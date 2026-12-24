import tempfile
from pathlib import Path

import dashboard
from dashboard import SCHEMA, apply, key_of, with_ids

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
    {"time": "09:12:00", "who": "Mia", "text": "ok"}, {"time": "09:13:00", "who": "Mia", "text": "invented"}])]}, "[09:12:00] Mia : ok", TODAY)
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
assert key_of("me") is None
try:
    key_of("mia")
    raise AssertionError("a guest must not use the owner's account")
except SystemExit:
    pass
(dashboard.SECRETS / "anthropic-mia").write_text("k\n")
assert key_of("mia") == "k"
print("OK")
