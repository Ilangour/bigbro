"""Capte RAG : indexe data/transcripts dans Postgres (plein texte + pgvector) et sert la
recherche par MCP (HTTP + jeton Bearer). Un seul processus : un fil indexeur + le serveur.
Le serveur ne fait que retrouver les passages ; c'est Claude qui rédige les réponses."""
import hmac
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

TRANSCRIPTS = Path(os.environ.get("TRANSCRIPTS_DIR", "/data/transcripts"))
MIGRATIONS = Path(__file__).parent / "migrations"
MODEL = "BAAI/bge-m3"  # dense, 1024 dimensions (= vector(1024) dans la migration)
MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
THREADS = int(os.environ.get("THREADS", "4"))
WINDOW_S = 60    # durée maximale d'un passage
POLL_S = 30
RRF_K = 60       # constante habituelle de la fusion RRF
MAX_CHARS = 40_000  # plafond de transcription() : ~12 000 jetons, sous la limite MCP de Claude Code
TS = "YYYY-MM-DD HH24:MI:SS"

log = logging.getLogger("rag")


# --- Logique pure (testée par test_rag.py) -----------------------------------------------

def build_passages(segments, started_at, window_s=WINDOW_S):
    """Regroupe des segments consécutifs en fenêtres d'au plus window_s secondes (un segment
    plus long forme un passage à lui seul). Renvoie [{start_at, end_at, speakers, text}]."""
    # ponytail: fenêtres sans recouvrement ; si une idée coupée entre deux passages se
    # retrouve mal, faire chevaucher les fenêtres d'un ou deux segments.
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
        turns = []  # tours de parole : segments consécutifs du même locuteur fusionnés
        for seg in group:
            who = seg.get("speaker") or "inconnu"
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


def rrf(rankings, k=RRF_K):
    """Fusion RRF : chaque classement (liste d'ids, meilleur d'abord) donne 1/(k+rang) à ses
    ids. Renvoie [(id, score)] du meilleur au moins bon."""
    scores = {}
    for ranking in rankings:
        for rank, id_ in enumerate(ranking, 1):
            scores[id_] = scores.get(id_, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: -item[1])


def parse_when(value, end=False):
    """'2026-12-07' ou '2026-12-07T09:30' (heure de Paris). Une date seule en borne de fin
    couvre la journée entière."""
    if not value:
        return None
    try:
        when = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ToolError(f"Date invalide « {value} » : attendu « 2026-12-07 » ou « 2026-12-07T09:30 » "
                        "(heure de Paris).") from None
    return when + timedelta(days=1) if end and len(value.strip()) <= 10 else when


# --- Base et modèle ----------------------------------------------------------------------

def db():
    # ponytail: une connexion par opération, sans pool : largement suffisant pour un seul
    # utilisateur ; passer à psycopg_pool si les appels se multiplient.
    return psycopg.connect(
        host=os.environ.get("DB_HOST", "db"), dbname="capte", user="capte",
        password=Path(os.environ["DB_PASSWORD_FILE"]).read_text().strip(),
        options="-c timezone=Europe/Paris",  # les dates sans fuseau sont en heure de Paris
    )


def migrate():
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                     "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name not in done:
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,))
                log.info("migration appliquée : %s", path.name)


_model = None
_model_lock = threading.Lock()  # un seul calcul à la fois (indexeur et recherches partagent le modèle)


def embed(texts):
    global _model
    with _model_lock:
        if _model is None:
            import torch
            from sentence_transformers import SentenceTransformer
            torch.set_num_threads(THREADS)
            _model = SentenceTransformer(MODEL, revision=MODEL_REVISION, device="cpu")
        return _model.encode(texts, normalize_embeddings=True, batch_size=8, show_progress_bar=False).tolist()


# --- Indexation --------------------------------------------------------------------------

def index_file(path, mtime):
    """(Ré)indexe un JSON du transcriber : tout ce qui le concerne est remplacé en une transaction."""
    doc = json.loads(path.read_text())
    started_at = datetime.fromisoformat(doc["started_at"])
    segments = [s for s in doc["segments"] if s["text"].strip()]
    passages = build_passages(segments, started_at)
    vectors = []
    for i in range(0, len(passages), 8):  # par lots : une recherche peut passer entre deux
        vectors += embed([p["text"] for p in passages[i:i + 8]])
    with db() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM files WHERE name = %s", (path.name,))  # cascade : segments, passages
        cur.execute("INSERT INTO files (name, mtime, started_at, audio_seconds) VALUES (%s, %s, %s, %s)",
                    (path.name, mtime, started_at, doc.get("audio_seconds")))
        cur.executemany(
            "INSERT INTO segments (file, start_at, end_at, speaker, text) VALUES (%s, %s, %s, %s, %s)",
            [(path.name, started_at + timedelta(seconds=s["start"]), started_at + timedelta(seconds=s["end"]),
              s.get("speaker"), s["text"].strip()) for s in segments])
        cur.executemany(
            "INSERT INTO passages (file, start_at, end_at, speakers, text, embedding) "
            "VALUES (%s, %s, %s, %s, %s, %s::vector)",
            [(path.name, p["start_at"], p["end_at"], p["speakers"], p["text"], str(v))
             for p, v in zip(passages, vectors)])
    return len(segments), len(passages)


def indexer():
    unreadable = {}  # nom -> mtime déjà signalé illisible (on ne répète pas l'erreur toutes les 30 s)
    while True:
        try:
            embed(["."])  # charge le modèle (téléchargé au premier démarrage)
            with db() as conn:
                known = dict(conn.execute("SELECT name, mtime FROM files").fetchall())
            present = {p.name: p for p in TRANSCRIPTS.glob("*.json")}
            for name, path in sorted(present.items()):
                mtime = path.stat().st_mtime
                if mtime in (known.get(name), unreadable.get(name)):
                    continue
                t0 = time.monotonic()
                try:
                    n_seg, n_pas = index_file(path, mtime)
                except (ValueError, KeyError, TypeError, AttributeError, OSError):
                    # JSON illisible ou en cours d'écriture : réessayé dès que son mtime change.
                    log.exception("transcription illisible, ignorée : %s", name)
                    unreadable[name] = mtime
                    continue
                log.info("indexé %s : %d segments, %d passages en %.1f s", name, n_seg, n_pas, time.monotonic() - t0)
            gone = sorted(known.keys() - present.keys())
            if gone:
                with db() as conn:
                    conn.execute("DELETE FROM files WHERE name = ANY(%s)", (gone,))
                log.info("retiré de l'index (fichier disparu) : %s", ", ".join(gone))
        except Exception:
            log.exception("indexeur : erreur, nouvel essai dans %d s", POLL_S)
        time.sleep(POLL_S)


# --- Outils MCP --------------------------------------------------------------------------

mcp = MCPServer("capte", instructions=(
    "Capte : transcriptions horodatées de ce qu'Ilan dit et entend au quotidien (enregistrements "
    "de son iPhone, avec les locuteurs). Sers-t'en dès qu'une question porte sur ce qui a été dit, "
    "entendu ou décidé à l'oral. Les dates sont en heure de Paris. Les outils renvoient des "
    "extraits bruts (la transcription automatique peut contenir des erreurs) : à toi de rédiger "
    "la réponse en citant la date et l'heure."))

PASSAGE_FILTER = """(%(depuis)s::timestamptz IS NULL OR end_at >= %(depuis)s::timestamptz)
    AND (%(jusqu_a)s::timestamptz IS NULL OR start_at < %(jusqu_a)s::timestamptz)
    AND (%(locuteur)s::text IS NULL OR lower(%(locuteur)s::text) = ANY(lower(speakers::text)::text[]))"""


@mcp.tool()
def rechercher(question: str, depuis: str | None = None, jusqu_a: str | None = None,
               locuteur: str | None = None, limite: int = 15) -> dict:
    """Retrouve dans les transcriptions les passages (environ une minute chacun) qui parlent
    d'un sujet. À utiliser pour toute question du type « qu'est-ce qui a été dit sur… »,
    « quand ai-je parlé de… », « qui a dit que… ». Recherche hybride : par le sens et par les mots.

    question : le sujet, en français, en langage naturel ou en mots-clés.
    depuis / jusqu_a : bornes optionnelles, heure de Paris, « 2026-12-07 » ou « 2026-12-07T14:30 »
        (une date seule en jusqu_a inclut toute la journée).
    locuteur : ne garder que les passages où cette personne parle (ex. « ilan », « SPEAKER_01 »).
    limite : nombre maximal de passages (15 par défaut, 50 au plus).
    Renvoie les passages du plus pertinent au moins pertinent : début, fin, locuteurs, texte,
    fichier source, score (fusion RRF, utile seulement pour comparer les passages entre eux)."""
    limite = max(1, min(limite, 50))
    params = {"q": question, "vec": str(embed([question])[0]), "n": limite * 4, "locuteur": locuteur or None,
              "depuis": parse_when(depuis), "jusqu_a": parse_when(jusqu_a, end=True)}
    with db() as conn:
        # Natif pgvector >= 0.8 : continue le parcours de l'index quand les filtres écartent des voisins.
        conn.execute("SET hnsw.iterative_scan = relaxed_order")
        by_meaning = [r[0] for r in conn.execute(
            f"SELECT id FROM passages WHERE {PASSAGE_FILTER} ORDER BY embedding <=> %(vec)s::vector LIMIT %(n)s",
            params)]
        # ponytail: classement par mots sans pondération par rareté (ts_rank_cd n'a pas d'IDF, et la
        # liste de mots vides 'french' est courte : « le », « comment » comptent). D'abord les passages
        # qui contiennent tous les mots (ET), puis ceux qui en contiennent certains (OU), sinon une
        # question en langage naturel ne trouve rien. Effet de bord : « -mot » n'exclut pas vraiment.
        # Si la base grossit et que ce classement bruite : extension BM25 (ParadeDB pg_search).
        by_words = [r[0] for r in conn.execute(
            f"""WITH q AS (SELECT websearch_to_tsquery('french', %(q)s) AS all_words),
                     qq AS (SELECT all_words, replace(all_words::text, ' & ', ' | ')::tsquery AS any_word FROM q)
                SELECT id FROM passages, qq WHERE tsv @@ any_word AND {PASSAGE_FILTER}
                ORDER BY (tsv @@ all_words) DESC, ts_rank_cd(tsv, any_word) DESC, id LIMIT %(n)s""", params)]
        fused = rrf([by_meaning, by_words])[:limite]
        rows = {r[0]: r[1:] for r in conn.execute(
            f"SELECT id, to_char(start_at, '{TS}'), to_char(end_at, '{TS}'), speakers, text, file "
            "FROM passages WHERE id = ANY(%s)", ([i for i, _ in fused],))}
    return {"passages": [
        {"debut": rows[i][0], "fin": rows[i][1], "locuteurs": rows[i][2], "texte": rows[i][3],
         "fichier": rows[i][4], "score": round(score, 4)} for i, score in fused]}


@mcp.tool()
def transcription(depuis: str, jusqu_a: str, locuteur: str | None = None) -> dict:
    """Renvoie la transcription brute, dans l'ordre chronologique, de tout ce qui a été dit sur
    un intervalle de temps. À utiliser pour résumer ou relire une période (« résume ma matinée »,
    « que s'est-il dit entre 14 h et 15 h »), pas pour chercher un sujet (voir rechercher).

    depuis / jusqu_a : bornes obligatoires, heure de Paris, « 2026-12-07 » ou « 2026-12-07T09:00 »
        (une date seule en jusqu_a inclut toute la journée).
    locuteur : ne garder que les paroles de cette personne.
    Renvoie une ligne par segment : « [date heure] locuteur : texte ». Si « tronque » est vrai, la
    période dépasse la taille maximale : rappeler l'outil avec depuis = « reprendre_depuis »."""
    with db() as conn:
        rows = conn.execute(
            f"""SELECT to_char(start_at, '{TS}'), coalesce(speaker, 'inconnu'), text FROM segments
                WHERE start_at >= %(depuis)s::timestamptz AND start_at < %(jusqu_a)s::timestamptz
                  AND (%(locuteur)s::text IS NULL OR lower(speaker) = lower(%(locuteur)s::text))
                ORDER BY start_at, id""",
            {"depuis": parse_when(depuis), "jusqu_a": parse_when(jusqu_a, end=True),
             "locuteur": locuteur or None}).fetchall()
    lines, size, resume = [], 0, None
    for start, speaker, text in rows:
        line = f"[{start}] {speaker} : {text}"
        if lines and size + len(line) > MAX_CHARS:
            resume = start.replace(" ", "T")
            break
        lines.append(line)
        size += len(line) + 1
    return {"segments": len(lines), "segments_total": len(rows), "tronque": resume is not None,
            "reprendre_depuis": resume, "texte": "\n".join(lines)}


@mcp.tool()
def journees() -> dict:
    """Liste les jours pour lesquels il existe des enregistrements, avec pour chacun la première
    et la dernière heure de parole, la durée de parole, le nombre de segments et les locuteurs.
    À utiliser pour savoir ce qui est disponible avant de chercher ou de résumer une période."""
    with db() as conn:
        rows = conn.execute(
            """SELECT to_char(date_trunc('day', start_at), 'YYYY-MM-DD'), to_char(min(start_at), 'HH24:MI'),
                      to_char(max(end_at), 'HH24:MI'), round(sum(extract(epoch FROM end_at - start_at)))::int,
                      count(*), array_agg(DISTINCT coalesce(speaker, 'inconnu'))
               FROM segments GROUP BY 1 ORDER BY 1""").fetchall()
    return {"journees": [
        {"jour": r[0], "premiere_parole": r[1], "derniere_parole": r[2], "parole_secondes": r[3],
         "segments": r[4], "locuteurs": r[5]} for r in rows]}


# --- Serveur -----------------------------------------------------------------------------

class BearerAuth:
    """Refuse (401) toute requête HTTP sans le bon jeton « Authorization: Bearer … »."""

    def __init__(self, app, token):
        self.app, self.expected = app, b"Bearer " + token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            got = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(got, self.expected):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"www-authenticate", b"Bearer"), (b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"401 : jeton manquant ou invalide\n"})
                return
        await self.app(scope, receive, send)


def main():
    import uvicorn
    # force=True : remplace le journal « rich » installé par le SDK mcp ; seuls nos messages sont en INFO.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    log.setLevel(logging.INFO)
    token = Path(os.environ["MCP_TOKEN_FILE"]).read_bytes().strip()
    if len(token) < 32:
        raise SystemExit("jeton MCP absent ou trop court : lancer infra/compose/gen-password.sh")
    migrate()
    threading.Thread(target=indexer, daemon=True, name="indexer").start()
    # Sans état + réponses JSON : pas de session à perdre quand le conteneur redémarre.
    app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
    uvicorn.run(BearerAuth(app, token), host="0.0.0.0", port=8091, log_level="warning")


if __name__ == "__main__":
    main()
