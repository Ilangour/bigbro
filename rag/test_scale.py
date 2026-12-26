"""Too slow for CI, to run by hand after a change of a query: 2,500 parts and 200,000 segments (two months of long days)
in a real, empty database, under a time limit. With few parts a bad plan shows nothing. Then what an erasure hides, with
the real queries. From rag/, with the images of infra/compose; never the database of an install (it refuses one that is not empty):

  docker network create nuit-scale
  docker run -d --rm --name nuit-scale-db --network nuit-scale --memory 1g -e POSTGRES_USER=bigbro -e POSTGRES_HOST_AUTH_METHOD=trust pgvector/pgvector:0.8.7-pg17-bookworm
  docker run --rm --name nuit-scale-rag --network nuit-scale -v "$PWD:/t:ro" -w /t -e DB_HOST=nuit-scale-db -e DB_PASSWORD_FILE=/dev/null --entrypoint python compose-rag test_scale.py
  docker stop nuit-scale-db; docker network rm nuit-scale"""
import json
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import psycopg

import app_api
import rag

LIMIT_S = 2
# As it was until 12/2026.
BEFORE = """SELECT name, started_at::timestamp, audio_seconds, name IN (SELECT file FROM segments WHERE owner = %(who)s)
            FROM files WHERE split_part(name, '/', 1) = %(who)s"""

for _ in range(60):  # the database has just been started
    try:
        rag.db().close()
        break
    except psycopg.OperationalError:
        time.sleep(1)
with rag.db() as conn:
    if conn.execute("SELECT to_regclass('files')").fetchone()[0]:
        raise SystemExit("Not an empty database: nothing done")
rag.DEFAULT_OWNER = "me"
rag.migrate()
with rag.db() as conn:  # 40 parts a day, one in six without a word
    conn.execute("""INSERT INTO files (name, mtime, started_at, audio_seconds)
        SELECT format('me/%s_08-00-00 %s.json', to_char(at, 'YYYY-MM-DD'), n % 40 + 1), 0, at + n % 40 * interval '15 min', 900
        FROM (SELECT n, timestamptz '2026-01-05 08:00' + n / 40 * interval '1 day' AS at FROM generate_series(0, 2499) n) d""")
    conn.execute("""INSERT INTO segments (file, start_at, end_at, speaker, text)
        SELECT name, started_at + s * interval '9 s', started_at + s * interval '9 s' + interval '7 s', 'SPEAKER_00', 'le devis de la mairie est pret'
        FROM (SELECT *, row_number() OVER (ORDER BY started_at) AS n FROM files) f, generate_series(0, 95) s WHERE n % 6 > 0""")
    conn.execute("ANALYZE files, segments")  # autovacuum does it within a minute
    print(*conn.execute("SELECT count(*), (SELECT count(*) FROM segments) FROM files").fetchone(), "parts, segments")

with tempfile.TemporaryDirectory() as t:
    data = Path(t)
    rag.TRANSCRIPTS = data / "transcripts"
    rag.TRANSCRIPTS.mkdir()
    rag.owner.set("me")
    t0 = time.monotonic()
    rows = app_api.known_parts([])
    took = time.monotonic() - t0
    print(f"known_parts(): {took:.3f} s")
    assert took < LIMIT_S and len(rows) == 2500
    with rag.db() as conn:
        conn.execute(f"SET statement_timeout = '{LIMIT_S}s'")
        try:
            conn.execute(BEFORE, {"who": "me"}).fetchall()
            raise AssertionError("the query of before fits in the time limit: this check proves nothing any more")
        except psycopg.errors.QueryCanceled:
            print(f"the query of before: stopped after {LIMIT_S} s")
    with rag.db() as conn:
        conn.execute("SET work_mem = '64MB'")  # it was right, only slow
        assert sorted(rows) == sorted((*app_api.part_of(name[3:-5]), at, seconds, "voice" if spoke else "quiet")
                                      for name, at, seconds, spoke in conn.execute(BEFORE, {"who": "me"}).fetchall())

    # Erased, while the transcriber is busy: the transcript and the index are still there, only the request waits.
    rag.encode = lambda texts: [[1.0] + [0.0] * 1023 for _ in texts]
    start = datetime(2026, 12, 26, 9)
    for who, n, word in (("me", 1, "cafetière"), ("me", 2, "divorce"), ("bob", 2, "radiateur")):
        file = rag.TRANSCRIPTS / who / f"2026-12-26_09-00-00 {n}.json"
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps({"started_at": (start + timedelta(minutes=15 * n - 15)).isoformat() + "+01:00", "audio_seconds": 900,
                                    "segments": [{"start": 60, "end": 65, "speaker": word.capitalize(), "text": f"on parle du {word}"}]}))
        rag.index_file(file, 0, f"{who}/{file.name}")

    class Asked:
        query_params, path_params = {"q": "divorce"}, {"date": "2026-12-26"}

    def told(who):
        """All that the phone and Claude can read, for the last day."""
        rag.owner.set(who)
        return json.dumps([app_api.search(Asked), app_api.day(Asked), app_api.days(None)["days"][0], rag.search("divorce", limit=50), rag.days()["days"][-1],
                           rag.transcript("2026-12-26", "2026-12-26")], ensure_ascii=False).lower()
    mine, bob = told("me"), told("bob")
    assert mine.count("divorce") > 6 and "cafetière" in mine and "radiateur" in bob and "radiateur" not in mine
    (data / "inbox/me").mkdir(parents=True)
    for request in ("inbox/erase-1.json", "inbox/me/erase-1.json"):  # sent by the single-user login, or by theirs
        (data / request).write_text('{"names": ["2026-12-26_09-00-00 2.m4a"]}')
        hid = told("me").replace('"searched": "divorce"', "")
        assert "divorce" not in hid and "cafetière" in hid and told("bob") == bob, hid
        (data / request).unlink()
        assert told("me") == mine
    rag.owner.set("me")
print("ok")
