#!/usr/bin/env python3
"""Answers a question asked in the app, from the passages it has just shown, with the lines that prove it.

  answer.py <owner>

Started by the arrival of question.json in the owner's upload folder (see infra/dashboard):
  {"id", "at", "question", "me", "passages": [{"start": "YYYY-MM-DD HH:MM:SS", "end", "text"}]}
text: a date line, then "speaker : words" lines, as the search returns them. Writes answer.json next to it:
  {"id", "text", "sources": [{"n", "start", "who", "text"}]}   [1] in the text is the source 1
  {"id", "none": true}                                         nothing there answers
  {"id", "error": "missing" | "refused" | "limit" | "failed"}  no AI account, account refused, usage limit, the rest

Claude only gives line numbers: the lines shown are copied from the passages here, so a quote cannot be
invented. It runs as for the dashboard (dashboard.py): the account of this owner, no tools, only text."""
import json, os, re, shutil, signal, subprocess, sys, tempfile, time, unicodedata
from datetime import datetime
from pathlib import Path

from dashboard import DATA, HERE, account_of, save

MODEL = os.environ.get("ANSWER_MODEL", "sonnet")
MAX_BYTES, MAX_PASSAGES, MAX_QUESTION = 200_000, 30, 200
MAX_NAMES, MAX_NAME = 30, 60
MAX_AGE_S = 5 * 60   # older: nobody waits for the answer any more
LIMIT_S = 50         # the app waits 60 s
NONE = "Je ne l'ai pas trouvé dans tes enregistrements."  # as in answer.md
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
REFS = re.compile(r"\s*\[\s*(?:lignes?\s+)?\d+(?:\s*(?:[,;–-]|et)\s*\d+)*\s*\]")


class Failed(Exception):
    """Its message is the "error" of the answer."""


def date_of(t):
    return f"{DAYS[t.weekday()]} {t.day} {MONTHS[t.month - 1]} {t.year}"


def check(raw, now):
    """(question, [(start, text)]), or an exception: what the phone sends is not trusted."""
    q = json.loads(raw)
    at = q["at"]
    asked = at / 1000 if isinstance(at, (int, float)) else datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    if now - asked > MAX_AGE_S:
        raise ValueError("old")
    question = " ".join(q["question"].split())
    if not 0 < len(question) <= MAX_QUESTION or len(q["passages"]) > MAX_PASSAGES:
        raise ValueError("size")
    return question, [(datetime.strptime(p["start"], "%Y-%m-%d %H:%M:%S"), p["text"]) for p in q["passages"]]


def number(passages):
    """The lines, once each, in the order they were said: [(start, who, words)], and the text given to Claude,
    where the first one is line 1."""
    lines, shown = [], []
    for start, text in sorted(set(passages)):
        shown.append(f"\n## {date_of(start)}, {start:%H:%M}")
        for line in text.splitlines():
            who, said, words = line.partition(" : ")
            if said and words.strip():  # not the date line
                lines.append((start, who.strip(), words.strip()))
                shown.append(f"{len(lines)}. {line.strip()}".replace("<", "‹"))  # cannot close <extraits>
    return lines, "\n".join(shown)


def corrected(folder, question, lines):
    """The line that gives Claude the names the person corrected (dashboard.json, next to their question), those
    heard in these lines or in the question only. Empty without any: an older or cut dashboard is no error."""
    try:
        names = json.loads((folder / "dashboard.json").read_text())["names"].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return ""
    fine = lambda n: isinstance(n, str) and n.strip() and len(n) <= MAX_NAME and len(n.splitlines()) == 1
    plain = lambda t: "".join(c for c in unicodedata.normalize("NFD", t.casefold()) if not unicodedata.combining(c))  # as the search does
    text = plain("\n".join([question, *(f"{who} : {words}" for _, who, words in lines)]))
    # A voice without a name is not the same person every day.
    kept = [f"« {heard.strip()} » est « {real.strip()} »" for heard, real in names if fine(heard) and fine(real)
            and not re.fullmatch(r"unknown|SPEAKER_\d+|\W+", heard.strip(), re.I)
            and re.search(rf"(?<!\w){re.escape(plain(heard.strip()))}(?!\w)", text)][:MAX_NAMES]
    return f"Noms corrigés par la personne : {', '.join(kept)}.\n\n".replace("<", "‹") if kept else ""


def sourced(text, lines):
    """The answer with its real lines: those that do not exist are dropped, the others numbered 1, 2, 3 in the
    order they appear. None when Claude found nothing, or proves nothing."""
    order = []

    def renumber(m):
        here = [n for n in dict.fromkeys(map(int, re.findall(r"\d+", m[0]))) if 0 < n <= len(lines)]
        order[:] = dict.fromkeys(order + here)
        return " " * bool(here) + "".join(f"[{order.index(n) + 1}]" for n in here)
    bare = " ".join(REFS.sub("", text).replace("’", "'").strip(" «»\"\n").split())
    text = re.sub(r"\]\s+\[", "][", REFS.sub(renumber, text)).strip()
    text = re.sub(r"\bSPEAKER_\d+", "une voix sans nom", re.sub(r"\s*\(SPEAKER_\d+\)", "", text))  # our labels, not words for a person
    if not order or bare == NONE:
        return None
    return {"text": text, "sources": [{"n": i, "start": str(lines[n - 1][0]), "who": lines[n - 1][1], "text": lines[n - 1][2]}
                                      for i, n in enumerate(order, 1)]}


def ask(request, account):
    """Claude's text and its price. Same isolation as dashboard.ask(). `account` comes from account_of()."""
    claude = shutil.which("claude") or str(Path.home() / ".local/bin/claude")
    # Never two accounts at once.
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and not (account and k == "ANTHROPIC_API_KEY")}
    with tempfile.TemporaryDirectory() as empty:
        r = subprocess.run(
            [claude, "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--no-session-persistence", "--model", MODEL,
             "--effort", "low", "--system-prompt", (HERE / "answer.md").read_text(), "--output-format", "json"],
            input=request, capture_output=True, text=True, cwd=empty, env=env | account, timeout=LIMIT_S)
    try:
        answer = json.loads(r.stdout)
    except ValueError:
        answer = {"is_error": True, "result": r.stderr or r.stdout}
    said = str(answer.get("result") or "")
    if r.returncode or answer.get("is_error") or not said:
        if re.search(r"\blimit\b|rate.?limit|\b429\b", said, re.I):
            raise Failed("limit")
        if re.search(r"invalid.*api.key|authentication|not logged in|/login|credit balance|\b40[13]\b", said, re.I):
            raise Failed("refused")
        raise Failed("failed")
    return said, answer.get("total_cost_usd") or 0


def answer(owner, raw, age, journal, folder):
    """What answer.json holds, without the id. folder: where the question was."""
    now = datetime.now()
    if len(raw) > MAX_BYTES or age > MAX_AGE_S:
        raise ValueError("too large or too old")
    question, passages = check(raw, now.timestamp())
    lines, shown = number(passages)
    journal.append(f"{len(passages)} passages, {len(lines)} lines")
    account = account_of(owner)
    if account is None:
        raise Failed("missing")
    if not lines:
        return {"none": True}
    text, price = ask(f"La personne est « {owner} ». Nous sommes le {date_of(now)}.\n\n<extraits>\n{shown}\n</extraits>\n\n"
                      f"{corrected(folder, question, lines)}Question : {question}", account)
    found = sourced(text, lines)
    journal.append(f"{len(found['sources']) if found else 'no'} sources, API price ${price:.3f}")
    return found or {"none": True}


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", sys.argv[1]):
        raise SystemExit("Usage: answer.py <owner>")
    owner = sys.argv[1]
    own = DATA / "inbox" / owner  # same rule as dashboard.py
    folder = own if own.is_dir() else DATA / "inbox"
    question, out = folder / "question.json", folder / "answer.json"
    if not question.exists():
        return  # on a Mac, taking the question away starts this again: the answer must stay
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # stopped by systemd: still writes an answer
    t0, journal, asked = time.monotonic(), [], None
    try:
        out.unlink(missing_ok=True)
        try:
            age = time.time() - question.stat().st_mtime
            with open(question, "rb") as f:
                raw = f.read(MAX_BYTES + 1)
        finally:
            question.unlink(missing_ok=True)  # first: as long as it is there, systemd starts this again
        # Found even in a question that cannot be read, so that the app knows which one failed.
        asked = (m := re.search(rb'"id"\s*:\s*"([\w.:-]{1,64})"', raw)) and m[1].decode()
        result = answer(owner, raw, age, journal, folder)
    except Failed as e:
        result = {"error": str(e)}
    except BaseException as e:  # time limit, unreadable question, bug: the person must not wait for nothing
        result = {"error": "failed"}
        journal.append(type(e).__name__)  # not its message, which could hold what was said
    save(out, {"id": asked, **result})
    # Counts only: the journal of the machine must not hold what was said.
    print(", ".join([*journal, result.get("error") or "ok", f"{time.monotonic() - t0:.1f} s"]), flush=True)


if __name__ == "__main__":
    main()
