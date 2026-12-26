"""Speed and quality bench: does a change make transcription faster without losing quality?

10 min excerpts of real days (calm, many voices, Ilan speaking, a one-to-one), cut once from data/done.
The reference is the most precise pipeline (whole file diarized); each run is compared to it:
seconds of computing, word error rate, and share of speech given to the same speaker.
Run from infra/compose, with the working tree's code (the machine should be otherwise idle):
  docker compose run --rm -v ../../transcriber:/app transcriber python bench.py excerpts
  docker compose run --rm -v ../../transcriber:/app transcriber python bench.py reference [excerpt…]
  docker compose run --rm -v ../../transcriber:/app transcriber python bench.py run "<what changed>" [excerpt…]
Results are appended to data/bench/results.jsonl (private: data/ is never committed), or to the
folder BENCH_OUT, with the runs: data/bench can then be mounted read-only.
Passages corrected by ear with correct.py (data/bench/truth) are the true reference: "true err."
and "true spk." compare only those, so they also catch errors the reference pipeline makes itself."""
import json
import os
import re
import sys
import time
import wave
from collections import Counter
from datetime import datetime
from pathlib import Path

import transcriber as t

BENCH = t.DATA / "bench"
BENCH_OUT = Path(os.environ.get("BENCH_OUT", BENCH))  # runs/ and results.jsonl
EXCERPTS = {  # name: (recording in data/done, start in seconds); 600 s each
    "calm": ("2026-12-10_08-21-58 01.m4a", 300),        # ~25% speech, 2 voices
    "voices": ("2026-12-10_08-21-58 02.m4a", 0),        # ~85% speech, 4 voices
    "ilan": ("2026-12-09_09-47-09 1.m4a", 900),         # ~85% speech, Ilan ~8 min
    "meeting": ("2026-12-11_09-32-08 05.m4a", 115),     # one-to-one, the other voice far from the phone
}
LENGTH_S = 600


def words(segments):
    return re.findall(r"\w+", " ".join(s["text"] for s in segments).lower())


def wer(ref, hyp):
    """Word error rate: (substitutions + deletions + insertions) / words of the reference."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1] / max(len(ref), 1)


def same_speaker(ref, hyp, known=None):
    """Share of the reference's speech seconds given to the same speaker. Known voices (names)
    must match exactly; anonymous labels (SPEAKER_xx) may be numbered differently, so each
    anonymous hypothesis label is matched to the reference label it overlaps most, unless that
    label is a known voice. known: the known voices (default: every label that is not SPEAKER_xx);
    a corrected reference names unknown people too (Arthur), who are then matched like SPEAKER_xx."""
    is_known = (lambda a: not a.startswith("SPEAKER_")) if known is None else (lambda a: a in known)
    def per_second(segments):
        return {s: seg["speaker"] for seg in segments for s in range(int(seg["start"]), int(seg["end"]))}
    r, h = per_second(ref), per_second(hyp)
    pairs = [(r[s], h.get(s)) for s in r if r[s]]
    # ponytail: greedy matching by overlap, enough for 2-4 voices; Hungarian matching if it ever misleads.
    match = {}
    anonymous = [(a, b) for a, b in pairs if b and not is_known(a) and b.startswith("SPEAKER_")]
    for (a, b), _ in Counter(anonymous).most_common():
        if b not in match and a not in match.values():
            match[b] = a
    return sum(match.get(b, b) == a for a, b in pairs) / max(len(pairs), 1)


def symptoms(segments):
    """Signs of Whisper inventing or skipping, visible without a reference: the same sentence
    repeated by consecutive segments, and the longest segment (one sentence over a minute of
    audio usually means speech was skipped)."""
    texts = [" ".join(re.findall(r"\w+", s["text"].lower())) for s in segments]
    repeats = sum(1 for a, b in zip(texts, texts[1:]) if a and a == b)
    return repeats, max((s["end"] - s["start"] for s in segments), default=0)


def against_truth(truth, hyp):
    """Word error and same speaker on the passages checked by ear only: the hypothesis segments
    whose middle falls between the first and last checked segment."""
    mine = t.VOICES / t.DEFAULT_OWNER
    known = {p.name for p in mine.iterdir() if p.is_dir()} if mine.exists() else set()
    by_case = {k.lower(): k for k in known}  # typed by hand: "Ilan" is the known voice "ilan"
    checked = [dict(s, speaker=by_case.get((s["speaker"] or "").strip().lower(), s["speaker"]))
               for s in truth if s.get("checked")]
    if not checked:
        return None, None
    lo, hi = min(s["start"] for s in checked), max(s["end"] for s in checked)
    inside = [s for s in hyp if lo <= (s["start"] + s["end"]) / 2 <= hi]
    return round(wer(words(checked), words(inside)), 4), round(same_speaker(checked, hyp, known), 4)


def excerpts():
    from faster_whisper import decode_audio
    (BENCH / "audio").mkdir(parents=True, exist_ok=True)
    for name, (source, start) in EXCERPTS.items():
        if (BENCH / "audio" / f"{name}.wav").exists():
            continue  # cut once: the corrections refer to these exact samples
        audio = decode_audio(str(t.DONE / t.DEFAULT_OWNER / source), sampling_rate=16000)[start * 16000:(start + LENGTH_S) * 16000]
        with wave.open(str(BENCH / "audio" / f"{name}.wav"), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes((audio.clip(-1, 1) * 32767).astype("<i2").tobytes())
        print(f"{name}: {len(audio) / 16000:.0f} s from {source} at {start} s")


def transcribe_all(out, names=tuple(EXCERPTS)):
    from faster_whisper import WhisperModel
    whisper = WhisperModel(t.WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=t.THREADS)
    diarizer = t.load_diarizer()
    voices = t.load_voices(diarizer, t.VOICES / t.DEFAULT_OWNER)
    t.OUT = out  # process() writes there instead of data/transcripts
    for name in names:
        t.process(BENCH / "audio" / f"{name}.wav", whisper, diarizer, voices)
    return {name: json.loads((out / f"{name}.json").read_text()) for name in names}


def main():
    waiting = [p for p in t.INBOX.iterdir() if p.suffix.lower() in t.AUDIO_EXT] if t.INBOX.exists() else []
    if waiting and sys.argv[1] != "excerpts":
        print(f"Warning: {len(waiting)} recording(s) waiting in the inbox: the live transcriber is busy, times will be slower.")
    if sys.argv[1] == "excerpts":
        excerpts()
    elif sys.argv[1] == "reference":
        t.speech_spans = lambda segments, total, pad=1.0: [[0.0, total]]  # always the whole file
        transcribe_all(BENCH / "reference", sys.argv[2:] or tuple(EXCERPTS))
    elif sys.argv[1] == "run":
        label = sys.argv[2]
        runs = BENCH_OUT / "runs" / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        t0 = time.monotonic()
        got = transcribe_all(runs, sys.argv[3:] or tuple(EXCERPTS))
        result = {"label": label, "date": datetime.now().isoformat(timespec="seconds"),
                  "total_seconds": round(time.monotonic() - t0), "excerpts": {}}
        print(f"\n{label}\n{'excerpt':8} {'transcr.':>9} {'speakers':>9} {'word err.':>10} {'same speaker':>13} "
              f"{'repeats':>8} {'longest':>8} {'true err.':>10} {'true spk.':>10} {'unheard':>8} {'faint':>7} {'ear':>6}")
        for name, hyp in got.items():
            ref = json.loads((BENCH / "reference" / f"{name}.json").read_text())
            row = {"transcription_s": hyp["transcription_seconds"], "diarization_s": hyp["diarization_seconds"],
                   "reference_s": round(ref["transcription_seconds"] + (ref["diarization_seconds"] or 0), 1),
                   "wer": round(wer(words(ref["segments"]), words(hyp["segments"])), 4),
                   "same_speaker": round(same_speaker(ref["segments"], hyp["segments"]), 4)}
            row["repeats"], row["longest_s"] = symptoms(hyp["segments"])
            truth = BENCH / "truth" / f"{name}.json"
            row["true_wer"], row["true_speaker"] = (against_truth(json.loads(truth.read_text())["segments"], hyp["segments"])
                                                    if truth.exists() else (None, None))
            row["unheard_s"] = hyp.get("unheard_seconds")  # heard by the voice filter, not written
            row["faint_s"], row["ear_s"] = hyp.get("faint_seconds"), hyp.get("ear_seconds")  # heard by pyannote only; time it took
            pct = lambda x: "-" if x is None else f"{x:.1%}"
            result["excerpts"][name] = row
            print(f"{name:8} {row['transcription_s']:>8.0f}s {row['diarization_s'] or 0:>8.0f}s "
                  f"{row['wer']:>10.1%} {row['same_speaker']:>13.1%} {row['repeats']:>8} {row['longest_s']:>7.0f}s "
                  f"{pct(row['true_wer']):>10} {pct(row['true_speaker']):>10} {row['unheard_s'] or 0:>7.0f}s "
                  f"{row['faint_s'] or 0:>6.0f}s {row['ear_s'] or 0:>5.1f}s")
        with open(BENCH_OUT / "results.jsonl", "a") as f:
            f.write(json.dumps(result) + "\n")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    main()
