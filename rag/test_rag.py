"""Checks the grouping into passages, the fusion of scores, the periods named in a search, the moments:
docker compose -f infra/compose/compose.yml run --rm --no-deps rag python test_rag.py"""
from datetime import datetime

from rag import WORDS_WEIGHT, ToolError, build_passages, fuse, parse_when, upload_gaps

T0 = datetime(2026, 12, 7, 21, 20, 44)


def seg(start, end, speaker, text):
    return {"start": start, "end": end, "speaker": speaker, "text": text}


# Windows of at most 60 s, cut between two segments, timestamped in real time.
segs = [seg(0, 20, "alice", "one"), seg(20, 40, "alice", "two"), seg(40, 58, None, "three"),
        seg(58, 70, "SPEAKER_01", "four"), seg(70, 200, "alice", "very long"), seg(200, 205, "alice", "end")]
p = build_passages(segs, T0)
assert [(x["start_at"].strftime("%H:%M:%S"), x["end_at"].strftime("%H:%M:%S")) for x in p] == [
    ("21:20:44", "21:21:42"), ("21:21:42", "21:21:54"), ("21:21:54", "21:24:04"), ("21:24:04", "21:24:09")], p
# Text: dated header, merged speech turns, unknown speaker named but not listed.
assert p[0]["text"] == "2026-12-07 21:20\nalice : one two\nunknown : three", p[0]["text"]
assert p[0]["speakers"] == ["alice"] and p[1]["speakers"] == ["SPEAKER_01"]
assert build_passages([], T0) == []

# Fusion: words settle what is close in meaning, never what is far; equal scores in a stable order.
assert [i for i, _ in fuse([(1, 0.50, 0.0), (2, 0.48, 0.3), (3, 0.40, 0.6)])] == [2, 1, 3]
assert abs(dict(fuse([(1, 0.5, 0.3), (2, 0.4, 0.6)]))[1] - (0.5 + WORDS_WEIGHT / 2)) < 1e-12
assert fuse([(7, 0.5, 0.0), (3, 0.5, 0.0), (5, 0.6, 0.0)]) == [(5, 0.6), (3, 0.5), (7, 0.5)]  # no word in common
assert fuse([]) == []

# Date bounds: a bare date as the end covers the whole day.
assert parse_when("2026-12-07") == datetime(2026, 12, 7)
assert parse_when("2026-12-07", end=True) == datetime(2026, 12, 8)
assert parse_when("2026-12-07T09:30", end=True) == datetime(2026, 12, 7, 9, 30)
assert parse_when(None) is None
try:
    parse_when("yesterday")
    raise AssertionError("an invalid date must be rejected")
except ToolError as e:
    assert "yesterday" in str(e)

# Upload gaps: "03" = part 3, a hole in the numbering is missing, transcribed wins over an
# old failed copy, unsplit recordings and fully transcribed ones are not reported.
R = "2026-12-11_08-11-04"
files = [(f"{R} 2", "failed"), (f"{R} 1", "empty"), (f"{R} 5", "waiting"),
         (f"{R} 2", "transcribed"), (f"{R} 03", "transcribed"), ("2026-12-10_08-19-33", "transcribed"),
         ("2026-12-10_08-21-58 1", "transcribed"), ("2026-12-10_08-21-58 10.m4a.error", "failed")]
assert upload_gaps(files) == [{"recording": R, "last_part_seen": 5,
                               "problems": {"1": "empty", "4": "missing", "5": "waiting"}}], upload_gaps(files)
assert upload_gaps([]) == []

print("ok")

# Tokens: each one opens its owner's data only
from rag import who_holds
known = {b"a" * 32: "ilan", b"b" * 32: "bob"}
assert who_holds(b"Bearer " + b"b" * 32, known) == "bob"
assert who_holds(b"Bearer " + b"a" * 32, known) == "ilan"
assert who_holds(b"Bearer " + b"c" * 32, known) is None
assert who_holds(b"", known) is None and who_holds(b"Bearer ", {}) is None
print("ok tokens")

# Phone app: turns of one speaker, cut after a minute; who the login stands for
from app_api import owner_of, turns
rows = [("09:00:00", "ilan", "a "), ("09:00:20", "ilan", "b"), ("09:00:30", None, "c"), ("09:00:40", "ilan", "d"), ("09:03:00", "ilan", "e")]
assert turns(rows) == [["09:00:00", "ilan", "a b"], ["09:00:30", None, "c"], ["09:00:40", "ilan", "d"], ["09:03:00", "ilan", "e"]]
assert owner_of("bob") == "bob" and owner_of("bigbro") != "bigbro"
print("ok app")

# The period named in a search. A Friday; then the change of year, the end of a month, a leap year.
from datetime import date
from app_api import find_period, group_moments
FRIDAY = date(2026, 12, 25)
for q, rest, since, until in [
    ("le devis aujourd'hui", "le devis", "2026-12-25", "2026-12-25"),
    ("le devis aujourd’hui", "le devis", "2026-12-25", "2026-12-25"),
    ("devis hier", "devis", "2026-12-24", "2026-12-24"),
    ("Qu'a dit Marc hier ?", "Qu'a dit Marc ?", "2026-12-24", "2026-12-24"),
    ("la réunion d'hier", "la réunion", "2026-12-24", "2026-12-24"),
    ("avant-hier, le chantier", "le chantier", "2026-12-23", "2026-12-23"),
    ("chantier avant hier", "chantier", "2026-12-23", "2026-12-23"),
    ("chantier ce matin", "chantier", "2026-12-25T00:00", "2026-12-25T13:00"),
    ("chantier cet après-midi", "chantier", "2026-12-25T12:00", "2026-12-25T19:00"),
    ("chantier ce soir", "chantier", "2026-12-25T17:00", "2026-12-26T04:00"),
    ("chantier hier matin", "chantier", "2026-12-24T00:00", "2026-12-24T13:00"),
    ("chantier hier apres midi", "chantier", "2026-12-24T12:00", "2026-12-24T19:00"),
    ("chantier hier soir", "chantier", "2026-12-24T17:00", "2026-12-25T04:00"),
    ("la réunion de lundi", "la réunion", "2026-12-21", "2026-12-21"),
    ("la réunion vendredi", "la réunion", "2026-12-18", "2026-12-18"),  # not today: the last one passed
    ("devis lundi dernier", "devis", "2026-12-21", "2026-12-21"),
    ("devis Mardi matin", "devis", "2026-12-22T00:00", "2026-12-22T13:00"),
    ("devis lundi à 14h", "devis à 14h", "2026-12-21", "2026-12-21"),
    ("devis cette semaine", "devis", "2026-12-21", "2026-12-27"),
    ("le devis de la semaine dernière", "le devis", "2026-12-14", "2026-12-20"),
    ("LA SEMAINE DERNIERE le devis", "le devis", "2026-12-14", "2026-12-20"),
    ("la semaine passée", "", "2026-12-14", "2026-12-20"),
    ("devis ce mois-ci", "devis", "2026-12-01", "2026-12-31"),
    ("les appels du mois dernier", "les appels", "2026-11-01", "2026-11-30"),
    ("les appels du mois passé", "les appels", "2026-11-01", "2026-11-30"),
    ("devis il y a 3 jours", "devis", "2026-12-22", "2026-12-22"),
    ("il y a deux semaines, le devis", "le devis", "2026-12-07", "2026-12-13"),
    ("devis il y a quinze jours", "devis", "2026-12-07", "2026-12-13"),
    ("devis y a douze mois", "devis", "2025-12-01", "2025-12-31"),
    ("Horizon le 17 octobre", "Horizon", "2026-10-17", "2026-10-17"),
    ("réunion du samedi 17 octobre 2026", "réunion", "2026-10-17", "2026-10-17"),
    ("réunion à l'école le 17 octobre", "réunion à l'école", "2026-10-17", "2026-10-17"),
    ("travaux dans la rue le 8 mai", "travaux dans la rue", "2026-05-08", "2026-05-08"),
    ("le cours du 17 octobre", "le cours", "2026-10-17", "2026-10-17"),
    ("devis le 17 octobre 14h", "devis 14h", "2026-10-17", "2026-10-17"),
    ("devis le 1er décembre", "devis", "2026-12-01", "2026-12-01"),
    ("devis le 31 décembre", "devis", "2025-12-31", "2025-12-31"),  # the latest one not in the future
    ("devis en octobre", "devis", "2026-10-01", "2026-10-31"),
    ("devis en fevrier 2024", "devis", "2024-02-01", "2024-02-29"),
    ("devis en août dernier", "devis", "2026-08-01", "2026-08-31"),
    ("devis début octobre", "devis", "2026-10-01", "2026-10-10"),
    ("devis mi-octobre", "devis", "2026-10-10", "2026-10-20"),
    ("devis à la fin octobre", "devis", "2026-10-20", "2026-10-31"),
    ("devis fin décembre", "devis", "2026-12-20", "2026-12-31"),
    ("devis depuis lundi", "devis", "2026-12-21", "2026-12-25"),
    ("devis depuis octobre", "devis", "2026-10-01", "2026-12-25"),
    ("devis à la fin du mois dernier", "devis", "2026-11-01", "2026-11-30"),
    ("hier à 15h", "", "2026-12-24", "2026-12-24"),
    ("qu'est-ce qu'on a dit hier ?", "", "2026-12-24", "2026-12-24"),
]:
    got, period = find_period(q, FRIDAY)
    assert period and (got, period["since"], period["until"]) == (rest, since, until), (q, got, period)
    parse_when(period["since"]), parse_when(period["until"], end=True)

for q in ["la planète mars", "qui passe le mardi", "tous les mardis", "le ménage du mardi soir", "un lundi sur deux",
          "du lundi au vendredi", "dernier devis", "la dernière semaine de travaux", "mais pas en mais", "il y a trois devis",
          "il y a trois jours de retard", "il y a deux semaines d'attente", "à rendre pour lundi", "avant le 17 octobre",
          "d'ici la fin octobre", "à partir de lundi", "du 10 au 17 octobre", "lundi prochain", "le 31 février",
          "hier ou lundi", "le mois passe vite", "lundi 14", "mardi gras", "en octobre de l'année dernière", "cette semaine-là", "avant la semaine dernière",
          "par rapport à la semaine dernière", "le budget pour octobre", 'le film "hier soir"', "les factures d'octobre",
          "le soir après le travail", "un matin", "il y a 9999 mois", "il y a une semaine de congé",
          "la chaudière rue du 8 mai", "place du 11 novembre", "station 4 septembre", "av. du 8 mai", "avenue du 8 mai 1945",
          "rue du 8-mai-1945", "place du 1er mai", "dans la semaine du 14 décembre", "Marc arrive demain ou vendredi",
          "il y a deux jours par semaine", "mardi en huit", "dimanche de Pâques",
          "8 mai 1945", "mardi 8 mai 1945", "8 mai 45", "en octobre 1998", "fin mai 1945"]:
    assert find_period(q, FRIDAY) == (q, None), (q, find_period(q, FRIDAY))

for q, today, since, until, label in [
    ("la semaine dernière", FRIDAY, "2026-12-14", "2026-12-20", "Du 14 au 20 déc."),
    ("la semaine dernière", date(2027, 1, 5), "2026-12-28", "2027-01-03", "Du 28 déc. 2026 au 3 janv. 2027"),
    ("hier", date(2027, 1, 1), "2026-12-31", "2026-12-31", "Le 31 déc. 2026"),
    ("le mois dernier", date(2027, 1, 31), "2026-12-01", "2026-12-31", "Du 1er au 31 déc. 2026"),
    ("le mois dernier", date(2026, 3, 31), "2026-02-01", "2026-02-28", "Du 1er au 28 févr."),
    ("hier soir", date(2026, 12, 1), "2026-11-30T17:00", "2026-12-01T04:00", "Le 30 nov., soir"),
    ("cette semaine", date(2026, 12, 6), "2026-11-30", "2026-12-06", "Du 30 nov. au 6 déc."),  # a Sunday
    ("le 29 février", FRIDAY, "2024-02-29", "2024-02-29", "Le 29 févr. 2024"),
    ("il y a 2 mois", date(2027, 1, 15), "2026-11-01", "2026-11-30", "Du 1er au 30 nov. 2026"),
]:
    assert find_period(q, today) == ("", {"since": since, "until": until, "label": label}), (q, find_period(q, today))
print("ok periods")

# Moments: passages of one file less than 5 minutes apart, in the order they were said; best moment first
pas = lambda file, start, end, score, *who: {"file": file, "start": f"2026-12-07 {start}", "end": f"2026-12-07 {end}",
                                             "speakers": list(who), "text": start, "score": score}
found = [pas("a", "09:10:00", "09:11:00", 0.7, "bob"), pas("b", "09:12:00", "09:13:00", 0.6),
         pas("a", "09:05:00", "09:06:00", 0.5, "alice", "bob"), pas("a", "09:16:00", "09:17:00", 0.65)]
m = group_moments(found)
assert [(x["file"], x["start"][11:], x["end"][11:], x["score"], x["speakers"]) for x in m] == [
    ("a", "09:05:00", "09:11:00", 0.7, ["alice", "bob"]), ("a", "09:16:00", "09:17:00", 0.65, []), ("b", "09:12:00", "09:13:00", 0.6, [])], m
assert m[0]["passages"] == [{"start": "2026-12-07 09:05:00", "text": "09:05:00", "score": 0.5},
                            {"start": "2026-12-07 09:10:00", "text": "09:10:00", "score": 0.7}]
assert group_moments([]) == []
print("ok moments")
