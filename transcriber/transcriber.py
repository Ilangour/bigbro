"""BigBro: transcribes (faster-whisper) and assigns speakers (pyannote) for each
stable recording in data/inbox. One file at a time.

Each user (owner) has their own folder everywhere: inbox/<owner>/ (where their login can
upload, webdav/httpd.conf), transcripts/<owner>/, done/<owner>/, failed/<owner>/ and
voices/<owner>/<name>/. Files at the top of inbox/ belong to DEFAULT_OWNER (the single-user
login of earlier installs)."""
import json
import logging
import os
import re
import shutil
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
TICK_S = 24 * 3600  # time left to tick the recordings to keep, once transcribed
PART_NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d \d{1,4}\.m4a")  # partName in app/logic.js
STABLE_S = 30  # Apache shows a file only once fully received (webdav/httpd.conf): a short margin is enough

log = logging.getLogger("transcriber")


def assign_speakers(segments, turns):
    """Gives each segment the speaker whose speech turns (start, end, speaker) overlap its
    interval the most; None if there is no overlap."""
    # ponytail: a single speaker per Whisper segment (up to ~30 s). If two people answer each
    # other within one segment, switch to word_timestamps=True and assign per word.
    for seg in segments:
        overlap = {}
        for start, end, speaker in turns:
            o = min(end, seg["end"]) - max(start, seg["start"])
            if o > 0:
                overlap[speaker] = overlap.get(speaker, 0) + o
        seg["speaker"] = max(overlap, key=overlap.get) if overlap else None
    return segments


def name_speakers(labels, embeddings, voices, threshold):
    """For each speaker in the file, the closest known voice (cosine similarity) if it
    reaches the threshold. Returns {label: (name or None, similarity or None)}."""
    import numpy as np
    names = {}
    for label, emb in zip(labels, embeddings):
        best, sim = None, None
        if not np.isnan(emb).any():
            emb = emb / np.linalg.norm(emb)
            for name, ref in voices.items():
                s = float(emb @ ref)
                if sim is None or s > sim:
                    best, sim = name, s
        names[label] = (best if sim is not None and sim >= threshold else None, sim)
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
            out = diarize(diarizer, decode_audio(str(f), sampling_rate=16000))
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
    lunch: 1 h 20 on 14/12), so the part ended when it arrived. Local time, as in the name (TZ)."""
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
    if seconds is None or held_back(path, DONE / out.name):
        return earliest
    # ponytail: a short upload delay still dates the part late by it (seen: a few minutes);
    # the app will name each part with its real start time
    return max(earliest, datetime.fromtimestamp(path.stat().st_mtime) - timedelta(seconds=seconds))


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
    # A voice folder holds audio, an owner folder holds folders. Via a temporary name: the voice
    # may bear the owner's name (voices/ilan/ -> voices/ilan/ilan/).
    for name in [p for p in VOICES.glob("*") if p.is_dir() and any(f.suffix.lower() in AUDIO_EXT for f in p.iterdir())]:
        moving = name.rename(VOICES / f".moving-{name.name}")
        (VOICES / DEFAULT_OWNER).mkdir(parents=True, exist_ok=True)
        moving.rename(VOICES / DEFAULT_OWNER / name.name)
        log.info("Moved voice %s to voices/%s/", name.name, DEFAULT_OWNER)


# --- What each person asks from the app: which audio to keep, what to erase -----------------
# The app writes in their upload folder: settings.json {"audio": "keep" or "delete", "since": date or null,
# "keep": [names]} and erase-*.json {"names": [names]}. audios.json tells it what is here.
# Without settings nothing is ever deleted.

def upload_folder(owner):
    """Same rule as dashboard.py: the top of the inbox is for the single-user login."""
    return INBOX / owner if (INBOX / owner).is_dir() else INBOX


def write(path, text):
    """Only if it changed, and never half-written."""
    if path.exists() and path.read_text() == text:
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def names_in(kind, owner):
    """Names kept in data/<kind>/<owner>.txt: "erased" (audio and text) or "deleted" (audio only)."""
    try:
        return set((DATA / kind / f"{owner}.txt").read_text().splitlines())
    except FileNotFoundError:
        return set()


def remember(kind, owner, names):
    (DATA / kind).mkdir(exist_ok=True)
    with open(DATA / kind / f"{owner}.txt", "a") as f:
        f.writelines(f"{n}\n" for n in names)


def erase(owner):
    """Erases the recordings asked for, audio and text. The search index follows the transcripts, the
    dashboard and the backup follow data/erased. A part that arrives later is dropped too (main)."""
    for request in sorted(upload_folder(owner).glob("erase-*.json")):
        try:
            names = [n for n in json.loads(request.read_text())["names"] if isinstance(n, str) and PART_NAME.fullmatch(n)]
        except (ValueError, KeyError, TypeError):
            names = []
        remember("erased", owner, names)
        for name in names:
            stem = name.removesuffix(".m4a")
            for f in (upload_folder(owner) / name, DONE / owner / name, FAILED / owner / name,
                      FAILED / owner / f"{name}.error.txt", OUT / owner / f"{stem}.json", OUT / owner / f"{stem}.txt"):
                f.unlink(missing_ok=True)
        request.unlink()  # last: a crash before this starts again
        log.info("Erased at the request of %s: %d recording(s)", owner, len(names))


def settings_of(owner):
    """(delete after transcription?, only what was transcribed since this time, names to keep).
    Anything unclear means keep."""
    try:
        s = json.loads((upload_folder(owner) / "settings.json").read_text())
        since = datetime.fromisoformat(s["since"]).timestamp() if s.get("since") else 0
        return s.get("audio") == "delete", since, set(s.get("keep", []))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False, 0, set()


_transcripts = {}  # path -> (mtime, start, seconds): not read again at each round


def transcript_of(path):
    """(time it was written, start, seconds) of a complete transcript, else None."""
    try:
        mtime = path.stat().st_mtime
        if _transcripts.get(path, (None,))[0] != mtime:
            d = json.loads(path.read_text())
            if not isinstance(d["segments"], list):
                return None
            _transcripts[path] = (mtime, d["started_at"], d["audio_seconds"])
        return _transcripts[path]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def expire(owner, now=None):
    """Deletes the audio transcribed more than TICK_S ago, if this person chose so and did not tick it.
    Never without its transcript. Returns the names whose audio must not be in the backup."""
    now = now or time.time()
    delete, since, keep = settings_of(owner)
    here, leaving, gone = [], [], []
    for f in sorted((DONE / owner).glob("*")):
        if f.suffix.lower() not in AUDIO_EXT:
            continue
        done = transcript_of(OUT / owner / f"{f.stem}.json")
        if delete and done and f.name not in keep and done[0] >= since:
            if now - done[0] > TICK_S:
                gone.append(f)
                continue
            leaving.append(f.name)
        here.append({"name": f.name, "start": done and done[1], "seconds": done and done[2],
                     "transcribed": done and round(done[0] * 1000)})
    if gone:
        remember("deleted", owner, [f.name for f in gone])
        for f in gone:
            f.unlink()
        log.info("Audio deleted after transcription for %s: %d", owner, len(gone))
    write(upload_folder(owner) / "audios.json", json.dumps({"audios": here}, ensure_ascii=False))
    return leaving + sorted(names_in("deleted", owner))


def backup_patterns(owner, audio, erased):
    """What backup.sh leaves out, and takes out of the earlier backups (restic exclude patterns)."""
    quoted = lambda n: re.sub(r"([\\*?\[\]])", r"\\\1", n).replace("$", "$$")
    inbox = [f"inbox/{owner}"] + (["inbox"] if owner == DEFAULT_OWNER else [])
    for name in audio + erased:
        yield from (f"{d}/{quoted(name)}" for d in [f"done/{owner}", f"failed/{owner}", *inbox])
    for name in erased:
        yield from (f"transcripts/{owner}/{quoted(name.removesuffix('.m4a'))}{ext}" for ext in (".json", ".txt"))


def tidy():
    """Applies the choices of everyone. A problem with one person never stops the others."""
    out, complete = [], True
    for owner in sorted({DEFAULT_OWNER, *(p.name for p in INBOX.glob("*") if p.is_dir() and OWNER.fullmatch(p.name))}):
        try:
            erase(owner)
            out += backup_patterns(owner, expire(owner), sorted(names_in("erased", owner)))
        except Exception:
            log.exception("Could not apply the choices of %s", owner)
            complete = False
    if complete:  # else the previous list stays
        write(DATA / "backup-exclude.txt", "".join(f"{line}\n" for line in out))


def process(path, whisper, diarizer, voices, out=None):
    out = out or OUT
    import numpy as np
    from faster_whisper import decode_audio

    import ctranslate2
    ctranslate2.set_random_seed(SEED)
    t0 = time.monotonic()
    audio = decode_audio(str(path), sampling_rate=16000)  # decoded only once, for both models
    found, info = whisper.transcribe(audio, language="fr", vad_filter=True,
                                      vad_parameters={"threshold": VAD_THRESHOLD},
                                      condition_on_previous_text=False)  # avoids "Merci. Merci. Merci." loops
    # No hotwords: on noisy speech Whisper copied the name list in a loop (bench 13/12: 38 repeats with, 0 without)
    segments = [{"start": round(s.start, 2), "end": round(s.end, 2), "speaker": None, "text": s.text.strip()}
                for s in found if any(c.isalnum() for c in s.text)]  # "..." = noise taken for speech
    t1 = time.monotonic()

    speakers = {}
    if diarizer and segments:
        # Speech as the VAD hears it, not Whisper's segment bounds: a segment can stretch over
        # 18 min of silence ("donc voilà..." 495 -> 1564 s), which made a silent file diarized whole.
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        heard = [{"start": v["start"] / 16000, "end": v["end"] / 16000}
                 for v in get_speech_timestamps(audio, VadOptions(threshold=VAD_THRESHOLD))]
        spans = speech_spans(heard, info.duration)
        speech = np.concatenate([audio[int(a * 16000):int(b * 16000)] for a, b in spans])
        result = diarize(diarizer, speech)
        labels = result.speaker_diarization.labels()
        names = name_speakers(labels, result.speaker_embeddings, voices, VOICE_THRESHOLD)
        # Embedding kept in the JSON: lets voices added later be recognised after the fact.
        speakers = {label: {"name": names[label][0],
                            "similarity": None if names[label][1] is None else round(names[label][1], 3),
                            "embedding": [round(float(x), 5) for x in emb]}
                    for label, emb in zip(labels, result.speaker_embeddings)}
        # "exclusive" = no overlapping speakers: meant by pyannote for alignment with a text
        turns = [(to_file_time(turn.start, spans), to_file_time(turn.end, spans),
                  names.get(speaker, (None,))[0] or speaker)
                 for turn, _, speaker in result.exclusive_speaker_diarization.itertracks(yield_label=True)]
        assign_speakers(segments, turns)
    t2 = time.monotonic()

    start = started_at(path, out, info.duration)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{path.stem}.json").write_text(json.dumps({
        "source": path.name,
        "started_at": start.isoformat() if start else None,
        "audio_seconds": round(info.duration, 2),
        "whisper_model": WHISPER_MODEL,
        "diarization_model": DIAR_MODEL if diarizer else None,
        "transcription_seconds": round(t1 - t0, 2),
        "diarization_seconds": round(t2 - t1, 2) if diarizer else None,
        "diarized_audio_seconds": round(len(speech) / 16000, 2) if speakers else None,
        "speakers": speakers,
        "segments": segments,
    }, ensure_ascii=False, indent=2))
    base = start or datetime.min  # undated name: the time shown is the offset in the file
    (out / f"{path.stem}.txt").write_text("".join(
        f"[{base + timedelta(seconds=s['start']):%H:%M:%S}] {s['speaker'] or '?'} : {s['text']}\n" for s in segments))
    log.info("%s: %.0f s of audio, transcription %.1f s (x%.2f), diarization %s, %d segments",
             path.name, info.duration, t1 - t0, (t1 - t0) / max(info.duration, 1e-9),
             f"{t2 - t1:.1f} s (x{(t2 - t1) / max(info.duration, 1e-9):.2f})" if diarizer else "skipped",
             len(segments))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.nice(10)
    move_to_owner_folders()  # first, before the models load: the RAG finds the files at their new place
    from faster_whisper import WhisperModel
    logging.getLogger("httpx").setLevel(logging.WARNING)  # otherwise one line per download request
    log.info("Loading %s (CPU, int8, %d threads)…", WHISPER_MODEL, THREADS)
    whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS)
    diarizer = load_diarizer()
    voices = {}  # owner -> known voices, loaded on their first recording (restart after adding a voice)
    log.info("Watching %s every %d s", INBOX, POLL_S)

    sizes = {}  # size seen at the previous poll
    while True:
        tidy()
        for owner, path in pending():
            tidy()  # a part may take minutes: what was asked meanwhile comes first
            if not path.exists():
                continue
            if path.name in names_in("erased", owner):
                path.unlink()  # erased from the phone while it was on its way
                continue
            st = path.stat()
            # empty file = upload started but no data yet: never touched
            if st.st_size == 0 or sizes.get(path) != st.st_size or time.time() - st.st_mtime < STABLE_S:
                sizes[path] = st.st_size  # still uploading: look again next round
                continue
            sizes.pop(path)
            if not diarizer:  # no network at startup: try again
                diarizer = load_diarizer()
            if diarizer and owner not in voices:
                voices[owner] = load_voices(diarizer, VOICES / owner)
            try:
                process(path, whisper, diarizer, voices.get(owner, {}), OUT / owner)
                dest = DONE / owner
            except Exception as e:
                log.exception("Failed on %s/%s", owner, path.name)
                dest = FAILED / owner
                dest.mkdir(parents=True, exist_ok=True)
                (dest / f"{path.name}.error.txt").write_text(f"{type(e).__name__}: {e}\n")
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(path, dest / path.name)  # deleted only by expire() or erase(), if asked
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
