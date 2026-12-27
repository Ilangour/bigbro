"""BigBro: transcribes (faster-whisper) and assigns speakers (pyannote) for each
stable recording in data/inbox. One file at a time.

Each user (owner) has their own folder everywhere: inbox/<owner>/ (where their login can
upload, webdav/httpd.conf), transcripts/<owner>/, done/<owner>/, failed/<owner>/ and
voices/<owner>/<name>/. Files at the top of inbox/ belong to DEFAULT_OWNER (the single-user
login of earlier installs)."""
import errno
import json
import logging
import os
import re
import shutil
import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", "/data"))
INBOX, OUT, DONE, FAILED = DATA / "inbox", DATA / "transcripts", DATA / "done", DATA / "failed"
VOICES = DATA / "voices"  # voices/<owner>/<name>/*.m4a: samples where <name> speaks alone
DEFAULT_OWNER = os.environ.get("DEFAULT_OWNER", "me")
OWNER = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")  # same rule as infra/compose/add-user.sh
# ponytail: cosine similarity threshold set by hand; recalibrate on real days.
VOICE_THRESHOLD = float(os.environ.get("VOICE_THRESHOLD", "0.6"))
# Two known voices closer than this to the same speaker: no name rather than a wrong one.
VOICE_MARGIN = float(os.environ.get("VOICE_MARGIN", "0.10"))
MIN_SPEECH_S = 5.0  # a voice heard for less gets no name: its embedding says little
UNHEARD_S = 3.0  # speech without any word for longer than this is reported (the filter bridges 2 s silences)
# Sensitivity of the Silero silence filter (faster-whisper default 0.5): lower = keeps faint voices
# (phone in a pocket, low voice), at the cost of a few possible hallucinations on noise.
VAD_THRESHOLD = float(os.environ.get("VAD_THRESHOLD", "0.35"))
# Whisper retries a doubtful passage by random sampling (temperature fallback, which avoids loops):
# a fixed seed makes the same file always give the same text, so two runs can be compared.
SEED = int(os.environ.get("WHISPER_SEED", "0"))
THREADS = int(os.environ.get("THREADS", "6"))  # leaves cores free so the machine stays usable
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")  # bench: phone-sized models (small, base)
# Same files as pyannote/speaker-diarization-community-1 (compared by SHA-256), without its access form:
# no Hugging Face account needed. Licence CC-BY-4.0. Pinned: a change there cannot reach us.
DIAR_MODEL = "pyannote-community/speaker-diarization-community-1"
DIAR_REVISION = "8a527374977391da736e0daaef26855d949d9685"
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus"}
POLL_S = 30
SPLIT_S = int(os.environ.get("SPLIT_S", 900))  # duration of one part: PART_S in app/logic.js, Audio Memos "Split" setting
TICK_S = 24 * 3600  # time left to change one's mind before an audio is deleted
PART_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d \d{1,4}\.m4a")  # partName in app/logic.js
try:
    BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()  # another one each time the computer starts
except OSError:
    BOOT = None
MAX_ATTEMPTS = 3  # a recording that stops the process (memory limit) this many times is set aside
PASSING = {errno.ENOSPC, errno.EDQUOT, errno.EIO}  # the disk's fault, not the recording's: tried again later
MIN_FREE = 50_000_000  # bytes: below, no hours of computing for a transcript that could not be written
FSYNC_S = 5  # a recording received is forced to the disk within this time
STABLE_S = 30  # Apache shows a file only once fully received (webdav/httpd.conf): a short margin is enough

log = logging.getLogger("transcriber")


def assign_speakers(segments, turns):
    """Gives each segment the speaker whose speech turns (start, end, speaker) overlap its
    interval the most; None if there is no overlap."""
    # ponytail: a single speaker per Whisper segment (up to ~30 s). Splitting where the
    # voice changes was tried on 25/12 with the word times of transcribe(): 6 segments in 40 min, and
    # "true spk." cannot judge it, the corrections holding one speaker per segment too.
    for seg in segments:
        overlap = {}
        for start, end, speaker in turns:
            o = min(end, seg["end"]) - max(start, seg["start"])
            if o > 0:
                overlap[speaker] = overlap.get(speaker, 0) + o
        seg["speaker"] = max(overlap, key=overlap.get) if overlap else None
    return segments


def unheard(heard, words, longest=UNHEARD_S):
    """Parts of the voice filter's intervals (start, end) without any word (start, end) for longer
    than `longest` seconds: speech probably too far or too low to be written."""
    gaps = []
    for start, end in heard:
        t = start
        for a, b in sorted(w for w in words if w[1] > start and w[0] < end) + [(end, end)]:
            if a - t > longest:
                gaps.append([round(t, 2), round(a, 2)])
            t = max(t, b)
    return gaps


def joined(spans, gap=1.5):
    """Intervals [start, end] less than `gap` seconds apart make one, in order. A person who speaks breathes and
    hesitates: at 0.5 s a far voice came in scraps of a few seconds, too short for the phone to show."""
    out = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def second_ear(diarizer, audio):
    """Where pyannote hears speech in the whole file, the voices too faint for the voice filter included: its
    segmentation alone, without the voice embeddings (6 s for 10 min). A noise with the rhythm of speech deceives it."""
    import numpy as np
    import torch
    spans, step = [], 1800 * 16000  # half an hour at a time: a recording of several hours must fit in memory
    for at in range(0, len(audio), step):
        seg = diarizer.get_segmentations({"waveform": torch.from_numpy(audio[at:at + step])[None], "sample_rate": 16000})
        count = diarizer.speaker_count(seg, diarizer._segmentation.model.receptive_field, warm_up=(0.0, 0.0))
        edges = np.flatnonzero(np.diff(np.r_[0, count.data[:, 0] > 0, 0]))
        spans += [(at / 16000 + count.sliding_window[a].middle, at / 16000 + count.sliding_window[b - 1].middle)
                  for a, b in zip(edges[::2], edges[1::2])]
    return joined(spans)


def name_speakers(labels, embeddings, voices, threshold, margin=0.0, seconds=None):
    """For each speaker in the file, the closest known voice (cosine similarity) if it reaches the
    threshold, the second one is not within the margin, and the speaker was heard for MIN_SPEECH_S
    (seconds: {label: seconds of speech}). Returns {label: (name or None,
    similarity or None, [(similarity, voice), ...] from the closest)}."""
    import numpy as np
    names = {}
    for label, emb in zip(labels, embeddings):
        close = []
        if not np.isnan(emb).any():
            emb = emb / np.linalg.norm(emb)
            close = sorted(((float(emb @ ref), name) for name, ref in voices.items()), reverse=True)
        sure = close and close[0][0] >= threshold and (len(close) < 2 or close[0][0] - close[1][0] >= margin) \
            and (seconds is None or seconds.get(label, 0) >= MIN_SPEECH_S)
        names[label] = (close[0][1] if sure else None, close[0][0] if close else None, close)
    return names


def speech_spans(segments, total, pad=1.0):
    """Merged (start, end) intervals around the transcribed segments, with a margin: the only
    parts of the file worth diarizing (pyannote computes voice embeddings on silence too).
    The whole file when speech fills more than half of it: little time to save, and on a
    talkative 30 min part, speech-only diarization merged two people into one."""
    spans = []
    for seg in sorted(segments, key=lambda s: s["start"]):
        a, b = max(0.0, seg["start"] - pad), min(total, seg["end"] + pad)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    # ponytail: 50% set from two real parts (x4.5 faster at 22% speech, same speakers on 95%);
    # recheck on more days if speakers look merged.
    return spans if sum(b - a for a, b in spans) <= total / 2 else [[0.0, total]]


def to_file_time(t, spans):
    """Time t in the speech-only audio (spans put end to end) -> time in the file."""
    offset = 0.0
    for a, b in spans:
        if t <= offset + (b - a):
            return a + (t - offset)
        offset += b - a
    return spans[-1][1] if spans else t


def diarize(diarizer, audio):
    import torch
    return diarizer({"waveform": torch.from_numpy(audio)[None], "sample_rate": 16000})


def load_voices(diarizer, folder):
    """Mean (normalised) embedding of each known voice in folder (voices/<owner>), from its
    samples. In each sample, the speaker who talks the longest is kept."""
    import numpy as np
    from faster_whisper import decode_audio
    voices = {}
    for folder in sorted(p for p in folder.glob("*") if p.is_dir()):
        embs = []
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() not in AUDIO_EXT:
                continue
            try:
                out = diarize(diarizer, decode_audio(str(f), sampling_rate=16000))
            except Exception:  # one bad sample must not stop the recordings
                log.exception("Voice sample skipped: %s", f)
                continue
            labels = out.speaker_diarization.labels()
            if labels:
                top = out.speaker_diarization.chart()[0][0]
                embs.append(out.speaker_embeddings[labels.index(top)])
        if embs:
            ref = np.mean(embs, axis=0)
            voices[folder.name] = ref / np.linalg.norm(ref)
            log.info("Known voice: %s (%d sample(s))", folder.name, len(embs))
    return voices


def part_seconds(out, stem):
    """Length of the parts of a split recording, measured on its part 1 already transcribed
    (Audio Memos and the app may not split alike), else SPLIT_S. Rounded to the minute: the
    files run a second over the setting (1801 s for 30 min)."""
    for name in (f"{stem} 1.json", f"{stem} 01.json"):
        try:
            return round(json.loads((out / name).read_text())["audio_seconds"] / 60) * 60
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return SPLIT_S


def started_at(path, out=None, seconds=None):
    """Start time deduced from the name, else None.
    "2026-12-08_09-08-36 15.m4a" = 15th part of a split recording: its start + 14 parts, unless
    it arrived later than that (given its length in `seconds`): the recording was paused (a call,
    lunch: 1 h 20 on 14/12), so the part ended when it arrived; or it was only sent late, and the hour inside
    the file says so. Local time, as in the name (TZ)."""
    try:
        start = datetime.strptime(path.stem[:19], "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None
    part = path.stem[19:].strip()
    if not part.isdigit() or int(part) < 2:
        return start
    out = out or OUT
    earliest = start + timedelta(seconds=(int(part) - 1) * part_seconds(out, path.stem[:19]))
    for name in (f"{path.stem[:19]} {int(part) - 1}.json", f"{path.stem[:19]} {int(part) - 1:02d}.json"):
        try:  # never before the end of the previous part, which a pause may have pushed later
            prev = json.loads((out / name).read_text())
            earliest = max(earliest, datetime.fromisoformat(prev["started_at"]) + timedelta(seconds=prev["audio_seconds"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if seconds is None or on_time(path, earliest, seconds) or held_back(path, DONE / out.name):
        return earliest
    # ponytail: without a known hour in the file, a short upload delay still dates the part late by it (seen: a few
    # minutes); an iPhone may write another one: read a real file of its own
    return max(earliest, datetime.fromtimestamp(path.stat().st_mtime) - timedelta(seconds=seconds))


def on_time(path, start, seconds):
    """True if the hour the phone wrote in the file agrees with this start: no pause, whenever it arrived. It is the
    creation time of the mvhd box, in UTC: the end of the part on Android; its start is accepted too."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - 2_000_000))  # written last
            _, found, box = f.read().rpartition(b"mvhd")
        if not found:
            return False
        made = int.from_bytes(box[4:12] if box[0] else box[4:8], "big") - 2082844800  # seconds since 1904
        return any(abs(made - start.timestamp() - late) < 120 for late in (0, seconds))
    except (OSError, IndexError, ValueError, OverflowError):  # cut file, year without a timestamp
        return False


def held_back(path, done):
    """True if iOS held the upload, so its arrival says nothing of when the part ended: other
    parts of the recording arrived with it (10/12: 7 parts at 19:25), or a later part before it."""
    arrived, part = path.stat().st_mtime, int(path.stem[19:])
    for other in {*path.parent.glob(f"{path.stem[:19]} *"), *done.glob(f"{path.stem[:19]} *")}:
        n = other.stem[19:].strip()
        if other != path and n.isdigit() and other.suffix.lower() in AUDIO_EXT:
            t = other.stat().st_mtime
            if abs(t - arrived) < 120 or (int(n) > part and t < arrived):
                return True
    return False


def onnx_embeddings(pipeline):
    """Runs pyannote's speaker-embedding network (98% of diarization time) in ONNX Runtime:
    2.8x faster on CPU for the same embeddings (cosine 1.0). Exported in memory at startup;
    PyTorch stays in use if anything fails, and for calls without weights."""
    import io
    import torch
    try:
        import onnxruntime as ort
        model = pipeline._embedding.model_
        torch_resnet = model.resnet

        class Export(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.r = torch_resnet

            def forward(self, fbank, weights):
                return self.r(fbank, weights=weights)[1]

        example = (torch.zeros(2, 998, 80), torch.ones(2, 589))  # 10 s window; any size works
        buf = io.BytesIO()
        torch.onnx.export(Export().eval(), example, buf, input_names=["fbank", "weights"], output_names=["emb"],
                          dynamic_axes={"fbank": {0: "b", 1: "t"}, "weights": {0: "b", 1: "f"}, "emb": {0: "b"}},
                          opset_version=17, dynamo=False)
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = THREADS, 1
        session = ort.InferenceSession(buf.getvalue(), options, providers=["CPUExecutionProvider"])

        class OnnxResNet(torch.nn.Module):
            embed_dim = torch_resnet.embed_dim  # read by pyannote when nobody speaks (np.zeros((0, dim)))

            def forward(self, fbank, weights=None):
                if weights is None:
                    return torch_resnet(fbank)
                emb = session.run(None, {"fbank": fbank.numpy(), "weights": weights.numpy().astype("float32")})[0]
                return None, torch.from_numpy(emb)

        model.resnet = OnnxResNet()
        log.info("Speaker embeddings: ONNX Runtime")
    except Exception as e:
        log.warning("Speaker embeddings stay on PyTorch (%s: %s)", type(e).__name__, e)


def load_diarizer():
    """Pipeline pyannote, or None (with the reason in the logs) if it cannot be loaded."""
    try:
        import torch
        from pyannote.audio import Pipeline
        torch.set_num_threads(THREADS)
        pipeline = Pipeline.from_pretrained(DIAR_MODEL, revision=DIAR_REVISION)
        onnx_embeddings(pipeline)
        log.info("Diarization ready: %s", DIAR_MODEL)
        return pipeline
    except Exception as e:  # network, disk…
        log.error("NO DIARIZATION: could not load %s (%s: %s). "
                  "Transcribing without speakers.", DIAR_MODEL, type(e).__name__, e)
        return None


def pending():
    """(owner, recording) for each audio file of the inbox, its top level being DEFAULT_OWNER's."""
    for path in sorted(INBOX.glob("*")) + sorted(INBOX.glob("*/*")):
        owner = DEFAULT_OWNER if path.parent == INBOX else path.parent.name
        if path.is_file() and path.suffix.lower() in AUDIO_EXT and not path.name.startswith(".") \
                and OWNER.fullmatch(owner):
            yield owner, path


def move_to_owner_folders():
    """Installs from before owners kept everything at the top of transcripts/, done/, failed/
    and voices/<name>/: moved once into DEFAULT_OWNER's folders (mtimes kept, the index follows)."""
    for top in (OUT, DONE, FAILED):
        for f in [p for p in top.glob("*") if p.is_file()]:
            (top / DEFAULT_OWNER).mkdir(parents=True, exist_ok=True)
            f.rename(top / DEFAULT_OWNER / f.name)
    # A voice folder holds audio, an owner folder holds folders. All leave under a temporary name before the first comes
    # back: a voice may bear the owner's name (voices/ilan/ -> voices/ilan/ilan/), and must not take the others with it.
    voices = [p for p in VOICES.glob("*") if p.is_dir() and any(f.suffix.lower() in AUDIO_EXT for f in p.iterdir())]
    moving = [p.rename(VOICES / f".moving-{p.name.removeprefix('.moving-')}") for p in voices]  # already so: a cut run
    for p in moving:
        name = p.name.removeprefix(".moving-")
        (VOICES / DEFAULT_OWNER).mkdir(parents=True, exist_ok=True)
        p.rename(VOICES / DEFAULT_OWNER / name)
        log.info("Moved voice %s to voices/%s/", name, DEFAULT_OWNER)


# --- What each person asks from the app: which audio to keep, what to erase -----------------
# The app writes in their upload folder: settings.json {"audio": "keep" or "delete", "since": date or null,
# "keep": [names]} and erase-*.json {"names": [names]}. audios.json tells it what is here.
# Without settings nothing is ever deleted. data/leaving/<owner>.json {name: time} keeps since when each audio has to
# leave: every deletion can be called off for TICK_S, whatever made it due.

def upload_folder(owner):
    """Same rule as dashboard.py: the top of the inbox is for the single-user login."""
    return INBOX / owner if (INBOX / owner).is_dir() else INBOX


def upload_folders(owner):
    """All those whose files are theirs: a phone paired before add-user.sh still sends to the top of the inbox."""
    return [INBOX / owner] + ([INBOX] if owner == DEFAULT_OWNER else [])


def write(path, text):
    """Only if it changed, and never half-written, even if the power goes."""
    if path.exists() and path.read_bytes() == text.encode():  # bytes: the old file may be cut in the middle of an accent
        return
    tmp = path.with_name("write.tmp")  # not longer than the name itself, which may be at the limit
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def names_in(kind, owner):
    """Names kept in data/<kind>/<owner>.txt: "erased" (audio and text) or "deleted" (audio only)."""
    try:
        return set((DATA / kind / f"{owner}.txt").read_text(errors="replace").splitlines()) - {""}
    except FileNotFoundError:
        return set()


def remember(kind, owner, names):
    """Adds names there. Whole lines only, on the disk when it returns: dashboard.py takes a cut or empty name for
    a recording of any date. A last line cut by an earlier version is dropped: what asked for it is asked again."""
    if not names:
        return
    (DATA / kind).mkdir(exist_ok=True)
    file = DATA / kind / f"{owner}.txt"
    known = file.read_text(errors="replace").split("\n")[:-1] if file.exists() else []
    write(file, "".join(f"{n}\n" for n in dict.fromkeys([*known, *names]) if n))


def erase(owner):
    """Erases the recordings asked for, audio and text. The search index follows the transcripts, the
    dashboard and the backup follow data/erased. A part that arrives later is dropped too (main)."""
    folders = upload_folders(owner)
    for request in sorted(f for folder in folders for f in folder.glob("erase-*.json")):
        try:
            names = [n for n in json.loads(request.read_text())["names"] if isinstance(n, str) and PART_NAME.fullmatch(n)]
        except (ValueError, KeyError, TypeError):
            names = []
        remember("erased", owner, names)
        for name in names:
            stem = name.removesuffix(".m4a")
            for f in (*(folder / name for folder in folders), DONE / owner / name, FAILED / owner / name,
                      FAILED / owner / f"{name}.error.txt", OUT / owner / f"{stem}.json", OUT / owner / f"{stem}.txt"):
                f.unlink(missing_ok=True)
        request.unlink()  # last: a crash before this starts again
        if not names:  # the app never asks for nothing
            log.warning("A request to erase from %s named no recording: nothing was erased", owner)
            continue
        log.info("Erased at the request of %s: %d recording(s)", owner, len(names))


def settings_of(owner):
    """(delete after transcription?, only what was transcribed since this time, names to keep).
    Anything unclear means keep."""
    try:
        s = json.loads((upload_folder(owner) / "settings.json").read_text())
        since = datetime.fromisoformat(s["since"]).timestamp() if s.get("since") else 0
        keep = s.get("keep", [])
        if not isinstance(keep, list) or not all(isinstance(n, str) for n in keep):
            raise ValueError("keep is not a list of names")
        return s.get("audio") == "delete", since, set(keep)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False, 0, set()


_transcripts = {}  # path -> what transcript_of() returns: not read again at each round


def transcript_of(path):
    """(time it was written, start, seconds, has it a text?, name of its audio) of a complete transcript, else None."""
    try:
        mtime = path.stat().st_mtime
        if _transcripts.get(path, (None,))[0] != mtime:
            d = json.loads(path.read_text())
            if not isinstance(d["segments"], list):
                return None
            _transcripts[path] = (mtime, d["started_at"], d["audio_seconds"], bool(d["segments"]), d.get("source"))
        return _transcripts[path]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def leaving_since(owner, now):
    """{name: time this audio was first seen having to leave}. What cannot be read, or is not in the past, is left
    out: its 24 h start again."""
    try:
        seen = json.loads((DATA / "leaving" / f"{owner}.json").read_text())
        return {n: t for n, t in seen.items() if type(t) in (int, float) and t <= now}
    except (OSError, ValueError, AttributeError):
        return {}


def expire(owner, now=None):
    """Deletes the audio that has had to leave for more than TICK_S: this person chose so, did not tick it, and its
    own transcript has some text. Returns the names whose audio must not be in the backup."""
    now = now or time.time()
    delete, since, keep = settings_of(owner)
    seen = leaving_since(owner, now)
    here, leaving, fresh, gone = [], {}, [], []
    audio = [f for f in sorted((DONE / owner).glob("*")) if f.suffix.lower() in AUDIO_EXT]
    stems = [f.stem for f in audio]
    for f in audio:
        done = transcript_of(OUT / owner / f"{f.stem}.json")
        if done and done[4] != f.name and (done[4] is not None or stems.count(f.stem) > 1):
            done = None  # the text of another audio: "a.m4a" says nothing of "a.wav"
        text = done and done[3]
        end = None
        if delete and text and f.name not in keep and done[0] >= since:
            first = seen.get(f.name, now)
            end = max(done[0], first) + TICK_S
            if now > end:
                gone.append(f)
            else:
                leaving[f.name] = first
                if now - done[0] <= TICK_S:  # else it only waits because the choice is recent: still in the backup
                    fresh.append(f.name)
        # For an empty transcript, "transcribed" would make an older app announce a deletion.
        here.append({"name": f.name, "start": done and done[1], "seconds": done and done[2],
                     "transcribed": round(done[0] * 1000) if text else None,
                     "leaves": end and round(end * 1000), "empty": bool(done and not text)})
    try:
        if leaving or gone or (DATA / "leaving" / f"{owner}.json").exists():
            (DATA / "leaving").mkdir(exist_ok=True)
            write(DATA / "leaving" / f"{owner}.json", json.dumps(leaving))  # ASCII: a name may not be valid UTF-8
    except OSError as e:  # no trace of the choice, no deletion
        log.warning("No audio deleted for %s: data/leaving cannot be written (%s)", owner, e.strerror)
        gone = []
    if gone:
        remember("deleted", owner, [f.name for f in gone])
        for f in gone:
            f.unlink()
        names = {f.name for f in gone}
        here = [a for a in here if a["name"] not in names]
        log.info("Audio deleted after transcription for %s: %d", owner, len(gone))
    write(upload_folder(owner) / "audios.json", json.dumps({"audios": here}, ensure_ascii=False))
    return fresh + sorted(names_in("deleted", owner) - {a["name"] for a in here})


def backup_patterns(owner, audio, erased):
    """What backup.sh leaves out, and takes out of the earlier backups (restic exclude patterns)."""
    quoted = lambda n: re.sub(r"([\\*?\[\]])", r"\\\1", n).replace("$", "$$")
    inbox = [f"inbox/{owner}"] + (["inbox"] if owner == DEFAULT_OWNER else [])
    for name in audio + erased:
        yield from (f"{d}/{quoted(name)}" for d in [f"done/{owner}", f"failed/{owner}", *inbox])
    for name in erased:
        yield from (f"transcripts/{owner}/{quoted(name.removesuffix('.m4a'))}{ext}" for ext in (".json", ".txt"))


def drop_cut_uploads(owner):
    """What Apache leaves of an upload when it is killed: hidden, never finished (the phone sends the part again)."""
    for f in [f for folder in upload_folders(owner) for f in folder.glob(".davfs.tmp*")]:
        try:
            if f.is_file() and time.time() - f.stat().st_mtime > 24 * 3600:
                f.unlink()
                log.info("Leftover of a cut upload deleted")
        except OSError as e:
            log.warning("Leftover of a cut upload not deleted (%s)", e.strerror)


def tidy():
    """Applies the choices of everyone. A problem with one person never stops the others."""
    out, complete = [], True
    for owner in sorted({DEFAULT_OWNER, *(p.name for p in INBOX.glob("*") if p.is_dir() and OWNER.fullmatch(p.name))}):
        try:
            erase(owner)
            drop_cut_uploads(owner)
            out += backup_patterns(owner, expire(owner), sorted(names_in("erased", owner)))
        except Exception:
            log.exception("Could not apply the choices of %s", owner)
            complete = False
    if complete:  # else the previous list stays
        try:
            write(DATA / "backup-exclude.txt", "".join(f"{line}\n" for line in out))
        except OSError:  # disk full: next round
            log.exception("Could not write what the backup leaves out")


def transcribe(whisper, audio, chunks):
    """Whisper's segments on the speech chunks of the voice filter, with "words" [(start, end)].
    Same text as whisper.transcribe(vad_filter=True). Its word_timestamps=True is not used: it also
    moves the 30 s window to the last word, which changes the text. The words are aligned afterwards,
    on what the encoder computed for the same window."""
    from itertools import groupby
    import numpy as np
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.transcribe import SpeechTimestampsMap
    from faster_whisper.vad import collect_chunks

    speech = np.concatenate(collect_chunks(audio, chunks)[0])
    encoded = None

    def encode(features):
        nonlocal encoded
        encoded = type(whisper).encode(whisper, features)
        return encoded
    whisper.encode = encode
    # condition_on_previous_text=False avoids "Merci. Merci. Merci." loops.
    # No hotwords: on noisy speech Whisper copied the name list in a loop (bench 13/12: 38 repeats with, 0 without)
    found, info = whisper.transcribe(speech, language="fr", condition_on_previous_text=False)
    tokenizer = Tokenizer(whisper.hf_tokenizer, whisper.model.is_multilingual, task="transcribe", language="fr")
    options, in_file = info.transcription_options, SpeechTimestampsMap(chunks, 16000)
    segments, last = [], 0.0
    for seek, window in groupby(found, key=lambda s: s.seek):  # lazy: `encoded` is this window's
        features, window = encoded, list(window)
        aligned = [{"seek": seek, "start": s.start, "end": s.end, "tokens": s.tokens} for s in window]
        frames = min(whisper.feature_extractor.nb_max_frames, len(speech) // whisper.feature_extractor.hop_length - seek)
        try:
            last = whisper.add_word_timestamps([aligned], tokenizer, features, frames, options.prepend_punctuations,
                                               options.append_punctuations, last)
        except Exception as e:  # e.g. a last window of 10 ms (faster-whisper #1460). Only `unheard` needs the words:
            # never lose the text for them, not even on a MemoryError
            log.warning("Words not aligned after %.0f s of speech, segment bounds used (%s)", seek / 100, type(e).__name__)
        for s, a in zip(window, aligned):
            if not any(c.isalnum() for c in s.text):  # "..." = noise taken for speech
                continue
            start, end = in_file.get_original_time(s.start), in_file.get_original_time(s.end, is_end=True)
            words = []
            for w in a.get("words", []):
                chunk = in_file.get_chunk_index((w["start"] + w["end"]) / 2)
                words.append((in_file.get_original_time(w["start"], chunk), in_file.get_original_time(w["end"], chunk)))
            segments.append({"start": round(start, 2), "end": round(end, 2),
                             "speaker": None, "text": s.text.strip(), "words": words or [(start, end)]})
    return segments


def process(path, whisper, diarizer, voices, out=None):
    out = out or OUT
    import numpy as np
    from faster_whisper import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    import ctranslate2
    ctranslate2.set_random_seed(SEED)
    t0 = time.monotonic()
    audio = decode_audio(str(path), sampling_rate=16000)  # decoded only once, for both models
    seconds = len(audio) / 16000
    chunks = get_speech_timestamps(audio, VadOptions(threshold=VAD_THRESHOLD))
    segments = transcribe(whisper, audio, chunks) if chunks else []
    heard = [(c["start"] / 16000, c["end"] / 16000) for c in chunks]
    words = [w for s in segments for w in s.pop("words")]
    missed = unheard(heard, words)
    t1 = time.monotonic()

    speakers = {}
    if diarizer and segments:
        # Speech as the VAD hears it, not Whisper's segment bounds: a segment can stretch over
        # 18 min of silence ("donc voilà..." 495 -> 1564 s), which made a silent file diarized whole.
        spans = speech_spans([{"start": a, "end": b} for a, b in heard], seconds)
        speech = np.concatenate([audio[int(a * 16000):int(b * 16000)] for a, b in spans])
        result = diarize(diarizer, speech)
        labels = result.speaker_diarization.labels()
        # "exclusive" = no overlapping speakers: meant by pyannote for alignment with a text
        turns = [(to_file_time(turn.start, spans), to_file_time(turn.end, spans), speaker)
                 for turn, _, speaker in result.exclusive_speaker_diarization.itertracks(yield_label=True)]
        spoken = {label: result.exclusive_speaker_diarization.label_duration(label) for label in labels}
        names = name_speakers(labels, result.speaker_embeddings, voices, VOICE_THRESHOLD, VOICE_MARGIN, spoken)
        # Embedding kept in the JSON: lets voices added later be recognised after the fact.
        # The two closest voices too, named or not: to set VOICE_MARGIN again without the audio.
        speakers = {label: {"name": names[label][0],
                            "similarity": None if names[label][1] is None else round(names[label][1], 3),
                            "closest": [[name, round(s, 3)] for s, name in names[label][2][:2]],
                            "seconds": round(spoken[label], 1),  # of speech alone
                            "embedding": [round(float(x), 5) for x in emb]}
                    for label, emb in zip(labels, result.speaker_embeddings)}
        assign_speakers(segments, [(a, b, names.get(who, (None,))[0] or who) for a, b, who in turns])
    t2 = time.monotonic()

    faint = {}
    if diarizer:
        try:
            # Heard by pyannote, without a word, and not already in `missed`
            gaps = unheard(second_ear(diarizer, audio), words + [tuple(m) for m in missed])
            faint = {"faint": gaps, "faint_seconds": round(sum(b - a for a, b in gaps), 2), "ear_seconds": round(time.monotonic() - t2, 2)}
        except Exception as e:  # never lose the transcript for it, not even on a MemoryError
            log.warning("%s: faint speech not looked for (%s: %s)", path.name, type(e).__name__, e)

    start = started_at(path, out, seconds)
    out.mkdir(parents=True, exist_ok=True)
    base = start or datetime.min  # undated name: the time shown is the offset in the file
    write(out / f"{path.stem}.txt", "".join(
        f"[{base + timedelta(seconds=s['start']):%H:%M:%S}] {s['speaker'] or '?'} : {s['text']}\n" for s in segments))
    # Last: for the index, the dashboard and expire(), the .json means the transcript is complete.
    write(out / f"{path.stem}.json", json.dumps({
        "source": path.name,
        "started_at": start.isoformat() if start else None,
        "audio_seconds": round(seconds, 2),
        "whisper_model": WHISPER_MODEL,
        "diarization_model": DIAR_MODEL if diarizer else None,
        "transcription_seconds": round(t1 - t0, 2),
        "diarization_seconds": round(t2 - t1, 2) if diarizer else None,
        "diarized_audio_seconds": round(len(speech) / 16000, 2) if speakers else None,
        "speakers": speakers,
        "unheard": missed,  # [[start, end], ...] in seconds: speech heard by the voice filter, not written
        "unheard_seconds": round(sum(b - a for a, b in missed), 2),
        **faint,  # "faint", same format: speech the voice filter did not hear, too far or too low, or a noise like speech
        "segments": segments,
    }, ensure_ascii=False, indent=2))
    log.info("%s: %.0f s of audio, transcription %.1f s (x%.2f), diarization %s, %d segments",
             path.name, seconds, t1 - t0, (t1 - t0) / max(seconds, 1e-9),
             f"{t2 - t1:.1f} s (x{(t2 - t1) / max(seconds, 1e-9):.2f})" if diarizer else "skipped",
             len(segments))


def read_attempts():
    """{path in the inbox: times it was started without an end}, kept on disk: the memory limit
    kills the process without a word. Forgotten once the computer has restarted: a power cut is not a failed attempt."""
    try:
        saved = json.loads((DATA / "attempts.json").read_text())
        if BOOT and saved.get("boot") not in (None, BOOT):
            return {}
        return {k: n for k, n in saved.items() if isinstance(n, int)}
    except (OSError, ValueError, AttributeError):
        return {}


def handle(owner, path, attempts, work):
    """Runs work() on a recording, then files it in done/ or failed/. It stays in the inbox, to be
    tried again, if the disk is at fault. Deleted only by expire() or erase(), if asked."""
    key, tried = str(path.relative_to(INBOX)), attempts.get(str(path.relative_to(INBOX)), 0)
    save = lambda: write(DATA / "attempts.json", json.dumps({**attempts, "boot": BOOT}))  # ASCII: a name may not be valid UTF-8
    error = None
    try:
        if tried >= MAX_ATTEMPTS:
            error = f"Set aside: {tried} attempts, none finished (memory limit?)"
            log.error("%s/%s: %s", owner, path.name, error)
        else:
            if shutil.disk_usage(DATA).free < MIN_FREE:
                raise OSError(errno.ENOSPC, "Almost no space left")
            attempts[key] = tried + 1
            save()  # before the work: nothing can be written after a kill
            try:
                path.name.encode()  # not UTF-8: no transcript can carry this name, known before hours of work
                work()
            except MemoryError:
                log.exception("Not enough memory for %s/%s (attempt %d)", owner, path.name, tried + 1)
                return
            except Exception as e:
                if isinstance(e, OSError) and e.errno in PASSING:
                    raise
                log.exception("Failed on %s/%s", owner, path.name)
                error = f"{type(e).__name__}: {e}"
        dest = (FAILED if error else DONE) / owner
        dest.mkdir(parents=True, exist_ok=True)
        if error:
            try:
                write(dest / f"{path.name}.error.txt", f"{error}\n")
            except OSError as e:
                if e.errno in PASSING:
                    raise
                log.warning("No .error.txt for %s/%s (%s)", owner, path.name, e.strerror)  # name too long
        shutil.move(path, dest / path.name)
        attempts.pop(key, None)
        save()
    except (OSError, SystemExit, KeyboardInterrupt) as e:
        attempts[key] = tried
        try:
            save()
        except OSError:  # needs no space; the counts are still in memory, written at the next attempt
            (DATA / "attempts.json").unlink(missing_ok=True)
        if not isinstance(e, OSError):
            raise
        log.warning("%s/%s waits, tried again later (%s: %s)", owner, path.name, type(e).__name__, e)


def to_disk(known):
    """Forces each new recording of the inbox, and each request to erase, to the disk, once: Apache does not, and the
    phone has already deleted its copy. Neither reads nor moves anything. known: those already done; returns those there now."""
    here = set()
    for path in [*(p for _, p in pending()), *INBOX.glob("erase-*.json"), *INBOX.glob("*/erase-*.json")]:
        try:
            st = path.stat()
            key = (path, st.st_ino, st.st_mtime_ns)
            here.add(key)
            if key in known:
                continue
            for p in (path, path.parent):
                fd = os.open(p, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except FileNotFoundError:  # erased, or already dealt with
            pass
        except OSError as e:  # once: a second fsync would say yes without having written anything
            log.warning("A file received may not be on the disk yet (%s)", e.strerror)
    return here


def keep_to_disk():
    """In its own thread: transcribing a part takes minutes."""
    known, pause = set(), threading.Event()
    while True:
        try:
            known = to_disk(known)
        except Exception as e:
            log.warning("Inbox not looked at (%s)", type(e).__name__)
        pause.wait(FSYNC_S)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.nice(10)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # docker stop: not an attempt that failed
    threading.Thread(target=keep_to_disk, daemon=True).start()
    move_to_owner_folders()  # first, before the models load: the RAG finds the files at their new place
    from faster_whisper import WhisperModel
    logging.getLogger("httpx").setLevel(logging.WARNING)  # otherwise one line per download request
    log.info("Loading %s (CPU, int8, %d threads)…", WHISPER_MODEL, THREADS)
    whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS)
    diarizer = load_diarizer()
    voices = {}  # owner -> known voices, loaded on their first recording (restart after adding a voice)
    log.info("Watching %s every %d s", INBOX, POLL_S)

    for f in OUT.glob("*/*.tmp"):  # the process was killed while writing: the recording is still in the inbox
        f.unlink()
    attempts = read_attempts()
    sizes = {}  # size seen at the previous poll
    while True:
        tidy()
        for key in [k for k in attempts if not (INBOX / k).exists()]:
            del attempts[key]
        # Those that already stopped the process come last: nobody waits for them.
        for owner, path in sorted(pending(), key=lambda p: attempts.get(str(p[1].relative_to(INBOX)), 0)):
            tidy()  # a part may take minutes: what was asked meanwhile comes first
            if not path.exists():
                continue
            if path.name in names_in("erased", owner):
                path.unlink()  # erased from the phone while it was on its way
                continue
            st = path.stat()
            # empty file = upload started but no data yet: never touched. abs(): received while the clock was ahead
            if st.st_size == 0 or sizes.get(path) != st.st_size or abs(time.time() - st.st_mtime) < STABLE_S:
                sizes[path] = st.st_size  # still uploading: look again next round
                continue
            sizes.pop(path)
            if not diarizer:  # no network at startup: try again
                diarizer = load_diarizer()

            def work():
                if diarizer and owner not in voices:
                    voices[owner] = load_voices(diarizer, VOICES / owner)
                process(path, whisper, diarizer, voices.get(owner, {}), OUT / owner)
            handle(owner, path, attempts, work)
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
