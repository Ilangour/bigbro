"""What the phone app reads: days, the text of a day, search. Plain HTTP + JSON on a port that is not
published: only Apache (webdav/httpd.conf) reaches it, after checking the login, and says who it is in
X-BigBro-User. Each user only gets their own transcripts."""
import json
import os
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

import rag
import voices


def owner_of(user):
    """Login -> owner. "bigbro" is the login of single-user installs: DEFAULT_OWNER."""
    return rag.DEFAULT_OWNER if user == "bigbro" else user


def endpoint(answer):
    async def handle(request):
        user = request.headers.get("x-bigbro-user", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", user):
            return JSONResponse({"error": "no user"}, 401)

        def run():
            rag.owner.set(owner_of(user))
            return answer(request)
        try:
            result = await run_in_threadpool(run)
        except rag.ToolError:  # the search model is still loading (rag.embed)
            return JSONResponse({"error": "not ready"}, 503)
        if result is None:
            return JSONResponse({"error": "bad request"}, 400)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    return handle


# --- What a day holds, and what is missing ------------------------------------------------

PART_S = 900        # SPLIT_S in transcriber.py: where a part nobody has read is placed
GAP_S = 5 * 60      # nothing recorded for less than this is not told
DRIFT_S = 10 * 60   # between two parts that follow each other: a late upload shifts their dates, it is no gap
UNHEARD_S = 10      # speech that was heard but not written, from this long in a row


def part_of(stem):
    """"2026-12-22_08-02-00 3" -> ("2026-12-22_08-02-00", 3); a recording in one piece is its part 1."""
    recording, _, n = stem.partition(" ")
    return recording, int(n) if n.isdecimal() else 1


def cover(rows):
    """What is known of each day. rows: (recording, part, start, seconds, state), state voice, quiet, or the
    status of a part that was not read, whose start is None. Paris time.
    Returns {"2026-12-22": [["08:02", "09:21", "voice"], ...]}, in order, without overlap; "off": nothing
    recorded between two of them."""
    by_day, ends, midnight = {}, {}, lambda t: datetime.combine(t.date(), time())
    for recording, n, start, seconds, state in sorted(rows, key=lambda r: r[:2]):
        if start is None:
            try:
                start = datetime.strptime(recording, "%Y-%m-%d_%H-%M-%S") + timedelta(seconds=(n - 1) * PART_S)
            except (ValueError, OverflowError):  # undated
                continue
            start = max(start, ends.get(recording, start))  # the parts before it may be dated later: it still follows them
            seconds = PART_S
        if start.year > 9998:  # a phone clock gone mad: no day after it
            continue
        end = ends[recording] = start + timedelta(seconds=seconds or 0)
        while start < end:
            stop = min(end, midnight(start) + timedelta(days=1))
            by_day.setdefault(midnight(start), []).append((start, stop, state, recording, n))
            start = stop
    out = {}
    for day, parts in by_day.items():
        spans, before = [], None
        for a, b, state, recording, n in sorted(parts):
            if spans:
                gap = (a - spans[-1][1]).total_seconds()
                if gap >= (DRIFT_S if before == (recording, n - 1) else GAP_S):
                    spans.append([spans[-1][1], a, "off"])
                else:
                    a = spans[-1][1]
            before = (recording, n)
            if spans and spans[-1][2] == state:
                spans[-1][1] = max(b, spans[-1][1])
            elif b > a:
                spans.append([a, b, state])
        shown, at = [], 0  # in whole minutes, one at least
        for a, b, state in spans:
            first = max(int((a - day).total_seconds() // 60), at)
            at = min(max(round((b - day).total_seconds() / 60), first + 1), 1440)
            if first < at:
                shown.append([f"{first // 60:02}:{first % 60:02}", f"{at // 60:02}:{at % 60:02}", state])
        out[f"{day:%Y-%m-%d}"] = shown
    return out


def recorded(rows):
    """Seconds recorded on each day, read parts only."""
    total = {}
    for _, _, start, seconds, _ in rows:
        while start is not None and seconds:
            left = (datetime.combine(start.date(), time()) + timedelta(days=1) - start).total_seconds()
            day = f"{start:%Y-%m-%d}"
            total[day] = total.get(day, 0) + min(seconds, left)
            start, seconds = start + timedelta(seconds=left), max(0, seconds - left)
    return {day: round(s) for day, s in total.items()}


def transcripts():
    """Names of the transcripts of the current owner. By os.listdir: Path.glob is ten times slower on thousands of files."""
    try:
        return [name for name in os.listdir(rag.TRANSCRIPTS / rag.owner.get()) if name.endswith(".json")]
    except OSError:
        return []


def known_parts(problems):
    """The parts of the current owner, as cover() takes them, without those erased from the phone.
    problems: rag.scan_uploads()."""
    who = rag.owner.get()
    erased = {part_of(name.rpartition("/")[2].removesuffix(".json")) for name in rag.hidden()}
    with rag.db() as conn:
        # Not "name IN (SELECT ...)": past work_mem (about 2,000 parts) that list is read again for each file, 35 s
        # at 4,000. See test_scale.py.
        read = conn.execute(
            "SELECT name, started_at::timestamp, audio_seconds, file IS NOT NULL FROM files "
            "LEFT JOIN (SELECT DISTINCT file FROM segments WHERE owner = %(who)s) spoke ON file = name "
            "WHERE split_part(name, '/', 1) = %(who)s", {"who": who}).fetchall()
    rows = [(*part_of(name.rpartition("/")[2].removesuffix(".json")), start, seconds, "voice" if spoke else "quiet")
            for name, start, seconds, spoke in read if not start or start.year < 9999]
    # Transcribed, not indexed yet: neither in the database nor a problem.
    done = {f"{who}/{name}" for name in transcripts()} - {name for name, *_ in read}
    rows += [(*part_of(name.rpartition("/")[2].removesuffix(".json")), None, None, "waiting") for name in done]
    rows += [(p["recording"], int(n), None, None, status) for p in problems for n, status in p["problems"].items()]
    return [row for row in rows if row[:2] not in erased]


def days(_):
    """silent_days: recorded, but without a word, or not read yet. Apart from "days", where the first
    versions of the app would show them as "1 min"."""
    d = rag.days()
    rows = known_parts(d["upload_problems"])
    covers, seconds = cover(rows), recorded(rows)
    about = lambda day: {"recorded_seconds": seconds.get(day, 0), "cover": covers.get(day, [])}
    spoken = {x["day"] for x in d["days"]}
    return {"me": rag.owner.get(), "days": [x | about(x["day"]) for x in d["days"][::-1]],
            "silent_days": [{"day": day, "speech_seconds": 0} | about(day) for day in sorted(covers.keys() - spoken, reverse=True)],
            "upload_problems": d["upload_problems"]}


def not_written(rows, day):
    """{"unheard": [["10:44:12", 29], ...], "faint": [...]}: speech heard but not written on that day, and what may
    be speech too faint for the voice filter, from the transcripts. Those made before they were noted say nothing."""
    files = {part_of(name.removesuffix(".json")): rag.TRANSCRIPTS / rag.owner.get() / name for name in transcripts()}
    out = {"unheard": [], "faint": []}
    for recording, n, start, seconds, _ in rows:
        path = files.get((recording, n))
        if start is None or not path or not f"{start:%Y-%m-%d}" <= day <= f"{start + timedelta(seconds=seconds or 0):%Y-%m-%d}":
            continue
        try:
            transcript = json.loads(path.read_text())
        except (OSError, ValueError):  # gone, or cut
            continue
        for kind, found in out.items():
            try:
                for a, b in transcript.get(kind) or []:
                    at = start + timedelta(seconds=a)
                    if b - a >= UNHEARD_S and f"{at:%Y-%m-%d}" == day:
                        found.append([f"{at:%H:%M:%S}", round(b - a)])
            except (ValueError, TypeError, AttributeError, OverflowError):  # not as expected
                continue
    return {kind: sorted(found) for kind, found in out.items()}


def turns(rows):
    """Consecutive segments of one speaker make one turn, cut after about a minute: [time, speaker, text].
    rows: (time, speaker, text, voice). voice: what tells apart two people both shown as "unknown"."""
    seconds = lambda t: int(t[:2]) * 3600 + int(t[3:5]) * 60 + int(t[6:8])
    out, last = [], None
    for t, who, text, voice in rows:
        if out and last == voice and seconds(t) - seconds(out[-1][0]) < 60:
            out[-1][2] += " " + text.strip()
        else:
            out.append([t, who, text.strip()])
        last = voice
    return out


def corrections():
    """{heard: real name}, the names this person corrected on their dashboard, where dashboard.py publishes it."""
    who, inbox = rag.owner.get(), rag.TRANSCRIPTS.parent / "inbox"
    folder = inbox / who
    if not folder.is_dir():
        if who != rag.DEFAULT_OWNER:  # the top of the inbox is not theirs
            return {}
        folder = inbox
    try:
        names = json.loads((folder / "dashboard.json").read_text())["names"].items()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):  # none yet, or cut
        return {}
    return {heard: real for heard, real in names if isinstance(real, str) and heard.strip() and real.strip()}


def names_of(speakers):
    """{speaker: real name} for those whose name was corrected. A number is not a name: it changes every day."""
    real = {heard.lower(): name for heard, name in corrections().items()}
    return {who: real[who.lower()] for who in sorted({s for s in speakers if s}) if who.lower() in real
            and who != "unknown" and not re.match(voices.UNKNOWN, who)}


def day(request):
    wanted = request.path_params["date"]
    try:
        start, end = rag.parse_when(wanted), rag.parse_when(wanted, end=True)
    except Exception:  # ToolError: not a date
        return None
    with rag.db() as conn:
        rows = conn.execute(
            "SELECT to_char(start_at, 'HH24:MI:SS'), speaker, text, file FROM segments "
            "WHERE owner = %s AND start_at >= %s::timestamptz AND start_at < %s::timestamptz AND file <> ALL(%s::text[]) ORDER BY start_at, id",
            (rag.owner.get(), start, end, rag.hidden())).fetchall()
    name, parts = f"{start:%Y-%m-%d}", [p for p in known_parts(rag.scan_uploads(rag.owner.get()))
                                        if p[2] is None or abs(p[2] - start) < timedelta(days=3)]  # the others tell nothing of it
    labels, said = voices.labels_of([name])[name] if rows else {}, []
    for at, who, text, file in rows:
        shown = labels.get(file, {}).get(who, who)
        said.append((at, shown, text, (file, who) if who and shown == "unknown" else shown))
    return {"me": rag.owner.get(), "date": wanted[:10], "turns": turns(said), "names": names_of(who for _, who, *_ in said),
            "cover": cover(parts).get(name, []), "recorded_seconds": recorded(parts).get(name, 0)} | not_written(parts, name)


# --- The period named in a search: "le devis de la semaine dernière" ------------------------
# When in doubt, no period: a wrong filter hides the answer, a missing one only ranks it lower.
WEEKDAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre",
          "novembre", "decembre"]
SHORT_MONTHS = ["janv.", "févr.", "mars", "avril", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
NUMBERS = {w: n for n, w in enumerate(
    "un deux trois quatre cinq six sept huit neuf dix onze douze".split(), 1)} | {"une": 1, "quinze": 15}
# Generous bounds. An evening runs past midnight.
PARTS = {"matin": ("T00:00", "T13:00", "matin"), "midi": ("T12:00", "T19:00", "après-midi"), "soir": ("T17:00", "T04:00", "soir")}

_W, _M, _N = "|".join(WEEKDAYS), "|".join(MONTHS), "|".join(NUMBERS)
PERIOD = re.compile(rf"""
    (?P<since>\bdepuis[ ])? (?:\b(?:(?:au|en|le|a[ ]la|la)[ ])?(?:debut|milieu|fin)[ ](?=d[eu][ ]))?
    (?:\b(?:de|dans|pendant|durant|au[ ]cours[ ]de)[ ]|\bd')?
    (?: \b(?P<today>aujourd'?[ ]?hui)\b
      | (?: \b(?P<eve>avant[- ]hier|hier)\b | \b(?P<weekday>{_W})\b(?:[ ](?:dernier|passe)\b)?(?![ ](?:gras|saint|noir|en[ ]huit|de[ ]paques)\b) )
        (?:[ ](?:apres[- ])?(?P<part>matin|midi|soir)\b)? (?![ ]\d+\b(?![ ]?h))
      | \bcet?[ ](?:apres[- ])?(?P<now>matin|midi|soir)\b
      | \b(?P<this>cette[ ]semaine|ce[ ]mois(?:[- ]ci)?)\b(?![ ]d(?:e[ ]|'))
      | \b(?:la[ ])?(?P<lastweek>semaine[ ](?:derniere|passee))\b
      | \b(?:(?:le|du)[ ])?(?P<lastmonth>mois[ ](?:dernier|passe))\b
      | \b(?:il[ ])?y[ ]a[ ](?P<n>\d{{1,3}}|{_N})[ ](?P<unit>jours?|semaines?|mois)\b
        (?![ ](?:de|des|du|entre|par|pour|qui|a|avant|apres|ouvr\w+)\b|[ ]d')
      | (?: (?:\b(?:le|du)[ ])?(?:\b(?:{_W})[ ])?\b(?P<day>\d{{1,2}}|1er|premier)[ ]
          | \b(?:en[ ]|au[ ]|a[ ]la[ ])?(?P<third>debut|mi|fin)[- ]
          | \b(?:en[ ]|au[ ]mois[ ](?:de[ ]|d'))
          | (?<=depuis[ ]) )
        (?P<month>{_M})\b (?:[ ](?P<year>20\d\d)\b|[ ](?:dernier|passe)\b)? (?![ -]\d+\b(?![ ]?h))
    ) (?!-la\b)""", re.X)
# Just before the expression: it is a deadline, a bound, a habit or a comparison, not when it was said.
NOT_BEFORE = re.compile(r"(?:\b(?:jusqu'(?:a|au|en)|avant|apres|pour|d'ici|a|au|aux|a partir(?: d[eu])?|entre|sauf|des|vers|chaque)"
                        r"|\d[ ]?(?:-|,|et|ou))[ ](?:le[ ]|la[ ])?$")
# "rue du 8 mai", "place du 11 novembre": an address, not a day. "La semaine du 14 décembre": not one day.
PLACE = re.compile(r"\b(?:rue|avenue|av\.?|boulevard|bd|bld|place|square|quai|allees?|impasse|chemin|route|pont|"
                   r"esplanade|faubourg|rond[- ]point|cite|residence|station|metro|arret|ecole|college|lycee|stade|salle|semaine)[ ](?:du[ ])?$")
HABIT = re.compile(r"\b(?:les?|du|un|ce|par|tous les)[ ]$")
# "le plombier vient vendredi", "ce que je dois rendre cette semaine", "on mange toujours chez elle dimanche": something
# to come or a habit, said on another day. Not for "hier" or "lundi dernier", which can only be when it was said.
TO_DO = "faire|rendre|payer|envoyer|livrer|signer|appeler|rappeler|finir|terminer|preparer|acheter|donner|commander|remettre|" \
        "deposer|relancer|verifier|prendre|recuperer|regler|venir|aller|partir|passer|voir|emmener|chercher"
TO_COME = re.compile(rf"""\b(?: (?!(?:camera|opera|vera|samira|shakira|elvira|perez|environ)s?\b)
        (?:\w*(?:er|ir|ettr|aitr|endr|audr|oindr|eindr|ondr|ourr|verr|evr|ivr)|s?aur)(?:ai|as|a|ons|ez|ont|ais|ait|aient|ions|iez)
      | vien[ts]|viennent|venons|venez|revien[ts]|reviennent|par[ts]|partent|partons|partez|vais|vas|va|vont|allons|allez
      | doi[ts]|doivent|devons|devez|faut|peu[xt]|peuvent|pouvons|pouvez|reprend|reprends|reprennent|prends?|prennent|fais|faisons
      | arrivent|passent|commencent|ferment|rentrent|mangent|livrent
      | quand[ ](?:est|sont)(?!-)|a[ ]quelle[ ]heure[ ](?:est|sont)[ ](?:le|la|les|l'|mon|ma|mes|notre)
      | prevue?s?|censee?s?|a[ ]venir|qui[ ]vient|bientot|d'habitude|en[ ]general|toujours|souvent|regulierement
      | (?:ai|as|a|avons|avez|ont)(?:-t-(?:on|il|elle))?[ ](?:(?:une?|quoi)[ ])?(?:rendez-vous|rdv|reunion|cours|examen|match|controle)
      | {TO_DO} )\b""", re.X)
# The same letters without the accent as "arrivé", "passé": in the present only.
PRESENT = re.compile(r"\b(?:arrive|passe|commence|ferme|rentre|mange|livre|demarre|termine|demenage|joue|travaille)s?\b")
AUXILIARY = re.compile(r"\b(?:ai|as|a|avons|avez|ont|est|es|suis|sommes|etes|sont|ete|etait|etaient|avait|avaient)[ ](?:(?:bien|deja|pas|tout)[ ])?$"
                       r"|\b(?:le|un|du|de|ce|mon|livre)[ ]$")
# "peux-tu me dire ce que...": said to the app, tells nothing of the day.
POLITE = re.compile(r"^(?:est-ce que )?(?:tu peux|peux[- ]tu|tu pourrais|pourrais[- ]tu|fais[- ]moi)\b")
OTHER_TIME = re.compile(r"\bprochaine?s?\b|\bdemain\b|\bannees?\b|\ban (?:dernier|passe)\b|\"")
# "qu'est-ce qu'on a dit hier ?": nothing is left to search for.
EMPTY_WORDS = set("a ai as avons ont on j je tu il elle nous vous m me l le la les de du des d c ce s se est etait qu que quoi "
                  "qui dit dite dis dire parle parler raconte fait faire passe y en et ou quand comment tout".split())


def plain(text):
    """Without accents nor capitals, same length as the text (composed form)."""
    return "".join(unicodedata.normalize("NFD", c)[0].lower() for c in text).replace("’", "'")


def month_days(year, month):
    """First and last day of a month (month may be 0 or less: earlier years)."""
    first = date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)
    return first, (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def latest(today, year, start_end):
    """(first, last) = start_end(year), for the given year or the latest one that is not in the future."""
    for y in [int(year)] if year else range(today.year, today.year - 9, -1):
        try:
            first, last = start_end(y)
        except ValueError:  # 29 February
            continue
        if first <= today:
            return first, last
    return None


def named_days(m, today):
    """The first and last day of a PERIOD match, or None."""
    monday, one = today - timedelta(days=today.weekday()), timedelta(days=1)
    week = lambda ago: (monday - ago * 7 * one, monday - (ago * 7 - 6) * one)
    if m["today"] or m["now"]:
        return today, today
    if m["eve"]:
        return (today - (1 if m["eve"] == "hier" else 2) * one,) * 2
    if m["this"]:
        return week(0) if "semaine" in m["this"] else month_days(today.year, today.month)
    if m["lastweek"]:
        return week(1)
    if m["lastmonth"]:
        return month_days(today.year, today.month - 1)
    if m["n"]:
        n = NUMBERS.get(m["n"]) or int(m["n"])
        if m["unit"] == "mois":
            return month_days(today.year, today.month - n)
        if m["unit"].startswith("semaine"):
            return week(n)
        return week(n // 7) if n in (8, 15) else (today - n * one,) * 2  # "huit jours", "quinze jours": weeks
    if m["day"]:
        day = int(m["day"]) if m["day"].isdigit() else 1
        return latest(today, m["year"], lambda y: (date(y, MONTHS.index(m["month"]) + 1, day),) * 2)
    if m["month"]:
        def third(y):
            first, last = month_days(y, MONTHS.index(m["month"]) + 1)
            return {"debut": (first, first.replace(day=10)), "mi": (first.replace(day=10), first.replace(day=20)),
                    "fin": (first.replace(day=20), last)}.get(m["third"], (first, last))
        return latest(today, m["year"], third)
    return (today - ((today.weekday() - WEEKDAYS.index(m["weekday"]) - 1) % 7 + 1) * one,) * 2  # the last one passed


def period_label(first, last, today, part=None):
    name = lambda d, month=True: (f"{'1er' if d.day == 1 else d.day}" + (f" {SHORT_MONTHS[d.month - 1]}" if month else "")
                                  + (f" {d.year}" if month and (first.year, last.year) != (today.year, today.year) else ""))
    if first == last:
        return f"Le {name(first)}" + (f", {part}" if part else "")
    return f"Du {name(first, (first.year, first.month) != (last.year, last.month))} au {name(last)}"


def to_come(q, text):
    text = POLITE.sub(lambda m: " " * len(m[0]), text)  # same length as q
    return bool(TO_COME.search(text)) or any(
        "é" not in q[m.start():m.end()].lower() and not AUXILIARY.search(text[:m.start()]) for m in PRESENT.finditer(text))


def find_period(q, today):
    """"le devis de la semaine dernière" -> ("le devis", {"since", "until", "label"}), bounds as
    rag.search() takes them. (q, None) if no period is named, or if it is not clear which one."""
    q = unicodedata.normalize("NFC", " ".join(q.split()))
    text = plain(q)
    found = list(PERIOD.finditer(text))
    if len(found) != 1 or OTHER_TIME.search(text):
        return q, None
    m = found[0]
    before = text[:m.start()]
    if NOT_BEFORE.search(before) or m["weekday"] and HABIT.search(before) or m["day"] and PLACE.search(text[:m.start("day")]):
        return q, None
    past = m["since"] or m["eve"] or m["lastweek"] or m["lastmonth"] or m["n"] or re.search(r"(?:dernier|passe)$", m[0])
    if not past and to_come(q, text):
        return q, None
    if (m["lastmonth"] or "").endswith("passe") and "é" not in q[m.start():m.end()].lower():  # "le mois passe vite"
        return q, None
    days = named_days(m, today)
    if not days:
        return q, None
    (first, last), part = days, m["now"] or m["part"]
    if m["since"]:
        last, part = today, None
    start, end, name = PARTS.get(part, ("", "", None))
    period = {"since": f"{first}{start}", "until": f"{last + timedelta(days=part == 'soir')}{end}",
              "label": period_label(first, last, today, name)}
    rest = " ".join(f"{q[:m.start()]} {q[m.end():]}".split()).strip(" ,;:.")
    words = {w for w in re.findall(r"\w+", plain(rest)) if not re.fullmatch(r"\d{1,2}(h\d{0,2})?|h|heures?", w)}
    return ("" if words <= EMPTY_WORDS else rest), period


# --- Search ------------------------------------------------------------------------------

MOMENTS = 12           # shown on the phone
MOMENT_GAP_S = 5 * 60


def group_moments(passages, gap_s=MOMENT_GAP_S):
    """Passages of one file less than gap_s apart make one moment, best score first. Its passages are in
    the order they were said."""
    when = datetime.fromisoformat
    moments = []
    for p in sorted(passages, key=lambda p: (p["file"], p["start"])):
        m = moments[-1] if moments else None
        if not m or m["file"] != p["file"] or (when(p["start"]) - when(m["end"])).total_seconds() >= gap_s:
            m = {"file": p["file"], "start": p["start"], "end": p["end"], "speakers": [], "score": p["score"], "passages": []}
            moments.append(m)
        m["end"] = max(m["end"], p["end"])
        m["score"] = max(m["score"], p["score"])
        m["speakers"] = sorted({*m["speakers"], *p["speakers"]})
        m["passages"].append({k: p[k] for k in ("start", "text", "score")})
    return sorted(moments, key=lambda m: (-m["score"], m["start"]))


def of_the_day(passages):
    """The passages with the voices numbered as in the text of their day."""
    labels = voices.labels_of({p["start"][:10] for p in passages})
    # Not heard that day (a passage that goes past midnight): its raw number could be the one of someone else.
    number = lambda mine, who: mine.get(who, "unknown" if re.match(voices.UNKNOWN, who) else who)
    out = []
    for p in passages:
        mine = labels[p["start"][:10]].get(p["file"], {})
        text = re.sub(r"^(SPEAKER_[0-9]+)(?= : )", lambda m: number(mine, m[1]), p["text"], flags=re.M)
        out.append(p | {"text": text, "speakers": sorted({number(mine, s) for s in p["speakers"]} - {"unknown"})})
    return out


def heard_as(q):
    """The names heard by mistake for a real name of the question, whole words, whatever the accents and capitals."""
    text = plain(unicodedata.normalize("NFC", q))
    return [heard for heard, real in corrections().items()
            if re.search(rf"(?<!\w){re.escape(plain(unicodedata.normalize('NFC', real.strip())))}(?!\w)", text)]


def today():
    return datetime.now(ZoneInfo("Europe/Paris")).date()


def search(request):
    """period=on: the period named in the question filters the answer. The app asks for it; its first
    versions read only me and passages and could not remove the filter: without it, none. searched: the
    words really looked for, empty when the question is only a period: the app then lists its days.
    also: names heard by mistake for one of the question, looked for too. names: as in day()."""
    q = request.query_params.get("q", "").strip()
    if not 2 <= len(q) <= 200:
        return None
    searched, period = find_period(q, today()) if request.query_params.get("period") == "on" else (q, None)
    bounds = {"since": period["since"], "until": period["until"]} if period else {}
    also = heard_as(searched)
    words = " ".join(re.findall(r"\w+", " ".join(also)))  # no quote nor minus sign: they mean something in a query
    passages = of_the_day(rag.find(searched, limit=30, also=words, **bounds)["passages"]) if searched else []
    return {"me": rag.owner.get(), "passages": passages, "moments": group_moments(passages)[:MOMENTS],
            "period": period, "searched": searched, "also": also, "names": names_of(s for p in passages for s in p["speakers"])}


app = Starlette(routes=[
    Route("/days", endpoint(days)), Route("/day/{date}", endpoint(day)), Route("/search", endpoint(search))])
