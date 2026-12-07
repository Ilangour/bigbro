"""Capte : transcrit (faster-whisper) et attribue les locuteurs (pyannote) pour
chaque enregistrement stable de data/inbox. Un fichier à la fois."""
import json
import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", "/data"))
INBOX, OUT, DONE, FAILED = DATA / "inbox", DATA / "transcripts", DATA / "done", DATA / "failed"
TOKEN_FILE = Path(os.environ.get("HF_TOKEN_FILE", "/run/secrets/hf-token"))
THREADS = int(os.environ.get("THREADS", "6"))  # 6 des 16 cœurs : le PC reste utilisable
WHISPER_MODEL = "large-v3-turbo"
DIAR_MODEL = "pyannote/speaker-diarization-community-1"
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus"}
POLL_S = STABLE_S = 30

log = logging.getLogger("transcriber")


def assign_speakers(segments, turns):
    """Donne à chaque segment le locuteur dont les tours de parole (start, end, speaker)
    recouvrent le plus son intervalle ; None si aucun recouvrement."""
    # ponytail: un seul locuteur par segment Whisper (jusqu'à ~30 s). Si deux personnes se
    # répondent dans un même segment, passer à word_timestamps=True et attribuer par mot.
    for seg in segments:
        overlap = {}
        for start, end, speaker in turns:
            o = min(end, seg["end"]) - max(start, seg["start"])
            if o > 0:
                overlap[speaker] = overlap.get(speaker, 0) + o
        seg["speaker"] = max(overlap, key=overlap.get) if overlap else None
    return segments


def started_at(path):
    """Date de début déduite du nom (2026-12-07_20-30-16.m4a), sinon None."""
    try:
        return datetime.strptime(path.stem[:19], "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None


def load_diarizer():
    """Pipeline pyannote, ou None (avec la raison dans les logs) si jeton absent ou refusé."""
    jeton = TOKEN_FILE.read_text().strip() if TOKEN_FILE.is_file() else ""
    if not jeton:
        log.warning("PAS DE DIARISATION : jeton Hugging Face absent ou vide (%s). "
                    "Transcription sans locuteurs (speaker = null).", TOKEN_FILE)
        return None
    try:
        import torch
        from pyannote.audio import Pipeline
        torch.set_num_threads(THREADS)
        pipeline = Pipeline.from_pretrained(DIAR_MODEL, token=jeton)
        log.info("Diarisation prête : %s", DIAR_MODEL)
        return pipeline
    except Exception as e:  # jeton invalide, conditions du modèle non acceptées, réseau…
        log.error("PAS DE DIARISATION : chargement de %s impossible (%s: %s). "
                  "Transcription sans locuteurs.", DIAR_MODEL, type(e).__name__, e)
        return None


def process(path, whisper, diarizer):
    import torch
    from faster_whisper import decode_audio

    t0 = time.monotonic()
    audio = decode_audio(str(path), sampling_rate=16000)  # décodé une seule fois, pour les deux modèles
    found, info = whisper.transcribe(audio, language="fr", vad_filter=True)
    segments = [{"start": round(s.start, 2), "end": round(s.end, 2), "speaker": None, "text": s.text.strip()}
                for s in found]
    t1 = time.monotonic()

    if diarizer and segments:
        result = diarizer({"waveform": torch.from_numpy(audio)[None], "sample_rate": 16000})
        # « exclusive » = sans chevauchement de locuteurs : prévu par pyannote pour l'alignement avec un texte
        turns = [(turn.start, turn.end, speaker)
                 for turn, _, speaker in result.exclusive_speaker_diarization.itertracks(yield_label=True)]
        assign_speakers(segments, turns)
    t2 = time.monotonic()

    start = started_at(path)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{path.stem}.json").write_text(json.dumps({
        "source": path.name,
        "started_at": start.isoformat() if start else None,
        "audio_seconds": round(info.duration, 2),
        "whisper_model": WHISPER_MODEL,
        "diarization_model": DIAR_MODEL if diarizer else None,
        "transcription_seconds": round(t1 - t0, 2),
        "diarization_seconds": round(t2 - t1, 2) if diarizer else None,
        "segments": segments,
    }, ensure_ascii=False, indent=2))
    base = start or datetime.min  # nom non daté : l'heure affichée est l'offset dans le fichier
    (OUT / f"{path.stem}.txt").write_text("".join(
        f"[{base + timedelta(seconds=s['start']):%H:%M:%S}] {s['speaker'] or '?'} : {s['text']}\n" for s in segments))
    log.info("%s : %.0f s d'audio, transcription %.1f s (x%.2f), diarisation %s, %d segments",
             path.name, info.duration, t1 - t0, (t1 - t0) / max(info.duration, 1e-9),
             f"{t2 - t1:.1f} s (x{(t2 - t1) / max(info.duration, 1e-9):.2f})" if diarizer else "non faite",
             len(segments))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.nice(10)
    from faster_whisper import WhisperModel
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête de téléchargement
    log.info("Chargement de %s (CPU, int8, %d threads)…", WHISPER_MODEL, THREADS)
    whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS)
    diarizer = load_diarizer()
    log.info("Surveillance de %s toutes les %d s", INBOX, POLL_S)

    sizes = {}  # taille vue au sondage précédent
    while True:
        for path in sorted(INBOX.iterdir()):
            if path.suffix.lower() not in AUDIO_EXT or path.name.startswith("."):
                continue
            st = path.stat()
            if sizes.get(path.name) != st.st_size or time.time() - st.st_mtime < STABLE_S:
                sizes[path.name] = st.st_size  # encore en cours d'envoi : on revoit au prochain tour
                continue
            sizes.pop(path.name)
            diarizer = diarizer or load_diarizer()  # le jeton peut arriver après le démarrage
            try:
                process(path, whisper, diarizer)
                dest = DONE
            except Exception as e:
                log.exception("Échec sur %s", path.name)
                dest = FAILED
                dest.mkdir(parents=True, exist_ok=True)
                (dest / f"{path.name}.error.txt").write_text(f"{type(e).__name__}: {e}\n")
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(path, dest / path.name)  # jamais de suppression
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
