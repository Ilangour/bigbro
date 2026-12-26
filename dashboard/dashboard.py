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

What the person decides in the app (a task done, refused or corrected, a name corrected) arrives as act-*.json
files, kept in acts.jsonl. home/dashboard.json stays the AI's board, never corrected: what is published, and shown
to Claude, is view(board, acts), worked out again each time.

A power loss can leave a file cut. processed.json and batches.json have a copy next to them (.copy); the board goes back
to its latest readable version in history/, and what was read since then is read again. A cut file is kept as .damaged.

  dashboard.py <owner>              process what is new
  dashboard.py <owner> --skip-all   mark every present transcript as processed (existing dashboard)
"""
import argparse, contextlib, copy, fcntl, json, os, re, shutil, subprocess, sys, tempfile, unicodedata
from datetime import date, datetime, timedelta
from itertools import chain, filterfalse
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", HERE.parent / "data"))
SECRETS = Path(os.environ.get("SECRETS_DIR", HERE.parent / "infra/compose/secrets"))
MODEL = os.environ.get("DASHBOARD_MODEL", "opus")
EFFORT = os.environ.get("DASHBOARD_EFFORT", "high")
# Of transcript per request, about two parts; the rest follows in the next one. Measured on 2 hours of talk after a PC was
# off: one request keeps every task and only 1 conversation of 8, and saying so in the prompt changes nothing; by two parts, 8 of 8.
MAX_CHARS = 32_000
KEEP = 300            # earlier versions kept in history/
PUBLISHED = 50        # finished, and refused, tasks sent to the phone for each project: it downloads them every minute
WAITS = [2, 10, 30, 60]  # minutes before asking again after 1, 2, 3, 4 or more failures in a row
COLORS = ["#4ea7c9", "#8f84e0", "#5fb987", "#d49a3c", "#d9779b", "#e08a5b", "#8aa2c2", "#b5b14a", "#5aa9a0", "#a98be0"]
PART_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d \d{1,4}\.m4a")  # as in transcriber.py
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
    awaited=many(obj(project=TEXT, who=TEXT, named=FLAG, what=TEXT, since=TEXT, due=MAYBE, due_on=MAYBE, source=SOURCE)),
    closed=many(obj(id=TEXT, how={"enum": ["done", "dropped"]})),
    changed=many(obj(id=TEXT, who=MAYBE, due=MAYBE, due_on=MAYBE, source=SOURCE)),
    decisions=many(obj(project=TEXT, replaces=MAYBE, date=TEXT, text=TEXT, lean=FLAG, source=SOURCE)),
    settled=many(TEXT),
    private={"type": "integer"},
)
PART = timedelta(minutes=15)  # length of a recording part, SPLIT_S in transcriber.py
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
    plain = "".join(filterfalse(unicodedata.combining, unicodedata.normalize("NFD", t.casefold().replace("œ", "oe"))))
    return " " + "".join(f"{w} " for w in re.findall(r"\d+|[^\W\d_]+", plain) if w not in ("euh", "heu", "hum", "hmm"))


def key(text):
    """Two tasks with the same words are the same task, in any order. The app sends 300 characters at most."""
    return tuple(sorted(words(text[:300]).split()))


def later(x, at):
    """Was this entry said after `at`? Both are the time shown by the phone. Without a source only the day is known."""
    q = x.get("source")
    return f"{q['date']}T{q['time']}" > at[:19] if q else x["since"] > at[:10]


def order(a, b):
    """Below 0 when the decision `a` was said before `b`, above when after: by the hour if both are known, else by the day."""
    qa, qb = a.get("source"), b.get("source")
    ka, kb = ((qa["date"], qa["time"]), (qb["date"], qb["time"])) if qa and qb else (a["date"], b["date"])
    return (ka > kb) - (ka < kb)


def as_first(x):
    """A task as it was before the AI moved its date (see `changed` in apply())."""
    return {k: v for k, v in x.items() if k not in ("due", "due_on", "source", "first")} | x["first"] if "first" in x else x


def by_time(acts):
    """Each act once, oldest first, whatever the order they came in."""
    return sorted({a["id"]: a for a in reversed(acts)}.values(), key=lambda a: (datetime.fromisoformat(a["at"]), a["id"]))


def reopened(a):
    """The hour from which it takes something new to close this task again. `seen`: the closing the person undid, in
    case their phone is in another time zone since."""
    return max(a["at"][:19], a.get("seen") or "")


def about(board, acts):
    """What each act on a task is about: [(act, the entries it applies to)]. By id and text; when that id no longer
    holds that text (ids start again after an erasure), by the words. The text is the AI's; an app that does not know
    `was` sends the words the person gave."""
    entries = [(p["id"], x) for p in board["projects"] for name in ("mine", "theirs", "done", "refused")
               for x in p.get(name, []) if "since" in x]  # the finished tasks of older versions have only a text and a date
    projects, alike, given = {p["id"] for p in board["projects"]}, {}, {}  # words -> entries: the AI's words, the person's
    for e in entries:
        alike.setdefault(key(e[1]["what"]), []).append(e)

    def find(a, *those):
        same = [t.get(key(a["text"]), []) for t in those]
        by_id = ([e for e in s if a["entry"] and e[1].get("id") == a["entry"]] for s in same)
        by_words = ([(p, x) for p, x in s if (p == a["project"] or a["project"] not in projects) and not later(as_first(x), a["at"])] for s in same)
        return next(filter(None, chain(by_id, by_words)), [])
    found = {}
    for a in acts:
        if a["set"] == "edit":
            found[a["id"]] = find(a, alike)
            if "what" in a:
                given.setdefault(key(a["what"]), []).extend(found[a["id"]])
    return [(a, [x for _, x in (found[a["id"]] if a["set"] == "edit" else find(a, alike, given))])
            for a in acts if a["set"] in ("state", "edit")]


def remember(board, acts):
    """Copies in each act the task it is about, whole: an erasure can take it off the board, and Claude, told that it was
    refused or done, does not add it again. An act that matches nothing keeps what it had."""
    task = {a["id"]: {k: v for k, v in entries[0].items() if k not in ("id", "date", "at", "by")} for a, entries in about(board, acts) if entries}
    return [a | {"task": task[a["id"]]} if a["id"] in task else a for a in acts]


def correct(x, edits):
    """The words and the due date the person gave to a task, in place. edits: the last act on each field."""
    if (a := edits.get("what")) and a["what"] != x["what"]:
        x["was"], x["what"] = x["what"], a["what"]
    if a := edits.get("due_on"):
        spot = lambda q: q and (q["date"], q["time"])
        if spot(x.get("source")) == spot(a["source"]) or not later(x, a["at"]):  # else the AI heard another date since then
            x.pop("due", None)
            x.pop("due_on", None)
            x |= {"due_on": a["due_on"]} if a["due_on"] else {}


def renamer(acts, heard):
    """(name -> its real name, corrections still in force). Names that differ only by capitals are one person.
    heard: every name on the board."""
    fold, real = str.casefold, {}

    def walk(n):
        seen = set()
        while fold(n) in real and fold(n) not in seen:  # Mya -> Mia -> Mia Roche; a loop stops
            seen.add(fold(n))
            n = real[fold(n)][1]
        return n
    for a in acts:
        real.pop(fold(a["from"]), None)
        if a["to"]:
            if fold(a["to"]) != fold(a["from"]) and fold(walk(a["to"])) == fold(a["from"]):
                real.pop(fold(a["to"]), None)  # back to an earlier name: the last word wins
            real[fold(a["from"])] = (a["from"], a["to"])
    spelling = {}
    for n in sorted(set(heard), key=lambda n: (n[:1].isupper(), not n.isupper(), n)):
        spelling[fold(n)] = n
    spelling |= {fold(to): to for _, to in real.values()}
    name = lambda n: spelling.get(fold(walk(n)), walk(n))
    # A name the person typed, then corrected, was never heard: it is not shown as such.
    typed = {fold(a["to"]) for a in acts if a["to"]} - set(map(fold, heard))
    return name, {n: name(n) for n, _ in real.values() if fold(name(n)) != fold(n) and fold(n) not in typed}


def view(board, acts):
    """The board to show: the AI's board and what the person decided. Changes neither."""
    board, acts = with_ids(copy.deepcopy(board)), by_time(acts)
    said, lost, edits = {}, {}, {}  # the last act on each entry; on each task that left the board (an erasure); the corrections of both
    for a, entries in about(board, acts):
        k = a["project"], key(a.get("task", {}).get("what") or a["text"])
        if a["set"] == "edit":
            for e in map(id, entries) if entries else [k]:
                edits.setdefault(e, {}).update({field: a for field in ("what", "due_on") if field in a})
            continue
        for x in entries:
            said[id(x)] = a
        if not entries:
            lost[k] = a | {"known": a.get("task") or lost.get(k, {}).get("known")}
    for p in board["projects"]:
        p.setdefault("refused", [])
        for x in (x for name in ("mine", "theirs", "done", "refused") for x in p[name] if id(x) in edits):
            correct(x, edits[id(x)])
        moves = [(x, name) for name in ("mine", "theirs", "done", "refused") for x in p[name] if id(x) in said]
        for x, name in moves:
            a, closed = said[id(x)], name in ("done", "refused")
            if a["to"] == "open" and (not closed or reopened(a) < x["at"]):  # closed again by the AI since then
                continue
            p[name][:] = [y for y in p[name] if y is not x]
            if a["to"] == "open":
                p["theirs" if "from" in x else "mine"].insert(0, {k: v for k, v in x.items() if k not in ("date", "at", "by")})
            else:
                p[a["to"]].insert(0, x | {"date": a["at"][:10], "at": a["at"], "by": "you"})
        for (project, k), a in lost.items():  # still known: Claude must not propose it again
            if project != p["id"]:
                continue
            x = a["known"] or {"what": a["text"], "since": (a["source"] or {"date": a["at"][:10]})["date"]} | (
                {"from": "?"} if (a["entry"] or "").startswith("w") else {})
            correct(x := {**x}, edits.get((project, k), {}))
            if a["to"] != "open":
                p[a["to"]].insert(0, x | {"date": a["at"][:10], "at": a["at"], "by": "you"})
            elif "task" not in a:  # put back once off the board. Before that, Claude reads it again and adds it itself
                p["theirs" if "from" in x else "mine"].insert(0, x)
        for name in ("done", "refused"):
            p[name].sort(key=lambda x: x.get("at", x["date"]), reverse=True)
    lists = [p["people"] for p in board["projects"]] + [e["people"] for p in board["projects"] for e in p["episodes"]]
    waited = [x for p in board["projects"] for name in ("theirs", "done", "refused") for x in p[name] if "from" in x]
    name, board["names"] = renamer([a for a in acts if a["set"] == "name"], [n for l in lists for n in l] + [x["from"] for x in waited])
    for l in lists:
        l[:] = dict.fromkeys(name(n) for n in l if n != "?")  # "?": nobody, written by older versions
    for x in waited:
        x["from"] = name(x["from"])
    board["heard"] = [a["id"] for a in acts[-500:]]  # the app keeps each act until it is here
    return board


def to_publish(shown):
    """What the phone needs of view(): the latest finished and refused tasks, how many older ones stay here, and what
    this version understands: the app offers nothing more."""
    for p in shown["projects"]:
        p["older"] = {name: max(0, len(p[name]) - PUBLISHED) for name in ("done", "refused")}
        for name in p["older"]:
            del p[name][PUBLISHED:]
        for x in (x for name in ("mine", "theirs", "done", "refused") for x in p[name]):
            x.pop("first", None)
    return shown | {"can": ["edit"]}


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


def apply(board, change, text, today, acts=(), until=None):
    """Applies Claude's answer to the dashboard, in place. `text`: the transcript it was given, that ends at `until`.
    Returns what was refused: unknown ids or projects, dates that are not dates, invented quotes."""
    refused = []
    with_ids(board)
    until = until or f"{today}T23:59:59"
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

    where = {x["id"]: (p, name, x) for p in board["projects"] for name in (*LISTS, "done", "refused") for x in p.get(name, []) if "id" in x}
    open_now = {x.get("id") for p in view(board, acts)["projects"] for name in ("mine", "theirs") for x in p[name]}
    back = {id(x): reopened(a) if a["to"] == "open" else "" for a, entries in about(board, by_time(acts)) if a["set"] == "state" for x in entries}
    for c in change["closed"]:
        p, name, x = where.get(c["id"], (None, None, None))
        if name not in ("mine", "theirs") and c["id"] not in open_now:
            refused.append(f"close {c['id']!r}")
        elif back.get(id(x), "") >= until:
            refused.append(f"close {c['id']!r}, put back since")
        elif any(x is y for y in p[name]):
            p[name][:] = [y for y in p[name] if y is not x]
            p.setdefault("done" if c["how"] == "done" else "refused", []).insert(0, x | {"date": today, "at": until, "by": "ai"})
    for i in change["settled"]:
        _, name, x = where.get(i, (None, None, None))
        if name == "decisions":
            x.pop("lean", None)
        else:
            refused.append(f"settle {i!r}")

    def add(p, name, x, field):
        """Refuses an exact repeat, and what the person refused. What they did can have to be done again, if it was said after that."""
        if name == "decisions":  # the order of its words can change what it says
            alike = lambda y: x[field].casefold() == y[field].casefold()
            # Replaced since: only what was said after that goes back to it.
            again = any(alike(y) or (order(x, y) <= 0 and any(map(alike, y.get("before", [])))) for y in p[name])
        else:
            shown = next(q for q in view(board, acts)["projects"] if q["id"] == p["id"])
            alike = lambda y: key(x["what"]) in (key(y["what"]), key(y.get("was", y["what"]))) and ("from" in y) == ("from" in x)

            def decided(y, how):
                if "id" in y:
                    return how == "refused" or not later(x, y["at"])
                return how == "refused" and later(x, y["at"])  # left the board with an erasure: comes back, and view() hides it
            again = any(map(alike, shown[name])) or any(
                decided(y, how) for how in ("done", "refused") for y in shown[how] if y.get("by") == "you" and alike(y))
        if again:
            refused.append(f"repeat {x[field]!r}")
        else:
            p[name].insert(0, x)
        return not again

    def replace(p, new, i):
        """The decision `i` goes inside `new`, already added, that takes its place. In doubt both stay."""
        old = where.get(i, (None, None, None))[2]
        if not any(old is y for y in p["decisions"]) or order(new, old) < 0 or (new.get("lean") and not old.get("lean")):
            refused.append(f"replace {i!r}")
            return
        p["decisions"][:] = [y for y in p["decisions"] if y is not old]
        new["before"] = [{k: v for k, v in old.items() if k != "before"}, *old.get("before", [])]  # the latest first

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

    for c in change.get("changed", []):
        p, name, x = where.get(c["id"], (None, None, None))
        if c["id"] not in open_now or not any(x is y for y in p[name]):  # unknown, closed above, or by the person
            refused.append(f"change {c['id']!r}")
            continue
        who = (c.get("who") or "").strip() if x.get("from") == "?" else ""
        if named := who not in ("", "?"):  # someone already named is never replaced
            x["from"] = who
            x.pop("role", None)
            people(p, [who])
        new = extra(c)
        if new.get("source") and x.get("source") and not later(new, "T".join(x["source"][k] for k in ("date", "time"))):
            refused.append(f"change {c['id']!r}, said before")  # a part received late
        elif new.keys() - {"source"}:  # never its words: the acts of the person find it by them
            x.setdefault("first", {k: x[k] for k in ("due", "due_on", "source") if k in x})  # should the new date be erased
            for k in ("due", "due_on"):  # never an old day next to new words
                x.pop(k, None)
            x.update(new)
        elif not named:
            refused.append(f"change {c['id']!r}, no date")
    for t in change["todo"]:
        if p := target(t, t["since"]):
            add(p, "mine", {"what": t["what"].strip(), "since": t["since"], **extra(t)}, "what")
    for t in change["awaited"]:
        if p := target(t, t["since"]):
            who = t["who"].strip() or "?"
            named = t.get("named", True) and who != "?"
            add(p, "theirs", {"from": who, **({} if named else {"role": True}), "what": t["what"].strip(), "since": t["since"], **extra(t)}, "what")
            people(p, [who] if named else [])
    for d in change["decisions"]:
        if p := target(d, d["date"]):
            x = {"date": d["date"], "text": d["text"].strip(), **({"lean": True} if d["lean"] else {}), **extra(d)}
            if add(p, "decisions", x, "text") and d.get("replaces"):
                replace(p, x, d["replaces"])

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
    """What Claude needs to know of the dashboard, as given by view(): all that is open, and the recent past."""
    out = []
    bare = lambda entries: [{k: v for k, v in x.items() if k not in ("source", "first", "was", "role", "before")} for x in entries]  # for the app
    for p in board["projects"]:
        out.append({k: p.get(k) for k in ("id", "name", "state", "health", "blocker", "people")} | {
            "todo": bare(p["mine"]), "awaited": bare(p["theirs"]),
            "recently_done": [{"what": x["what"], "date": x.get("at", x["date"])[:16]} for x in p["done"][:30]],
            # Only what the person refused: what the AI dropped can come back.
            "refused": [x["what"] for x in p.get("refused", []) if x["by"] == "you"][:40],
            "decisions": bare(sorted(p["decisions"], key=lambda d: d["date"], reverse=True)[:12]),
            "discussions": [{k: e[k] for k in ("id", "date", "start", "end", "title", "people", "summary")} for e in p["episodes"][-4:]]})
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def read(path):
    """A transcript as (start, end, text), text empty when nobody spoke."""
    d = json.loads(path.read_text())
    start = datetime.fromisoformat(d["started_at"]).replace(tzinfo=None)
    lines = [f"[{start + timedelta(seconds=s['start']):%H:%M:%S}] {s.get('speaker') or 'unknown'} : {s['text'].strip()}" for s in d["segments"]]
    return start, start + timedelta(seconds=d["audio_seconds"]), "\n".join(lines)


def read_acts(home):
    out = []
    file = home / "acts.jsonl"
    for line in file.read_text(errors="replace").split("\n") if file.exists() else []:  # not splitlines(): a text can hold other line ends
        try:
            out.append(json.loads(line))
        except ValueError:  # empty, or cut by a power loss: its file is still in the upload folder
            pass
    return out


def write_acts(home, acts, mode):
    """mode: "a" adds them, "w" replaces them all. On the disk when it returns."""
    file = home / "acts.jsonl"
    target = file if mode == "a" else home / "acts.tmp"
    with open(target, mode) as f:
        f.write("".join("\n" + json.dumps(a, ensure_ascii=False) for a in acts))  # a new line first: the last one may have been cut
        f.flush()
        os.fsync(f.fileno())
    if mode == "w":
        target.replace(file)


def valid_act(file):
    """An act sent by the app, or an exception. An unknown `set` comes from a newer app: kept, and ignored."""
    if file.stat().st_size > 4096:
        raise ValueError("too long")
    a = json.loads(file.read_text())
    json.dumps(a, ensure_ascii=False).encode()  # half an emoji cannot be written
    a.pop("task", None)  # ours, see remember()
    a["at"] = datetime.fromisoformat(a["at"])
    a["at"] = a["at"] if a["at"].tzinfo else a["at"].astimezone()
    datetime.now().astimezone() - a["at"]  # the year 1 cannot be compared
    text = lambda *keys: all(isinstance(a[k], str) and a[k].strip() and len(a[k]) <= 300 for k in keys)
    q = a.get("source")
    on_task = lambda: text("project", "text") and (a["entry"] is None or text("entry")) and (
        a["source"] is None or is_day(q["date"]) and re.fullmatch(HOUR, q["time"]))
    ok = file.name == f"act-{a['id']}.json" and re.fullmatch(r"[A-Za-z0-9_-]{4,40}", a["id"]) and text("set") and (
        on_task() and a["to"] in ("done", "refused", "open") and (a.get("seen") is None or text("seen")) if a["set"] == "state"
        else on_task() and {"what", "due_on"} & a.keys() and ("what" not in a or text("what")) and (a.get("due_on") is None or is_day(a["due_on"])) if a["set"] == "edit"
        else text("from") and (a["to"] is None or text("to")) if a["set"] == "name" else True)
    if not ok:
        raise ValueError("not an act")
    return a


def take_acts(home, folder, board, erased, places):
    """Moves what the app sent (act-*.json) to acts.jsonl. Returns all the acts."""
    acts, new, files = read_acts(home), [], []
    known = {a["id"] for a in acts}
    for f in folder.glob("act-*.json"):
        try:
            a = valid_act(f)
        except OSError:  # the disk, not the act: at the next run
            continue
        except Exception:  # said once: it does not come back
            (home / "bad-acts").mkdir(exist_ok=True)
            shutil.move(f, home / "bad-acts" / f.name)
            print("Unreadable answer from the app, set aside", flush=True)
            continue
        files.append(f)
        if a["id"] not in known:
            known.add(a["id"])
            new.append(a)
    now = datetime.now().astimezone()
    for i, a in enumerate(sorted(new, key=lambda a: (a["at"], a["id"]))):
        if a["at"] > now:  # the phone is ahead: they stay in order
            a["at"] = (now + timedelta(microseconds=i + 1)).astimezone(a["at"].tzinfo)
        a["at"] = a["at"].isoformat()
    if new:
        new = forget(remember(board, acts + new), board, erased, places, len(acts))  # with what was corrected before
        write_acts(home, new, "a")
        print(f"{len(new)} answers from the app", flush=True)
    for f in files:  # last: after a crash they are read again, and already known
        f.unlink(missing_ok=True)
    return acts + new


def strings(x):
    """Every text in a JSON value."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, (dict, list)):
        for y in [*x, *x.values()] if isinstance(x, dict) else x:
            yield from strings(y)


def forget(acts, board, erased, places, start=0):
    """Nothing said in an erased recording stays in the acts. A task still on the board, or said in another
    recording, is kept, and a name still written somewhere; in doubt, the act loses its words and keeps its id,
    for the app that waits for it. erased: names of the parts. places: folder of the transcripts.
    Returns the acts from `start` on: those before were judged when they came."""
    if not erased:
        return acts[start:]
    spans = []
    for name in erased:
        m = re.match(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d) (\d+)$", Path(name).stem)
        try:
            begin = datetime.strptime(m[1], "%Y-%m-%d_%H-%M-%S") + (int(m[2]) - 1) * PART if m else datetime.min
            spans.append((begin, begin + PART + timedelta(minutes=1) if m else datetime.max))  # an end can be late
        except (ValueError, OverflowError):  # a date that does not exist: nothing was said then
            pass

    def elsewhere(q):
        """Was it said, without a doubt, outside of the erased parts?"""
        try:
            at = datetime.fromisoformat(f"{q['date']}T{q['time']}")
            return not any(lo <= at < hi for lo, hi in spans)
        except (KeyError, TypeError, ValueError):
            return False

    def texts():
        """The board, then the transcripts that are left: a year of them takes a minute to read."""
        yield words(json.dumps(board, ensure_ascii=False))
        gone = {f"{Path(n).stem}.json" for n in erased}
        for f in places.glob("*.json"):
            if f.name not in gone:
                yield words(" 0 ".join(strings(recall(f, ""))))  # 0: a name does not go over two texts
    unread, seen = texts(), []

    def written(name):
        """Is it still somewhere? Reads no further than needed."""
        w = words(name)
        if any(w in t for t in seen):
            return True
        for t in unread:
            seen.append(t)
            if w in t:
                return True
        return False
    acts = remember(board, acts)  # the task as it is on this board, not as it was once the erased part was read
    kept = {a["id"] for a, entries in about(board, acts) if entries}
    typed = set()  # the names the person gave to a name still written somewhere: they can be corrected too
    if any(a["set"] == "name" for a in acts[start:]):
        for a in by_time([a for a in acts if a["set"] == "name"]):
            if words(a["from"]) in typed or written(a["from"]):
                kept.add(a["id"])
                typed.add(words(a["to"] or a["from"]))
    projects, out = {p["id"] for p in board["projects"]}, []
    for a in acts[start:]:
        task = a.get("task", {})
        if a["id"] not in kept and a["set"] != "name":
            first = as_first(task).get("source") if "first" in task else a.get("source")
            if elsewhere(first):
                kept.add(a["id"])
                if "first" in task and not elsewhere(task.get("source")):  # only its new date was said there
                    a = a | {"source": {k: first[k] for k in ("date", "time")}, "task": as_first(task)}
        if a["id"] not in kept:
            out.append({"id": a["id"], "at": a["at"], "set": "erased"})
            continue
        if "from" in task and not written(task["from"]):
            a = a | {"task": a["task"] | {"from": "?"}}
        if a["set"] in ("state", "edit") and a["project"] not in projects:
            a = a | {"project": "?"}  # the id of a project is made of words too. Without it, the act goes by the words of its task
        out.append(a)
    return out


def erased_by(owner):
    """The transcripts this person erased from the app: the requests the transcriber has not taken yet (it can be busy for
    25 minutes), then its list. In that order: it writes in the list first, and deletes the request after."""
    own, names = DATA / "inbox" / owner, []
    # Without a folder the top of the inbox is theirs (same rule as in main()), except for a guest (add-user.sh).
    folder = DATA / "inbox" if not own.is_dir() and not (SECRETS / "users" / f"{owner}.txt").exists() else own
    for request in folder.glob("erase-*.json"):
        try:
            names += [n for n in json.loads(request.read_text())["names"] if isinstance(n, str) and PART_NAME.fullmatch(n)]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):  # just taken, or unreadable: erases nothing
            pass
    with contextlib.suppress(FileNotFoundError):
        lines = (DATA / "erased" / f"{owner}.txt").read_text(errors="replace").splitlines()
        names += filter(PART_NAME.fullmatch, lines)  # forget() would take an empty or cut line for a recording of any date
    return {f"{Path(n).stem}.json" for n in names}


def is_board(x):
    return isinstance(x, dict) and isinstance(x.get("projects"), list)


def version_before(home, batches, i):
    """(the board from before the batch i, i). If that version cannot be read, an earlier one, with the number of its
    batch. None if there is none: never an empty board instead, everything would be read, and paid, again."""
    if batches[i]["before"] is None:
        return {"updated": "", "projects": []}, i
    for j in range(i, -1, -1):
        if (before := batches[j]["before"]) and is_board(old := recall(home / "history" / before, None)):
            return old, j
    return None


def latest_version(home, batches, published):
    """As version_before(), for a dashboard.json that cannot be read."""
    if batches:
        return version_before(home, batches, len(batches) - 1)
    if versions := sorted((home / "history").glob("*.json")):  # an erasure undid every batch: the last version is the board
        old = recall(versions[-1], None)
        return (old, 0) if is_board(old) and (home / "batches.json").exists() else None  # without a log, nobody knows
    return None if is_board(published) and published["projects"] else ({"updated": "", "projects": []}, 0)  # nothing was ever read


def undo_erased(home, board, seen, erased):
    """Recordings erased from the app must leave the dashboard: goes back to the version before the first
    batch that held one; the other transcripts since then are processed again. Returns the board, or None
    if there is nothing to undo."""
    batches = read_twice(home / "batches.json")
    first = next((i for i, b in enumerate(batches) if erased & set(b["files"])), None)
    if first is None:
        return None
    if not (version := version_before(home, batches, first)):
        raise SystemExit(f"Cannot take erased recordings out of the dashboard: {batches[first]['before']} is gone or cannot be read")
    old, first = version
    before = batches[first]["before"]
    if "ai" in board:
        old["ai"] = board["ai"]
    for b in batches[first:]:
        seen -= set(b["files"])
    later = {b["before"] for b in batches[first + 1:]}  # these versions hold what was erased, those of batches already undone too
    for f in (home / "history").iterdir():
        if f.name in later or f.name > (before or ""):
            f.unlink()
    for f in (home / "tail.json", *home.glob("*.damaged")):
        f.unlink(missing_ok=True)
    save(home / "dashboard.json", old)
    save_twice(home / "processed.json", sorted(seen))
    save_twice(home / "batches.json", batches[:first])  # last: a crash before this starts again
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
    """Never half-written, even if the power goes."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w") as f:
            f.write(json.dumps(value, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def recall(path, default):
    """A small file that is safe to lose: missing or cut (power loss), the default."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def copy_of(path):
    return path.with_name(path.name + ".copy")


def set_aside(path):
    if path.exists():
        path.replace(path.with_name(path.name + ".damaged"))


def read_twice(path):
    """A list that is not safe to lose, from its copy if it cannot be read; [] if there is none yet."""
    both = path, copy_of(path)
    if good := [v for v in (recall(p, None) for p in both) if isinstance(v, list)]:
        return good[0]
    if any(p.exists() for p in both):  # as an empty list, everything would be read, and paid, again
        raise SystemExit(f"Dashboard stopped, Claude is not asked: neither {path.name} nor its copy can be read")
    return []


def save_twice(path, value):
    """One after the other: a power loss can only cut one."""
    for p in (path, copy_of(path)):
        if recall(p, None) != value:
            save(p, value)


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
    # Where the app reads it: the upload folder of its login (top of the inbox for the single-user login).
    own = DATA / "inbox" / args.owner
    public = (own if own.is_dir() else DATA / "inbox") / "dashboard.json"

    board_file, seen_file, log = home / "dashboard.json", home / "processed.json", home / "batches.json"
    done, batches = read_twice(seen_file), read_twice(log)
    seen, board, version = set(done), recall(board_file, None), None
    if not is_board(board):
        if not board_file.exists() and not batches:
            board = {"updated": "", "projects": []}
        elif not (version := latest_version(home, batches, recall(public, None))):
            raise SystemExit("Dashboard stopped, Claude is not asked: neither dashboard.json nor an earlier version can be read")
    # Nothing is written before this line: what cannot be repaired stays as it is.
    for file, value in ((seen_file, done), (log, batches)):
        if file.exists() and not isinstance(recall(file, None), list):
            set_aside(file)
            print(f"{file.name} could not be read: taken from its copy", flush=True)
        if file.exists() or copy_of(file).exists():  # an install from before the copies gets them here
            save_twice(file, value)

    def go_back(version):
        """To an earlier board; what was read since then is read again. The log keeps these batches, for undo_erased()."""
        old, first = version
        if is_board(board) and "ai" in board:
            old["ai"] = board["ai"]
        seen.difference_update(*(b["files"] for b in batches[first:]))
        if seen_file.exists():
            save_twice(seen_file, sorted(seen))  # first: a crash before the end starts this again
        if not is_board(board):
            set_aside(board_file)
        save(board_file, old)
        return old

    if version:
        board = go_back(version)
        print(f"dashboard.json could not be read: back to an earlier version, {len({n for b in batches[version[1]:] for n in b['files']})} transcripts to read again", flush=True)

    answer = public.with_name("answer.json")  # the app deletes it once read, unless it stopped waiting: it holds what was said
    if answer.exists() and datetime.now().timestamp() - answer.stat().st_mtime > 300:
        answer.unlink(missing_ok=True)

    acts = []

    def publish():
        """Compared with what is there: a run cut before this is made good by the next one."""
        shown = to_publish(view(board, acts))
        if public.parent.is_dir() and recall(public, None) != shown:  # no folder: installed before the other services
            save(public, shown)

    erased = erased_by(args.owner)
    take = lambda: take_acts(home, public.parent, board, erased_by(args.owner), DATA / "transcripts" / args.owner)
    take()  # before the board goes back: a task decided just now is still on it; forget() then goes over the acts
    if (old := undo_erased(home, board, seen, erased)) is not None:
        board, batches = old, read_twice(log)
        print("Erased recordings taken out of the dashboard", flush=True)
    # Cut between the board and processed.json: its last batches would be read again on a board that already holds them.
    first = len(batches)
    while first and not seen.issuperset(batches[first - 1]["files"]):
        first -= 1
    if first < len(batches) and (version := version_before(home, batches, first)) and version[1] == first and version[0]["projects"] != board["projects"]:
        board = go_back(version)

    # Judged on its own, not in undo_erased(): a part waiting to be read again is in no batch, but the acts still hold its words.
    judged = home / "forgotten.json"  # the erased parts the acts were already cleaned of; safe to lose
    if erased and recall(judged, None) != sorted(erased):
        if acts := read_acts(home):
            write_acts(home, forget(acts, board, erased, DATA / "transcripts" / args.owner), "w")
        shutil.rmtree(home / "bad-acts", ignore_errors=True)
        save(judged, sorted(erased))  # last: a crash before this starts again
    acts = read_acts(home)
    publish()  # even empty: the app then knows that something fills it

    now = datetime.now().timestamp()
    files = [f for f in (DATA / "transcripts" / args.owner).glob("*.json") if f.name not in seen and f.name not in erased and now - f.stat().st_mtime > 5]
    if args.skip_all:
        save_twice(seen_file, sorted(seen | {f.name for f in files}))
        return print(f"{len(files)} transcripts marked as processed")

    account = account_of(args.owner)
    if (key_changed := take_key(args.owner, public.parent)):
        account = account_of(args.owner)

    def tell(ai):
        """ai: "ok", "missing" or "refused", shown by the app."""
        if board.get("ai") != ai or not public.exists():
            board["ai"] = ai
            save(board_file, board)
            publish()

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
        save_twice(seen_file, sorted(seen))
    pending = [x for x in pending if x[2]]
    if not pending:
        return retry.unlink(missing_ok=True)  # nothing is left to wait for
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
        tail = recall(context, None)
        follows = isinstance(tail, dict) and timedelta(0) <= first - datetime.fromisoformat(tail["end"]) + timedelta(minutes=1) < timedelta(minutes=30)
        with_ids(board)
        shown = view(board, acts)
        request = (
            f"The user is \"{args.owner}\" (also their speaker label, once their voice is known; before that, find them among the voices). It is {datetime.now():%Y-%m-%d %H:%M}.\n\n"
            f"<dashboard updated=\"{board['updated']}\">\n{digest(shown)}\n</dashboard>\n\n"
            f"<names>\n{json.dumps(shown['names'], ensure_ascii=False)}\n</names>\n\n"
            f"<already_processed>\n{tail['text'] if follows else ''}\n</already_processed>\n\n<new_transcript>\n{text}\n</new_transcript>")
        names, old = {f.name for *_, f in batch}, copy.deepcopy(board)
        pause = lambda: {"failures": failed["failures"] + 1,
                         "until": datetime.now().timestamp() + 60 * WAITS[min(failed["failures"], len(WAITS) - 1)]}
        if erased_by(args.owner) - erased:
            return  # asked since the start: the next run takes it off the board first
        try:
            save(retry, pause())  # before the call: whatever happens after it, it is not paid again every 2 minutes
        except OSError as e:
            raise SystemExit(f"Claude is not asked: the pause cannot be written ({e.strerror})")
        try:
            change, answer = ask(request, account)
            if (erased_by(args.owner) - erased) & (seen | names):  # the call can last 20 minutes
                retry.unlink(missing_ok=True)
                return print("Recordings erased during the call: its answer is not used", flush=True)
            acts = take()
            refused = apply(board, change, text, max(f"{last:%Y-%m-%d}", f"{first:%Y-%m-%d}"), acts, f"{last:%Y-%m-%dT%H:%M:%S}")
            board["ai"] = "ok"
            before = None
            if board_file.exists():
                before = f"{datetime.now():%Y-%m-%d_%H-%M-%S}.json"
                save(home / "history" / before, old)
                for f in sorted((home / "history").glob("*.json"))[:-KEEP]:
                    f.unlink()
            batches = (batches + [{"before": before, "files": sorted(names)}])[-KEEP:]
            save_twice(log, batches)  # for undo_erased; written before the board, so none is ever missed
            board["updated"] = max(board["updated"], f"{last:%Y-%m-%dT%H:%M}")
            save(board_file, board)
            publish()
            seen |= names
            save_twice(seen_file, sorted(seen))
            save(context, {"end": last.isoformat(), "text": text[-4000:]})
        except Refused as e:
            tell("refused")
            retry.unlink(missing_ok=True)  # has its own rule, above
            raise SystemExit(f"AI account refused: {e}")
        except (Exception, SystemExit):
            with contextlib.suppress(OSError):  # disk full: the one written before the call stays
                save(retry, pause())  # from now on
            raise
        retry.unlink(missing_ok=True)
        failed = {"failures": 0, "until": 0}
        # Counts only: the journal of the machine must not hold what was said.
        print(f"{len(batch)} transcripts, {size} characters: "
              + ", ".join(f"{len(change.get(k, []))} {k}" for k in ("discussions", "projects", "todo", "awaited", "changed", "closed", "decisions"))
              + f", {len(refused)} refused, {answer.get('duration_ms', 0) // 1000} s, "
              + f"API price ${answer.get('total_cost_usd', 0):.2f}", flush=True)
        if refused and os.environ.get("DASHBOARD_DEBUG"):
            print("\n".join(refused), file=sys.stderr)


if __name__ == "__main__":
    main()
