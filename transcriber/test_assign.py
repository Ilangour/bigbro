"""Tests speaker assignment: python test_assign.py"""
import json
import os
import tempfile
from datetime import datetime
from unittest import TestCase
from transcriber import assign_speakers

turns = [(0.0, 4.0, "SPEAKER_00"), (4.0, 9.0, "SPEAKER_01"), (9.0, 9.5, "SPEAKER_00")]
segs = [{"start": 0.5, "end": 3.0},    # entirely within SPEAKER_00
        {"start": 3.0, "end": 8.0},    # 1 s of 00, 4 s of 01 -> 01
        {"start": 3.5, "end": 9.4},    # 00 in two pieces (0.5 + 0.4) < 01 (5 s)
        {"start": 20.0, "end": 22.0}]  # nobody speaks -> None
assert [s["speaker"] for s in assign_speakers(segs, turns)] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01", None]
assert assign_speakers([{"start": 0, "end": 1}], [])[0]["speaker"] is None
print("ok assignment")

# Heard by the voice filter, not written
from transcriber import unheard
assert unheard([(0, 10)], [(0, 4), (4.5, 7.5), (9, 10)]) == []             # small gaps between words
assert unheard([(0, 10), (20, 22)], [(0, 4)]) == [[4, 10]]                 # 2 s alone: too short
assert unheard([(0, 10), (30, 40)], [(4, 5), (28, 36)]) == [[0, 4], [5, 10], [36, 40]]
assert unheard([(5, 9)], []) == [[5, 9]] and unheard([], [(0, 1)]) == []
print("ok unheard")

# Word times are only for `unheard`: when they cannot be computed, the transcript is written all the same
from types import SimpleNamespace as NS
import numpy as np
from transcriber import transcribe
class FakeWhisper:
    hf_tokenizer = NS(token_to_id=lambda _: 0)
    model = NS(is_multilingual=True)
    feature_extractor = NS(nb_max_frames=3000, hop_length=160)
    def encode(self, features): return features
    def transcribe(self, speech, **_):
        def found():  # two windows, the second one of 10 ms
            for seek, text in ((0, " Le bateau rentre."), (3000, " Merci.")):
                self.encode(seek)
                yield NS(seek=seek, start=seek / 100, end=seek / 100 + 2, text=text, tokens=[1])
        return found(), NS(transcription_options=NS(prepend_punctuations="", append_punctuations=""))
    def add_word_timestamps(self, segments, tokenizer, encoded, frames, prepend, append, last):
        assert encoded == segments[0][0]["seek"]  # the words are aligned on their own window
        if frames < 2:
            raise IndexError("boolean index did not match")  # what faster-whisper 1.2.1 does
        segments[0][0]["words"] = [{"start": 0.5, "end": 1.5}]
        return 1.5
try:
    import faster_whisper  # absent from the GitHub job (numpy only); the pre-commit runs this one in the image
except ModuleNotFoundError:
    print("skipped: words not aligned (no faster-whisper here)")
else:
    got = transcribe(FakeWhisper(), np.zeros(3001 * 160, dtype="float32"), [{"start": 0, "end": 3001 * 160}])
    assert [(s["text"], s["words"]) for s in got] == [("Le bateau rentre.", [(0.5, 1.5)]), ("Merci.", [(30.0, 32.0)])], got
    print("ok words not aligned")

# Recognition of known voices
import numpy as np
from transcriber import name_speakers
voices = {"alice": np.array([1.0, 0.0]), "bob": np.array([0.0, 1.0])}
embs = np.array([[0.9, 0.1], [0.5, 0.5], [np.nan, np.nan]])
names = name_speakers(["A", "B", "C"], embs, voices, 0.8)
assert names["A"][0] == "alice" and names["A"][1] > 0.99
assert names["B"][0] is None          # equally far from both: under the threshold
assert names["C"] == (None, None, [])  # no embedding (speaker too brief)
assert name_speakers(["A"], embs[:1], {}, 0.5)["A"] == (None, None, [])  # no known voice
near = np.array([[0.75, 0.66], [0.9, 0.1]])  # cosines 0.75 / 0.66, then 0.99 / 0.11
names = name_speakers(["A", "B"], near, voices, 0.6, 0.1)
assert names["A"][0] is None and [n for _, n in names["A"][2]] == ["alice", "bob"]  # two close voices: no name
assert names["B"][0] == "alice"
assert name_speakers(["A"], near[:1], voices, 0.6)["A"][0] == "alice"  # no margin: the closest
assert name_speakers(["A"], near[:1], {"alice": voices["alice"]}, 0.6, 0.1)["A"][0] == "alice"  # a single known voice
names = name_speakers(["A", "B", "C"], embs[[0, 0, 0]], voices, 0.8, 0.1, {"A": 5.0, "B": 4.9})
assert [names[k][0] for k in "ABC"] == ["alice", None, None]  # a few words are not enough for a name
assert names["B"][1] > 0.99 and names["B"][2][0][1] == "alice"  # but the closest voice is kept
print("ok voices")

# The second ear: what pyannote hears and nobody wrote. It never costs the transcript.
from transcriber import joined, second_ear
assert joined([(6.5, 7), (0, 1), (2.4, 3), (4.5, 5), (4.6, 4.8)]) == [[0, 3], [4.5, 5], [6.5, 7]] and joined([]) == []
assert unheard(joined([(0, 4), (4.3, 9), (20, 30)]), [(0, 1), (22, 30), (3.5, 9)]) == []  # written, or already in `unheard`
assert unheard([[0, 10]], [(0, 1), (6, 10)]) == [[1, 6]]
class Ear:
    """Hears speech in the middle third of what it is given, frames of 0.1 s; `broken` instead of an answer."""
    _segmentation = NS(model=NS(receptive_field=None))
    def __init__(self, broken=None): self.broken = broken
    def get_segmentations(self, file):
        if self.broken: raise self.broken
        return file["waveform"].shape[1] // 1600
    def speaker_count(self, n, frames, warm_up):
        class Frames:
            def __getitem__(self, i): return NS(middle=i / 10 + 0.05)
        on = np.zeros((n, 1), dtype="uint8")
        on[n // 3: 2 * n // 3] = 2
        return NS(data=on, sliding_window=Frames())
try:
    import faster_whisper
    import torch
except ModuleNotFoundError:
    print("skipped: second ear (no models' libraries here)")
else:
    import json
    import wave
    from pathlib import Path
    import transcriber as t
    near = lambda got, wanted: len(got) == len(wanted) and all(abs(x - y) < 0.2 for a, b in zip(got, wanted) for x, y in zip(a, b))
    assert near(second_ear(Ear(), np.zeros(60 * 16000, "float32")), [[20, 40]])
    assert near(second_ear(Ear(), np.zeros(2400 * 16000, "float32")), [[600, 1200], [2000, 2200]])  # over half an hour: in two pieces
    with tempfile.TemporaryDirectory() as d:
        path, out = Path(d) / "2026-12-20_09-00-00 1.wav", Path(d) / "out"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes(bytes(60 * 32000))  # silence: the voice filter hears nothing, the second ear does
        def written(diarizer):
            t.process(path, FakeWhisper(), diarizer, {}, out)
            return json.loads((out / f"{path.stem}.json").read_text())
        got = written(Ear())
        assert near(got["faint"], [[20, 40]]) and got["segments"] == [] and got["unheard"] == [], got
        for diarizer in (Ear(MemoryError()), Ear(RuntimeError("no")), None):
            got = written(diarizer)
            assert "faint" not in got and got["segments"] == [] and got["audio_seconds"] == 60, got
    print("ok second ear")

from pathlib import Path
from transcriber import started_at
assert started_at(Path("2026-12-08_09-08-36 15.m4a")).strftime("%H:%M:%S") == "12:38:36"  # 14 parts of 15 min
assert started_at(Path("2026-12-08_09-08-36 1.m4a")).strftime("%H:%M:%S") == "09:08:36"
assert started_at(Path("2026-12-07_20-30-16.m4a")).strftime("%H:%M:%S") == "20:30:16"
assert started_at(Path("memo.m4a")) is None
with tempfile.TemporaryDirectory() as d:  # part 1 already transcribed: its real length wins
    (Path(d) / "2026-12-14_08-13-53 1.json").write_text('{"audio_seconds": 1801.0}')
    assert started_at(Path("2026-12-14_08-13-53 12.m4a"), Path(d)).strftime("%H:%M:%S") == "13:43:53"
    late = Path(d) / "2026-12-14_08-13-53 12.m4a"  # paused 1 h 22 before it: arrived 15:19:53
    late.write_bytes(b"x")
    os.utime(late, (datetime(2026, 12, 14, 15, 19, 53).timestamp(),) * 2)
    assert started_at(late, Path(d), 794).strftime("%H:%M:%S") == "15:06:39"
    os.utime(late, (datetime(2026, 12, 14, 13, 50, 0).timestamp(),) * 2)  # no pause: name wins
    assert started_at(late, Path(d), 794).strftime("%H:%M:%S") == "13:43:53"
    os.utime(late, (datetime(2026, 12, 14, 15, 19, 53).timestamp(),) * 2)
    batch = Path(d) / "2026-12-14_08-13-53 11.m4a"  # arrived with it: iOS held both
    batch.write_bytes(b"x")
    os.utime(batch, (datetime(2026, 12, 14, 15, 19, 0).timestamp(),) * 2)
    assert started_at(late, Path(d), 794).strftime("%H:%M:%S") == "13:43:53"
    os.utime(batch, (datetime(2026, 12, 14, 15, 7, 58).timestamp(),) * 2)  # 12 min before: not held
    assert started_at(late, Path(d), 794).strftime("%H:%M:%S") == "15:06:39"
print("ok chunk times")

# The hour the phone writes in the file (mvhd box): a part sent late keeps its own, a paused memo is dated as before
def m4a(made, version=0):
    made = int(made.timestamp()) + 2082844800 if made else 0
    return b"audio" * 9 + b"moov\0\0\0\x6cmvhd" + bytes([version, 0, 0, 0]) + made.to_bytes(8 if version else 4, "big") * 2 + bytes(80)
with tempfile.TemporaryDirectory() as d:
    at = lambda day, h, m: datetime(2026, 12, day, h, m)
    f = Path(d) / "2026-12-25_21-00-00 4.m4a"  # spoken from 21:45 to 21:58
    (Path(d) / "2026-12-25_21-00-00 3.json").write_text(json.dumps({"started_at": "2026-12-25T21:30:00", "audio_seconds": 900}))
    def dated(data, arrived):
        f.write_bytes(data)
        os.utime(f, (arrived.timestamp(),) * 2)
        return started_at(f, Path(d), 780)
    morning, end, spoken, by_arrival = at(26, 8, 2), at(25, 21, 58), at(25, 21, 45), at(26, 7, 49)
    assert dated(m4a(end), end) == spoken
    assert dated(m4a(end), morning) == spoken       # alone, the next day
    (Path(d) / "2026-12-25_21-00-00 4.json").write_text(json.dumps({"started_at": "2026-12-25T21:45:00", "audio_seconds": 780}))
    assert dated(m4a(end), morning) == spoken       # the same, sent again
    assert dated(m4a(end, 1), morning) == spoken and dated(m4a(spoken, 1), morning) == spoken
    assert dated(m4a(spoken), morning) == spoken    # the hour of the start instead
    paused = at(25, 23, 18)                         # 1 h 20 of pause
    for data in (m4a(paused), m4a(paused, 1), b"x"):
        assert dated(data, paused) == at(25, 23, 5)
    whole = m4a(end)
    cut = whole.index(b"mvhd") + 4
    for data in (b"", b"no box" * 99, m4a(None), m4a(None, 1), whole[:cut], whole[:cut + 1], whole[:cut + 6], m4a(at(1, 9, 0))):
        assert dated(data, morning) == by_arrival, data
    from transcriber import on_time
    assert on_time(f, datetime.min, 780) is False and on_time(Path(d) / "gone.m4a", spoken, 780) is False
print("ok late parts")

# Diarization on speech only: intervals and time mapping back to the file
from transcriber import speech_spans, to_file_time
segs = [{"start": 10.0, "end": 12.0}, {"start": 12.5, "end": 14.0}, {"start": 100.0, "end": 103.0}]
assert speech_spans([{"start": 1.0, "end": 8.0}], 10) == [[0.0, 10]]  # more speech than silence: whole file
spans = speech_spans(segs, 900)
assert spans == [[9.0, 15.0], [99.0, 104.0]]          # close segments merged
assert speech_spans([{"start": 0.5, "end": 3.0}], 900) == [[0.0, 4.0]]  # start clipped to the file
assert to_file_time(0.0, spans) == 9.0
assert to_file_time(6.0, spans) == 15.0                # end of the first interval
assert to_file_time(7.0, spans) == 100.0               # 1 s into the second interval
assert to_file_time(50.0, spans) == 104.0              # past the end: end of the last interval
assert speech_spans([], 900) == []
print("ok speech spans")

# Bench measures
from bench import wer, same_speaker
assert wer("le bateau rentre".split(), "le bateau rentre".split()) == 0
assert wer("le bateau rentre".split(), "le gros bateau".split()) == 2 / 3   # one insertion, one deletion
seg = lambda a, b, who: {"start": a, "end": b, "speaker": who}
ref = [seg(0, 10, "leo"), seg(10, 20, "SPEAKER_00")]
assert same_speaker(ref, [seg(0, 10, "leo"), seg(10, 20, "SPEAKER_03")]) == 1      # renumbered: same person
assert same_speaker(ref, [seg(0, 20, "SPEAKER_01")]) == 0.5                          # two people merged
assert same_speaker(ref, [seg(0, 10, "SPEAKER_00"), seg(10, 20, "leo")]) == 0       # names must match
assert same_speaker([seg(0, 10, "leo"), seg(10, 20, "Arthur")],
                    [seg(0, 10, "leo"), seg(10, 20, "SPEAKER_04")], known={"leo"}) == 1  # named by hand
assert same_speaker([seg(0, 10, "leo")], [seg(0, 10, "SPEAKER_04")], known={"leo"}) == 0   # voice not recognised
print("ok bench measures")
from bench import symptoms
assert symptoms([{"start": 0, "end": 2, "text": "Qu'est-ce que j'ai dit ?"}, {"start": 2, "end": 4, "text": "qu'est-ce que j'ai dit"},
                 {"start": 4, "end": 120, "text": "Merci à vous, au revoir."}]) == (1, 116)
print("ok symptoms")
from bench import against_truth
truth = [{"start": 0, "end": 5, "speaker": "leo", "text": "le bateau rentre", "checked": True},
         {"start": 5, "end": 9, "speaker": "SPEAKER_00", "text": "pas vérifié", "checked": False}]
hyp = [{"start": 0, "end": 5, "speaker": "leo", "text": "le bateau rentre"},
       {"start": 5, "end": 9, "speaker": "SPEAKER_01", "text": "n'importe quoi"}]
assert against_truth(truth, hyp) == (0, 1)              # unchecked passage ignored
assert against_truth([dict(truth[0], checked=False)], hyp) == (None, None)
print("ok truth")

# One folder per owner; files at the top of the inbox and of older installs belong to DEFAULT_OWNER
from pathlib import Path
import transcriber as t
glob = Path.glob
for backwards in (False, True):  # the disk lists a folder in any order
    Path.glob = lambda *a, **k: iter(sorted(glob(*a, **k), reverse=backwards))
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        t.INBOX, t.OUT, t.DONE, t.FAILED, t.VOICES = (d / n for n in ("inbox", "transcripts", "done", "failed", "voices"))
        t.DEFAULT_OWNER = "leo"
        for f in ("inbox/a.m4a", "inbox/.tmp.m4a", "inbox/note.txt", "inbox/bob/b.m4a", "inbox/Bad Name/c.m4a",
                  "transcripts/a.json", "done/a.m4a", "voices/leo/1.m4a", "voices/alice/2.m4a"):
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_bytes(b"x")
        assert [(o, p.name) for o, p in t.pending()] == [("leo", "a.m4a"), ("bob", "b.m4a")]
        t.move_to_owner_folders()
        assert sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() and "inbox" not in p.parts) == [
            "done/leo/a.m4a", "transcripts/leo/a.json", "voices/leo/alice/2.m4a", "voices/leo/leo/1.m4a"]
        t.move_to_owner_folders()  # nothing left to move: unchanged
        assert (d / "voices/leo/leo/1.m4a").exists() and not (d / "voices/leo/leo/leo").exists()
Path.glob = glob
print("ok owners")

# Choices made in the app: audio deleted 24 h after it was first seen having to leave, unless ticked; erasing on request
import json
import transcriber as T
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    T.DATA, T.INBOX, T.OUT, T.DONE, T.FAILED, T.DEFAULT_OWNER = d, d / "inbox", d / "transcripts", d / "done", d / "failed", "leo"
    now = 1_800_000_000
    def recording(owner, name, hours, text=True, segments=[{"text": "x"}], **source):
        for top in (T.DONE, T.OUT, T.FAILED):
            (top / owner).mkdir(parents=True, exist_ok=True)
        (T.DONE / owner / name).write_bytes(b"x")
        j = T.OUT / owner / f"{Path(name).stem}.json"
        if text:
            j.write_text(json.dumps({"segments": segments, **source, "started_at": "2026-12-25T10:00:00", "audio_seconds": 900}))
            j.with_suffix(".txt").write_text("x")
            os.utime(j, (now - hours * 3600,) * 2)
    name = "2026-12-25_10-00-00 {}.m4a".format
    (T.INBOX / "nora").mkdir(parents=True)
    for owner in ("leo", "nora"):
        for i, hours in enumerate((100, 30, 30, 2), 1):
            recording(owner, name(i), hours)
        recording(owner, name(5), 30, text=False)
    left = lambda owner: [int(p.stem[-1]) for p in sorted((T.DONE / owner).iterdir())]
    assert T.expire("leo", now) == [] and left("leo") == [1, 2, 3, 4, 5]  # no settings: nothing deleted
    for bad in ("", "[]", '{"audio":"delete","since":"soon"}', '{"audio":"delete","keep":3}',
                '{"audio":"delete","keep":"abc"}', '{"audio":"delete","keep":[1]}', '{"audio":"delete","keep":null}'):
        (T.INBOX / "settings.json").write_text(bad)
        assert T.expire("leo", now) == [] and left("leo") == [1, 2, 3, 4, 5], bad
    since = datetime.fromtimestamp(now - 50 * 3600).astimezone().isoformat()
    (T.INBOX / "settings.json").write_text(json.dumps({"audio": "delete", "since": since, "keep": [name(3)]}))
    app = lambda owner="leo": {a["name"]: a for a in json.loads((T.upload_folder(owner) / "audios.json").read_text())["audios"]}
    H = 3600
    # 2 only waits because the choice is recent: its copy stays in the backup. 4 was just transcribed: not in it.
    assert T.expire("leo", now) == [name(4)] and left("leo") == [1, 2, 3, 4, 5]
    assert {a["name"]: a["leaves"] and a["leaves"] / 1000 - now for a in app().values()} == {
        name(1): None, name(2): 24 * H, name(3): None, name(4): 24 * H, name(5): None}
    assert T.expire("leo", now + 23 * H) == [] and left("leo") == [1, 2, 3, 4, 5]
    assert T.expire("leo", now + 24 * H + 1) == [name(2), name(4)]  # deleted: out of the earlier backups too
    assert left("leo") == [1, 3, 5] and list(app()) == [name(1), name(3), name(5)]  # 1 older than the choice, 3 ticked, 5 has no text
    assert left("nora") == [1, 2, 3, 4, 5]  # someone else's choice

    # Whatever makes an audio due, 24 h to change one's mind, each time
    def choose(keep=(), since=None, audio="delete", owner="mia"):
        (T.INBOX / owner / "settings.json").write_text(json.dumps({"audio": audio, "since": since, "keep": list(keep)}))
    (T.INBOX / "mia").mkdir()
    recording("mia", name(1), 48)
    at = lambda hours: (T.expire("mia", now + hours * H), left("mia"))[1]
    choose([name(1)])
    assert at(0) == [1] and at(30) == [1]
    choose()  # a stray tap takes the tick away
    assert at(31) == [1] and at(54) == [1]
    choose([name(1)])  # ticked again after 23 h
    assert at(54.1) == [1] and at(200) == [1]
    choose()
    assert at(201) == [1] and at(224) == [1]
    choose(audio="keep")
    assert at(224.1) == [1] and at(260) == [1]
    choose()
    assert at(261) == [1] and at(284) == [1]
    choose(since=datetime.fromtimestamp(now + 284 * H).astimezone().isoformat())  # "keep those already here"
    assert at(284.1) == [1] and at(400) == [1]
    choose()
    assert at(401) == [1]
    kept = T.DATA / "leaving" / "mia.json"
    for lost in ("", "[]", "{", json.dumps({name(1): "x"}), '{"%s": NaN}' % name(1), json.dumps({name(1): 9e12})):
        kept.write_text(lost)
        assert at(500) == [1] and at(500 + 23) == [1], lost
    kept.unlink()
    assert at(600) == [1] and at(623) == [1]
    real, T.write = T.write, lambda path, text: (_ for _ in ()).throw(OSError(28, "No space left on device")) if "leaving" in path.parts else real(path, text)
    assert at(625) == [1] and app("mia")[name(1)]["leaves"]  # not written, nothing deleted; the other files go on
    T.write = real
    assert at(626) == [] and T.names_in("deleted", "mia") == {name(1)}
    recording("mia", name(1), 0)  # sent again under the same name, and ticked: back in the backup
    choose([name(1)])
    assert T.expire("mia", now + 700 * H) == []

    # Only with its own text
    (T.INBOX / "zoe").mkdir()
    choose(owner="zoe")
    recording("zoe", "empty.m4a", 48, segments=[])
    recording("zoe", "other.wav", 48, source="other.m4a")
    recording("zoe", "old.m4a", 48)  # without "source"
    recording("zoe", "twin.wav", 48)
    recording("zoe", "twin.m4a", 48)
    recording("zoe", "own.m4a", 48, source="own.m4a")
    T.expire("zoe", now), T.expire("zoe", now + 25 * H)
    assert sorted(p.name for p in (T.DONE / "zoe").iterdir()) == ["empty.m4a", "other.wav", "twin.m4a", "twin.wav"]
    assert {n: (a["transcribed"], a["leaves"], a["empty"]) for n, a in app("zoe").items()} == {
        "empty.m4a": (None, None, True), **dict.fromkeys(("other.wav", "twin.m4a", "twin.wav"), (None, None, False))}

    (T.INBOX / "nora" / "erase-1.json").write_text(json.dumps({"names": [name(2), "../leo/" + name(3), "x", 4]}))
    (T.INBOX / "erase-2.json").write_text("not json")
    T.time.time = lambda: now
    with TestCase().assertLogs("transcriber") as logs:
        T.tidy()
    assert [x.getMessage() for x in logs.records if "erase" in x.getMessage().lower()] == [
        "A request to erase from leo named no recording: nothing was erased", "Erased at the request of nora: 1 recording(s)"]
    assert left("nora") == [1, 3, 4, 5] and left("leo") == [1, 3, 5]  # only theirs
    assert not (T.OUT / "nora" / "2026-12-25_10-00-00 2.txt").exists() and T.names_in("erased", "nora") == {name(2)}
    assert not list(T.INBOX.rglob("erase-*"))
    lines = (d / "backup-exclude.txt").read_text().splitlines()
    assert f"transcripts/nora/{name(2)[:-4]}.json" in lines and f"done/leo/{name(4)}" in lines and f"inbox/{name(2)}" in lines
    assert not any(name(3) in x or name(1) in x for x in lines)
    # A phone paired before add-user.sh made inbox/leo/ still asks at the top: for leo, never for nora
    (T.INBOX / "leo").mkdir()
    (T.INBOX / "erase-3.json").write_text(json.dumps({"names": [name(1)]}))
    cut, recent, hidden = (T.INBOX / n for n in (".davfs.tmp00a1b2", "nora/.davfs.tmp00a1b3", ".other"))
    for f, days in ((cut, 2), (recent, .5), (hidden, 2)):
        f.write_text("x")
        os.utime(f, (now - days * 86400,) * 2)
    T.tidy()
    assert left("leo") == [3, 5] and left("nora") == [1, 3, 4, 5] and not list(T.INBOX.rglob("erase-*"))
    assert not cut.exists() and recent.exists() and hidden.exists()
    (T.DATA / "erased/nora.txt").write_text(name(1) + "\n\n" + name(2)[:12])  # cut by the end of the power
    T.remember("erased", "nora", [name(2), name(3)])
    assert (T.DATA / "erased/nora.txt").read_text().splitlines() == [name(1), name(2), name(3)]
    assert next(T.backup_patterns("a", ["b[1]*$.m4a"], [])) == "done/a/b\\[1\\]\\*$$.m4a"
print("ok keep, delete, erase")

# The queue: nothing blocks it, a full disk loses nothing. The real main(), fake models, invented files.
import subprocess
import sys
CHILD = """
import errno, json, os, sys, types
fw = types.ModuleType("faster_whisper"); fw.WhisperModel = lambda *a, **k: None; sys.modules["faster_whisper"] = fw
import transcriber as t
t.load_diarizer, t.POLL_S, rounds = lambda: None, 0, [0]
if os.environ["BOOT"]: t.BOOT = os.environ["BOOT"]
mode, last = sys.argv[1], int(sys.argv[2])
def sleep(s):
    rounds[0] += 1
    if rounds[0] >= last: os._exit(0)
t.time.sleep = sleep
def process(path, whisper, diarizer, voices, out):
    print("START", path.parent.name, path.stem[-1], flush=True)
    if path.stem[-1] == "1" and path.parent.name == "mia":
        if mode == "kill" and os.environ["BOOT"] != "calm": os._exit(137)  # what the kernel does above mem_limit
        if mode == "stop": os.kill(os.getpid(), 15)  # docker stop
        if mode == "memory": raise MemoryError
        if mode == "bad": raise ValueError("not audio")
    if path.stem[-1] == "3": raise ValueError("not audio")
    if mode == "full" and rounds[0] < 6: raise OSError(errno.ENOSPC, "No space left on device")
    out.mkdir(parents=True, exist_ok=True)
    t.write(out / f"{path.stem}.json", "{}")
t.process = process
if mode == "full-everywhere":  # not even the count of attempts
    real = t.write
    def write(path, text):
        if rounds[0] < 6: raise OSError(errno.ENOSPC, "No space left on device")
        real(path, text)
    t.write = write
t.main()
"""
def queue(mode, starts=1, rounds=3, more=(), boots=None, age=99):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for f in ("mia/1", "mia/2", "zoe/1", *more):
            owner, n = f.split("/")
            path = d / "inbox" / owner / f"2026-12-20_09-00-00 {n}.m4a"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            os.utime(path, (datetime.now().timestamp() - age,) * 2)
        started = []
        for boot in boots or [""] * starts:
            r = subprocess.run([sys.executable, "-c", CHILD, mode, str(rounds)], capture_output=True, text=True, timeout=60,
                               env={**os.environ, "DATA_DIR": str(d), "DEFAULT_OWNER": "mia", "BOOT": boot, "PYTHONPATH": str(Path(__file__).parent)})
            assert r.returncode in (0, 137), r.stderr
            started.append([line[6:] for line in r.stdout.splitlines() if line.startswith("START")])
        there = lambda top: sorted(f"{p.parent.name}/{p.stem[-1]}" for p in (d / top).glob("*/*.m4a"))
        why = "".join(p.read_text() for p in d.glob("failed/*/*.error.txt"))
        assert not list(d.rglob("*.tmp"))
        left = json.loads((d / "attempts.json").read_text()) if (d / "attempts.json").exists() else {}
        left.pop("boot", None)
        return started, there("inbox"), there("done"), there("failed"), why, left
started, *files, why, left = queue("kill", starts=4)  # 3 restarts by Docker
assert files == [[], ["mia/2", "zoe/1"], ["mia/1"]] and "3 attempts" in why and left == {}, (started, files, why)
assert started == [["mia 1"], ["mia 2", "zoe 1", "mia 1"], ["mia 1"], []], started  # last after its first attempt
# The same three kills, but it was the power: the part is healthy
started, *files, why, left = queue("kill", boots=["one", "two", "three", "calm"])
assert files == [[], ["mia/1", "mia/2", "zoe/1"], []] and left == {}, (started, files, why)
assert queue("kill", boots=["one", "two", "two", "two", "two"])[3] == ["mia/1"]  # still set aside after a power cut
assert queue("calm", age=-7200)[2] == ["mia/1", "mia/2", "zoe/1"]  # received while the clock was 2 h ahead
assert queue("calm", age=5)[1] == ["mia/1", "mia/2", "zoe/1"]  # just received: may still be growing
with tempfile.TemporaryDirectory() as d:
    boot, T.DATA, T.INBOX, T.DONE = T.BOOT, Path(d), Path(d) / "inbox", Path(d) / "done"
    part = T.INBOX / "mia/2026-12-20_09-00-00 1.m4a"
    key, counts = str(part.relative_to(T.INBOX)), T.DATA / "attempts.json"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x")
    T.BOOT, seen = "one", []
    T.handle("mia", part, {key: 1}, lambda: seen.append(counts.read_text()))
    counts.write_text(seen[0])
    assert {k: n for k, n in json.loads(seen[0]).items() if isinstance(n, int)} == {key: 2}  # how the earlier version reads it
    assert T.read_attempts() == {key: 2}
    T.BOOT = None  # cannot be read: as before
    assert T.read_attempts() == {key: 2}
    T.BOOT = "two"
    assert T.read_attempts() == {}
    counts.write_text(json.dumps({key: 2}))  # written by the earlier version
    assert T.read_attempts() == {key: 2}
    for damaged in ("", "{", "[]", "3", "null", '"boot"', "\0" * 40):
        counts.write_text(damaged)
        assert T.read_attempts() == {}, damaged
    counts.write_bytes(b"\xff\xfe")
    assert T.read_attempts() == {}
    T.BOOT = boot
started, *files, why, left = queue("full", rounds=9)
assert files == [[], ["mia/1", "mia/2", "zoe/1"], []] and len(started[0]) == 12 and left == {}, (started, files)
assert queue("full", rounds=6)[1:4] == (["mia/1", "mia/2", "zoe/1"], [], [])  # after three tries, all still waiting
assert queue("full-everywhere", rounds=9)[1:4] == ([], ["mia/1", "mia/2", "zoe/1"], [])
started, *files, why, left = queue("memory", rounds=8)  # an attempt each time
assert files == [[], ["mia/2", "zoe/1"], ["mia/1"]] and started[0].count("mia 1") == 3 and left == {}, (started, files)
started, *files, why, left = queue("bad")
assert files == [[], ["mia/2", "zoe/1"], ["mia/1"]] and why == "ValueError: not audio\n", (started, files, why)
for name, reason, tries in (("r\udce93", "UnicodeEncodeError", 0),  # not UTF-8 (byte E9): no work done for nothing
                            ("a" * 220 + "3", "not audio", 1),      # 245 bytes: just room for .error.txt
                            ("a" * 230 + "3", "", 1)):              # 255 bytes, the most: no room for it
    started, *files, why, left = queue("name", starts=2, more=[f"mia/{name}"])
    assert files == [[], ["mia/1", "mia/2", "zoe/1"], ["mia/3"]] and left == {}, (name, files, left)
    assert (reason in why if reason else not why) and sum(s.count("mia 3") for s in started) == tries, (name, why, started)
started, *files, why, left = queue("stop", starts=5)  # stopping the service is not a failed attempt
assert files == [["mia/1", "mia/2", "zoe/1"], [], []] and not any(left.values()), (started, files, left)
print("ok queue")

# While a part is being transcribed for minutes, what arrives is forced to the disk, once, and stays where it is
LONG = """
import os, sys, threading, time, types
from pathlib import Path
fw = types.ModuleType("faster_whisper"); fw.WhisperModel = lambda *a, **k: None; sys.modules["faster_whisper"] = fw
import transcriber as t
t.load_diarizer, t.POLL_S, t.FSYNC_S, real, synced = lambda: None, 0.1, 0.05, os.fsync, []
def fsync(fd):
    synced.append(os.readlink(f"/proc/self/fd/{fd}")); real(fd)
os.fsync = fsync
def process(path, *_):
    new = path.with_name("2026-12-20_10-00-00 1.m4a")
    new.write_bytes(b"x")
    asked = [new.with_name("erase-1.json"), new.parents[1] / "erase-2.json"]
    for f in asked:
        f.write_text("{}")
    (new.parent / "gone.m4a").symlink_to("nowhere")
    time.sleep(1)
    print(synced.count(str(new)), synced.count(str(path)), new.exists(), *(synced.count(str(f)) for f in asked), flush=True)
    os._exit(0)
t.process = process
t.main()
"""
if sys.platform == "linux":
    with tempfile.TemporaryDirectory() as d:
        path = Path(d).resolve() / "inbox/mia/2026-12-20_09-00-00 1.m4a"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x")
        os.utime(path, (datetime.now().timestamp() - 99,) * 2)
        r = subprocess.run([sys.executable, "-c", LONG], capture_output=True, text=True,
                           timeout=60, env={**os.environ, "DATA_DIR": str(path.parents[2]), "PYTHONPATH": str(Path(__file__).parent)})
        assert r.stdout == "1 1 True 1 1\n", (r.stdout, r.stderr)
print("ok on the disk")

# A transcript is complete or absent under its name, even if the power goes while it is written
KILLED = """
import os, sys, transcriber as t
from pathlib import Path
t.os.fsync = lambda fd: os._exit(137)
t.write(Path(sys.argv[1]), "x" * 100000)
"""
with tempfile.TemporaryDirectory() as d:
    out = Path(d) / "a.json"
    r = subprocess.run([sys.executable, "-c", KILLED, str(out)], env={**os.environ, "PYTHONPATH": str(Path(__file__).parent)})
    assert r.returncode == 137 and not out.exists() and not list(Path(d).glob("*.json"))
    T.write(Path(d) / ("a" * 250 + ".json"), "x")  # as long as a name can be
    out.write_bytes(b'{"text":"\xc3')  # cut in the middle of an accent by an older version
    T.write(out, "é")
    assert out.read_text() == "é"
print("ok write")
