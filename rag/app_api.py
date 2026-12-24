"""What the phone app reads: days, the text of a day, search. Plain HTTP + JSON on a port that is not
published: only Apache (webdav/httpd.conf) reaches it, after checking the login, and says who it is in
X-BigBro-User. Each user only gets their own transcripts."""
import re

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route

import rag


def owner_of(user):
    """Login -> owner. "bigbro" is the login of single-user installs: DEFAULT_OWNER."""
    return rag.DEFAULT_OWNER if user == "bigbro" else user


def endpoint(answer):
    async def handle(request):
        user = request.headers.get("x-bigbro-user", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", user):
            return JSONResponse({"error": "no user"}, 401)

        def run():
            rag.owner.set(owner_of(user))
            return answer(request)
        result = await run_in_threadpool(run)
        if result is None:
            return JSONResponse({"error": "bad request"}, 400)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    return handle


def days(_):
    d = rag.days()
    return {"me": rag.owner.get(), "days": d["days"][::-1]}


def turns(rows):
    """Consecutive segments of one speaker make one turn, cut after about a minute: [time, speaker, text]."""
    seconds = lambda t: int(t[:2]) * 3600 + int(t[3:5]) * 60 + int(t[6:8])
    out = []
    for t, who, text in rows:
        if out and out[-1][1] == who and seconds(t) - seconds(out[-1][0]) < 60:
            out[-1][2] += " " + text.strip()
        else:
            out.append([t, who, text.strip()])
    return out


def day(request):
    date = request.path_params["date"]
    try:
        start, end = rag.parse_when(date), rag.parse_when(date, end=True)
    except Exception:  # ToolError: not a date
        return None
    with rag.db() as conn:
        rows = conn.execute(
            "SELECT to_char(start_at, 'HH24:MI:SS'), speaker, text FROM segments "
            "WHERE owner = %s AND start_at >= %s::timestamptz AND start_at < %s::timestamptz ORDER BY start_at, id",
            (rag.owner.get(), start, end)).fetchall()
    return {"me": rag.owner.get(), "date": date[:10], "turns": turns(rows)}


def search(request):
    q = request.query_params.get("q", "").strip()
    if not 2 <= len(q) <= 200:
        return None
    return {"me": rag.owner.get(), "passages": rag.search(q, limit=30)["passages"]}


app = Starlette(routes=[
    Route("/days", endpoint(days)), Route("/day/{date}", endpoint(day)), Route("/search", endpoint(search))])
