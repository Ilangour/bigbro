"""BigBro RAG: indexes data/transcripts into Postgres (full text + pgvector) and serves
search over MCP (HTTP + Bearer token). A single process: one indexer thread + the server.
The server only retrieves passages; Claude writes the answers.
Each user (owner) has their own token and only ever sees their own transcripts
(data/transcripts/<owner>/)."""
import contextvars
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

TRANSCRIPTS = Path(os.environ.get("TRANSCRIPTS_DIR", "/data/transcripts"))
DEFAULT_OWNER = os.environ.get("DEFAULT_OWNER", "me")  # owner of the single-user token and install
owner = contextvars.ContextVar("owner")  # set per request by BearerAuth, read by the tools
MIGRATIONS = Path(__file__).parent / "migrations"
MODEL = "BAAI/bge-m3"  # dense, 1024 dimensions (= vector(1024) in the migration)
MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
THREADS = int(os.environ.get("THREADS", "4"))
WINDOW_S = 60    # maximum duration of a passage
POLL_S = 30
WAIT_S = 25      # a question gives up after this, before the phone does (30 s, app/Days.js)
WORDS_WEIGHT = 0.05  # share of the word search in the score. Chosen on the sets it was measured on (no
                     # separate control set, none is real speech): see test_search.py before changing it.
MAX_CHARS = 40_000  # cap for transcript(): ~12,000 tokens, under Claude Code's MCP limit
TS = "YYYY-MM-DD HH24:MI:SS"
PART_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d \d{1,4}\.m4a")  # as in transcriber.py

log = logging.getLogger("rag")


# --- Pure logic (tested by test_rag.py) --------------------------------------------------

def build_passages(segments, started_at, window_s=WINDOW_S):
    """Groups consecutive segments into windows of at most window_s seconds (a longer
    segment forms a passage on its own). Returns [{start_at, end_at, speakers, text}]."""
    # ponytail: non-overlapping windows; if an idea split between two passages is hard to
    # find, overlap the windows by one or two segments.
    groups, cur = [], []
    for seg in segments:
        if cur and seg["end"] - cur[0]["start"] > window_s:
            groups.append(cur)
            cur = []
        cur.append(seg)
    if cur:
        groups.append(cur)
    passages = []
    for group in groups:
        start_at = started_at + timedelta(seconds=group[0]["start"])
        turns = []  # speech turns: consecutive segments from the same speaker, merged
        for seg in group:
            who = seg.get("speaker") or "unknown"
            if turns and turns[-1][0] == who:
                turns[-1][1].append(seg["text"].strip())
            else:
                turns.append((who, [seg["text"].strip()]))
        passages.append({
            "start_at": start_at,
            "end_at": started_at + timedelta(seconds=group[-1]["end"]),
            "speakers": sorted({s["speaker"] for s in group if s.get("speaker")}),
            "text": f"{start_at:%Y-%m-%d %H:%M}\n" + "\n".join(f"{who} : {' '.join(t)}" for who, t in turns),
        })
    return passages


def fuse(candidates):
    """candidates: [(id, cosine, word score)]. Adds the scores rather than the ranks: the meaning leads,
    the words (relative to the best word score of this query) settle what is close.
    Returns [(id, score)] from best to worst, equal scores by id."""
    best = max((words for _, _, words in candidates), default=0) or 1
    scored = [(id_, cosine + WORDS_WEIGHT * words / best) for id_, cosine, words in candidates]
    return sorted(scored, key=lambda item: (-item[1], item[0]))


def upload_gaps(files):
    """files: (file stem, status) pairs, status in transcribed / waiting / empty / failed,
    later pairs win (list transcribed last). Returns the split recordings with a part that
    is not transcribed, a gap in the numbering being "missing".
    ponytail: a missing LAST part is invisible (no total known); add the expected end time
    of the recording if that bites."""
    memos = {}
    for stem, status in files:
        prefix, _, part = stem.partition(" ")
        if part.isdecimal() and len(part) <= 4:
            memos.setdefault(prefix, {})[int(part)] = status
    report = []
    for prefix, parts in sorted(memos.items()):
        problems = {str(n): parts.get(n, "missing") for n in range(1, max(parts) + 1)
                    if parts.get(n) != "transcribed"}
        if problems:
            report.append({"recording": prefix, "last_part_seen": max(parts), "problems": problems})
    return report


def hidden():
    """The transcripts the current owner erased from the phone, as named in the index. Hidden at once: the transcriber can be
    busy for 25 minutes before it takes the requests (erase-*.json). The requests first, its list second: it writes in the
    list, then deletes the request."""
    data, who, names = TRANSCRIPTS.parent, owner.get(), []
    for folder in [data / "inbox" / who] + [data / "inbox"] * (who == DEFAULT_OWNER):  # as in scan_uploads()
        for request in folder.glob("erase-*.json"):
            try:
                names += [n for n in json.loads(request.read_text())["names"] if isinstance(n, str) and PART_NAME.fullmatch(n)]
            except (OSError, ValueError, KeyError, TypeError, RecursionError):  # just taken, or unreadable: erases nothing
                pass
    try:
        names += (data / "erased" / f"{who}.txt").read_text(errors="replace").splitlines()
    except OSError:
        pass
    return sorted({f"{who}/{n.rpartition('.')[0]}.json" for n in names})


def scan_uploads(who):
    """Reads who's data/failed, data/inbox and data/transcripts folders for upload_gaps()
    (the top of the inbox is the default owner's)."""
    data = TRANSCRIPTS.parent

    def waiting(p):
        try:
            return p.is_file() and (p.stem, "waiting" if p.stat().st_size else "empty")
        except OSError:  # the transcriber has just moved it: read below, in transcripts
            return None
    inbox = list((data / "inbox" / who).glob("*"))
    if who == DEFAULT_OWNER:
        inbox += (data / "inbox").glob("*")
    files = [(p.stem, "failed") for p in (data / "failed" / who).glob("*")]
    files += filter(None, map(waiting, inbox))
    files += [(p.stem, "transcribed") for p in (TRANSCRIPTS / who).glob("*.json")]
    return upload_gaps(files)


def parse_when(value, end=False):
    """'2026-12-07' or '2026-12-07T09:30' (Paris time). A bare date as the end bound covers
    the whole day."""
    if not value:
        return None
    try:
        when = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ToolError(f"Invalid date '{value}': expected '2026-12-07' or '2026-12-07T09:30' "
                        "(Paris time).") from None
    return when + timedelta(days=1) if end and len(value.strip()) <= 10 else when


# --- Database and model ------------------------------------------------------------------

def db():
    # ponytail: one connection per operation, no pool: plenty for a single user; switch to
    # psycopg_pool if calls multiply.
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "db"), dbname="bigbro", user="bigbro",
        password=Path(os.environ["DB_PASSWORD_FILE"]).read_text().strip(),
        options="-c timezone=Europe/Paris",  # dates without a zone are in Paris time
    )


def migrate():
    with db() as conn:
        conn.execute("SELECT set_config('bigbro.default_owner', %s, false)", (DEFAULT_OWNER,))  # 002_owners.sql
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                     "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,))
                log.info("migration applied: %s", path.name)


_model = None
_free = threading.Condition()  # one computation at a time, a question before the indexer: a plain lock
_busy, _asking = False, 0      # is unfair, and made a question wait for several batches


def has_bf16(cpuinfo="/proc/cpuinfo"):
    """bfloat16 is 2.7 times faster on a processor that has it, 2.8 times slower on the others."""
    try:
        return "avx512_bf16" in Path(cpuinfo).read_text().split()
    except OSError:
        return False


def encode(texts):
    global _model
    import torch
    if _model is None:
        from sentence_transformers import SentenceTransformer
        torch.set_num_threads(THREADS)
        fast = has_bf16()
        _model = SentenceTransformer(MODEL, revision=MODEL_REVISION, device="cpu",
                                     model_kwargs={"dtype": torch.bfloat16} if fast else {})
        log.info("model loaded in %s", "bf16" if fast else "fp32")
    vectors = _model.encode(texts, convert_to_tensor=True, batch_size=8, show_progress_bar=False)
    return torch.nn.functional.normalize(vectors.float(), dim=1).tolist()  # a length measured in bf16 is wrong


def embed(texts, question=True):
    """The vectors of the texts. The indexer (question=False) only gets the model when no question waits."""
    global _busy, _asking
    with _free:
        _asking += question
        try:
            # The time limit is for the first start, when the model is being downloaded.
            if not _free.wait_for(lambda: not _busy and (question or not _asking), WAIT_S if question else None):
                raise ToolError("The search model is still loading: try again in a minute.")
        finally:
            _asking -= question
            _free.notify_all()  # the indexer may be waiting for this question to leave
        _busy = True
    try:
        return encode(texts)
    finally:
        with _free:
            _busy = False
            _free.notify_all()


# --- Indexing ----------------------------------------------------------------------------

def index_file(path, mtime, name):
    """(Re)indexes one transcriber JSON, named "<owner>/<file>.json" in the index: everything
    about it is replaced in one transaction."""
    doc = json.loads(path.read_text())
    started_at = datetime.fromisoformat(doc["started_at"])
    segments = [s for s in doc["segments"] if s["text"].strip()]
    passages = build_passages(segments, started_at)
    # One at a time: a batch is no faster on a CPU, and a question goes in between two.
    vectors = [embed([p["text"]], question=False)[0] for p in passages]
    with db() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM files WHERE name = %s", (name,))  # cascade: segments, passages
        cur.execute("INSERT INTO files (name, mtime, started_at, audio_seconds) VALUES (%s, %s, %s, %s)",
                    (name, mtime, started_at, doc.get("audio_seconds")))
        cur.executemany(
            "INSERT INTO segments (file, start_at, end_at, speaker, text) VALUES (%s, %s, %s, %s, %s)",
            [(name, started_at + timedelta(seconds=s["start"]), started_at + timedelta(seconds=s["end"]),
              s.get("speaker"), s["text"].strip()) for s in segments])
        cur.executemany(
            "INSERT INTO passages (file, start_at, end_at, speakers, text, embedding) "
            "VALUES (%s, %s, %s, %s, %s, %s::vector)",
            [(name, p["start_at"], p["end_at"], p["speakers"], p["text"], str(v))
             for p, v in zip(passages, vectors)])
    return len(segments), len(passages)


def indexer():
    import voices  # imports this module
    stale = True  # the voices of the days are to be worked out again
    unreadable = {}  # name -> mtime already reported unreadable (no repeating the error every 30 s)
    while True:
        try:
            embed(["."], question=False)  # loads the model (downloaded on first start)
            with db() as conn:
                known = dict(conn.execute("SELECT name, mtime FROM files").fetchall())
            present = {f"{p.parent.name}/{p.name}": p for p in TRANSCRIPTS.glob("*/*.json")}
            for name, path in sorted(present.items()):
                mtime = path.stat().st_mtime
                if mtime in (known.get(name), unreadable.get(name)):
                    continue
                t0 = time.monotonic()
                try:
                    n_seg, n_pas = index_file(path, mtime, name)
                except (ValueError, KeyError, TypeError, AttributeError, OSError):
                    # JSON unreadable or still being written: retried as soon as its mtime changes.
                    log.exception("unreadable transcript, skipped: %s", name)
                    unreadable[name] = mtime
                    continue
                stale = True
                log.info("indexed %s: %d segments, %d passages in %.1f s", name, n_seg, n_pas, time.monotonic() - t0)
            gone = sorted(known.keys() - present.keys())
            if gone:
                stale = True
                with db() as conn:
                    conn.execute("DELETE FROM files WHERE name = ANY(%s)", (gone,))
                log.info("removed from the index (file gone): %s", ", ".join(gone))
            if stale:  # else a search would read a month of transcripts at once
                voices.prepare({p.parent.name for p in present.values()})
                stale = False
        except Exception:
            log.exception("indexer: error, retrying in %d s", POLL_S)
        time.sleep(POLL_S)


# --- MCP tools ---------------------------------------------------------------------------

mcp = MCPServer("bigbro", instructions=(
    "BigBro: timestamped transcripts of what the user says and hears day to day (recordings "
    "from their iPhone, with speakers). Use it whenever a question is about what was said, "
    "heard or decided out loud. Dates are in Paris time. The tools return raw excerpts "
    "(automatic transcription may contain errors): it is up to you to write the answer, "
    "quoting the date and time."))

PASSAGE_FILTER = """(%(since)s::timestamptz IS NULL OR end_at >= %(since)s::timestamptz)
    AND (%(until)s::timestamptz IS NULL OR start_at < %(until)s::timestamptz)
    AND (%(speaker)s::text IS NULL OR lower(%(speaker)s::text) = ANY(lower(speakers::text)::text[]))
    AND owner = %(owner)s AND file <> ALL(%(hidden)s::text[])"""


@mcp.tool()
def search(query: str, since: str | None = None, until: str | None = None,
           speaker: str | None = None, limit: int = 15) -> dict:
    """Finds the transcript passages (about one minute each) that talk about a topic. Use it
    for any question like "what was said about…", "when did I talk about…", "who said that…".
    Hybrid search: by meaning and by words.

    query: the topic, in natural language or keywords, ideally in the language of the
        transcripts (the word search uses the French text search configuration).
    since / until: optional bounds, Paris time, "2026-12-07" or "2026-12-07T14:30"
        (a bare date as until includes the whole day).
    speaker: keep only passages where this person speaks (e.g. "alice", "SPEAKER_01").
    limit: maximum number of passages (15 by default, 50 at most).
    Returns passages from most to least relevant: start, end, speakers, text, source file,
    score (closeness of meaning plus a little for shared words, only useful to compare passages
    of one search with each other)."""
    return find(query, since, until, speaker, limit)


def find(query, since=None, until=None, speaker=None, limit=15, also=""):
    """search(), for the phone app too. also: more words for the word search only, such as a name as it was heard."""
    limit = max(1, min(limit, 50))
    params = {"q": f"{also} {query}".strip(), "vec": str(embed([query])[0]), "n": limit * 4, "speaker": speaker or None,
              "since": parse_when(since), "until": parse_when(until, end=True), "owner": owner.get(), "hidden": hidden()}
    with db() as conn:
        # Native in pgvector >= 0.8: keeps scanning the index when filters discard neighbours.
        conn.execute("SET hnsw.iterative_scan = relaxed_order")
        # The nearest passages by meaning and the best ones by words, each with both scores.
        # ponytail: word ranking without rarity weighting (ts_rank_cd has no IDF, and the 'french'
        # stop word list is short: "le", "comment" count), hence its small weight. Any word is enough,
        # otherwise a natural-language question finds nothing. Side effect: "-word" does not really
        # exclude. BM25 in plain SQL measured +0.01 nDCG for twice the time: not worth it yet.
        rows = {r[0]: r[1:] for r in conn.execute(
            f"""WITH q AS (SELECT replace(websearch_to_tsquery('french', %(q)s)::text, ' & ', ' | ')::tsquery AS any_word),
                     by_meaning AS (SELECT id FROM passages WHERE {PASSAGE_FILTER}
                                    ORDER BY embedding <=> %(vec)s::vector LIMIT %(n)s),
                     by_words AS (SELECT id FROM passages, q WHERE tsv @@ any_word AND {PASSAGE_FILTER}
                                  ORDER BY ts_rank_cd(tsv, any_word) DESC, id LIMIT %(n)s)
                SELECT id, 1 - (embedding <=> %(vec)s::vector), ts_rank_cd(tsv, any_word),
                       to_char(start_at, '{TS}'), to_char(end_at, '{TS}'), speakers, text, file
                FROM passages, q WHERE owner = %(owner)s
                  AND id IN (SELECT id FROM by_meaning UNION SELECT id FROM by_words)""", params)}
    fused = fuse([(i, r[0], r[1]) for i, r in rows.items()])[:limit]
    return {"passages": [
        {"start": rows[i][2], "end": rows[i][3], "speakers": rows[i][4], "text": rows[i][5],
         "file": rows[i][6], "score": round(score, 4)} for i, score in fused]}


@mcp.tool()
def transcript(since: str, until: str, speaker: str | None = None) -> dict:
    """Returns the raw transcript, in chronological order, of everything that was said over a
    time range. Use it to summarise or re-read a period ("summarise my morning", "what was
    said between 2 pm and 3 pm"), not to look for a topic (see search).

    since / until: required bounds, Paris time, "2026-12-07" or "2026-12-07T09:00"
        (a bare date as until includes the whole day).
    speaker: keep only what this person said.
    Returns one line per segment: "[date time] speaker : text". If "truncated" is true, the
    period exceeds the maximum size: call the tool again with since = "resume_from"."""
    with db() as conn:
        rows = conn.execute(
            f"""SELECT to_char(start_at, '{TS}'), coalesce(speaker, 'unknown'), text FROM segments
                WHERE owner = %(owner)s AND start_at >= %(since)s::timestamptz AND start_at < %(until)s::timestamptz
                  AND (%(speaker)s::text IS NULL OR lower(speaker) = lower(%(speaker)s::text))
                  AND file <> ALL(%(hidden)s::text[])
                ORDER BY start_at, id""",
            {"since": parse_when(since), "until": parse_when(until, end=True),
             "speaker": speaker or None, "owner": owner.get(), "hidden": hidden()}).fetchall()
    lines, size, resume = [], 0, None
    for start, who, text in rows:
        line = f"[{start}] {who} : {text}"
        if lines and size + len(line) > MAX_CHARS:
            resume = start.replace(" ", "T")
            break
        lines.append(line)
        size += len(line) + 1
    return {"segments": len(lines), "segments_total": len(rows), "truncated": resume is not None,
            "resume_from": resume, "text": "\n".join(lines)}


@mcp.tool()
def days() -> dict:
    """Lists the days for which recordings exist, each with the first and last time of
    speech, the speech duration, the number of segments and the speakers. Use it to know
    what is available before searching or summarising a period.
    upload_problems lists recording parts that are not transcribed: "missing" (never
    received), "empty" (0-byte file, to re-send), "waiting" (in the queue)
    or "failed" (transcription error). Tell the user about missing, empty and failed parts."""
    with db() as conn:
        rows = conn.execute(
            """SELECT to_char(date_trunc('day', start_at), 'YYYY-MM-DD'), to_char(min(start_at), 'HH24:MI'),
                      to_char(max(end_at), 'HH24:MI'), round(sum(extract(epoch FROM end_at - start_at)))::int,
                      count(*), array_agg(DISTINCT coalesce(speaker, 'unknown'))
               FROM segments WHERE owner = %s AND file <> ALL(%s::text[]) GROUP BY 1 ORDER BY 1""", (owner.get(), hidden())).fetchall()
    return {"days": [
        {"day": r[0], "first_speech": r[1], "last_speech": r[2], "speech_seconds": r[3],
         "segments": r[4], "speakers": r[5]} for r in rows],
        "upload_problems": scan_uploads(owner.get())}


# --- Server ------------------------------------------------------------------------------

def tokens():
    """token -> owner: secrets/mcp-tokens/<owner> files (infra/compose/add-user.sh), plus the
    single-user token of earlier installs for the default owner. Read on each request, so a new
    user needs no restart; tokens under 32 characters are ignored."""
    found = {}
    legacy = Path(os.environ["MCP_TOKEN_FILE"])
    folder = Path(os.environ.get("MCP_TOKENS_DIR", "/run/secrets/mcp-tokens"))
    for path, who in [(legacy, DEFAULT_OWNER)] + [(p, p.name) for p in sorted(folder.glob("*"))]:
        token = path.read_bytes().strip() if path.is_file() else b""
        if len(token) >= 32:
            found[token] = who
    return found


def who_holds(header, known):
    """The owner whose token is in the "Authorization: Bearer …" header, else None. Compares
    with every token in constant time (no early exit that would leak which one matched)."""
    match = None
    for token, who in known.items():
        if hmac.compare_digest(header, b"Bearer " + token):
            match = who
    return match


class BearerAuth:
    """Rejects (401) any HTTP request without a known "Authorization: Bearer …" token; else runs
    it as the token's owner."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            who = who_holds(dict(scope["headers"]).get(b"authorization", b""), tokens())
            if who is None:
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"www-authenticate", b"Bearer"), (b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"401: missing or invalid token\n"})
                return
            owner.set(who)
        await self.app(scope, receive, send)


def main():
    import uvicorn
    # force=True: replaces the "rich" logger installed by the mcp SDK; only our messages are at INFO.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    log.setLevel(logging.INFO)
    if not tokens():
        raise SystemExit("No MCP token (or too short): run infra/compose/gen-password.sh or add-user.sh")
    migrate()
    threading.Thread(target=indexer, daemon=True, name="indexer").start()
    # For the phone app: a port of its own, never published (compose.yml), reached through Apache only.
    import app_api
    phone = uvicorn.Server(uvicorn.Config(app_api.app, host="0.0.0.0", port=8093, log_level="warning"))
    threading.Thread(target=phone.run, daemon=True, name="phone").start()
    # Stateless + JSON responses: no session to lose when the container restarts.
    app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
    uvicorn.run(BearerAuth(app), host="0.0.0.0", port=8091, log_level="warning")


if __name__ == "__main__":
    import rag  # the one copy of this module, shared with app_api
    rag.main()
