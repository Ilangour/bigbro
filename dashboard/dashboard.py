#!/usr/bin/env python3
"""Keeps the app's dashboard up to date as transcripts arrive.

Run every few minutes (see infra/dashboard). When new transcripts are there, asks Claude Code what they
change (prompt.md) and applies the answer to the dashboard. Claude gets no tools and only returns changes,
checked here before they are applied. If it fails (no network, usage limit), the transcripts stay pending
and are taken at the next run.

Uses the Claude Code installed on this machine: with the account of its owner for their own dashboard,
with their own for the others, because a Claude subscription is for the person who pays it. They send an
API key from the app (kept in infra/compose/secrets/anthropic-<owner>), or sign in themselves, on this
machine, with claude-login.sh. The text of the transcripts is sent to Anthropic, never the audio.

  dashboard.py <owner>              process what is new
  dashboard.py <owner> --skip-all   mark every present transcript as processed (existing dashboard)
"""
import argparse, fcntl, json, os, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", HERE.parent / "data"))
SECRETS = Path(os.environ.get("SECRETS_DIR", HERE.parent / "infra/compose/secrets"))
MODEL = os.environ.get("DASHBOARD_MODEL", "opus")
EFFORT = os.environ.get("DASHBOARD_EFFORT", "high")
MAX_CHARS = 120_000   # of transcript per request; the rest follows in the next one
KEEP = 300            # earlier versions kept in history/
COLORS = ["#4ea7c9", "#8f84e0", "#5fb987", "#d49a3c", "#d9779b", "#e08a5b", "#8aa2c2", "#b5b14a", "#5aa9a0", "#a98be0"]
DAY, HOUR = r"^\d{4}-\d\d-\d\d$", r"^\d\d:\d\d$"


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def many(item):
    return {"type": "array", "items": item}


TEXT, FLAG = {"type": "string"}, {"type": "boolean"}
MAYBE = {"type": ["string", "null"]}
SCHEMA = obj(
    projects=many(obj(id=TEXT, name=TEXT, state=TEXT, health={"enum": ["on", "risk", "off"]}, blocker=MAYBE)),
    discussions=many(obj(id=MAYBE, project=TEXT, date=TEXT, start=TEXT, end=TEXT, kind=TEXT, title=TEXT,
                         people=many(TEXT), block=FLAG, summary=TEXT,
                         excerpt=many(obj(time=TEXT, who=TEXT, text=TEXT)))),
    todo=many(obj(project=TEXT, what=TEXT, since=TEXT, due=MAYBE)),
    awaited=many(obj(project=TEXT, who=TEXT, what=TEXT, since=TEXT, due=MAYBE)),
    closed=many(obj(id=TEXT, how={"enum": ["done", "dropped"]})),
    decisions=many(obj(project=TEXT, date=TEXT, text=TEXT, lean=FLAG)),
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
        if x["project"] not in projects:
            refused.append(f"unknown project {x['project']!r}")
        elif not all(re.fullmatch(DAY, d) and d <= today for d in days):
            refused.append(f"date {days}")
        else:
            return projects[x["project"]]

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

    for t in change["todo"]:
        if p := target(t, t["since"]):
            add(p, "mine", {"what": t["what"].strip(), "since": t["since"], **({"due": t["due"]} if t["due"] else {})}, "what")
    for t in change["awaited"]:
        if p := target(t, t["since"]):
            add(p, "theirs", {"from": t["who"].strip() or "?", "what": t["what"].strip(), "since": t["since"], **({"due": t["due"]} if t["due"] else {})}, "what")
            people(p, [t["who"].strip()])
    for d in change["decisions"]:
        if p := target(d, d["date"]):
            add(p, "decisions", {"date": d["date"], "text": d["text"].strip(), **({"lean": True} if d["lean"] else {})}, "text")

    for d in change["discussions"]:
        p = target(d, d["date"])
        if not p:
            continue
        if not (re.fullmatch(HOUR, d["start"]) and re.fullmatch(HOUR, d["end"])):
            refused.append(f"hours {d['start']} {d['end']}")
            continue
        quotes = [[q["time"], q["who"], q["text"]] for q in d["excerpt"] if f"[{q['time']}]" in text]
        if len(quotes) < len(d["excerpt"]):
            refused.append(f"quote without its time in {d['title']!r}")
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
    for p in board["projects"]:
        out.append({k: p.get(k) for k in ("id", "name", "state", "health", "blocker", "people")} | {
            "todo": p["mine"], "awaited": p["theirs"],
            "recently_done": p["done"][:10],
            "decisions": sorted(p["decisions"], key=lambda d: d["date"], reverse=True)[:12],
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
    if key_changed or board.get("ai") == "missing":
        tell("ok")
    if board.get("ai") == "refused" and not key_changed and datetime.now().minute % 30 > 2:
        return  # no use insisting every 2 minutes; credit may have been added
    pending = sorted((*read(f), f) for f in files)
    if silent := [f.name for *_, text, f in pending if not text]:
        seen |= set(silent)
        save(seen_file, sorted(seen))
    pending = [x for x in pending if x[2]]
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
        except Refused as e:
            tell("refused")
            raise SystemExit(f"AI account refused: {e}")
        board["ai"] = "ok"
        before = None
        if board_file.exists():
            before = f"{datetime.now():%Y-%m-%d_%H-%M-%S}.json"
            shutil.copy2(board_file, home / "history" / before)
            for old in sorted((home / "history").glob("*.json"))[:-KEEP]:
                old.unlink()
        refused = apply(board, change, text, max(f"{last:%Y-%m-%d}", f"{first:%Y-%m-%d}"))
        log = home / "batches.json"  # for undo_erased; written before the board, so none is ever missed
        save(log, ((json.loads(log.read_text()) if log.exists() else []) + [{"before": before, "files": [f.name for *_, f in batch]}])[-KEEP:])
        board["updated"] = max(board["updated"], f"{last:%Y-%m-%dT%H:%M}")
        save(board_file, board)
        save(public, board)
        seen |= {f.name for *_, f in batch}
        save(seen_file, sorted(seen))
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
