#!/usr/bin/env python3
"""Keeps the app's dashboard up to date as transcripts arrive.

Run every few minutes (see infra/dashboard). When new transcripts are there, asks Claude Code what they
change (prompt.md) and applies the answer to the dashboard. Claude gets no tools and only returns changes,
checked here before they are applied. If it fails (no network, usage limit), the transcripts stay pending
and are taken at a later run: 2 minutes after the first failure, then 10, 30 and 60.

Uses the Claude Code installed on this machine: with the account of its owner for their own dashboard,
with their own for the others, because a Claude subscription is for the person who pays it. They send an
API key from the app (kept in infra/compose/secrets/anthropic-<owner>), or sign in themselves, on this
machine, with claude-login.sh. The text of the transcripts is sent to Anthropic, never the audio.

  dashboard.py <owner>              process what is new
  dashboard.py <owner> --skip-all   mark every present transcript as processed (existing dashboard)
"""
import argparse, fcntl, json, os, re, shutil, subprocess, sys, tempfile, unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", HERE.parent / "data"))
SECRETS = Path(os.environ.get("SECRETS_DIR", HERE.parent / "infra/compose/secrets"))
MODEL = os.environ.get("DASHBOARD_MODEL", "opus")
EFFORT = os.environ.get("DASHBOARD_EFFORT", "high")
MAX_CHARS = 120_000   # of transcript per request; the rest follows in the next one
KEEP = 300            # earlier versions kept in history/
WAITS = [2, 10, 30, 60]  # minutes before asking again after 1, 2, 3, 4 or more failures in a row
COLORS = ["#4ea7c9", "#8f84e0", "#5fb987", "#d49a3c", "#d9779b", "#e08a5b", "#8aa2c2", "#b5b14a", "#5aa9a0", "#a98be0"]
DAY, HOUR = r"^\d{4}-\d\d-\d\d$", r"^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$"


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def many(item):
    return {"type": "array", "items": item}


TEXT, FLAG = {"type": "string"}, {"type": "boolean"}
MAYBE = {"type": ["string", "null"]}
SOURCE = {"anyOf": [obj(date=TEXT, time=TEXT, text=TEXT), {"type": "null"}]}  # where it was said
SCHEMA = obj(
    projects=many(obj(id=TEXT, name=TEXT, state=TEXT, health={"enum": ["on", "risk", "off"]}, blocker=MAYBE)),
    discussions=many(obj(id=MAYBE, project=TEXT, date=TEXT, start=TEXT, end=TEXT, kind=TEXT, title=TEXT,
                         people=many(TEXT), block=FLAG, summary=TEXT,
                         excerpt=many(obj(time=TEXT, who=TEXT, text=TEXT)))),
    todo=many(obj(project=TEXT, what=TEXT, since=TEXT, due=MAYBE, due_on=MAYBE, source=SOURCE)),
    awaited=many(obj(project=TEXT, who=TEXT, what=TEXT, since=TEXT, due=MAYBE, due_on=MAYBE, source=SOURCE)),
    closed=many(obj(id=TEXT, how={"enum": ["done", "dropped"]})),
    decisions=many(obj(project=TEXT, date=TEXT, text=TEXT, lean=FLAG, source=SOURCE)),
    settled=many(TEXT),
    private={"type": "integer"},
)
LISTS = {"mine": "t", "theirs": "w", "decisions": "d", "episodes": "e"}  # list -> id prefix


def with_ids(board):
    """Gives an id to every entry that has none; ids are never reused."""
    n = board.setdefault("next_id", 1)
    for p in board["projects"]:
        for name, prefix in LISTS.items():
            for x in p.setdefault(name, []):
                if "id" not in x:
                    x["id"], n = f"{prefix}{n}", n + 1
        p.setdefault("done", [])
        p.setdefault("people", [])
    board["next_id"] = n
    return board


def is_day(d):
    try:
        return bool(re.fullmatch(DAY, d) and date.fromisoformat(d))
    except ValueError:  # 2026-02-31
        return False


def words(t):
    """The words alone: no case, accents, punctuation or hesitations."""
    plain = "".join(c for c in unicodedata.normalize("NFD", t.casefold().replace("œ", "oe")) if not unicodedata.combining(c))
    return " " + "".join(f"{w} " for w in re.findall(r"\d+|[^\W\d_]+", plain) if w not in ("euh", "heu", "hum", "hmm"))


def said_on(text, day, time, quote):
    """The day a quote was said, None if it is not in the transcript at that time. `day`: its real day, or the
    one of its heading, which differ after midnight. The quote may go on over the next lines, or start there.
    What it leaves out must show ("..."): a "not" dropped in silence would change the meaning."""
    parts = [w for q in re.split(r"…|\.{3}", quote) if (w := words(q)).strip()]
    if not parts:
        return None
    for piece in re.split(r"^## ", text, flags=re.M)[1:]:
        head, *lines = piece.splitlines()
        for i, line in enumerate(lines):
            if not line.startswith(f"[{time}]"):
                continue
            real = head[:10]
            if time < head[12:17]:  # the part began before midnight
                real = f"{date.fromisoformat(real) + timedelta(days=1)}"
            if day not in (real, head[:10]):
                continue
            heard = words(" ".join(l.partition(" : ")[2] for l in lines[i:i + 4]))
            at = 0
            for w in parts:
                at = heard.find(w, at)
                if at < 0:
                    break
                at += len(w) - 1
            else:
                return real
    return None


def apply(board, change, text, today):
    """Applies Claude's answer to the dashboard, in place. `text`: the transcript it was given.
    Returns what was refused: unknown ids or projects, dates that are not dates, invented quotes."""
    refused = []
    with_ids(board)
    projects = {p["id"]: p for p in board["projects"]}

    for c in change["projects"]:
        p = projects.get(c["id"])
        if p is None:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", c["id"]) or not c["name"].strip():
                refused.append(f"project {c['id']!r}")
                continue
            used = {q["color"] for q in projects.values()}
            color = next((k for k in COLORS if k not in used), COLORS[len(projects) % len(COLORS)])
            p = {"id": c["id"], "name": c["name"].strip(), "color": color, "people": [], "done": [], **{k: [] for k in LISTS}}
            projects[p["id"]] = p
            board["projects"].append(p)
        if c["state"].strip():
            p["state"] = c["state"].strip()
        p["health"], p["blocker"] = c["health"], c["blocker"]

    def target(x, *days):
        if not all(is_day(d) and d <= today for d in days):
            refused.append(f"date {days}")
            return None
        if x["project"] == "autre" and "autre" not in projects:  # prompt.md always offers it, a new dashboard has none
            projects["autre"] = {"id": "autre", "name": "Autre", "color": COLORS[len(projects) % len(COLORS)], "state": "", "health": "on",
                                 "blocker": None, "people": [], "done": [], **{k: [] for k in LISTS}}
            board["projects"].append(projects["autre"])
        if x["project"] not in projects:
            refused.append(f"unknown project {x['project']!r}")
        return projects.get(x["project"])

    def people(p, names):
        p["people"] += [n for n in dict.fromkeys(names) if n and n not in p["people"]]

    where = {x["id"]: (p, name, x) for p in board["projects"] for name in LISTS for x in p[name]}
    for c in change["closed"]:
        p, name, x = where.get(c["id"], (None, None, None))
        if name not in ("mine", "theirs"):
            refused.append(f"close {c['id']!r}")
        elif x in p[name]:
            p[name].remove(x)
            if c["how"] == "done":
                p["done"].insert(0, {"what": x["what"], "date": today})
    for i in change["settled"]:
        _, name, x = where.get(i, (None, None, None))
        if name == "decisions":
            x.pop("lean", None)
        else:
            refused.append(f"settle {i!r}")

    def add(p, name, x, key):
        """Refuses an exact repeat: the phone also tells tasks apart by their text."""
        if any(x[key].casefold() == y[key].casefold() for y in p[name]):
            refused.append(f"repeat {x[key]!r}")
        else:
            p[name].insert(0, x)

    def extra(x):
        """The optional fields that hold; a wrong one is dropped, not the entry."""
        out = {"due": x["due"]} if x.get("due") else {}
        if day := x.get("due_on"):
            if is_day(day):  # most often in the future
                out["due_on"] = day
            else:
                refused.append(f"due_on {day!r}")
        if q := x.get("source"):
            if day := said_on(text, q["date"], q["time"], q["text"]):
                out["source"] = {"date": day, "time": q["time"], "text": q["text"].strip()}
            else:
                refused.append(f"source {q['date']} {q['time']}")
        return out

    for t in change["todo"]:
        if p := target(t, t["since"]):
            add(p, "mine", {"what": t["what"].strip(), "since": t["since"], **extra(t)}, "what")
    for t in change["awaited"]:
        if p := target(t, t["since"]):
            add(p, "theirs", {"from": t["who"].strip() or "?", "what": t["what"].strip(), "since": t["since"], **extra(t)}, "what")
            people(p, [t["who"].strip()])
    for d in change["decisions"]:
        if p := target(d, d["date"]):
            add(p, "decisions", {"date": d["date"], "text": d["text"].strip(), **({"lean": True} if d["lean"] else {}), **extra(d)}, "text")

    for d in change["discussions"]:
        d |= {k: re.sub(r"^(?=\d:)", "0", d[k]) for k in ("start", "end")}  # 9:05
        if not (re.fullmatch(HOUR, d["start"]) and re.fullmatch(HOUR, d["end"])):
            refused.append(f"hours {d['start']} {d['end']}")
            continue
        p = target(d, d["date"])
        if not p:
            continue
        d |= {"start": d["start"][:5], "end": d["end"][:5]}  # Claude often copies the seconds of the transcript
        after = f"{date.fromisoformat(d['date']) + timedelta(days=1)}"  # a discussion can go past midnight
        quotes = [[q["time"], q["who"], q["text"]] for q in d["excerpt"]
                  if said_on(text, d["date"], q["time"], q["text"]) or (q["time"] < d["start"] and said_on(text, after, q["time"], q["text"]))]
        if len(quotes) < len(d["excerpt"]):
            refused.append(f"quote not found in {d['title']!r}")
        e = {k: d[k] for k in ("date", "start", "end", "kind", "title", "people", "summary")}
        e["excerpt"] = quotes[:3]
        if d["block"]:
            e["block"] = True
        if d["id"]:
            q, name, old = where.get(d["id"], (None, None, None))
            if name != "episodes":
                refused.append(f"continue {d['id']!r}")
                continue
            q["episodes"].remove(old)  # the same discussion, longer
            e |= {"id": old["id"], "date": old["date"], "start": min(old["start"], e["start"]),
                  "people": list(dict.fromkeys(old["people"] + e["people"])),
                  "excerpt": (old["excerpt"] + e["excerpt"])[:3]}
            e["end"] = max(old["end"], e["end"]) if old["date"] == d["date"] else e["end"]
        p["episodes"].append(e)
        p["episodes"].sort(key=lambda x: (x["date"], x["start"]))
        people(p, e["people"])

    rank = {"off": 0, "risk": 1, "on": 2}
    last = lambda p: max((e["date"] + e["start"] for e in p["episodes"]), default="")
    board["projects"].sort(key=last, reverse=True)
    board["projects"].sort(key=lambda p: (p["id"] == "autre", rank[p["health"]]))
    with_ids(board)
    return refused


def digest(board):
    """What Claude needs to know of the dashboard: all that is open, and the recent past."""
    out = []
    bare = lambda entries: [{k: v for k, v in x.items() if k != "source"} for x in entries]  # the quotes are for the app
    for p in board["projects"]:
        out.append({k: p.get(k) for k in ("id", "name", "state", "health", "blocker", "people")} | {
            "todo": bare(p["mine"]), "awaited": bare(p["theirs"]),
            "recently_done": p["done"][:10],
            "decisions": bare(sorted(p["decisions"], key=lambda d: d["date"], reverse=True)[:12]),
            "discussions": [{k: e[k] for k in ("id", "date", "start", "end", "title", "people", "summary")} for e in p["episodes"][-4:]]})
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def read(path):
    """A transcript as (start, end, text), text empty when nobody spoke."""
    d = json.loads(path.read_text())
    start = datetime.fromisoformat(d["started_at"]).replace(tzinfo=None)
    lines = [f"[{start + timedelta(seconds=s['start']):%H:%M:%S}] {s.get('speaker') or 'unknown'} : {s['text'].strip()}" for s in d["segments"]]
    return start, start + timedelta(seconds=d["audio_seconds"]), "\n".join(lines)


def undo_erased(home, board, seen, erased):
    """Recordings erased from the app must leave the dashboard: goes back to the version before the first
    batch that held one; the other transcripts since then are processed again. Returns the board, or None
    if there is nothing to undo."""
    file = home / "batches.json"
    batches = json.loads(file.read_text()) if file.exists() else []
    first = next((i for i, b in enumerate(batches) if erased & set(b["files"])), None)
    if first is None:
        return None
    before = batches[first]["before"]
    if before and not (home / "history" / before).exists():
        raise SystemExit(f"Cannot take erased recordings out of the dashboard: {before} is gone")
    old = json.loads((home / "history" / before).read_text()) if before else {"updated": "", "projects": []}
    if "ai" in board:
        old["ai"] = board["ai"]
    for b in batches[first:]:
        seen -= set(b["files"])
    for b in batches[first + 1:]:  # these versions hold what was erased
        if b["before"]:
            (home / "history" / b["before"]).unlink(missing_ok=True)
    (home / "tail.json").unlink(missing_ok=True)
    save(home / "dashboard.json", old)
    save(home / "processed.json", sorted(seen))
    save(file, batches[:first])  # last: a crash before this starts again
    return old


class Refused(Exception):
    """The AI account of this user does not work: they have to act, trying again will not help."""


def take_key(owner, folder):
    """Moves the key sent by the app out of the upload folder. An empty file takes the key away."""
    sent, kept = folder / "ai-key.txt", SECRETS / f"anthropic-{owner}"
    if not sent.is_file():
        return False
    key = sent.read_text(errors="replace").strip()
    sent.unlink()
    kept.unlink(missing_ok=True)
    if re.fullmatch(r"sk-ant-[A-Za-z0-9_-]{20,300}", key):
        with open(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(key)
    return True


def account_of(owner):
    """The environment that gives Claude Code the account of this owner; None if they have none yet.
    The owner of the machine uses the one it is signed in with; a guest (add-user.sh) never does."""
    file, login = SECRETS / f"anthropic-{owner}", SECRETS / f"claude-{owner}"
    if file.is_file() and (key := file.read_text().strip()):
        return {"ANTHROPIC_API_KEY": key}
    if login.is_dir():
        return {"CLAUDE_CONFIG_DIR": str(login)}
    return None if (SECRETS / "users" / f"{owner}.txt").exists() else {}


def ask(request, account):
    """Claude's answer, checked against SCHEMA by Claude Code. No tools, none of the user's settings."""
    claude = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    if account:  # never two accounts at once
        env.pop("ANTHROPIC_API_KEY", None)
        env |= account
    with tempfile.TemporaryDirectory() as empty:
        r = subprocess.run(
            [claude, "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--no-session-persistence",
             "--model", MODEL, "--effort", EFFORT, "--system-prompt", (HERE / "prompt.md").read_text(),
             "--output-format", "json", "--json-schema", json.dumps(SCHEMA)],
            input=request, capture_output=True, text=True, cwd=empty, env=env, timeout=1200)
    try:
        answer = json.loads(r.stdout)
    except ValueError:
        raise SystemExit(f"Claude Code failed ({r.returncode}): {(r.stderr or r.stdout)[-300:]}")
    if r.returncode or answer.get("is_error") or not isinstance(answer.get("structured_output"), dict):
        reason = str(answer.get("result"))[-300:]
        if account and re.search(r"invalid.*api.key|authentication|not logged in|/login|credit balance|401|403", reason, re.I):
            raise Refused(reason)
        raise SystemExit(f"Claude Code failed ({r.returncode}): {reason}")
    return answer["structured_output"], answer


def save(path, value):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False))
    tmp.replace(path)


def recall(path, default):
    """A small file that is safe to lose: missing or cut (power loss), the default."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("owner")
    ap.add_argument("--skip-all", action="store_true")
    args = ap.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", args.owner):
        raise SystemExit("Invalid owner")
    home = DATA / "dashboard" / args.owner
    (home / "history").mkdir(parents=True, exist_ok=True)
    lock = open(home / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return  # the previous run is still working
    board_file, seen_file = home / "dashboard.json", home / "processed.json"
    board = json.loads(board_file.read_text()) if board_file.exists() else {"updated": "", "projects": []}
    seen = set(json.loads(seen_file.read_text())) if seen_file.exists() else set()
    # Where the app reads it: the upload folder of its login (top of the inbox for the single-user login).
    own = DATA / "inbox" / args.owner
    public = (own if own.is_dir() else DATA / "inbox") / "dashboard.json"

    erased_file = DATA / "erased" / f"{args.owner}.txt"  # written by the transcriber
    if erased_file.exists():
        erased = {f"{Path(n).stem}.json" for n in erased_file.read_text().splitlines()}
        if (old := undo_erased(home, board, seen, erased)) is not None:
            board = old
            save(public, board)
            print("Erased recordings taken out of the dashboard", flush=True)

    now = datetime.now().timestamp()
    files = [f for f in (DATA / "transcripts" / args.owner).glob("*.json") if f.name not in seen and now - f.stat().st_mtime > 5]
    if args.skip_all:
        save(seen_file, sorted(seen | {f.name for f in files}))
        return print(f"{len(files)} transcripts marked as processed")

    account = account_of(args.owner)
    if (key_changed := take_key(args.owner, public.parent)):
        account = account_of(args.owner)

    def tell(ai):
        """ai: "ok", "missing" or "refused", shown by the app."""
        if board.get("ai") != ai or not public.exists():
            board["ai"] = ai
            save(board_file, board)
            save(public, board)

    if account is None:
        return tell("missing")  # the transcripts wait: they are taken once an AI is connected
    retry = home / "retry.json"  # after a failure: { failures, until }
    if key_changed:
        retry.unlink(missing_ok=True)
    if key_changed or board.get("ai") == "missing":
        tell("ok")
    if board.get("ai") == "refused" and not key_changed and datetime.now().minute % 30 > 2:
        return  # no use insisting every 2 minutes; credit may have been added
    pending, bad = [], []
    for f in files:
        try:
            pending.append((*read(f), f))
        except Exception:  # cut, still being written, undated: the others go on, this one is tried again next time
            bad.append(f.name)
    skipped = home / "unreadable.json"  # said once, not at every run
    known = recall(skipped, [])
    for name in sorted(set(bad) - set(known)):
        print(f"Unreadable transcript, skipped: {name}", flush=True)
    if sorted(bad) != known:
        save(skipped, sorted(bad))
    pending.sort()
    if silent := [f.name for *_, text, f in pending if not text]:
        seen |= set(silent)
        save(seen_file, sorted(seen))
    pending = [x for x in pending if x[2]]
    failed = recall(retry, {"failures": 0, "until": 0})
    if 0 < failed["until"] - now <= WAITS[-1] * 60:  # further away: the clock of the machine was changed
        return
    while pending:
        batch, size = [], 0
        while pending and (not batch or size + len(pending[0][2]) <= MAX_CHARS):
            batch.append(pending.pop(0))
            size += len(batch[-1][2])
        first, last = batch[0][0], max(x[1] for x in batch)
        text = "\n\n".join(f"## {start:%Y-%m-%d}, {start:%H:%M} to {end:%H:%M}\n{body}" for start, end, body, _ in batch)
        context = home / "tail.json"  # end of the last piece, if this one follows it
        tail = json.loads(context.read_text()) if context.exists() else None
        follows = tail and timedelta(0) <= first - datetime.fromisoformat(tail["end"]) + timedelta(minutes=1) < timedelta(minutes=30)
        with_ids(board)
        request = (
            f"The user is \"{args.owner}\" (also their speaker label, once their voice is known; before that, find them among the voices). It is {datetime.now():%Y-%m-%d %H:%M}.\n\n"
            f"<dashboard updated=\"{board['updated']}\">\n{digest(board)}\n</dashboard>\n\n"
            f"<already_processed>\n{tail['text'] if follows else ''}\n</already_processed>\n\n<new_transcript>\n{text}\n</new_transcript>")
        try:
            change, answer = ask(request, account)
            refused = apply(board, change, text, max(f"{last:%Y-%m-%d}", f"{first:%Y-%m-%d}"))
        except Refused as e:
            retry.unlink(missing_ok=True)  # has its own rule, above
            tell("refused")
            raise SystemExit(f"AI account refused: {e}")
        except (Exception, SystemExit):
            save(retry, {"failures": failed["failures"] + 1,
                         "until": datetime.now().timestamp() + 60 * WAITS[min(failed["failures"], len(WAITS) - 1)]})
            raise
        board["ai"] = "ok"
        before = None
        if board_file.exists():
            before = f"{datetime.now():%Y-%m-%d_%H-%M-%S}.json"
            shutil.copy2(board_file, home / "history" / before)
            for old in sorted((home / "history").glob("*.json"))[:-KEEP]:
                old.unlink()
        log = home / "batches.json"  # for undo_erased; written before the board, so none is ever missed
        save(log, ((json.loads(log.read_text()) if log.exists() else []) + [{"before": before, "files": [f.name for *_, f in batch]}])[-KEEP:])
        board["updated"] = max(board["updated"], f"{last:%Y-%m-%dT%H:%M}")
        save(board_file, board)
        save(public, board)
        seen |= {f.name for *_, f in batch}
        save(seen_file, sorted(seen))
        retry.unlink(missing_ok=True)
        failed = {"failures": 0, "until": 0}
        save(context, {"end": last.isoformat(), "text": text[-4000:]})
        # Counts only: the journal of the machine must not hold what was said.
        print(f"{len(batch)} transcripts, {size} characters: "
              + ", ".join(f"{len(change[k])} {k}" for k in ("discussions", "projects", "todo", "awaited", "closed", "decisions"))
              + f", {len(refused)} refused, {answer.get('duration_ms', 0) // 1000} s, "
              + f"API price ${answer.get('total_cost_usd', 0):.2f}", flush=True)
        if refused and os.environ.get("DASHBOARD_DEBUG"):
            print("\n".join(refused), file=sys.stderr)


if __name__ == "__main__":
    main()
