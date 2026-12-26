"""What the phone app reads: days, the text of a day, search. Plain HTTP + JSON on a port that is not
published: only Apache (webdav/httpd.conf) reaches it, after checking the login, and says who it is in
X-BigBro-User. Each user only gets their own transcripts."""
import re
import unicodedata
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

import rag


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
        result = await run_in_threadpool(run)
        if result is None:
            return JSONResponse({"error": "bad request"}, 400)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    return handle


def days(_):
    d = rag.days()
    return {"me": rag.owner.get(), "days": d["days"][::-1], "upload_problems": d["upload_problems"]}


def turns(rows):
    """Consecutive segments of one speaker make one turn, cut after about a minute: [time, speaker, text]."""
    seconds = lambda t: int(t[:2]) * 3600 + int(t[3:5]) * 60 + int(t[6:8])
    out = []
    for t, who, text in rows:
        if out and out[-1][1] == who and seconds(t) - seconds(out[-1][0]) < 60:
            out[-1][2] += " " + text.strip()
        else:
            out.append([t, who, text.strip()])
    return out


def day(request):
    wanted = request.path_params["date"]
    try:
        start, end = rag.parse_when(wanted), rag.parse_when(wanted, end=True)
    except Exception:  # ToolError: not a date
        return None
    with rag.db() as conn:
        rows = conn.execute(
            "SELECT to_char(start_at, 'HH24:MI:SS'), speaker, text FROM segments "
            "WHERE owner = %s AND start_at >= %s::timestamptz AND start_at < %s::timestamptz ORDER BY start_at, id",
            (rag.owner.get(), start, end)).fetchall()
    return {"me": rag.owner.get(), "date": wanted[:10], "turns": turns(rows)}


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


def today():
    return datetime.now(ZoneInfo("Europe/Paris")).date()


def search(request):
    """period=on: the period named in the question filters the answer. The app asks for it; its first
    versions read only me and passages and could not remove the filter: without it, none. searched: the
    words really looked for, empty when the question is only a period: the app then lists its days."""
    q = request.query_params.get("q", "").strip()
    if not 2 <= len(q) <= 200:
        return None
    searched, period = find_period(q, today()) if request.query_params.get("period") == "on" else (q, None)
    bounds = {"since": period["since"], "until": period["until"]} if period else {}
    passages = rag.search(searched, limit=30, **bounds)["passages"] if searched else []
    return {"me": rag.owner.get(), "passages": passages, "moments": group_moments(passages)[:MOMENTS],
            "period": period, "searched": searched}


app = Starlette(routes=[
    Route("/days", endpoint(days)), Route("/day/{date}", endpoint(day)), Route("/search", endpoint(search))])
