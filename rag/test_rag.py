"""Vérifie le regroupement en passages et la fusion RRF :
docker compose -f infra/compose/compose.yml run --rm --no-deps rag python test_rag.py"""
from datetime import datetime

from rag import ToolError, build_passages, parse_when, rrf

T0 = datetime(2026, 12, 7, 21, 20, 44)


def seg(start, end, speaker, text):
    return {"start": start, "end": end, "speaker": speaker, "text": text}


# Fenêtres d'au plus 60 s, coupées entre deux segments, horodatées en heure réelle.
segs = [seg(0, 20, "ilan", "un"), seg(20, 40, "ilan", "deux"), seg(40, 58, None, "trois"),
        seg(58, 70, "SPEAKER_01", "quatre"), seg(70, 200, "ilan", "très long"), seg(200, 205, "ilan", "fin")]
p = build_passages(segs, T0)
assert [(x["start_at"].strftime("%H:%M:%S"), x["end_at"].strftime("%H:%M:%S")) for x in p] == [
    ("21:20:44", "21:21:42"), ("21:21:42", "21:21:54"), ("21:21:54", "21:24:04"), ("21:24:04", "21:24:09")], p
# Texte : en-tête daté, tours de parole fusionnés, locuteur inconnu nommé mais pas listé.
assert p[0]["text"] == "2026-12-07 21:20\nilan : un deux\ninconnu : trois", p[0]["text"]
assert p[0]["speakers"] == ["ilan"] and p[1]["speakers"] == ["SPEAKER_01"]
assert build_passages([], T0) == []

# RRF : un id présent dans les deux classements passe devant les premiers de chacun.
fused = rrf([["a", "b", "c"], ["d", "b"]])
assert [i for i, _ in fused] == ["b", "a", "d", "c"], fused
assert abs(fused[0][1] - (1 / 62 + 1 / 62)) < 1e-12 and abs(fused[1][1] - 1 / 61) < 1e-12
assert rrf([[], []]) == []

# Bornes de dates : une date seule en fin couvre toute la journée.
assert parse_when("2026-12-07") == datetime(2026, 12, 7)
assert parse_when("2026-12-07", end=True) == datetime(2026, 12, 8)
assert parse_when("2026-12-07T09:30", end=True) == datetime(2026, 12, 7, 9, 30)
assert parse_when(None) is None
try:
    parse_when("hier")
    raise AssertionError("une date invalide doit être refusée")
except ToolError as e:
    assert "hier" in str(e)
print("ok")
