import tempfile
from pathlib import Path

import dashboard
from dashboard import SCHEMA, account_of, apply, take_key, with_ids

EMPTY = {k: [] for k in SCHEMA["properties"]} | {"private": 0}
TODAY = "2026-12-24"


def board():
    return with_ids({"updated": "", "projects": [{
        "id": "stock", "name": "Stock", "color": "#4ea7c9", "state": "Old.", "health": "on", "blocker": None,
        "mine": [{"what": "Call the supplier", "since": "2026-12-01"}], "theirs": [{"from": "Leo", "what": "Send the list", "since": "2026-12-01"}],
        "decisions": [{"date": "2026-12-01", "text": "One aisle first", "lean": True}],
        "episodes": [{"date": TODAY, "start": "09:00", "end": "09:10", "kind": "Call", "title": "Count", "people": ["Leo"], "summary": "a", "excerpt": []}]}]})


def talk(**k):
    return {"id": None, "project": "stock", "date": TODAY, "start": "10:00", "end": "10:05", "kind": "Call", "title": "T", "people": ["Mia"],
            "block": False, "summary": "s", "excerpt": []} | k


b = board()
p = b["projects"][0]
todo, wait, lean, ep = p["mine"][0]["id"], p["theirs"][0]["id"], p["decisions"][0]["id"], p["episodes"][0]["id"]
assert len({todo, wait, lean, ep}) == 4

# Nothing said: nothing changes
before = repr(b)
assert apply(b, EMPTY, "", TODAY) == [] and repr(b) == before

# Close, settle, add; a finished task is kept in "done", a dropped one is not
r = apply(b, EMPTY | {"closed": [{"id": todo, "how": "done"}, {"id": wait, "how": "dropped"}], "settled": [lean],
                      "todo": [{"project": "stock", "what": "Print labels", "since": TODAY, "due": None}]}, "", TODAY)
assert r == [] and [t["what"] for t in p["mine"]] == ["Print labels"] and p["theirs"] == []
assert p["done"] == [{"what": "Call the supplier", "date": TODAY}] and "lean" not in p["decisions"][0]
assert p["mine"][0]["id"] not in (todo, wait, lean, ep)

# Refused: repeat, unknown project, future date, unknown ids, closing something that is not a task
r = apply(b, EMPTY | {"todo": [{"project": "stock", "what": "print labels", "since": TODAY, "due": None},
                               {"project": "nope", "what": "x", "since": TODAY, "due": None},
                               {"project": "stock", "what": "y", "since": "2027-01-01", "due": None}],
                      "closed": [{"id": "t999", "how": "done"}, {"id": ep, "how": "done"}], "settled": ["zz"]}, "", TODAY)
assert len(r) == 6 and len(p["mine"]) == 1 and len(p["episodes"]) == 1

# The same discussion goes on: one entry, longer; a quote whose time is not in the transcript is dropped
r = apply(b, EMPTY | {"discussions": [talk(id=ep, start="09:10", end="09:25", excerpt=[
    {"time": "09:12:00", "who": "Mia", "text": "ok"}, {"time": "09:13:00", "who": "Mia", "text": "invented"}])]}, f"## {TODAY}, 09:10 to 09:25\n[09:12:00] Mia : ok", TODAY)
assert len(r) == 1 and len(p["episodes"]) == 1
e = p["episodes"][0]
assert (e["id"], e["start"], e["end"], e["people"], len(e["excerpt"])) == (ep, "09:00", "09:25", ["Leo", "Mia"], 1)
assert "Mia" in p["people"]

# New project, blocked: comes first, with a colour of its own
new = {"id": "van", "name": "Van", "state": "Broken.", "health": "off", "blocker": "Engine"}
assert apply(b, EMPTY | {"projects": [new, new | {"id": "Bad Id"}], "discussions": [talk(project="van")]}, "", TODAY) == ["project 'Bad Id'"]
assert [q["id"] for q in b["projects"]] == ["van", "stock"] and b["projects"][0]["color"] != p["color"]

# Whose Claude: the owner of the machine uses their account, a guest needs a key
dashboard.SECRETS = Path(tempfile.mkdtemp())
(dashboard.SECRETS / "users").mkdir()
(dashboard.SECRETS / "users/mia.txt").touch()
assert account_of("me") == {} and account_of("mia") is None  # a guest never uses the owner's account
box = Path(tempfile.mkdtemp())
assert not take_key("mia", box)
(box / "ai-key.txt").write_text("sk-ant-" + "x" * 30 + "\n")
assert take_key("mia", box) and not list(box.iterdir())
assert account_of("mia") == {"ANTHROPIC_API_KEY": "sk-ant-" + "x" * 30}
assert (dashboard.SECRETS / "anthropic-mia").stat().st_mode & 0o777 == 0o600
(box / "ai-key.txt").write_text("not a key; rm -rf")  # refused, and the old one is gone
assert take_key("mia", box) and account_of("mia") is None
(dashboard.SECRETS / "claude-mia").mkdir()
assert account_of("mia") == {"CLAUDE_CONFIG_DIR": str(dashboard.SECRETS / "claude-mia")}

# Erased from the app: back to the version before it; what came later is processed again
import json
home = Path(tempfile.mkdtemp())
(home / "history").mkdir()
put = lambda name, value: (home / name).write_text(json.dumps(value))
put("history/a.json", {"updated": "1", "projects": [], "next_id": 1})
put("history/b.json", {"updated": "2", "projects": ["secret"]})
put("history/c.json", {"updated": "3", "projects": ["secret"]})
put("batches.json", [{"before": "a.json", "files": ["1.json"]}, {"before": "b.json", "files": ["2.json", "3.json"]}, {"before": "c.json", "files": ["4.json"]}])
put("tail.json", {})
seen = {"0.json", "1.json", "2.json", "3.json", "4.json"}
assert dashboard.undo_erased(home, {}, seen, {"9.json"}) is None and len(seen) == 5
put("history/b.json", {"updated": "2", "projects": ["before"]})
old = dashboard.undo_erased(home, {"ai": "ok"}, seen, {"3.json"})
assert old == {"updated": "2", "projects": ["before"], "ai": "ok"} and seen == {"0.json", "1.json"}
assert not (home / "history/c.json").exists() and not (home / "tail.json").exists()
assert json.loads((home / "batches.json").read_text()) == [{"before": "a.json", "files": ["1.json"]}]
assert dashboard.undo_erased(home, old, seen, {"3.json"}) is None  # once is enough

# Quotes: word for word, at their time, on their day
said = dashboard.said_on
heard = """## 2026-12-23, 09:00 to 09:15
[09:12:00] Mia : on verra demain

## 2026-12-23, 23:50 to 00:05
[00:01:00] Mia : On ne livre pas lundi,
[00:01:04] Mia : c'est trop tôt.

## 2026-12-24, 09:00 to 09:15
[09:12:00] Leo : Euh, le DEVIS part à 10h, promis.
[09:12:05] Mia : D'accord."""
assert said(heard, "2026-12-23", "09:12:00", "je livre lundi, promis") is None  # invented, at a real time
assert said(heard, "2026-12-24", "09:12:00", "Le devis part a 10 h : promis !") == "2026-12-24"
assert said(heard, "2026-12-23", "09:12:00", "Le devis part à 10h") is None  # said the next day at that time
assert said(heard, "2026-12-24", "09:12:00", "on verra demain") is None
assert said(heard, "2026-12-24", "09:12:00", "le devis... promis") == "2026-12-24" and said(heard, "2026-12-24", "09:12:00", "le devis promis") is None
assert said(heard, "2026-12-23", "00:01:00", "ne livre pas lundi, c’est trop tôt") == "2026-12-24"  # the real day, after midnight
assert said(heard, "2026-12-24", "00:01:00", "on livre lundi") is None  # the "not" cannot disappear
assert dashboard.words("Un œuf") == dashboard.words("un oeuf")
assert said(heard, "2026-12-24", "09:12:00", "...") is None and said(heard, "2026-12-24", "09:13:00", "D'accord") is None
b = board()
q = lambda t, text: {"time": t, "who": "Mia", "text": text}
r = apply(b, EMPTY | {"discussions": [talk(date="2026-12-23", start="23:55", end="00:05", excerpt=[q("00:01:00", "c'est trop tôt"), q("09:12:00", "on verra demain"), q("00:01:00", "on livre lundi")])]}, heard, TODAY)
assert [x[2] for x in b["projects"][0]["episodes"][0]["excerpt"]] == ["c'est trop tôt", "on verra demain"] and len(r) == 1

# Hours with seconds, as Claude often gives them, are kept without; what is not an hour is refused
b = board()
r = apply(b, EMPTY | {"discussions": [talk(date="2026-12-23", start="23:55:10", end="00:01:04", excerpt=[q("00:01:00", "c'est trop tôt")]), talk(start="25:99", end="26:00")]}, heard, TODAY)
e = b["projects"][0]["episodes"][0]
assert (e["start"], e["end"], len(e["excerpt"])) == ("23:55", "00:01", 1) and r == ["hours 25:99 26:00"] and len(b["projects"][0]["episodes"]) == 2

b = board()
assert apply(b, EMPTY | {"discussions": [talk(start="9:05", end="9:10")]}, "", TODAY) == [] and any(e["start"] == "09:05" for e in b["projects"][0]["episodes"])
b = {"updated": "", "projects": []}
assert len(apply(b, EMPTY | {"discussions": [talk(project="autre", start="9h")]}, "", TODAY)) == 1 and not b["projects"]  # refused: no empty project

# "autre" on a new dashboard: created with its first entry, so none is lost
b = {"updated": "", "projects": []}
assert apply(b, EMPTY | {"todo": [{"project": "autre", "what": "x", "since": TODAY, "due": None}], "discussions": [talk(project="autre")]}, "", TODAY) == []
assert [(p["id"], len(p["mine"]), len(p["episodes"])) for p in b["projects"]] == [("autre", 1, 1)]

# Dates and sources: what does not hold is dropped, never the entry
src = lambda text, day=TODAY: {"date": day, "time": "09:12:00", "text": text}
task = lambda what, **k: {"project": "stock", "what": what, "since": TODAY, "due": None, "due_on": None, "source": None} | k
b = board()
r = apply(b, EMPTY | {
    "todo": [task("a", due="mardi", due_on="2026-12-29", source=src("le devis part")), task("b", due_on="2026-02-31"), task("c", source=src("je livre lundi")), task("d", due_on="demain"), task("e", since="2026-02-30")],
    "awaited": [task("f", who="Leo", due_on="2027-01-04")],
    "decisions": [{"project": "stock", "date": TODAY, "text": "g", "lean": False, "source": src("on verra", "2026-12-23")}]}, heard, TODAY)
p = b["projects"][0]
got = {x["what"]: {k: x[k] for k in ("due", "due_on", "source") if k in x} for x in p["mine"] + p["theirs"]}
assert got["a"] == {"due": "mardi", "due_on": "2026-12-29", "source": src("le devis part")}
assert got["b"] == got["c"] == got["d"] == {} and "e" not in got and got["f"] == {"due_on": "2027-01-04"} and len(r) == 4
assert p["decisions"][0]["source"]["date"] == "2026-12-23" and "le devis part" not in dashboard.digest(b)

# Whole runs, with a stub instead of Claude
import contextlib, io, os, sys, time
root = Path(tempfile.mkdtemp())
dashboard.DATA, place, home = root, root / "transcripts/me", root / "dashboard/me"
place.mkdir(parents=True)
(root / "inbox/me").mkdir(parents=True)
sys.argv = ["dashboard.py", "me"]


def transcript(name, content):
    (place / name).write_text(content)
    os.utime(place / name, (1, 1))


def run():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            dashboard.main()
        except SystemExit:
            pass
    return out.getvalue()


calls, works = [], True


def stub(request, account):
    calls.append(request)
    if not works:
        raise SystemExit("Claude Code failed")
    return EMPTY, {}


dashboard.ask = stub
good = {"started_at": "2026-12-24T09:00:00", "audio_seconds": 60, "segments": [{"start": 1, "speaker": "Mia", "text": "Bonjour"}]}
transcript("good.json", json.dumps(good))
transcript("cut.json", json.dumps(good)[:40])
transcript("undated.json", json.dumps(good | {"started_at": None}))
seen_now = lambda: json.loads((home / "processed.json").read_text())
out = run()
assert len(calls) == 1 and seen_now() == ["good.json"] and "cut.json" in out and "undated.json" in out and "Bonjour" not in out
assert "Unreadable" not in run() and len(calls) == 1  # said once, and nothing new to ask
transcript("cut.json", json.dumps(good))  # it was still being written
run()
assert len(calls) == 2 and seen_now() == ["cut.json", "good.json"]

# Claude fails: 2, 10, 30 then 60 minutes between attempts; a success or a new key resets the wait
clock = [time.time()]


class Clock(dashboard.datetime):
    @classmethod
    def now(cls):
        return cls.fromtimestamp(clock[0])


dashboard.datetime = Clock


def attempts(minutes, step=2):
    """The minutes at which Claude was asked, with a run every 2 minutes."""
    at, begin = [], clock[0]
    while clock[0] < begin + minutes * 60:
        n = len(calls)
        run()
        at += [round((clock[0] - begin) / 60)] * (len(calls) - n)
        clock[0] += step * 60
    return at


works = False
transcript("next.json", json.dumps(good))
assert attempts(10) == [0, 2]  # 5 runs, 2 calls
assert attempts(170) == [2, 32, 92, 152]
(root / "inbox/me/ai-key.txt").write_text("")
assert attempts(2) == [0]
works = True
assert attempts(10) == [0] and not (home / "retry.json").exists() and "next.json" in seen_now()
works = False
transcript("last.json", json.dumps(good))
assert attempts(10) == [0, 2]
for name in ("retry.json", "unreadable.json"):  # cut by a power loss: as if absent
    (home / name).write_text("")
assert attempts(2) == [0]
print("OK")
