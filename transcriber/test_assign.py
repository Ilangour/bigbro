"""Test de l'attribution des locuteurs : python test_assign.py"""
from transcriber import assign_speakers

turns = [(0.0, 4.0, "SPEAKER_00"), (4.0, 9.0, "SPEAKER_01"), (9.0, 9.5, "SPEAKER_00")]
segs = [{"start": 0.5, "end": 3.0},    # entièrement dans SPEAKER_00
        {"start": 3.0, "end": 8.0},    # 1 s de 00, 4 s de 01 -> 01
        {"start": 3.5, "end": 9.4},    # 00 en deux morceaux (0,5 + 0,4) < 01 (5 s)
        {"start": 20.0, "end": 22.0}]  # personne ne parle -> None
assert [s["speaker"] for s in assign_speakers(segs, turns)] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01", None]
assert assign_speakers([{"start": 0, "end": 1}], [])[0]["speaker"] is None
print("ok")
