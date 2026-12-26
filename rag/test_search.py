"""Quality of the search: the real SQL of rag.py and real bge-m3 vectors, on invented conversations
(search_corpus.py). Prints nDCG@10 and how often the right passage comes first, by kind of question, and
fails under a floor. Too slow for the pre-commit hook (about 10 minutes the first time, one minute once
the vectors are kept in the nuit-vectors volume): run it by hand before touching the ranking, from rag/:

docker network create nuit-search
docker run -d --rm --name nuit-search-db --network nuit-search -e POSTGRES_USER=bigbro -e POSTGRES_DB=bigbro \\
  -e POSTGRES_HOST_AUTH_METHOD=trust pgvector/pgvector:0.8.7-pg17-bookworm
docker run --rm --user root --cpus 4 --network nuit-search -e DB_HOST=nuit-search-db -e HF_HUB_OFFLINE=1 \\
  -v compose_models:/models:ro -v nuit-vectors:/vectors -v "$PWD":/t:ro -w /t --entrypoint python compose-rag test_search.py
docker rm -f nuit-search-db; docker network rm nuit-search

Measured on 25/12/2026 (120 questions, limit 30), equal-weight RRF then the sum of the scores:
                          nDCG@10          right passage first
  A  without accents   1.000 -> 1.000        100% -> 100%
  K  keywords          1.000 -> 1.000        100% -> 100%
  P  reworded          0.526 -> 0.666         33% ->  57%
  Q  natural           0.770 -> 0.878         67% ->  87%
  all                  0.824 -> 0.886         75% ->  86%

On 26/12/2026, questions in bf16 on an index in fp32 (an existing install): 0.888, 86%.

It wants an empty database and stops if it finds an index: never point it at the real one."""
import hashlib
import json
import math
import os
import statistics
import tempfile
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np

import rag
from search_corpus import QUESTIONS, build

FLOOR_NDCG, FLOOR_FIRST = 0.88, 0.85  # just under the measure above
ZONE = ZoneInfo("Europe/Paris")
LIMIT = 30  # what the phone asks for

# --- Vectors, computed once ---------------------------------------------------------------
KEPT = Path(os.environ.get("VECTORS", "/vectors")) / f"{rag.MODEL_REVISION[:8]}.npz"
key = lambda text: hashlib.sha1(text.encode()).hexdigest()
vectors, compute = {}, rag.embed
if KEPT.exists():
    with np.load(KEPT) as kept:
        vectors = dict(zip(kept["keys"].tolist(), kept["vectors"]))


def embed(texts, question=True):
    missing = [t for t in dict.fromkeys(texts) if key(t) not in vectors]
    if missing:
        vectors.update(zip(map(key, missing), np.array(compute(missing), "float32")))
    return [vectors[key(t)].tolist() for t in texts]


def keep():
    KEPT.parent.mkdir(parents=True, exist_ok=True)
    np.savez(KEPT, keys=np.array(list(vectors)), vectors=np.array(list(vectors.values())))


# --- Index ---------------------------------------------------------------------------------

def index(who, conversations, folder):
    """Through index_file(), like a transcript: five seconds per line."""
    for name, start, lines in conversations:
        path = Path(folder) / "doc.json"
        path.write_text(json.dumps({"started_at": start.replace(tzinfo=ZONE).isoformat(), "segments": [
            {"start": i * 5, "end": i * 5 + 5, "speaker": None if speaker == "unknown" else speaker, "text": text}
            for i, (speaker, text) in enumerate(lines)]}))
        rag.index_file(path, 0.0, f"{who}/{name}")


# --- Measures ------------------------------------------------------------------------------

def measure(questions, right=lambda file, expected: file == expected):
    """questions: [(kind, question, expected)]. Prints one line per kind, returns (nDCG@10, first) for all."""
    scores, times = defaultdict(list), []
    for kind, question, expected in questions:
        t0 = time.perf_counter()
        passages = rag.search(question, limit=LIMIT)["passages"]
        times.append((time.perf_counter() - t0) * 1000)
        rank = next((n for n, p in enumerate(passages[:10], 1) if right(p["file"], expected)), None)
        for group in (kind, "all"):
            scores[group].append((1 / math.log2(rank + 1) if rank else 0.0, rank == 1))
    for group, values in sorted(scores.items()):
        print(f"{group:4} {len(values):4} questions   nDCG@10 {statistics.mean(v[0] for v in values):.3f}   "
              f"right passage first {statistics.mean(v[1] for v in values):.0%}")
    print(f"search without the embedding of the question: median {statistics.median(times):.1f} ms, slowest {max(times):.1f} ms")
    return tuple(statistics.mean(v[i] for v in scores["all"]) for i in (0, 1))


if __name__ == "__main__":
    folder = tempfile.mkdtemp()  # goes with the container
    password = Path(folder) / "password"
    password.write_text("none")
    os.environ["DB_PASSWORD_FILE"] = str(password)
    with rag.db() as conn:
        assert not conn.execute("SELECT to_regclass('passages')").fetchone()[0], "this database is already used"
    rag.migrate()
    rag.embed = embed
    corpus = build()
    embed([q for _, q, _ in QUESTIONS])
    index("me", corpus, folder)
    index("other", corpus[:35], folder)  # the same topics, said by someone else
    keep()
    with rag.db() as conn:
        conn.autocommit = True
        conn.execute("VACUUM ANALYZE passages")
    rag.owner.set("me")
    rag.search("warm up")
    ndcg, first = measure([(kind, q, f"me/{name}") for kind, q, name in QUESTIONS])

    # Two owners: never a passage of the other, even one that only the words would bring.
    for who in ("me", "other"):
        rag.owner.set(who)
        for _, question, _ in QUESTIONS:
            for limit in (1, LIMIT):
                files = {p["file"].split("/")[0] for p in rag.search(question, limit=limit)["passages"]}
                assert files == {who}, (who, question, files)
    rag.owner.set("nobody")
    assert rag.search("chaudière")["passages"] == []
    print("ok owners")

    assert ndcg >= FLOOR_NDCG and first >= FLOOR_FIRST, f"below the floor: {ndcg:.3f} < {FLOOR_NDCG} or {first:.3f} < {FLOOR_FIRST}"

    # What the phone receives. The Horizon project comes back every other week: 3, 17, 31 October...
    import app_api
    rag.owner.set("me")
    app_api.today = lambda: date(2026, 10, 21)
    ask = lambda **params: app_api.search(SimpleNamespace(query_params=params))
    old = ask(q="chaudière technicien")
    assert set(old["passages"][0]) == {"start", "end", "speakers", "text", "file", "score"} and old["me"] == "me" and old["period"] is None
    assert old["moments"][0]["file"] == "me/t0" and len(old["moments"]) <= app_api.MOMENTS
    week = ask(q="le projet Horizon la semaine dernière", period="on")
    assert week["period"]["label"] == "Du 12 au 18 oct." and week["searched"] == "le projet Horizon"
    assert week["moments"][0]["file"] == "me/w1", week["moments"][0]
    assert all("2026-10-12" <= p["start"] < "2026-10-19" for p in week["passages"])
    everywhere = ask(q="le projet Horizon la semaine dernière")
    assert everywhere["period"] is None and any(p["start"] > "2026-10-19" for p in everywhere["passages"])
    only = ask(q="la semaine dernière", period="on")
    assert only["moments"] == [] and only["searched"] == "" and only["period"] == week["period"]
    empty = ask(q="le projet Horizon en juillet", period="on")
    assert empty["moments"] == [] and empty["searched"] and empty["period"]["since"] == "2026-07-01"
    # First versions of the app: they cannot see nor remove a period, so nothing is filtered.
    for q in ("la chaudière rue du 8 mai", "le projet Horizon du 11 novembre", "rendez-vous du 3 janvier",
              "le technicien de la chaudière vient vendredi", "la semaine dernière"):
        answer = ask(q=q)
        assert answer["passages"] == app_api.of_the_day(rag.search(q, limit=30)["passages"]) and len(answer["passages"]) == 30, q
        assert answer["period"] is None
    assert ask(q="a") is None
    print("ok phone")

    # "Mya" was corrected into "Mia" on the dashboard: "Mia" finds what was written "Mya". The other searches do not move.
    index("me", [("mya", datetime(2026, 10, 20, 9), [("alice", "les volets de l'atelier on attend le devis de Mya pour jeudi"), ("SPEAKER_00", "d'accord je la rappelle")]),
                 ("vitre", datetime(2026, 10, 20, 11), [("alice", "la vitre de l'atelier on attend le devis pour jeudi"), ("SPEAKER_00", "d'accord je le rappelle")])], folder)
    rag.TRANSCRIPTS = Path(folder) / "transcripts"  # no dashboard there, then one
    plain_questions = [q for _, q, _ in QUESTIONS][::4]
    before, unknown = [ask(q=q) for q in plain_questions], ask(q="devis Mia")
    (Path(folder) / "inbox/me").mkdir(parents=True)
    (Path(folder) / "inbox/me/dashboard.json").write_text('{"names": {"Mya": "Mia"}}')
    assert [ask(q=q) for q in plain_questions] == before and all(a["also"] == [] for a in before)
    rank = lambda answer: next((n for n, p in enumerate(answer["passages"], 1) if p["file"] == "me/mya"), None)
    corrected = ask(q="devis Mia")
    ahead = lambda answer: round(*(a - b for a, b in [[next(p["score"] for p in answer["passages"] if p["file"] == f) for f in ("me/mya", "me/vitre")]]), 3)
    print(f"'devis Mia' finds the line that says Mya: rank {rank(unknown)} -> {rank(corrected)}, ahead of the other estimate by {ahead(unknown)} -> {ahead(corrected)}")
    assert corrected["also"] == ["Mya"] and rank(corrected) == 1 and ahead(corrected) > ahead(unknown) and "devis de Mya" in corrected["passages"][0]["text"]
    print("ok names")
    keep()
