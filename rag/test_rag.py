"""Checks the grouping into passages, the fusion of scores, the periods named in a search, the moments:
docker compose -f infra/compose/compose.yml run --rm --no-deps rag python test_rag.py"""
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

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
rows = [(t, who, text, who) for t, who, text in [
    ("09:00:00", "ilan", "a "), ("09:00:20", "ilan", "b"), ("09:00:30", None, "c"), ("09:00:40", "ilan", "d"), ("09:03:00", "ilan", "e")]]
assert turns(rows) == [["09:00:00", "ilan", "a b"], ["09:00:30", None, "c"], ["09:00:40", "ilan", "d"], ["09:03:00", "ilan", "e"]]
two = [("09:00:00", "unknown", "a", ("f", "SPEAKER_00")), ("09:00:05", "unknown", "b", ("f", "SPEAKER_01")), ("09:00:09", "unknown", "c", ("f", "SPEAKER_01"))]
assert turns(two) == [["09:00:00", "unknown", "a"], ["09:00:05", "unknown", "b c"]]  # two people without a number: two turns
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

# To come, a habit or a deadline: said on another day, no filter.
for q in ["le plombier vient vendredi", "quand Paul arrive lundi", "le chauffagiste passe mardi matin", "qui viendra samedi",
          "Marc doit rendre le dossier vendredi", "il faut rappeler la banque lundi", "on part mercredi", "je vais chez le dentiste jeudi",
          "ce qu'il y aura à la réunion de lundi", "le train partira dimanche soir", "la livraison est prévue mardi",
          "à quelle heure est la réunion vendredi", "quand est l'entretien lundi", "j'ai rendez-vous mercredi", "on a une réunion jeudi",
          "que dois-je faire aujourd'hui", "le technicien passe ce soir", "ce qu'on pourrait faire cette semaine",
          "on mange toujours chez mamie dimanche", "d'habitude elle appelle lundi", "le devis à envoyer mardi", "la facture à payer ce mois-ci",
          "qui vient le 3 janvier", "on partira en août", "Léa reprend l'école lundi", "les travaux commencent lundi",
          "Marc a dit qu'il passe vendredi", "tu devrais appeler Odile jeudi", "vendredi à venir, le dîner"]:
    assert find_period(q, FRIDAY) == (q, None), (q, find_period(q, FRIDAY))
# Said in the past, or nothing that tells: the filter stays. "hier" and "dernier" are when it was said, whatever was said.
for q, since in [
    ("ce que Marc a dit lundi", "2026-12-21"), ("ce qui s'est passé mardi", "2026-12-22"), ("ce qui s'est passe mardi", "2026-12-22"),
    ("Paul est arrivé lundi", "2026-12-21"), ("le colis arrivé mercredi", "2026-12-23"), ("la commande passée lundi", "2026-12-21"),
    ("qui était à la réunion mardi", "2026-12-22"), ("ce qu'on a dit à la réunion lundi", "2026-12-21"), ("j'ai parlé à Samira lundi", "2026-12-21"),
    ("la caméra du garage mardi", "2026-12-22"), ("le vrai prix donné lundi", "2026-12-21"), ("le livre dont on a parlé dimanche", "2026-12-20"),
    ("ce que je dois faire d'après la réunion d'hier", "2026-12-24"), ("hier Marc a dit qu'il viendra", "2026-12-24"),
    ("le plombier vient, dit lundi dernier", "2026-12-21"), ("qui doit payer, la semaine dernière", "2026-12-14"),
    ("ce qu'il faut acheter, il y a 3 jours", "2026-12-22"), ("Marc a appelé le 17 octobre", "2026-10-17"),
    ("peux-tu me dire ce que Paul a dit lundi", "2026-12-21"), ("fais-moi un résumé de lundi", "2026-12-21"), ("le mot de passe donné lundi", "2026-12-21"),
    ("où on en était ce matin", "2026-12-25T00:00"), ("on a signé en octobre", "2026-10-01")]:
    got = find_period(q, FRIDAY)[1]
    assert got and got["since"] == since, (q, got)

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

# One computation at a time, questions first. Without the model: encode() is replaced.
import threading
import time
import rag
from app_api import endpoint, search
order, running, together = [], [], []


def slow(texts):
    running.append(1)
    together.append(len(running))
    time.sleep(0.05)
    order.append(texts[0])
    running.pop()
    if texts[0] == "broken":
        raise ValueError("broken")
    return [[1.0]] * len(texts)


def start(*texts, question=True):
    threads = [threading.Thread(target=lambda t=t: rag.embed([t], question=question), daemon=True) for t in texts]
    for t in threads:
        t.start()
    return threads


def finish(threads):
    for t in threads:
        t.join(5)
    assert not any(t.is_alive() for t in threads), "stuck"


real_encode, rag.encode = rag.encode, slow
indexing = threading.Thread(target=lambda: [rag.embed([f"passage {i}"], question=False) for i in range(8)], daemon=True)
indexing.start()
time.sleep(0.12)  # in the third passage
finish(start("q1", "q2"))
finish([indexing])
assert {order.index("q1"), order.index("q2")} == {3, 4}, order  # right after the passage under way, both
assert len(order) == 10 and max(together) == 1, (order, together)
for question in (True, False):  # an error frees the model
    try:
        rag.embed(["broken"], question=question)
        raise AssertionError("the error must reach the caller")
    except ValueError:
        pass
    finish(start("after"))
# The first load can last (download): a question gives up, then things go on.
gate = threading.Event()
rag.encode, rag.WAIT_S = lambda texts: gate.wait(5) and [[1.0]], 0.1
loading = start("load", question=False)
time.sleep(0.05)
try:
    rag.embed(["too early"])
    raise AssertionError("a question must not wait for ever")
except ToolError as e:
    assert "loading" in str(e)
import asyncio
from starlette.requests import Request
asked = Request({"type": "http", "headers": [(b"x-bigbro-user", b"bob")], "query_string": b"q=chaudiere"})
assert asyncio.run(endpoint(search)(asked)).status_code == 503  # the phone is told, in time
gate.set()
finish(loading)
finish(start("indexer", question=False))  # the question that gave up no longer holds it back
rag.encode, rag.WAIT_S = real_encode, 25
with tempfile.TemporaryDirectory() as t:
    cpu = Path(t) / "cpuinfo"
    for flags, expected in [("flags : avx2 avx512_bf16 avx512f", True), ("flags : avx2 avx512f", False), ("Features : asimd bf16", False)]:
        cpu.write_text(flags)
        assert rag.has_bf16(cpu) is expected
    assert rag.has_bf16(Path(t) / "none") is False
print("ok queue")

# What a day holds. A morning of 16 parts (the 10th never came, the 6th and 7th are quiet, a late upload dates
# the parts from the 4th on 4 minutes late), a short memo, an afternoon whose last part waits.
import json
import app_api
from app_api import cover
at = lambda t, day="2026-12-22": datetime.fromisoformat(f"{day}T{t}")
A, B, C = "2026-12-22_08-02-00", "2026-12-22_12-41-00", "2026-12-22_13-55-00"
late = lambda i: timedelta(seconds=900 * i + (240 if i >= 3 else 0))
rows = [(A, i + 1, at("08:02") + late(i), 900, "quiet" if i in (5, 6) else "voice") for i in range(16) if i != 9]
rows += [(B, 1, at("12:41"), 900, "voice")]
rows += [(C, i + 1, at("13:55") + timedelta(seconds=900 * i), 900.6, "voice") for i in range(14)]
rows += [(A, 10, None, None, "missing"), (C, 15, None, None, "waiting")]
assert cover(rows) == {"2026-12-22": [
    ["08:02", "09:21", "voice"], ["09:21", "09:51", "quiet"], ["09:51", "10:21", "voice"], ["10:21", "10:36", "missing"],
    ["10:36", "12:06", "voice"], ["12:06", "12:41", "off"], ["12:41", "12:56", "voice"], ["12:56", "13:55", "off"],
    ["13:55", "17:25", "voice"], ["17:25", "17:40", "waiting"]]}, cover(rows)
one = lambda *rows: cover(rows).get("2026-12-22")
# Midnight: cut, "24:00" as an end, no "off" for the night.
night = [(A, 1, at("23:50"), 900, "voice"), ("x", 1, at("08:00", "2026-12-23"), 60, "quiet")]
assert cover(night) == {"2026-12-22": [["23:50", "24:00", "voice"]],
                        "2026-12-23": [["00:00", "00:05", "voice"], ["00:05", "08:00", "off"], ["08:00", "08:01", "quiet"]]}
assert app_api.recorded(night) == {"2026-12-22": 600, "2026-12-23": 360}
# Under 10 minutes between two parts that follow each other, nothing; between two recordings, from 5 minutes.
assert one((A, 1, at("08:00"), 900, "voice"), (A, 2, at("08:24"), 900, "voice")) == [["08:00", "08:39", "voice"]]
assert one((A, 1, at("08:00"), 900, "voice"), (A, 2, at("08:25"), 900, "voice"))[1] == ["08:15", "08:25", "off"]
assert one((A, 1, at("08:00"), 900, "voice"), (B, 1, at("08:19"), 900, "voice")) == [["08:00", "08:34", "voice"]]
assert one((A, 1, at("08:00"), 900, "voice"), (B, 1, at("08:20"), 900, "voice"))[1] == ["08:15", "08:20", "off"]
# A part never vanishes: after a pause that dates the previous one an hour late, or when it lasts 20 seconds.
assert one((A, 1, at("08:02"), 900, "voice"), (A, 2, at("09:20"), 900, "voice"), (A, 3, None, None, "failed"))[-1] == ["09:35", "09:50", "failed"]
assert one((A, 1, at("08:02:10"), 20, "voice"), (B, 1, at("09:00"), 60, "quiet"))[0] == ["08:02", "08:03", "voice"]
# Overlap (two phones): in order, never on top of each other. Undated names are left out.
got = one((A, 1, at("08:00"), 1800, "voice"), (B, 1, at("08:10"), 300, "quiet"), (C, 1, at("08:20"), 900, "quiet"), ("memo", 2, None, None, "waiting"))
assert got == [["08:00", "08:30", "voice"], ["08:30", "08:35", "quiet"]], got
assert cover([("9999-12-31_10-00-00", 1, None, None, "waiting")]) == {}  # a phone clock gone mad
assert cover([]) == {} and cover([("memo", 1, None, None, "waiting"), (A, 1, at("08:00"), None, "quiet")]) == {}


# One voice, one number through a day.
from voices import day_labels
E1, E2, E3 = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.8, 0.6, 0.0]  # E3: 0.8 with E1, 0.6 with E2
voice = lambda file, label, first, seconds=20, e=None: (file, label, first, seconds, e)
label_of = lambda *found: {(file, label): n for file, labels in day_labels(found).items() for label, n in labels.items()}
got = label_of(voice("a", "SPEAKER_01", 1, e=E1), voice("a", "SPEAKER_00", 2, e=E2), voice("b", "SPEAKER_00", 900, e=E1), voice("b", "SPEAKER_01", 901, e=E2))
assert got == {("a", "SPEAKER_01"): "SPEAKER_00", ("a", "SPEAKER_00"): "SPEAKER_01", ("b", "SPEAKER_00"): "SPEAKER_00", ("b", "SPEAKER_01"): "SPEAKER_01"}, got
# Two voices of one part, alike: never together, not even through one of another part. In doubt, a new number.
got = label_of(voice("a", "x", 1, e=E1), voice("a", "y", 2, e=E1), voice("b", "x", 3, e=E1), voice("c", "x", 4, e=E1), voice("c", "y", 5, e=E1))
assert got["a", "x"] != got["a", "y"] and got["c", "x"] != got["c", "y"] and got["b", "x"] not in (got["a", "x"], got["a", "y"]), got
got = label_of(voice("a", "x", 1, e=E1), voice("b", "x", 2, e=E1), voice("b", "y", 3, e=[0.99, 0.14, 0]))
assert len(set(got.values())) == 3  # which of the two is it?
# The threshold, the margin over the second candidate, the mean weighted by the seconds.
assert len(set(label_of(voice("a", "x", 1, e=E1), voice("b", "x", 2, e=E3)).values())) == 1
assert len(set(label_of(voice("a", "x", 1, e=E1), voice("b", "x", 2, e=[0.74, 0.6726, 0])).values())) == 2
assert len(set(label_of(voice("a", "x", 1, e=E1), voice("a", "y", 2, e=[0.6, 0.8, 0]), voice("b", "x", 3, e=[0.9, 0.436, 0])).values())) == 3
far = [0.8, 0, 0.6]
assert len(set(label_of(voice("a", "x", 1, 300, E1), voice("b", "x", 2, 10, E3), voice("c", "x", 3, 20, far)).values())) == 1
assert len(set(label_of(voice("a", "x", 1, 10, E1), voice("b", "x", 2, 300, E3), voice("c", "x", 3, 20, far)).values())) == 2
# Too short: no number, and it links nothing. Without an embedding, or a broken one: its own number.
got = label_of(voice("a", "x", 1, 9.9, E1), voice("b", "x", 2, 10, E1), voice("c", "x", 3, 3, E1))
assert got == {("a", "x"): "unknown", ("b", "x"): "SPEAKER_00", ("c", "x"): "unknown"}, got
for broken in (None, [], [float("nan")] * 3, [0, 0, 0], ["a", 1, 2], "?", [1.0, 0.0], [float("inf"), 0, 0], [[1], [2], [3]]):
    assert len(set(label_of(voice("a", "x", 1, e=E1), voice("b", "x", 2, e=broken), voice("c", "x", 3, e=broken)).values())) >= 2, broken
assert len(set(label_of(*(voice(f, "x", n, e=None) for n, f in enumerate("abc"))).values())) == 3
many = label_of(*(voice(f"{n:03}", "x", n) for n in range(120)))
assert many["099", "x"] == "SPEAKER_99" and many["119", "x"] == "SPEAKER_119" and len(set(many.values())) == 120
assert day_labels([]) == {}
print("ok voices of a day")


# The answers of /days and /day, on files, with a database that only holds what they ask.
class FakeDb:
    files, spoken, days = [], set(), []  # (name, start, seconds), names, the rows of rag.days()
    segments = []  # (file, start, speaker, text), 20 s each

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, params):
        if "unnest" in sql:  # voices.labels_of
            rows = [(day, name, 0) for day in params["days"] for name, start, seconds in self.files if name.split("/")[0] == params["who"]
                    and f"{start:%Y-%m-%d}" <= day <= f"{start + timedelta(seconds=seconds):%Y-%m-%d}"]
        elif "GROUP BY 1, 2" in sql:
            found = {}
            for file, start, who, _ in self.segments:
                if file.startswith(params["who"] + "/") and params["from"] == f"{start:%Y-%m-%d}" and re.match(params["unknown"], who or ""):
                    found.setdefault((file, who), []).append(start)
            rows = [(*k, min(v), 20.0 * len(v)) for k, v in found.items()]
        elif "speaker, text, file" in sql:
            rows = [(f"{start:%H:%M:%S}", who, text, file) for file, start, who, text in sorted(self.segments, key=lambda s: s[1])
                    if file.startswith(params[0] + "/") and params[1] <= start < params[2] and not ("file <> ALL(%s" in sql and file in params[3])]
        elif "FROM files" in sql:
            mine = [f for f in self.files if f[0].split("/")[0] == params["who"]]
            rows = [(*f, f[0] in self.spoken) for f in mine]
        else:
            rows = self.days if "GROUP BY" in sql and params[0] == "me" else []
        return type("Rows", (), {"fetchall": lambda _: rows})()


old_db, old_transcripts, old_default = rag.db, rag.TRANSCRIPTS, rag.DEFAULT_OWNER
with tempfile.TemporaryDirectory() as t:
    data = Path(t)
    rag.db, rag.TRANSCRIPTS, rag.DEFAULT_OWNER = FakeDb, data / "transcripts", "me"

    def put(path, text="x"):
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_text(text)
        return path

    def read_part(who, name, start, seconds, spoke, **doc):
        put(f"transcripts/{who}/{name}.json", json.dumps({"started_at": start.isoformat(), "audio_seconds": seconds, "segments": []} | doc))
        FakeDb.files = FakeDb.files + [(f"{who}/{name}.json", start, seconds)]
        FakeDb.spoken = FakeDb.spoken | ({f"{who}/{name}.json"} if spoke else set())

    def ask(answer, who="me", **path):
        rag.owner.set(who)
        return answer(type("Request", (), {"path_params": path})())

    read_part("me", f"{A} 1", at("08:02"), 900, True, unheard=[[10, 12], [600.4, 629.6], [0, 9.9]])
    read_part("me", f"{A} 2", at("08:17"), 900, True)  # an old transcript: nothing on what was not heard
    read_part("me", f"{A} 7", at("09:32"), 900, True, unheard="?")
    put(f"inbox/{A} 3.m4a"), put(f"inbox/{A} 4.m4a", ""), put(f"failed/me/{A} 5.m4a"), put(f"failed/me/{A} 5.m4a.error.txt")
    FakeDb.days = [("2026-12-22", "08:02", "09:47", 60, 3, ["me"])]
    # The question and the answer of the app, the settings, a file being written: never taken for recordings.
    before = rag.scan_uploads("me")
    for name in ("question.json", "answer.json", "answer.json.tmp", "settings.json", ".davAb12", "\u00b2 \u00b2.m4a", "x 99999999999.m4a"):
        put(f"inbox/{name}", "{}"), put(f"inbox/me/{name}", "{}")
    assert rag.scan_uploads("me") == before == [{"recording": A, "last_part_seen": 7, "problems": {
        "3": "waiting", "4": "empty", "5": "failed", "6": "missing"}}], rag.scan_uploads("me")
    whole = [["08:02", "08:32", "voice"], ["08:32", "08:47", "waiting"], ["08:47", "09:02", "empty"], ["09:02", "09:17", "failed"],
             ["09:17", "09:32", "missing"], ["09:32", "09:47", "voice"]]
    d = ask(app_api.days)
    assert d["days"][0]["cover"] == whole and d["days"][0]["recorded_seconds"] == 2700 and d["silent_days"] == [], d
    # What the first versions of the app read has not moved.
    assert {k: v for k, v in d["days"][0].items() if k not in ("cover", "recorded_seconds")} == rag.days()["days"][0]
    assert d["upload_problems"] == rag.days()["upload_problems"] and "cover" not in rag.days()["days"][0]
    one_day = ask(app_api.day, date="2026-12-22")
    assert one_day["cover"] == whole and one_day["recorded_seconds"] == 2700 and one_day["unheard"] == [["08:12:00", 29]], one_day
    assert ask(app_api.day, date="2026-12-01") == {"me": "me", "date": "2026-12-01", "turns": [], "names": {}, "cover": [], "recorded_seconds": 0, "unheard": [], "faint": []}
    assert one_day["faint"] == []  # none of these transcripts looked for it
    # Erased from the phone: no trace, nothing said about it.
    put("erased/me.txt", f"{A} 6.m4a\n{A} 3.m4a\n")
    assert [s for *_, s in ask(app_api.days)["days"][0]["cover"]] == ["voice", "off", "empty", "failed", "off", "voice"]
    assert ask(app_api.days)["upload_problems"] == before
    (data / "erased/me.txt").unlink()
    # Days without a word: apart. One recorded, one that only waits, one transcribed but not indexed yet.
    read_part("me", "2026-12-23_09-00-00 1", at("09:00", "2026-12-23"), 900, False)
    put("inbox/2026-12-24_09-00-00 1.m4a")
    put("transcripts/me/2026-12-25_09-00-00 1.json", "{ cut")
    d = ask(app_api.days)
    assert [x["day"] for x in d["days"]] == ["2026-12-22"] and d["silent_days"] == [
        {"day": "2026-12-25", "speech_seconds": 0, "recorded_seconds": 0, "cover": [["09:00", "09:15", "waiting"]]},
        {"day": "2026-12-24", "speech_seconds": 0, "recorded_seconds": 0, "cover": [["09:00", "09:15", "waiting"]]},
        {"day": "2026-12-23", "speech_seconds": 0, "recorded_seconds": 900, "cover": [["09:00", "09:15", "quiet"]]}], d["silent_days"]
    # Erased, but the transcriber is busy: the request is enough, the transcript is still there. No "missing" part for it.
    FakeDb.segments = [(f"me/{A} {n}.json", at(t), "me", text) for n, t, text in ((1, "08:02", "un"), (2, "08:17", "deux"), (7, "09:32", "sept"))]
    texts = lambda: " ".join(t[2] for t in ask(app_api.day, date="2026-12-22")["turns"])
    assert texts() == "un deux sept"
    gaps = rag.scan_uploads("me")
    for top in ("inbox", "inbox/me"):  # the default owner has both
        put(f"{top}/erase-1.json", json.dumps({"names": [f"{A} 2.m4a", f"x/{A} 1.m4a", None, "../bob"]}))
        assert rag.hidden() == [f"me/{A} 2.json"] and texts() == "un sept"
        assert ask(app_api.days)["days"][0]["cover"][:2] == [["08:02", "08:17", "voice"], ["08:17", "08:32", "off"]]
        assert ask(app_api.days)["upload_problems"] == gaps
        assert (rag.owner.set("bob"), rag.hidden())[1] == []
        for bad in ("{ cut", "[]", '{"names": 3}', "[" * 100_000):
            put(f"{top}/erase-1.json", bad)
            assert texts() == "un deux sept", bad[:20]
        (data / top / "erase-1.json").unlink()
    # Taken by the transcriber between the two readings: in its list by then.
    put("inbox/erase-1.json", json.dumps({"names": [f"{A} 2.m4a"]}))
    plain_glob = Path.glob

    def taken(self, pattern):
        found = list(plain_glob(self, pattern))
        for f in found:
            put("erased/me.txt", f"{A} 2.m4a\n"), f.unlink()
        return found
    Path.glob = taken
    rag.owner.set("me")
    got, Path.glob = rag.hidden(), plain_glob
    assert got == [f"me/{A} 2.json"] == rag.hidden()

    class Asked(FakeDb):
        """Whatever reads what was said leaves it out. (The real queries: test_scale.py.)"""
        def execute(self, sql, params=()):
            if re.search(r"FROM (segments|passages)", sql) and "DISTINCT file" not in sql:
                hides.append("<> ALL(%" in sql and [f"me/{A} 2.json"] in list(params.values() if isinstance(params, dict) else params))
            return type("Rows", (list,), {"fetchall": lambda _: []})()
    hides, rag.db, rag.encode = [], Asked, lambda texts: [[1.0]] * len(texts)
    rag.search("devis"), rag.transcript("2026-12-22", "2026-12-22"), rag.days()
    app_api.day(type("Request", (), {"path_params": {"date": "2026-12-22"}})), app_api.search(type("Request", (), {"query_params": {"q": "devis"}}))
    assert hides == [True] * 5, hides
    rag.db, rag.encode, FakeDb.segments = FakeDb, real_encode, []
    (data / "erased/me.txt").unlink()
    # Someone else sees none of it, not even the top of the inbox.
    read_part("bob", "2026-12-22_07-00-00", at("07:00"), 600, False)
    d = ask(app_api.days, "bob")
    assert d["days"] == [] and d["upload_problems"] == [] and [x["cover"] for x in d["silent_days"]] == [[["07:00", "07:10", "quiet"]]]
    assert ask(app_api.days, "nobody")["silent_days"] == []

    # The voices of a night: one person in three parts, under two labels; someone else; a word from two others; a known voice.
    said = lambda file, start, *lines: FakeDb.segments.extend((f"me/{file}.json", start + timedelta(seconds=s), who, text) for s, who, text in lines)
    N, nan = "2026-12-05_23-20-00", float("nan")
    who_is = lambda **v: {label: {"name": None, "embedding": e} | ({"seconds": s} if s else {}) for label, (e, s) in v.items()}
    read_part("me", f"{N} 1", at("23:20", "2026-12-05"), 900, True, faint=[[30, 59], [100, 104]], speakers=who_is(SPEAKER_00=(E2, 30), SPEAKER_01=(E1, 40)))
    said(f"{N} 1", at("23:20", "2026-12-05"), (0, "SPEAKER_01", "un"), (30, "SPEAKER_00", "deux"), (60, "Mya", "trois"))
    read_part("me", f"{N} 2", at("23:35", "2026-12-05"), 900, True, speakers=who_is(SPEAKER_00=(E1, None), SPEAKER_01=(E1, 3), SPEAKER_02=(E2, 4)), faint="?")
    said(f"{N} 2", at("23:35", "2026-12-05"), (0, "SPEAKER_00", "quatre"), (30, "SPEAKER_01", "cinq"), (40, "SPEAKER_02", "six"), (50, None, "sept"))
    read_part("me", f"{N} 3", at("23:50", "2026-12-05"), 900, True, faint=[[590, 640], [605, 640]], speakers=who_is(SPEAKER_00=([nan] * 3, 50), SPEAKER_03=(E1, 50)))
    said(f"{N} 3", at("23:50", "2026-12-05"), (0, "SPEAKER_00", "huit"), (9, "SPEAKER_03", "neuf"), (700, "SPEAKER_03", "dix"))
    evening, morning = ask(app_api.day, date="2026-12-05"), ask(app_api.day, date="2026-12-06")
    assert [(t[1], t[2]) for t in evening["turns"]] == [("SPEAKER_00", "un"), ("SPEAKER_01", "deux"), ("Mya", "trois"), ("SPEAKER_00", "quatre"), ("unknown", "cinq"),
        ("unknown", "six"), (None, "sept"), ("SPEAKER_02", "huit"), ("SPEAKER_00", "neuf")], evening["turns"]
    assert [(t[1], t[2]) for t in morning["turns"]] == [("SPEAKER_00", "dix")]  # numbered again, on its own day
    assert evening["faint"] == [["23:20:30", 29], ["23:59:50", 50]] and morning["faint"] == [["00:00:05", 35]], (evening["faint"], morning["faint"])

    # The names corrected on the dashboard, each account its own.
    assert evening["names"] == {}
    put("inbox/me/dashboard.json", json.dumps({"names": {"mya": "Mia", "SPEAKER_00": "Paul", "vide": "", "x": 3, "Vladimir-Ange": "Jean Marc"}}))
    evening = ask(app_api.day, date="2026-12-05")
    assert evening["names"] == {"Mya": "Mia"} and evening["turns"][2][1] == "Mya", evening["names"]  # the label itself stays
    heard = lambda q, who="me": (rag.owner.set(who), app_api.heard_as(q))[1]
    assert heard("le devis de MIA") == ["mya"] and heard("jean marc") == ["Vladimir-Ange"] and heard("le mia\u0308 ?") == ["mya"]
    assert heard("la miam") == heard("le devis") == heard("jean") == heard("") == [] and heard("mia", "bob") == []
    # A search shows the same voices as the day.
    p = {"start": "2026-12-05 23:20:00", "file": f"me/{N} 1.json", "speakers": ["Mya", "SPEAKER_00", "SPEAKER_01"], "text": "2026-12-05 23:20\nSPEAKER_01 : un SPEAKER_00 : x\nSPEAKER_00 : deux\nMya : trois"}
    q = p | {"start": "2026-12-05 23:35:00", "file": f"me/{N} 2.json", "speakers": ["SPEAKER_01", "SPEAKER_02"], "text": "2026-12-05 23:35\nSPEAKER_01 : cinq\nSPEAKER_02 : six"}
    rag.owner.set("me")
    shown = app_api.of_the_day([p, q])
    assert shown[0]["text"] == "2026-12-05 23:20\nSPEAKER_00 : un SPEAKER_00 : x\nSPEAKER_01 : deux\nMya : trois" and shown[0]["speakers"] == p["speakers"]
    assert shown[1]["text"] == "2026-12-05 23:35\nunknown : cinq\nunknown : six" and shown[1]["speakers"] == []
    for bad in ("{ cut", "[]", '{"names": ["a"]}', "{}"):
        put("inbox/me/dashboard.json", bad)
        assert app_api.corrections() == {}, bad
    put("inbox/dashboard.json", '{"names": {"a": "b"}}')  # the board of the single-user login, not of those without a folder
    assert (rag.owner.set("carl"), app_api.corrections())[1] == {}
rag.db, rag.TRANSCRIPTS, rag.DEFAULT_OWNER = old_db, old_transcripts, old_default
print("ok cover, voices, names")
