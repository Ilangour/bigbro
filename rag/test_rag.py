"""Checks the grouping into passages and the RRF fusion:
docker compose -f infra/compose/compose.yml run --rm --no-deps rag python test_rag.py"""
from datetime import datetime

from rag import ToolError, build_passages, parse_when, rrf, upload_gaps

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

# RRF: an id present in both rankings goes ahead of the top of each.
fused = rrf([["a", "b", "c"], ["d", "b"]])
assert [i for i, _ in fused] == ["b", "a", "d", "c"], fused
assert abs(fused[0][1] - (1 / 62 + 1 / 62)) < 1e-12 and abs(fused[1][1] - 1 / 61) < 1e-12
assert rrf([[], []]) == []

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
