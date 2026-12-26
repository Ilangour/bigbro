"""One voice, one number through a day, for the phone app. pyannote numbers the voices again in each part: the
unknown ones are linked by their embeddings, kept in the transcripts. Computed when read, never written.
In doubt two voices stay apart: two numbers for one person, rather than one number for two."""
import json
import math
from datetime import date, timedelta

import rag

UNKNOWN = r"^SPEAKER_[0-9]+$"
# Calibrated on French readings, near and far from the microphone, not on conversations (12/2026): two people
# still got one number at 0.72, none from 0.73.
ALIKE, MARGIN = 0.75, 0.10  # cosine similarity; how far the second candidate must be
LONG_S = 10  # seconds of speech: under this an embedding says little


def unit(vector):
    """The vector with a length of 1, None if it says nothing (absent, NaN, zeros)."""
    try:
        size = math.sqrt(math.sumprod(vector, vector))
        return [x / size for x in vector] if size > 0 and math.isfinite(size) else None
    except (TypeError, ValueError, OverflowError):
        return None


def day_labels(voices):
    """voices: (file, label, first speech, seconds of speech, embedding or None), those without a name.
    Returns {file: {label: label of the day}}: SPEAKER_NN in the order of first speech, "unknown" for a voice
    too short to be told from another. Two voices of one file never get the same number."""
    files, people = {}, []  # people: {"sum": embeddings weighted by seconds, "first", "voices": [(file, label)]}
    for voice in sorted(voices, key=lambda v: v[2]):
        files.setdefault(voice[0], []).append(voice)
    for file, heard in files.items():
        long = [(label, first, seconds, unit(embedding)) for _, label, first, seconds, embedding in heard if seconds >= LONG_S]
        known = [(p, unit(p["sum"])) for p in people if p["sum"]]
        alike = {(label, i): math.sumprod(e, mean) if e and mean and len(e) == len(mean) else -1.0
                 for label, _, _, e in long for i, (_, mean) in enumerate(known)}
        for label, first, seconds, e in long:
            best = max(range(len(known)), key=lambda i: alike[label, i], default=None)
            # The second candidate: another person of the day for this voice, another voice of the part for this person.
            if best is not None and alike[label, best] >= max(ALIKE, MARGIN + max(
                    (s for (other, i), s in alike.items() if (other == label) != (i == best)), default=-1.0)):
                person = known[best][0]
            else:
                person = {"sum": [0.0] * len(e) if e else None, "first": first, "voices": []}
                people.append(person)
            if e:
                person["sum"] = [a + seconds * b for a, b in zip(person["sum"], e)]
            person["voices"].append((file, label))
    out = {file: {label: "unknown" for _, label, *_ in heard} for file, heard in files.items()}
    for n, person in enumerate(sorted(people, key=lambda p: p["first"])):
        for file, label in person["voices"]:
            out[file][label] = f"SPEAKER_{n:02}"
    return out


def about(name):
    """{label: (seconds of speech or None, embedding or None)} of a transcript."""
    try:
        speakers = json.loads((rag.TRANSCRIPTS / name).read_text()).get("speakers") or {}
        return {label: (s.get("seconds"), s.get("embedding")) for label, s in speakers.items()}
    except (OSError, ValueError, AttributeError):  # gone, cut, or not as expected
        return {}


_days = {}  # (owner, day) -> (its files and their mtimes, labels)


def labels_of(days):
    """{day: {file: {label: label of the day}}} for these days ("2026-12-22"), current owner, Paris time.
    Kept until a file of the day changes in the index."""
    who, out = rag.owner.get(), {}
    if not days:
        return out
    with rag.db() as conn:
        files = {}
        for day, *file in conn.execute(
                "SELECT to_char(d, 'YYYY-MM-DD'), name, mtime FROM unnest(%(days)s::date[]) d JOIN files ON split_part(name, '/', 1) = %(who)s "
                "AND started_at < d + 1 AND started_at + make_interval(secs => coalesce(audio_seconds, 86400)) >= d ORDER BY name",
                {"days": sorted(days), "who": who}).fetchall():
            files.setdefault(day, []).append(file)
        for day in days:
            state = files.get(day, [])
            if _days.get((who, day), (None,))[0] != state:
                rows = conn.execute(
                    "SELECT file, speaker, min(start_at), extract(epoch FROM sum(end_at - start_at))::float FROM segments "
                    "WHERE owner = %(who)s AND start_at >= %(from)s::timestamptz AND start_at < %(to)s::timestamptz AND speaker ~ %(unknown)s "
                    "GROUP BY 1, 2",
                    {"who": who, "from": day, "to": f"{date.fromisoformat(day) + timedelta(days=1)}", "unknown": UNKNOWN}).fetchall()
                known = {name: about(name) for name in {row[0] for row in rows}}
                voices = []
                for file, label, first, spoken in rows:
                    seconds, embedding = known[file].get(label, (None, None))
                    # Transcripts made before `seconds`: the length of the segments.
                    voices.append((file, label, first, seconds if isinstance(seconds, (int, float)) else spoken, embedding))
                _days[who, day] = state, day_labels(voices)
            out[day] = _days[who, day][1]
    return out


def prepare(owners):
    """Computes the days that changed, before anyone asks."""
    for who in owners:
        rag.owner.set(who)
        with rag.db() as conn:
            days = [d for d, in conn.execute("SELECT DISTINCT to_char(started_at, 'YYYY-MM-DD') FROM files WHERE split_part(name, '/', 1) = %s", (who,)).fetchall()]
        labels_of(days)
