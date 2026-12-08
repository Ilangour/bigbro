"""Test de l'attribution des locuteurs : python test_assign.py"""
from transcriber import assign_speakers

turns = [(0.0, 4.0, "SPEAKER_00"), (4.0, 9.0, "SPEAKER_01"), (9.0, 9.5, "SPEAKER_00")]
segs = [{"start": 0.5, "end": 3.0},    # entièrement dans SPEAKER_00
        {"start": 3.0, "end": 8.0},    # 1 s de 00, 4 s de 01 -> 01
        {"start": 3.5, "end": 9.4},    # 00 en deux morceaux (0,5 + 0,4) < 01 (5 s)
        {"start": 20.0, "end": 22.0}]  # personne ne parle -> None
assert [s["speaker"] for s in assign_speakers(segs, turns)] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01", None]
assert assign_speakers([{"start": 0, "end": 1}], [])[0]["speaker"] is None
print("ok attribution")

# Reconnaissance des voix connues
import numpy as np
from transcriber import name_speakers
voices = {"ilan": np.array([1.0, 0.0]), "paul": np.array([0.0, 1.0])}
embs = np.array([[0.9, 0.1], [0.5, 0.5], [np.nan, np.nan]])
names = name_speakers(["A", "B", "C"], embs, voices, 0.8)
assert names["A"][0] == "ilan" and names["A"][1] > 0.99
assert names["B"][0] is None          # à égale distance des deux : sous le seuil
assert names["C"] == (None, None)     # empreinte absente (locuteur trop bref)
assert name_speakers(["A"], embs[:1], {}, 0.5)["A"] == (None, None)  # aucune voix connue
print("ok voix")

from pathlib import Path
from transcriber import started_at
assert started_at(Path("2026-12-08_09-08-36 15.m4a")).strftime("%H:%M:%S") == "16:08:36"
assert started_at(Path("2026-12-08_09-08-36 1.m4a")).strftime("%H:%M:%S") == "09:08:36"
assert started_at(Path("2026-12-07_20-30-16.m4a")).strftime("%H:%M:%S") == "20:30:16"
assert started_at(Path("memo.m4a")) is None
print("ok heure des morceaux")
