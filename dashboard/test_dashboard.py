import copy, tempfile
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

# Close, settle, add; a finished task is kept in "done", a dropped one in "refused", whole
r = apply(b, EMPTY | {"closed": [{"id": todo, "how": "done"}, {"id": wait, "how": "dropped"}], "settled": [lean],
                      "todo": [{"project": "stock", "what": "Print labels", "since": TODAY, "due": None}]}, "", TODAY)
assert r == [] and [t["what"] for t in p["mine"]] == ["Print labels"] and p["theirs"] == []
closed = {"date": TODAY, "at": f"{TODAY}T23:59:59", "by": "ai"}
assert p["done"] == [{"what": "Call the supplier", "since": "2026-12-01", "id": todo} | closed]
assert p["refused"] == [{"from": "Leo", "what": "Send the list", "since": "2026-12-01", "id": wait} | closed] and "lean" not in p["decisions"][0]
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
put("history/d.json", {"updated": "4", "projects": ["secret"]})  # of a batch undone by an earlier erasure
put("batches.json", [{"before": "a.json", "files": ["1.json"]}, {"before": "b.json", "files": ["2.json", "3.json"]}, {"before": "c.json", "files": ["4.json"]}])
put("tail.json", {})
seen = {"0.json", "1.json", "2.json", "3.json", "4.json"}
assert dashboard.undo_erased(home, {}, seen, {"9.json"}) is None and len(seen) == 5
put("history/b.json", {"updated": "2", "projects": ["before"]})
old = dashboard.undo_erased(home, {"ai": "ok"}, seen, {"3.json"})
assert old == {"updated": "2", "projects": ["before"], "ai": "ok"} and seen == {"0.json", "1.json"}
assert {f.name for f in (home / "history").iterdir()} == {"a.json", "b.json"} and not (home / "tail.json").exists()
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

view = dashboard.view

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

# A date that moves: the same task, with its words. `heard` holds the quote on TODAY at 09:12
b = board()
p = b["projects"][0]
todo, wait = p["mine"][0]["id"], p["theirs"][0]["id"]
move = lambda i, **k: {"id": i, "due": None, "due_on": None, "source": None} | k
moves = lambda *c, acts=(), **more: apply(b, EMPTY | {"changed": [*c]} | more, heard, TODAY, acts)
p["mine"][0] |= {"due": "mercredi", "due_on": "2026-12-23"}
assert moves(move(todo, due="mardi", due_on="2026-12-29", source=src("le devis part")), move(wait, due="bientôt")) == []
once = {"what": "Call the supplier", "since": "2026-12-01", "id": todo, "due": "mardi", "due_on": "2026-12-29", "source": src("le devis part")}
assert dashboard.to_publish(dashboard.view(b, []))["projects"][0]["mine"] == [once] and p["theirs"][0]["due"] == "bientôt" and "due_on" not in p["theirs"][0]
assert '"first"' not in dashboard.digest(dashboard.view(b, [])) and len(p["mine"]) == 1
still = json.dumps(p["mine"])
assert len(moves(move("t999", due_on="2026-12-30"), move(p["decisions"][0]["id"], due_on="2026-12-30"), move(todo), move(todo, due_on="2026-02-31"))) == 5  # the false date is told, then the change
assert len(moves(move(todo, due_on="2026-12-30", source={"date": "2026-12-23", "time": "09:12:00", "text": "on verra demain"}))) == 1  # said before: a part received late
assert json.dumps(p["mine"]) == still
assert moves(move(todo, due_on="2026-12-30", source=src("je livre lundi"))) == [f"source {TODAY} 09:12:00"]  # invented quote: the date moves, the proof stays
assert p["mine"][0]["due_on"] == "2026-12-30" and "due" not in p["mine"][0] and p["mine"][0]["source"] == src("le devis part")
ticked = {"id": "act0", "at": f"{TODAY}T18:00:00+01:00", "set": "state", "project": "stock", "entry": todo, "text": "Call the supplier", "source": None, "to": "done"}
assert moves(move(todo, due_on="2026-12-31"), acts=[ticked]) == [f"change {todo!r}"] and p["mine"][0]["due_on"] == "2026-12-30"
assert moves(move(todo, due_on="2026-12-31"), closed=[{"id": todo, "how": "dropped"}]) == [f"change {todo!r}"]  # closed in the same answer
back_again = [ticked | {"to": "open", "seen": f"{TODAY}T23:59:59"}]  # closed by the AI, put back by the person
assert moves(move(todo, due_on="2026-12-31"), acts=back_again) == [] and dashboard.view(b, back_again)["projects"][0]["mine"][0]["due_on"] == "2026-12-31"
assert apply(b, {k: v for k, v in EMPTY.items() if k != "changed"}, "", TODAY) == []  # the answer of an older prompt

# A decision replaces another: the old one goes inside it, the latest first.
DAYS = ("2026-12-22", "2026-12-23", TODAY, "2026-12-25")
all_day = "\n\n".join(f"## {day}, 00:00 to 23:00\n" + "\n".join(f"[{h:02}:00:00] Mia : on décide" for h in range(24)) for day in DAYS)


def chosen(text, day, hour=None, replaces=None, lean=False, **k):
    source = None if hour is None else {"date": day, "time": f"{hour:02}:00:00", "text": "on décide"}
    return {"project": "stock", "replaces": replaces, "date": day, "text": text, "lean": lean, "source": source} | k


def choose(b, *decisions, **more):
    return apply(b, EMPTY | {"decisions": [*decisions]} | more, all_day, "2026-12-26")


ids_of = lambda b: {x["text"]: x["id"] for q in b["projects"] for x in q["decisions"]}
held = lambda b: [(x["text"], [y["text"] for y in x.get("before", [])]) for x in b["projects"][0]["decisions"]]


def decided(*first, **k):
    b = with_ids({"updated": "", "projects": [board()["projects"][0] | {"decisions": []}]})
    assert choose(b, *first, **k) == []
    return b


b = decided(chosen("A", DAYS[0], 9))
old = copy.deepcopy(b["projects"][0]["decisions"][0])
assert choose(b, chosen("B", DAYS[1], 9, old["id"])) == [] and b["projects"][0]["decisions"][0]["before"] == [old]  # whole
assert choose(b, chosen("C", TODAY, 9, ids_of(b)["B"])) == [] and held(b) == [("C", ["B", "A"])]
assert not any("before" in y for y in b["projects"][0]["decisions"][0]["before"]) and "before" not in dashboard.digest(view(b, [])) and '"A"' not in dashboard.digest(view(b, []))
assert dashboard.to_publish(view(b, []))["projects"][0]["decisions"] == b["projects"][0]["decisions"]
# Said again in a part received late: a repeat. Said later: back to it, for real
for late in (chosen("a", DAYS[0], 9), chosen("B", TODAY, 8), chosen("A", TODAY, 9), chosen("A", TODAY), chosen("A", DAYS[1], replaces=ids_of(b)["C"])):
    assert choose(b, late) == [f"repeat {late['text']!r}"] and held(b) == [("C", ["B", "A"])], late
assert choose(b, chosen("A", TODAY, 10, ids_of(b)["C"])) == [] and held(b) == [("A", ["C", "B", "A"])]
b = decided(chosen("A", DAYS[0]))
assert choose(b, chosen("B", DAYS[1], replaces=ids_of(b)["A"])) == choose(b, chosen("A", TODAY, replaces=ids_of(b)["B"])) == [] and held(b) == [("A", ["B", "A"])]
# The new one is refused: the old one stays
b = decided(chosen("A", DAYS[1], 9), chosen("Z", DAYS[1], 9))
a, still = ids_of(b)["A"], repr(b)
for wrong in (chosen("B", "2026-02-31", replaces=a), chosen("B", "2027-01-01", replaces=a), chosen("B", TODAY, 9, a, project="nope"), chosen("z", TODAY, 9, a), chosen("A", TODAY, 9, a)):
    assert len(choose(b, wrong)) == 1 and repr(b) == still, wrong
# Added, but it replaces nothing: said before the old one, unknown, not a decision, only leaning
for new, *first in ((chosen("B", DAYS[1], 8), chosen("A", DAYS[1], 9)), (chosen("B", DAYS[0]), chosen("A", DAYS[1], 9)), (chosen("B", DAYS[0], 9), chosen("A", DAYS[1])),
                    (chosen("B", TODAY, 9, "d999"), chosen("A", DAYS[1], 9)), (chosen("B", TODAY, 9, "t1"), chosen("A", DAYS[1], 9)), (chosen("B", TODAY, 9, lean=True), chosen("A", DAYS[1], 9))):
    b = decided(*first)
    new["replaces"] = new["replaces"] or ids_of(b)["A"]
    assert choose(b, new) == [f"replace {new['replaces']!r}"] and held(b) == [("B", []), ("A", [])], new
# The same day without an hour: nobody knows, Claude is believed. A leaning one gives way to both kinds, also when it is settled in the same answer
for old, new, more in ((chosen("A", TODAY, 9), chosen("B", TODAY), ()), (chosen("A", TODAY, lean=True), chosen("B", TODAY, 9, lean=True), ()), (chosen("A", TODAY, 9, lean=True), chosen("B", TODAY, 10), ("A",))):
    b = decided(old)
    assert choose(b, new | {"replaces": ids_of(b)["A"]}, settled=[ids_of(b)[x] for x in more]) == [] and held(b) == [("B", ["A"])]
b = decided(chosen("A", TODAY, 9, lean=True))
assert choose(b, chosen("B", TODAY, 10, ids_of(b)["A"], lean=True), settled=[ids_of(b)["A"]]) == [f"replace {ids_of(b)['A']!r}"] and held(b) == [("B", []), ("A", [])]
# In another project; twice in one answer: the first one replaces
b = decided(chosen("A", DAYS[1], 9))
a = ids_of(b)["A"]
assert choose(b, chosen("B", TODAY, 9, a, project="autre")) == [f"replace {a!r}"] and set(ids_of(b)) == {"A", "B"}
assert choose(b, chosen("C", TODAY, 9, a), chosen("D", TODAY, 9, a)) == [f"replace {a!r}"] and held(b) == [("D", []), ("C", ["A"])]
assert choose(b, {k: v for k, v in chosen("E", TODAY, 9).items() if k != "replaces"}) == []  # the answer of an older prompt

# Who is awaited: only a name goes among the people
b = board()
r = apply(b, EMPTY | {"awaited": [task("a", who="Mia", named=True), task("b", who="Fournisseur de pneus", named=False), task("c", who="?", named=False), task("d", who="", named=True), task("e", who="Hugo")]}, "", TODAY)
p = b["projects"][0]
assert r == [] and p["people"] == ["Mia", "Hugo"] and {x["what"]: (x["from"], x.get("role")) for x in p["theirs"][:5]} == {
    "a": ("Mia", None), "b": ("Fournisseur de pneus", True), "c": ("?", True), "d": ("?", True), "e": ("Hugo", None)}
# Then the answer tells who: with or without a date, which stays as it was. A named person, a role, a task to do: never
e, d, room, role, mia = p["theirs"][:5]
now = "## 2026-12-24, 09:00 to 09:15\n[09:12:00] Mia : le devis part"
room |= {"due": "mardi", "due_on": "2026-12-29", "source": src("le devis part")}
known = lambda i, who, **k: apply(b, EMPTY | {"changed": [move(i, who=who, **k)]}, now, TODAY)
assert room["what"] == "c" and [known(room["id"], who) for who in (None, " ", "?")] == [[f"change {room['id']!r}, no date"]] * 3 and room["from"] == "?"
assert known(room["id"], " Inès ") == [] and p["people"] == ["Mia", "Hugo", "Inès"]
assert room == {"from": "Inès", "what": "c", "since": TODAY, "id": room["id"], "due": "mardi", "due_on": "2026-12-29", "source": src("le devis part")}
for i in (room["id"], role["id"], mia["id"], p["mine"][0]["id"]):
    assert known(i, "Zoé") == [f"change {i!r}, no date"] and "Zoé" not in json.dumps(p, ensure_ascii=False)
for x, name_after in ((d, "Léa"), (mia, "Mia")):
    assert known(x["id"], "Léa", due_on="2026-12-30") == [] and (x["from"], x["due_on"]) == (name_after, "2026-12-30")
# What the person decided on that task while nobody was known still holds, and a task they closed is left alone
b["projects"][0]["theirs"].append(asked_one := {"from": "?", "role": True, "what": "Réserver la salle", "since": TODAY, "id": "w70"})
gone = {"id": "act1", "at": f"{TODAY}T10:00:00+01:00", "set": "state", "project": "stock", "entry": "w70", "text": "Réserver la salle", "source": None, "to": "refused"}
assert apply(b, EMPTY | {"changed": [move("w70", who="Zoé")]}, now, TODAY, [gone]) == ["change 'w70'"] and asked_one["from"] == "?"
assert known("w70", "Inès") == [] and view(b, [gone])["projects"][0]["refused"][0]["from"] == "Inès" and "Réserver la salle" not in str(view(b, [gone])["projects"][0]["theirs"])
p["people"][:] = ["Mia", "Hugo", "?"]  # "?" written by an older version
assert dashboard.view(b, [])["projects"][0]["people"] == ["Mia", "Hugo"]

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


stops = SystemExit


def run():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            dashboard.main()
        except stops:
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

# --- What the person decides -------------------------------------------------------------------
import random, shutil

def act(i, at, to="done", what="Envoyer le devis à Mia", entry="t1", source=None, project="shop"):
    return {"id": f"act{i}", "at": f"{at}+01:00", "set": "state", "project": project, "entry": entry, "text": what, "source": source, "to": to}


def name(i, at, heard, real):
    return {"id": f"act{i}", "at": f"{at}+01:00", "set": "name", "from": heard, "to": real}


spoken = lambda day, time: {"date": day, "time": time, "text": "x"}
raw = with_ids({"updated": "", "projects": [{
    "id": "shop", "name": "Shop", "state": "", "health": "on", "blocker": None, "color": "#fff", "people": ["Mya", "Mia", "léo", "Léo"], "done": [{"what": "Old", "date": "2026-12-01"}],
    "mine": [{"what": w, "since": "2026-12-20"} for w in ("Envoyer le devis à Mia", "Acheter une cafetière", "Trier la réserve")],
    "theirs": [{"from": "Mya", "what": "Rappeler", "since": "2026-12-20"}], "decisions": [],
    "episodes": [{"date": "2026-12-20", "start": "09:00", "end": "09:10", "kind": "Call", "title": "x", "people": ["Mya", "Mia"], "summary": "", "excerpt": []}]}]})
whats = lambda b, l: [x["what"] for x in b["projects"][0][l]]
acts = [act(1, "2026-12-24T18:00:00"), act(2, "2026-12-24T18:01:00", "refused", "Acheter une cafetière", "t2"), act(3, "2026-12-24T18:02:00", "done", "Trier la réserve", "t3"),
        act(4, "2026-12-24T18:03:00", "open", "Trier la réserve", "t3"), act(5, "2026-12-24T18:04:00", "done", "Rappeler", "w4"), name(6, "2026-12-24T18:05:00", "Mya", "Mia"),
        {"id": "act7", "at": "2026-12-24T18:06:00+01:00", "set": "colour", "to": 3}]
base, want = json.dumps(raw), view(raw, acts)
p = want["projects"][0]
assert whats(want, "mine") == ["Trier la réserve"] and whats(want, "refused") == ["Acheter une cafetière"] and p["theirs"] == []
assert whats(want, "done") == ["Rappeler", "Envoyer le devis à Mia", "Old"] and p["done"][0]["from"] == "Mia" and p["done"][0]["by"] == "you"
assert p["people"] == ["Mia", "Léo"] and p["episodes"][0]["people"] == ["Mia"] and want["names"] == {"Mya": "Mia"} and want["heard"] == [f"act{i}" for i in range(1, 8)]
for _ in range(2000):  # any order, any repeat: the same board, and the AI's one is never touched
    mixed = acts + random.choices(acts, k=4)
    random.shuffle(mixed)
    assert view(raw, mixed) == want
assert json.dumps(raw) == base
assert view(raw, acts + [name(8, "2026-12-25T09:00:00", "Mya", None)])["projects"][0]["people"] == ["Mya", "Mia", "Léo"]
# An hour is compared as an hour, not as text: 18:30 in Paris is before 17:45 in London
assert "Envoyer le devis à Mia" in whats(view(raw, [act(1, "2026-12-24T18:30:00"), act(2, "2026-12-24T17:45:00", "open") | {"at": "2026-12-24T17:45:00+00:00"}]), "mine")
# Names: a chain, then back to the first one, stops
chain = [name(1, "2026-12-24T18:00:00", "Mya", "Mia"), name(2, "2026-12-24T18:01:00", "Mia", "Mia Roche")]
assert view(raw, chain)["projects"][0]["people"] == ["Mia Roche", "Léo"]
assert view(raw, chain + [name(3, "2026-12-24T18:02:00", "Mia Roche", "Mya")])["projects"][0]["people"] == ["Mya", "Léo"]


# Said again: after the tick, a new task; before it, or refused, never
def again(b, acts, at, day):
    source = spoken(day, at) | {"text": "devis"} if at else None
    return apply(b, EMPTY | {"todo": [task("À Mia, envoyer le devis", project="shop", since=day, source=source)]}, f"## {day}, 08:00 to 23:00\n[{at}] Mia : devis", "2026-12-26", acts)


refused_one = [act(1, "2026-12-24T18:00:00", "refused")]
for made, at, day, times in ((acts, "09:00:00", "2026-12-26", 1), (acts, "17:59:00", TODAY, 0), (acts, "18:30:00", TODAY, 1), (acts, None, "2026-12-26", 1), (acts, None, TODAY, 0),
                             ([], "09:00:00", "2026-12-26", 1), (refused_one, "09:00:00", "2026-12-26", 0)):
    b = copy.deepcopy(raw)
    again(b, made, at, day)
    assert sum("devis" in w for w in whats(view(b, made), "mine")) == times, (at, day)
b = copy.deepcopy(raw)
again(b, acts, "09:00:00", "2026-12-26")
assert len(again(b, acts, "10:00:00", "2026-12-26")) == 1 and b["projects"][0]["mine"][0]["id"] not in ("t1", "t2", "t3")  # already there again

# What the AI closes can be put back; it needs something said since to close it again
b = copy.deepcopy(raw)
close = lambda until, acts: apply(b, EMPTY | {"closed": [{"id": "t1", "how": "dropped"}]}, "", TODAY, acts, until)
back = [act(1, "2026-12-24T12:00:00", "open")]
assert close("2026-12-24T11:00:00", []) == [] and whats(view(b, []), "refused") == ["Envoyer le devis à Mia"] and json.loads(dashboard.digest(view(b, [])))[0]["refused"] == []
assert "Envoyer le devis à Mia" in whats(view(b, back), "mine") and not {"at", "by", "date"} & view(b, back)["projects"][0]["mine"][0].keys()
assert len(close("2026-12-24T11:30:00", back)) == 1 and "Envoyer le devis à Mia" in whats(view(b, back), "mine")
assert "Envoyer le devis à Mia" in whats(view(b, [act(1, "2026-12-24T06:00:00", "open") | {"seen": "2026-12-24T11:00:00"}]), "mine")  # put back from another time zone
assert close("2026-12-24T13:00:00", back) == [] and whats(view(b, back), "refused") == ["Envoyer le devis à Mia"]
seen_by_claude = json.loads(dashboard.digest(view(raw, acts)))[0]
assert seen_by_claude["refused"] == ["Acheter une cafetière"] and seen_by_claude["recently_done"][1] == {"what": "Envoyer le devis à Mia", "date": "2026-12-24T18:00"}

# Whole runs with answers from the app. No AI account, a wait after a failure, no new transcript: published all the same
shown = lambda: json.loads(public.read_text())
log = lambda: (home / "acts.jsonl").read_text() if (home / "acts.jsonl").exists() else ""


def send(*acts):
    for a in acts:
        (box / f"act-{a['id']}.json").write_text(json.dumps(a))


def start(owner="me"):
    global home, place, public, box
    clock[0] = dashboard.datetime(2026, 12, 26, 12).timestamp()
    for d in ("dashboard", "transcripts", "inbox", "erased"):
        shutil.rmtree(root / d, ignore_errors=True)
    home, place, box = root / "dashboard" / owner, root / "transcripts" / owner, root / "inbox" / owner
    for d in (home / "history", place, box, root / "erased"):
        d.mkdir(parents=True)
    public = box / "dashboard.json"
    sys.argv = ["dashboard.py", owner]
    dashboard.save(home / "dashboard.json", raw)


# Corrected by the person: words, date. The same cases as actions.test.mjs
O, W, Q = "Envoyer le devis à Mia", "Envoyer le devis à Maya", {"date": "2026-12-23", "time": "09:00:00"}


def edit(i, at, what=None, entry="t1", text=O, source=Q, **due_on):
    return {"id": f"act{i}", "at": f"{at}+01:00", "set": "edit", "project": "shop", "entry": entry, "text": text, "source": source, **({"what": what} if what else {}), **due_on}


dated = copy.deepcopy(raw)
dated["projects"][0]["mine"][0] |= {"due": "lundi", "due_on": "2026-12-28", "source": Q | {"text": "x"}}
base = json.dumps(dated)
first_of = lambda b, l="mine": tuple(b["projects"][0][l][0].get(k) for k in ("what", "was", "due", "due_on"))
reworded, redated = edit(1, "2026-12-24T18:00:00", W), edit(2, "2026-12-24T18:01:00", due_on="2027-01-12")
for given, result in (([reworded], (W, O, "lundi", "2026-12-28")), ([redated], (O, None, None, "2027-01-12")),
                      ([edit(3, "2026-12-24T18:00:00", W, due_on="2027-01-12")], (W, O, None, "2027-01-12")), ([redated, reworded], (W, O, None, "2027-01-12")),
                      ([edit(3, "2026-12-24T18:00:00", due_on=None)], (O, None, None, None)),
                      ([reworded, redated, edit(3, "2026-12-24T18:02:00", "Autre", due_on="2027-01-13")], ("Autre", O, None, "2027-01-13")),
                      ([reworded, edit(3, "2026-12-24T18:02:00", O)], (O, None, "lundi", "2026-12-28"))):  # back to the first words
    assert first_of(view(dated, given)) == first_of(view(dated, given[::-1] + given)) == result, given
# The AI hears another date later: its date, the words of the person
moved = copy.deepcopy(dated)
both = [reworded, redated]
later_on = lambda day, at: apply(moved, EMPTY | {"changed": [move("t1", due_on="2026-12-30", source=spoken(day, at) | {"text": "devis"})]}, f"## {day}, 08:00 to 23:00\n[{at}] Mia : devis", "2026-12-26", both)
assert later_on("2026-12-24", "12:00:00") == [] and first_of(view(moved, both)) == (W, O, None, "2027-01-12")  # said before the correction
assert later_on("2026-12-25", "09:00:00") == [] and first_of(view(moved, both)) == (W, O, None, "2026-12-30")
elsewhere = edit(4, "2026-12-24T18:30:00", source={"date": "2026-12-25", "time": "09:00:00"}, due_on="2027-01-15")  # a phone in another time zone, that saw it
assert first_of(view(moved, both + [elsewhere]))[3] == "2027-01-15"
assert json.dumps(dated) == base
# Ticked, refused, undone, put back. An older phone sends the words it shows, and the ids may have started again
for text, entry in ((O, "t1"), (W, "t1"), (O, "t77"), (W, "t77")):
    for to in ("done", "refused"):
        closing = both + [act(5, "2026-12-24T19:00:00", to, text, entry, Q)]
        assert first_of(view(dated, closing), to) == (W, O, None, "2027-01-12") and whats(view(dated, closing), "mine") == ["Acheter une cafetière", "Trier la réserve"]
        assert first_of(view(dated, closing + [act(6, "2026-12-24T19:01:00", "open", O, "t1", Q)])) == (W, O, None, "2027-01-12")
by_ai = copy.deepcopy(dated)
apply(by_ai, EMPTY | {"closed": [{"id": "t1", "how": "dropped"}]}, "", "2026-12-25", [reworded])
assert first_of(view(by_ai, [reworded]), "refused")[0] == W and first_of(view(by_ai, [reworded, act(6, "2026-12-26T10:00:00", "open")])) == (W, O, "lundi", "2026-12-28")
# Another task that always had these words is ticked alone
twin = copy.deepcopy(dated)
twin["projects"][0]["mine"].append({"what": W, "since": "2026-12-20", "id": "t60"})
assert [x["id"] for x in view(twin, [reworded, act(5, "2026-12-24T19:00:00", "done", W, "t60")])["projects"][0]["done"] if "id" in x] == ["t60"]
# and an older phone that ticks the corrected one, by its new words and its id, does not tick the other
assert [x["id"] for x in view(twin, [reworded, act(5, "2026-12-24T19:00:00", "done", W, "t1")])["projects"][0]["done"] if "id" in x] == ["t1"]
# Claude is shown the corrected task, and cannot add it again under either name
assert json.loads(dashboard.digest(view(dated, both)))[0]["todo"][0] == {"what": W, "since": "2026-12-20", "id": "t1", "due_on": "2027-01-12"}
for w in (O, W):
    b = copy.deepcopy(dated)
    assert apply(b, EMPTY | {"todo": [task(w, project="shop")]}, "", TODAY, both) == [f"repeat {w!r}"]
    assert apply(b, EMPTY | {"todo": [task(w, project="shop")]}, "", "2026-12-26", both + [act(5, "2026-12-24T19:00:00", "refused")]) == [f"repeat {w!r}"]

# Published: the 50 latest of each list, and how many older ones; the rest of the program sees them all
full = copy.deepcopy(raw)
full["projects"][0]["done"] = [{"what": f"n{i}", "since": "2026-01-01", "id": f"t{100 + i}", "date": "2026-12-01", "at": f"2026-12-01T10:{i:02}:00", "by": "ai"} for i in range(60)]
out = dashboard.to_publish(view(full, []))
assert whats(out, "done") == [f"n{i}" for i in range(59, 9, -1)] and out["projects"][0]["older"] == {"done": 10, "refused": 0} and out["can"] == ["edit"]
assert len(view(full, [])["projects"][0]["done"]) == 60


works = True
start()
n = len(calls)
send(act(1, "2026-12-24T18:00:00"))
out = run()
assert "act1" in shown()["heard"] and "Envoyer le devis à Mia" in whats(shown(), "done") and len(calls) == n and "devis" not in out and not list(box.glob("act-*"))
assert json.loads((home / "dashboard.json").read_text()) == raw  # never corrected
# An answer nobody came for does not stay: it holds what was said
(box / "answer.json").write_text("{}")
os.utime(box / "answer.json", (clock[0], clock[0]))
run()
assert (box / "answer.json").exists()
os.utime(box / "answer.json", (0, 0))
run()
assert not (box / "answer.json").exists()
works = False
transcript("a.json", json.dumps(good))
run()
send(act(2, "2026-12-24T18:01:00", "refused", "Acheter une cafetière", "t2"))
n = len(calls)
run()
assert "act2" in shown()["heard"] and len(calls) == n  # waiting after a failure
start("mia")
send(act(3, "2026-12-24T18:00:00"))
(dashboard.SECRETS / "claude-mia").rmdir()
run()
assert shown()["heard"] == ["act3"] and shown()["ai"] == "missing"

# One that arrives during the call to Claude is in the board published after it
start()
works, plain_stub = True, dashboard.ask
transcript("a.json", json.dumps(good))


def slow(request, account):
    send(act(4, "2026-12-24T18:00:00"))
    return EMPTY | {"todo": [task("Envoyer le devis à Mia", project="shop", since=TODAY)]}, {}


dashboard.ask = slow
run()
assert shown()["heard"] == ["act4"] and whats(shown(), "mine") == ["Acheter une cafetière", "Trier la réserve"] and "a.json" in seen_now()
dashboard.ask = plain_stub

# Cut between the log and the removal of the file: counted once, and published
sent = act(5, "2026-12-24T18:00:00", "refused", "Trier la réserve", "t3")
send(sent)
dashboard.write_acts(home, [sent], "a")
with open(home / "acts.jsonl", "a") as f:
    f.write('{"id": "act6", "at": "20')  # and a line cut by a power loss
run()
assert shown()["heard"] == ["act4", "act5"] and whats(shown(), "refused") == ["Trier la réserve"] and not list(box.glob("act-*"))

odd = [act(1, "2026-12-24T18:00:00", what="Trier\u2028la\x85réserve")]
dashboard.write_acts(place, odd, "w")
assert dashboard.read_acts(place) == odd
(place / "acts.jsonl").unlink()

# What is not an answer is set aside and blocks nothing; an unknown kind is kept; an hour in the future comes back to now
far = act(8, "2031-01-01T00:00:00", "done", "Acheter une cafetière", "t2")
send({"id": "act7", "at": "2026-12-24T18:00:00+01:00", "set": "colour", "to": 3}, far, far | {"id": "act9", "at": "2031-01-01T00:00:01+01:00", "to": "open"},
     act(10, "2026-12-24T18:00:00", "maybe"), act(11, "2026-12-24T18:00:00", what="x" * 301), act(12, "2026-12-24T18:00:00", source={"date": "2026-02-31", "time": "10:00"}),
     act(13, "2026-12-24T18:00:00", what="\ud83d"), act(14, "x"))
(box / "act-zzzz.json").write_text("[" * 5000)
run()
assert shown()["heard"] == ["act4", "act5", "act7", "act8", "act9"] and len(list((home / "bad-acts").iterdir())) == 6
good_edit = edit(20, "2026-12-24T18:05:00", "x" * 300, "t3", "Trier la réserve", None, due_on=None)
bad_ones = [good_edit | {"id": f"act{21 + i}"} | bad for i, bad in enumerate(({"what": " "}, {"what": "x" * 301}, {"what": 5}, {"what": None}, {"due_on": "2026-02-31"}, {"due_on": 5}, {"text": ""}, {"entry": 3}, {"source": {"date": "2026-12-24"}}))]
send(good_edit, *bad_ones, {k: v for k, v in good_edit.items() if k not in ("what", "due_on")} | {"id": "act40"}, act(41, "2026-12-24T18:06:00", "done", "Trier la réserve", "t3"))
run()
assert set(shown()["heard"]) - {"act4", "act5", "act7", "act8", "act9"} == {"act20", "act41"} and len(list((home / "bad-acts").iterdir())) == 6 + 10 and not list(box.glob("act-*"))
assert "x" * 300 in whats(shown(), "done")
assert '"colour"' in log() and "2031" not in log() and "Acheter une cafetière" in whats(shown(), "mine") and not list(box.glob("act-*"))

# Erased: what was said there leaves the acts and the board; the rest holds, even when the ids start again
start()
parts = [("2026-12-26_09-00-00 1", "09:00", "Léo", "cafetière"), ("2026-12-26_09-00-00 2", "09:15", "Zelda", "divorce"), ("2026-12-26_10-00-00 1", "10:00", "Mya", "devis")]
for stem, hour, who, text in parts:
    transcript(f"{stem}.json", json.dumps({"started_at": f"2026-12-26T{hour}:00", "audio_seconds": 600, "segments": [{"start": 60, "speaker": who, "text": text}]}))
dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": [], "people": []}]})
tasks = {"cafetière": ("Acheter une cafetière", "09:01:00"), "divorce": ("Parler du divorce", "09:16:00"), "devis": ("Envoyer le devis à Mia", "10:01:00")}


def reader(request, account):
    clock[0] += 5  # each version kept has its own second
    new = request.split("<new_transcript>")[1]
    return EMPTY | {"todo": [task(w, project="shop", since="2026-12-26", source=spoken("2026-12-26", at) | {"text": k}) for k, (w, at) in tasks.items() if k in new],
                    "awaited": [task("x", project="shop", who=w, since="2026-12-26") for w in ("Zelda", "Mya") if w in new]}, {}


REAL_MAX = dashboard.MAX_CHARS
dashboard.ask, dashboard.MAX_CHARS = reader, 1  # one batch per part
run()
at_first = {x["what"]: x for x in shown()["projects"][0]["mine"]}
assert len(at_first) == 3


def decide(i, w, to):
    return act(i, "2026-12-26T11:00:00", to, w, at_first[w]["id"], {k: at_first[w]["source"][k] for k in ("date", "time")})


send(decide(1, "Acheter une cafetière", "done"), decide(2, "Parler du divorce", "refused"), decide(3, "Envoyer le devis à Mia", "done"),
     act(4, "2026-12-26T11:00:00", "done", "Sans source divorce", "t99"), name(5, "2026-12-26T11:00:00", "Zelda", "Zoé"), name(6, "2026-12-26T11:00:00", "Mya", "Mia"))
run()
assert "divorce" in log() and "divorce" in public.read_text() and "Zoé" in public.read_text()
(root / "erased/me.txt").write_text(f"{parts[1][0]}.m4a\n")
(place / f"{parts[1][0]}.json").unlink()
send(decide(7, "Parler du divorce", "open"))  # the phone did not know yet
write = dashboard.write_acts


def cut(*a):
    raise SystemExit("power loss")


dashboard.write_acts = cut
run()
dashboard.write_acts = write
run()
for word in ("divorce", "Zelda", "Zoé"):
    assert word not in log() and word not in public.read_text(), word
assert sorted(shown()["heard"]) == [f"act{i}" for i in range(1, 8)]  # the app stops waiting for them
p = shown()["projects"][0]
assert whats(shown(), "mine") == [] and sorted(whats(shown(), "done")) == ["Acheter une cafetière", "Envoyer le devis à Mia"] and [x["from"] for x in p["theirs"]] == ["Mia"]
assert {x["what"]: x["id"] for x in p["done"]}["Envoyer le devis à Mia"] != at_first["Envoyer le devis à Mia"]["id"]

# Claude does what prompt.md says: it does not add again what was refused or done. After an erasure these tasks are in the
# acts only, and can still be put back, with all they held
def obeys(request, account):
    change, answer = reader(request, account)
    shop = json.loads(request.split('">\n', 1)[1].split("\n</dashboard>")[0])[0]
    known = [x["what"] for l in ("todo", "awaited", "recently_done") for x in shop[l]] + shop["refused"]
    change["awaited"] = [task("Rappeler", project="shop", who="Mya", since="2026-12-26", due="mardi", due_on="2026-12-29", source=spoken("2026-12-26", "10:01:00") | {"text": "devis"})] if "devis" in request.split("<new_transcript>")[1] else []
    return change | {l: [t for t in change[l] if t["what"] not in known] for l in ("todo", "awaited")}, answer


def put_back(i, l, what, to="open"):
    """As stateAct() of the app, from the board published."""
    x = next(x for x in shown()["projects"][0][l] if x["what"] == what)
    q = x.get("source")
    send(act(i, f"2026-12-26T11:{i:02}:00", to, what, x.get("id"), q and {k: q[k] for k in ("date", "time")}))
    run()


start()
dashboard.ask = obeys
dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": [], "people": []}]})
for stem, hour, who, text in parts:
    transcript(f"{stem}.json", json.dumps({"started_at": f"2026-12-26T{hour}:00", "audio_seconds": 600, "segments": [{"start": 60, "speaker": who, "text": text}]}))
run()
first = {x["what"]: x for l in ("mine", "theirs") for x in shown()["projects"][0][l]}
put_back(1, "theirs", "Rappeler", "refused")
put_back(2, "mine", "Envoyer le devis à Mia", "done")
put_back(3, "mine", "Acheter une cafetière", "done")
put_back(4, "done", "Acheter une cafetière")  # a tick by mistake
send(name(5, "2026-12-26T11:05:00", "Mya", "Zoey"))
(root / "erased/me.txt").write_text(f"{parts[1][0]}.m4a\n")
(place / f"{parts[1][0]}.json").unlink()
run()
assert json.loads((home / "dashboard.json").read_text())["projects"][0]["theirs"] == [] and whats(shown(), "refused") == ["Rappeler"] and whats(shown(), "done") == ["Envoyer le devis à Mia"]
assert [("id" in x, x["what"]) for x in shown()["projects"][0]["mine"]] == [(True, "Acheter une cafetière")]  # read again, a task like any other
put_back(6, "refused", "Rappeler")
put_back(7, "done", "Envoyer le devis à Mia")
same = lambda x: {k: v for k, v in x.items() if k not in ("id", "from")}
now_open = {x["what"]: x for l in ("mine", "theirs") for x in shown()["projects"][0][l]}
assert all(same(now_open[w]) == same(first[w]) for w in ("Rappeler", "Envoyer le devis à Mia", "Acheter une cafetière")) and shown()["projects"][0]["refused"] == []
send(name(8, "2026-12-26T11:08:00", "Zoey", "Zoelie"))  # a correction corrected, after an erasure
run()
assert now_open["Rappeler"]["from"] == "Zoey" and shown()["projects"][0]["theirs"][0]["from"] == "Zoelie"
put_back(9, "theirs", "Rappeler", "done")
assert whats(shown(), "theirs") == [] and whats(shown(), "done") == ["Rappeler"]
transcript("later.json", json.dumps(good))  # Claude is shown a task that has no id
run()
assert "later.json" in seen_now()
(root / "erased/me.txt").write_text(f"{parts[1][0]}.m4a\n{parts[2][0]}.m4a\n")
(place / f"{parts[2][0]}.json").unlink()
run()
for word in ("devis", "Rappeler", "Mya", "Zoey", "Zoelie", "divorce"):
    assert word not in log() and word not in public.read_text(), word
assert whats(shown(), "mine") == ["Acheter une cafetière"] and sorted(shown()["heard"]) == [f"act{i}" for i in range(1, 10)]

# A reader that obeys prompt.md does not write again what was decided: put back after an erasure, the task is there, whole
def obeys_too(request, account):
    clock[0] += 5
    known, new = request.split("<new_transcript>")
    todo = [task(w, project="shop", since="2026-12-26", due_on="2026-12-30", source=spoken("2026-12-26", at) | {"text": k})
            for k, (w, at) in tasks.items() if k in new and w not in known]
    return EMPTY | {"todo": todo}, {}


for late in (False, True):  # late: the decision arrives together with the erasure
    start()
    for stem, hour, who, text in parts:
        transcript(f"{stem}.json", json.dumps({"started_at": f"2026-12-26T{hour}:00", "audio_seconds": 600, "segments": [{"start": 60, "speaker": who, "text": text}]}))
    dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": [], "people": []}]})
    dashboard.ask = obeys_too
    run()
    at_first = {x["what"]: x for x in shown()["projects"][0]["mine"]}
    send(decide(1, "Envoyer le devis à Mia", "refused"), decide(2, "Parler du divorce", "refused"))
    if not late:
        run()
    (root / "erased/me.txt").write_text(f"{parts[1][0]}.m4a\n")
    (place / f"{parts[1][0]}.json").unlink()
    run()
    x, = shown()["projects"][0]["refused"]
    assert x["what"] == "Envoyer le devis à Mia" and x["due_on"] == "2026-12-30" and x["source"]["text"] == "devis"
    assert "divorce" not in log() + public.read_text() + (home / "dashboard.json").read_text()
    send(act(3, "2026-12-26T11:30:00", "open", x["what"], x.get("id"), {k: x["source"][k] for k in ("date", "time")}))
    run()
    x = {x["what"]: x for x in shown()["projects"][0]["mine"]}["Envoyer le devis à Mia"]
    assert x["due_on"] == "2026-12-30" and whats(shown(), "refused") == [] and "act3" in log()

# Decided on a task that no board holds any more, then put back: open again
gone = {"date": "2026-12-26", "time": "09:00"}
v = dashboard.view(raw, [act(1, "2026-12-26T10:00:00", "refused", "Inconnue ici", "t99", gone), act(2, "2026-12-26T11:00:00", "open", "Inconnue ici", None, gone)])
assert "Inconnue ici" in whats(v, "mine") and "Inconnue ici" not in whats(v, "refused")
v = dashboard.view(raw, [act(1, "2026-12-26T10:00:00", "refused", "Attendue ici", "w99", gone)])
assert [x["from"] for x in v["projects"][0]["refused"] if x["what"] == "Attendue ici"] == ["?"]  # still an awaited item

# Erased: a corrected task still there keeps what the person wrote; one said there leaves nothing, not even their words
for part_gone, stays in ((parts[1][0], True), (parts[2][0], False)):  # another one, then its own
    start()
    dashboard.ask = obeys_too
    dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": [], "people": []}]})
    for stem, hour, who, text in parts:
        transcript(f"{stem}.json", json.dumps({"started_at": f"2026-12-26T{hour}:00", "audio_seconds": 600, "segments": [{"start": 60, "speaker": who, "text": text}]}))
    run()
    x = {x["what"]: x for x in shown()["projects"][0]["mine"]}[O]
    send(edit(1, "2026-12-26T11:00:00", "Poster la facture à Maya", x["id"], source={"date": "2026-12-26", "time": "10:01:00"}, due_on="2027-01-12"))
    run()
    corrected = lambda: [(x["was"], x["due_on"], "id" in x) for x in shown()["projects"][0]["mine"] if x["what"] == "Poster la facture à Maya"]
    assert corrected() == [(O, "2027-01-12", True)]
    (root / "erased/me.txt").write_text(f"{part_gone}.m4a\n")
    (place / f"{part_gone}.json").unlink()
    run()
    everything = log() + public.read_text() + (home / "dashboard.json").read_text()
    assert corrected() == [(O, "2027-01-12", True)] * stays and ("Maya" in everything) == ("devis" in everything) == stays and shown()["heard"] == ["act1"]

# A date that moved in a part that is erased: a decision on the task stays, without it. Its words came from its first recording
on_moved = act(1, "2026-12-26T11:00:00", "refused", "Rendre les clés", "t99", {"date": "2026-12-26", "time": "10:01:00"}) | {"task": {
    "what": "Rendre les clés", "since": "2026-12-26", "due_on": "2026-12-31", "source": spoken("2026-12-26", "10:01:00") | {"text": "finalement jeudi"},
    "first": {"due_on": "2026-12-29", "source": spoken("2026-12-26", "09:01:00") | {"text": "les clés"}}}}
nowhere = Path(tempfile.mkdtemp())
stays, = dashboard.forget([on_moved], raw, {f"{parts[2][0]}.json"}, nowhere)
assert "jeudi" not in json.dumps(stays) and stays["task"]["due_on"] == "2026-12-29" and stays["source"]["time"] == "09:01:00"
assert dashboard.forget([stays], raw, {f"{parts[2][0]}.json"}, nowhere) == [stays]  # judged again at the next erasure
assert dashboard.forget([on_moved], raw, {f"{parts[0][0]}.json"}, nowhere)[0]["set"] == "erased"

# Transcripts are read only for a name that is not on the board, and no further than needed
for i in range(9):
    (nowhere / f"{i}.json").write_text(json.dumps({"segments": [{"speaker": "Mia", "text": "Zelda"}]}))
reads, plain_recall = [], dashboard.recall
dashboard.recall = lambda f, default: reads.append(f) or plain_recall(f, default)
judged = lambda *acts: [a["set"] for a in dashboard.forget([*acts], raw, {"x.json"}, nowhere)]
assert judged(act(1, "2026-12-26T11:00:00")) == ["state"] and judged(name(1, "2026-12-26T11:00:00", "Mya", "Mia")) == ["name"] and not reads
assert judged(name(1, "2026-12-26T11:00:00", "Zelda", "Zoé"), name(2, "2026-12-26T11:01:00", "Zoé", "Zora")) == ["name"] * 2 and len(reads) == 1
assert judged(name(1, "2026-12-26T11:00:00", "Nobody", "Zoé"), name(2, "2026-12-26T11:01:00", "Zoé", "Zora")) == ["erased"] * 2 and len(reads) == 10
dashboard.recall = plain_recall

# First run, nothing recorded yet: a board all the same, for a guest too. No upload folder yet: nothing to say, no error
for owner in ("me", "mia"):
    start(owner)
    (home / "dashboard.json").unlink()
    run()
    assert shown()["projects"] == [] and shown()["can"] == ["edit"] and shown().get("ai") == {"mia": "missing"}.get(owner)
start()
(home / "dashboard.json").unlink()
shutil.rmtree(root / "inbox")
assert run() == "" and not (root / "inbox").exists()

# After any erasure, a name the person typed can be corrected again, and separated; one that nothing left contains goes
start()
dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"people": ["Mya"], "mine": [], "theirs": [], "done": [], "episodes": []}]})
(root / "erased/me.txt").write_text("2026-11-02_09-00-00 1.m4a\n")
for i, (a, b, now) in enumerate([("Mya", "Mai", "Mai"), ("Mai", "Mia", "Mia"), ("Mia", "Mia Roche", "Mia Roche"), ("Zelda", "Zoé", "Mia Roche"), ("Zoé", "Zora", "Mia Roche"), ("Mia", None, "Mia")]):
    send(name(i, f"2026-12-26T11:0{i}:00", a, b))
    run()
    assert shown()["projects"][0]["people"] == [now], (a, b)
    assert shown()["names"] == {"Mya": now}, (a, b)  # not "Mai": it was typed, never heard
assert not any(w in log() for w in ("Zelda", "Zoé", "Zora"))

# --- Erased at once, and repaired after a power loss -------------------------------------------
import errno, itertools, re
os.fsync = lambda fd: None  # hundreds of boards: 30 s of waiting for the disk, for nothing here
W4 = ["cafetière", "divorce", "devis", "radiateur"]
STEMS = [f"2026-12-26_09-00-00 {i}" for i in (1, 2, 3, 4)]


def writer(request, account):
    """One task, one discussion and one person for each word of the new transcript."""
    clock[0] += 5
    new = request.split("<new_transcript>")[1]
    asked.append(request)
    here = [(i, w) for i, w in enumerate(W4) if w in new]
    return EMPTY | {"todo": [task(f"Penser au {w}", project="shop", since="2026-12-26", source=spoken("2026-12-26", f"09:{15 * i + 2:02}:00") | {"text": w}) for i, w in here],
                    "discussions": [talk(project="shop", date="2026-12-26", start=f"09:{15 * i:02}", end=f"09:{15 * i + 5:02}", title=f"Le {w}", people=[f"Monsieur {w}"]) for i, w in here]}, {}


def fill(count=4, owner="me"):
    """A board filled with one batch for each part, and a decision of the person on the first two tasks."""
    global asked
    asked, dashboard.ask, dashboard.MAX_CHARS = [], writer, 1
    start(owner)
    dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": [], "people": []}]})
    for i in range(count):
        part(i)
    run()
    ids = {x["what"]: x["id"] for x in shown()["projects"][0]["mine"]}
    send(*(act(i, "2026-12-26T11:00:00", to, w, ids[w], {"date": "2026-12-26", "time": f"09:{15 * i + 2:02}:00"})
           for i, to, w in ((0, "done", "Penser au cafetière"), (1, "refused", "Penser au divorce")) if w in ids))
    run()
    asked.clear()


part = lambda i: transcript(f"{STEMS[i]}.json", json.dumps({"started_at": f"2026-12-26T09:{15 * i:02}:00", "audio_seconds": 900, "segments": [{"start": 120, "speaker": "SPEAKER_00", "text": W4[i]}]}))
request = lambda *names, folder=None, file="erase-1.json": ((folder or box) / file).write_text(json.dumps({"names": [f"{n}.m4a" for n in names]}))
tasks_shown = lambda: {x["what"].split()[-1]: l for l in ("mine", "done", "refused") for x in shown()["projects"][0][l]}
titles = lambda: sorted(e["title"].split()[-1] for e in shown()["projects"][0]["episodes"])
written = lambda word: [f.name for f in [*home.rglob("*"), public] if f.is_file() and word in f.read_text(errors="replace")]
WHOLE = {"cafetière": "done", "divorce": "refused", "devis": "mine", "radiateur": "mine"}


def later_runs(n=5):
    out = ""
    for _ in range(n):
        out += run()
        clock[0] += 120
    return out


# The transcriber is busy: the transcript is still there, only the request waits. Read already, or not yet
fill(3)
part(3)
request(STEMS[1], STEMS[3], "../../x")
(box / "erase-2.json").write_text("{ cut"), (box / "erase-3.json").write_text(json.dumps({"names": [None, f"x/{STEMS[0]}.m4a", STEMS[0], "*"]})), (box / "erase-4.json").write_text("[" * 100_000)
later_runs()
assert (place / f"{STEMS[1]}.json").exists() and asked and not any("divorce" in r or "radiateur" in r for r in asked)
assert not written("divorce") and not written("radiateur") and tasks_shown() == {"cafetière": "done", "devis": "mine"} and titles() == ["cafetière", "devis"]
n = len(asked)
(root / "erased/me.txt").write_text(f"{STEMS[1]}.m4a\n{STEMS[3]}.m4a\n")  # then the transcriber does its part
[(place / f"{STEMS[i]}.json").unlink() for i in (1, 3)], [f.unlink() for f in box.glob("erase-*.json")]
later_runs()
assert len(asked) == n and tasks_shown() == {"cafetière": "done", "devis": "mine"} and "act1" in shown()["heard"]

# Whose request: the top of the inbox is for who has no folder there, never for a guest nor for someone with a folder
for owner, folder, top in (("me", True, False), ("me", False, True), ("mia", True, False), ("mia", False, False)):
    start(owner)
    request(STEMS[0], folder=root / "inbox")
    if not folder:
        shutil.rmtree(box)
    assert dashboard.erased_by(owner) == ({f"{STEMS[0]}.json"} if top else set()), (owner, folder)
# The transcriber takes a request between the two readings: in its list by then
start()
request(STEMS[0])
plain_glob = Path.glob


def taken(self, pattern):
    found = list(plain_glob(self, pattern))
    if pattern.startswith("erase"):
        (root / "erased/me.txt").write_text(f"{STEMS[0]}.m4a\n")
        [f.unlink() for f in found]
    return found


Path.glob = taken
assert dashboard.erased_by("me") == {f"{STEMS[0]}.json"}
Path.glob = plain_glob

# Erased during the call: nothing of the answer is used, the rest of the batch comes with the next run
fill(1)
dashboard.MAX_CHARS = REAL_MAX
part(1), part(2)
before = public.read_text()


def during(request_, account):
    request(STEMS[1])
    return writer(request_, account)


dashboard.ask = during
out = run()
dashboard.ask = writer
assert public.read_text() == before and "erased during the call" in out and "divorce" not in out and not (home / "retry.json").exists() and not written("divorce")
run()
assert len(asked) == 2 and "divorce" not in asked[1] and tasks_shown() == {"cafetière": "done", "devis": "mine"}
# Another part, never read: the answer is used
part(3)
dashboard.ask = lambda r, a: (request("2026-12-26_12-00-00 1", file="erase-9.json"), writer(r, a))[1]
run()
assert "radiateur" in tasks_shown() and len(asked) == 3
# After the PC was off for 2 hours: small requests, or conversations are lost. The third one fails: the first two stand
start()
dashboard.save(home / "dashboard.json", {"updated": "", "projects": [raw["projects"][0] | {"mine": [], "theirs": [], "done": [], "episodes": []}]})
sizes, broken = [], True
hours = lambda text: re.findall(r"^## \S+ (\S+) to", text, re.M)


def long_ago(i, length):
    at = dashboard.datetime(2026, 12, 26, 8) + dashboard.timedelta(minutes=15 * i)
    transcript(f"p{i}.json", json.dumps({"started_at": at.isoformat(), "audio_seconds": 900, "segments": [{"start": 0, "speaker": "Mia", "text": "x" * (length - 17)}]}))


def talks(request, account):
    clock[0] += 5
    new = hours(request.split("<new_transcript>")[1])
    sizes.append(len(new))
    if broken and len(sizes) == 3:
        raise SystemExit("Claude Code failed")
    return EMPTY | {"discussions": [talk(project="shop", date="2026-12-26", start=h, end=h, title=h) for h in new]}, {}


dashboard.ask = talks
[long_ago(i, 14_800) for i in range(8)]
run()
starts = lambda: [e["start"] for e in shown()["projects"][0]["episodes"]]
assert sizes == [2, 2, 2] and starts() == ["08:00", "08:15", "08:30", "08:45"] and seen_now() == [f"p{i}.json" for i in range(4)]
broken = False
later_runs()
assert sizes == [2, 2, 2, 2, 2] and len(starts()) == 8 and len(seen_now()) == 8
long_ago(8, 1000), long_ago(9, 40_000), long_ago(10, 1000)  # a part above the limit goes alone
run()
assert sizes[5:] == [1, 1, 1] and len(starts()) == 11
# Asked between two batches of one run: the second one is not sent
fill(0)
part(0), part(1)
dashboard.ask = lambda r, a: (request(STEMS[1]), writer(r, a))[1]
run()
dashboard.ask = writer
later_runs()
assert len(asked) == 1 and titles() == ["cafetière"]

# A file empty, cut, or cut together with others: the board and the decisions are there, one batch at most is read again
FILES = ["tail.json", "dashboard.json", "processed.json", "batches.json"]
cuts = {"empty": lambda f: "", "cut": lambda f: f.read_text()[:-3], "zeros": lambda f: "\0" * 40, "other": lambda f: "3"}
for how, broken in [*((h, (f,)) for h in cuts for f in FILES), *(("cut", c) for n in (2, 3, 4) for c in itertools.combinations(FILES, n))]:
    for gone in range(4):  # then the erasure of a part read before the damage
        fill()
        dashboard_was = shown()["projects"]
        for f in broken:
            (home / f).write_text(cuts[how](home / f))
        out = later_runs()
        assert tasks_shown() == WHOLE and titles() == sorted(W4) and len(asked) == ("dashboard.json" in broken), (how, broken, len(asked), tasks_shown())
        assert len(shown()["projects"][0]["episodes"]) == 4 and shown()["heard"] == ["act0", "act1"] and not any(w in out for w in W4)
        assert all((home / f"{f}.damaged").exists() for f in broken if f != "tail.json") and len(seen_now()) == 4
        request(STEMS[gone])
        later_runs()
        left = {w: l for w, l in WHOLE.items() if w != W4[gone]}
        assert not written(W4[gone]) and tasks_shown() == left and titles() == sorted(left), (how, broken, gone, written(W4[gone]), tasks_shown(), titles())
# The next part comes after the damage: one call for it, one at most for what is read again
for how, f in itertools.product(cuts, FILES):
    fill(3)
    (home / f).write_text(cuts[how](home / f))
    part(3)
    later_runs()
    assert tasks_shown() == WHOLE and titles() == sorted(W4) and len(asked) == 1 + (f == "dashboard.json"), (how, f, len(asked))
# Erased together with the damage, before anything was read again; and with the latest version of history/ cut too
for gone in range(4):
    for deep in (False, True):
        fill()
        (home / "dashboard.json").write_text("{")
        if deep:
            max((home / "history").iterdir()).write_text("{")
        request(STEMS[gone])
        later_runs()
        left = {w: l for w, l in WHOLE.items() if w != W4[gone]}
        assert not written(W4[gone]) and tasks_shown() == left and titles() == sorted(left), (gone, deep)
# Damaged twice, then erased
fill()
for _ in range(2):
    (home / "dashboard.json").write_text("")
    later_runs()
assert len(asked) == 2 and tasks_shown() == WHOLE
request(STEMS[3])
later_runs()
assert not written("radiateur") and len(asked) == 2
# After an erasure that emptied the log, the last version is the board
fill(1)
request(STEMS[0])
later_runs()
(home / "dashboard.json").write_text("")
later_runs()
assert shown()["projects"][0]["id"] == "shop" and asked == []
# The part that held a new decision is erased: the one it had replaced is back, as it was
fill(0)
dashboard.ask = lambda r, a: (writer(r, a), (EMPTY | {"decisions": [chosen(f"Prendre le {w}", "2026-12-26", project="shop", replaces=now_shown[0]["id"] if now_shown else None)
                                                                    for w in W4[:2] if w in r.split("<new_transcript>")[1]]}, {}))[1]
now_shown = []
part(0)
run()
now_shown = shown()["projects"][0]["decisions"]
part(1)
run()
assert [(x["text"], x["before"]) for x in shown()["projects"][0]["decisions"]] == [("Prendre le divorce", now_shown)]
request(STEMS[1])
later_runs()
assert shown()["projects"][0]["decisions"] == now_shown and not written("divorce")
dashboard.ask = writer
# The first day: nothing read yet, or one batch on an empty board
for count in (0, 1):
    fill(0)
    (home / "dashboard.json").unlink(), public.unlink()
    if count:
        dashboard.ask = lambda r, a: (clock.append(clock[0]), writer(r, a), (EMPTY | {"projects": [{"id": "shop", "name": "Shop", "state": "", "health": "on", "blocker": None}]}, {}))[2]
        part(0)
        run()
    (home / "dashboard.json").write_text("{")
    later_runs()
    assert len(shown()["projects"]) == count and len(asked) == 2 * count
dashboard.ask = writer

# Neither a file nor its copy: no call, one line, nothing overwritten, for as long as it takes
state = lambda: {f: f.read_bytes() for f in [*home.rglob("*"), *box.iterdir()] if f.is_file()}
for lost in ("processed.json", "batches.json", "dashboard.json"):
    fill()
    part(3)
    transcript("new.json", json.dumps(good))
    for f in [home / lost, home / f"{lost}.copy"] if lost != "dashboard.json" else [home / lost, *(home / "history").iterdir()]:
        f.write_text("{")
    send(act(9, "2026-12-26T11:00:00", "done", "Penser au devis"))
    kept = state()
    for _ in range(3):
        try:
            dashboard.main()
            raise AssertionError("must stop")
        except SystemExit as e:
            assert lost in str(e) and "\n" not in str(e)
    assert state() == kept and asked == [], lost
# An install from before the copies: they appear, nothing else changes; without them a cut file stops everything
fill()
[f.unlink() for f in home.glob("*.copy")]
kept = state()
assert run() == "" and {f: b for f, b in state().items() if f.suffix != ".copy"} == kept and len(list(home.glob("*.copy"))) == 2

stops = (SystemExit, OSError)
# Whatever is not written after the call: a pause (2, 10, 30, 60), then the same board, each thing once
plain_save = dashboard.save
for what in ("history", "batches.json", "batches.json.copy", "dashboard.json", "public", "processed.json", "processed.json.copy", "tail.json"):
    fill(3)
    part(3)
    is_it = lambda p: p == public if what == "public" else p.parent.name == "history" if what == "history" else p == home / what

    def full(path, value):
        if is_it(path):
            raise OSError(errno.ENOSPC, "No space left on device")
        plain_save(path, value)
    calls, dashboard.save = asked, full
    at = attempts(170)
    dashboard.save = plain_save
    # What a run needs before the call fails there: it is not paid again. tail.json is safe to lose.
    assert at == ([0, 2, 12, 42, 102, 162] if what in ("history", "batches.json", "dashboard.json", "public", "processed.json") else [0]), (what, at)
    clock[0] += 3600
    later_runs()
    assert tasks_shown() == WHOLE and titles() == sorted(W4) and not (home / "retry.json").exists(), (what, titles())
# The pause itself cannot be written: no call. The machine goes off during the call: a pause
fill(3)
part(3)
is_it = lambda p: p == home / "retry.json"
dashboard.save = full
later_runs()
dashboard.save = plain_save
assert asked == []


stops = SystemExit


class Off(BaseException):
    pass


def off(request, account):
    asked.append(request)
    raise Off


dashboard.ask, calls = off, asked
for _ in range(3):
    try:
        dashboard.main()
    except Off:
        pass
assert len(asked) == 1 and json.loads((home / "retry.json").read_text())["failures"] == 1
dashboard.ask = writer
later_runs()
assert tasks_shown() == WHOLE

# The power goes at any change on the disk, during a batch, an erasure or a repair: the next runs finish, each thing once
plain = {(o, n): getattr(o, n) for o, n in ((Path, "replace"), (Path, "unlink"), (os, "fsync"))}


def cut_at(k):
    left = [k]

    def dying(f):
        def call(*a, **kw):
            left[0] -= 1
            if left[0] < 0:
                raise Off
            return f(*a, **kw)
        return call
    for (o, n), f in plain.items():
        setattr(o, n, dying(f))
    try:
        run()
    except Off:
        return True
    finally:
        for (o, n), f in plain.items():
            setattr(o, n, f)


for case in ("batch", "erasure", "repair", "both"):
    for k in itertools.count():
        fill(3)
        part(3)
        if case in ("repair", "both"):
            (home / "dashboard.json").write_text("{")
        if case in ("erasure", "both"):
            request(STEMS[1])
        cut = cut_at(k)
        clock[0] += 3600
        later_runs()
        left = {w: l for w, l in WHOLE.items() if w != "divorce" or case in ("batch", "repair")}
        assert tasks_shown() == left and titles() == sorted(left) and len(seen_now()) == len(left), (case, k, tasks_shown(), titles())
        assert (not written("divorce")) == ("divorce" not in left), (case, k, written("divorce"))
        if not cut:
            break
    assert k > 10, (case, k)

# A second part erased while the first erasure is made good: it is in no batch, but the acts still hold its words
def second(case, k=None):
    """Part 0 erased, then part 1 before it is read again: during the call, or while Claude cannot be reached."""
    fill(3)
    for i in (1, 2):  # the names are really said: a name written nowhere is forgotten at the first erasure
        transcript(f"{STEMS[i]}.json", (place / f"{STEMS[i]}.json").read_text().replace(W4[i], f"Monsieur {W4[i]}"))
    ids = {x["what"]: x["id"] for x in shown()["projects"][0]["mine"]}
    send(*({"id": f"name-{i}", "at": "2026-12-26T11:00:00+01:00", "set": "name", "from": f"Monsieur {W4[i]}", "to": to} for i, to in ((1, "Paul"), (2, "Jean"))),
         act(5, "2026-12-26T11:00:00", "done", "Penser au devis", ids["Penser au devis"], {"date": "2026-12-26", "time": "09:32:00"}))
    run()
    dashboard.MAX_CHARS = REAL_MAX
    request(STEMS[0])

    def ask(r, a):
        request(STEMS[1], file="erase-2.json")
        if case == "offline":
            raise SystemExit("offline")
        return writer(r, a)
    dashboard.ask = ask
    run()
    dashboard.ask = writer
    assert (box / "erase-2.json").exists() and {a["to"] for a in dashboard.read_acts(home) if a["set"] == "name"} == {"Paul", "Jean"}
    clock[0] += 3600
    (home / "bad-acts").mkdir(exist_ok=True), (home / "bad-acts/x").write_text("divorce")
    n, cut = len(asked), k is not None and cut_at(k)
    clock[0] += 3600
    later_runs()
    part(3)
    later_runs()
    assert not written("divorce") and not any("divorce" in r for r in asked[n:]), (case, k, written("divorce"))
    assert tasks_shown() == {"devis": "done", "radiateur": "mine"} and titles() == ["devis", "radiateur"], (case, k, tasks_shown())
    assert {"act1", "act5", "name-1"} <= set(shown()["heard"]) and [a["to"] for a in dashboard.read_acts(home) if a["set"] == "name"] == ["Jean"]
    return cut


for case in ("during", "offline"):
    second(case)
    for k in itertools.count():
        if not second(case, k):
            break
    assert k > 10, (case, k)
# Judged once for each erasure, not at every run: it can read a year of transcripts
plain_forget, judged = dashboard.forget, []
dashboard.forget = lambda *a: judged.append(1) or plain_forget(*a)
later_runs()
assert judged == []
for damage in ("", "{", "3"):  # safe to lose
    (home / "forgotten.json").write_text(damage)
    later_runs()
    assert len(judged) == 1 and not written("divorce")
    judged.clear()
dashboard.forget = plain_forget
# Words an earlier version left there: gone at the first run, without a call
(home / "forgotten.json").unlink()
dashboard.write_acts(home, [act(8, "2026-12-26T11:00:00", "refused", "Penser au divorce", None, {"date": "2026-12-26", "time": "09:17:00"})], "a")
asked.clear()
run()
assert not written("divorce") and asked == [] and "act8" in shown()["heard"]

# A cut or empty line of the list, or a date that does not exist, says nothing of the other decisions
dashboard.write_acts(home, [act(9, "2026-12-26T11:30:00", "refused", "Penser aux plaques", None, {"date": "2026-12-26", "time": "09:47:00"})], "a")
(root / "erased/me.txt").write_text("\n2026-12-20_10-0\n2026-99-99_99-99-99 1.m4a\n9999-12-31_23-59-00 9999.m4a\n")
kept_acts = dashboard.read_acts(home)
run()
assert dashboard.read_acts(home) == kept_acts and "2026-99-99_99-99-99 1.json" in json.loads((home / "forgotten.json").read_text())
(root / "erased/me.txt").unlink()

# A file that cannot be written leaves the old one, and no words in a .tmp
plain_fsync = os.fsync
os.fsync = lambda fd: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device"))
try:
    dashboard.save(home / "dashboard.json", {"secret": 1})
    raise AssertionError("must fail")
except OSError:
    pass
os.fsync = plain_fsync
assert not list(home.glob("*.tmp")) and "secret" not in (home / "dashboard.json").read_text()
print("OK")
