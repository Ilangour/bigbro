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
print("OK")
