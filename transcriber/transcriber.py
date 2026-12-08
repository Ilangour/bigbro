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
VOICES = DATA / "voices"  # voices/<nom>/*.m4a : échantillons où <nom> parle seul
# ponytail: seuil de similarité cosinus fixé à la main ; à recalibrer sur de vraies journées.
VOICE_THRESHOLD = float(os.environ.get("VOICE_THRESHOLD", "0.6"))
# Sensibilité du filtre de silence Silero (défaut faster-whisper 0.5) : plus bas = garde la voix faible
# (téléphone en poche, voix basse), au prix de quelques hallucinations possibles sur du bruit.
VAD_THRESHOLD = float(os.environ.get("VAD_THRESHOLD", "0.35"))
TOKEN_FILE = Path(os.environ.get("HF_TOKEN_FILE", "/run/secrets/hf-token"))
THREADS = int(os.environ.get("THREADS", "6"))  # 6 des 16 cœurs : le PC reste utilisable
WHISPER_MODEL = "large-v3-turbo"
DIAR_MODEL = "pyannote/speaker-diarization-community-1"
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus"}
POLL_S = 30
SPLIT_S = int(os.environ.get("SPLIT_S", 1800))  # durée d'un morceau Audio Memos
STABLE_S = 300  # l'iPhone peut suspendre un envoi en arrière-plan : on attend 5 min sans changement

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


def name_speakers(labels, embeddings, voices, threshold):
    """Pour chaque locuteur du fichier, la voix connue la plus proche (similarité cosinus)
    si elle dépasse le seuil. Renvoie {label: (nom ou None, similarité ou None)}."""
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


def diarize(diarizer, audio):
    import torch
    return diarizer({"waveform": torch.from_numpy(audio)[None], "sample_rate": 16000})


def load_voices(diarizer):
    """Empreinte moyenne (normalisée) de chaque voix connue, à partir de ses échantillons.
    Dans chaque échantillon, on garde le locuteur qui parle le plus longtemps."""
    import numpy as np
    from faster_whisper import decode_audio
    voices = {}
    for folder in sorted(p for p in VOICES.glob("*") if p.is_dir()):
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
            log.info("Voix connue : %s (%d échantillon(s))", folder.name, len(embs))
    return voices


def started_at(path):
    """Date de début déduite du nom, sinon None.
    « 2026-12-08_09-08-36 15.m4a » = 15e morceau d'un mémo scindé : début du mémo + 14 × SPLIT_S."""
    try:
        start = datetime.strptime(path.stem[:19], "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None
    part = path.stem[19:].strip()
    # ponytail: suppose des morceaux de durée fixe (réglage « Scinder » d'Audio Memos), à changer si le réglage change
    return start + timedelta(seconds=(int(part) - 1) * SPLIT_S) if part.isdigit() else start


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


def process(path, whisper, diarizer, voices):
    from faster_whisper import decode_audio

    t0 = time.monotonic()
    audio = decode_audio(str(path), sampling_rate=16000)  # décodé une seule fois, pour les deux modèles
    found, info = whisper.transcribe(audio, language="fr", vad_filter=True,
                                      vad_parameters={"threshold": VAD_THRESHOLD},
                                      condition_on_previous_text=False)  # évite les boucles « Merci. Merci. Merci. »
    segments = [{"start": round(s.start, 2), "end": round(s.end, 2), "speaker": None, "text": s.text.strip()}
                for s in found if any(c.isalnum() for c in s.text)]  # « ... » = bruit pris pour de la parole
    t1 = time.monotonic()

    speakers = {}
    if diarizer and segments:
        result = diarize(diarizer, audio)
        labels = result.speaker_diarization.labels()
        names = name_speakers(labels, result.speaker_embeddings, voices, VOICE_THRESHOLD)
        # Empreinte gardée dans le JSON : permettra de reconnaître après coup des voix ajoutées plus tard.
        speakers = {label: {"name": names[label][0],
                            "similarity": None if names[label][1] is None else round(names[label][1], 3),
                            "embedding": [round(float(x), 5) for x in emb]}
                    for label, emb in zip(labels, result.speaker_embeddings)}
        # « exclusive » = sans chevauchement de locuteurs : prévu par pyannote pour l'alignement avec un texte
        turns = [(turn.start, turn.end, names.get(speaker, (None,))[0] or speaker)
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
        "speakers": speakers,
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
    voices = load_voices(diarizer) if diarizer else {}
    log.info("Surveillance de %s toutes les %d s", INBOX, POLL_S)

    sizes = {}  # taille vue au sondage précédent
    while True:
        for path in sorted(INBOX.iterdir()):
            if path.suffix.lower() not in AUDIO_EXT or path.name.startswith("."):
                continue
            st = path.stat()
            # fichier vide = envoi commencé mais pas encore de données : on n'y touche jamais
            if st.st_size == 0 or sizes.get(path.name) != st.st_size or time.time() - st.st_mtime < STABLE_S:
                sizes[path.name] = st.st_size  # encore en cours d'envoi : on revoit au prochain tour
                continue
            sizes.pop(path.name)
            if not diarizer:  # le jeton peut arriver après le démarrage
                diarizer = load_diarizer()
                voices = load_voices(diarizer) if diarizer else {}
            try:
                process(path, whisper, diarizer, voices)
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
