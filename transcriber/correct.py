"""Correct the bench excerpts by ear: the corrected passages become the true reference of bench.py.

  python3 transcriber/correct.py      then open http://localhost:8092

Starts from data/bench/truth/<excerpt>.json when it exists, otherwise from the latest bench run.
Only segments ticked "checked" count as truth. Standard library only, listens on this machine only."""
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent / "data" / "bench"
EXCERPTS = ("calm", "voices", "ilan", "meeting")


def start_text(name):
    truth = BENCH / "truth" / f"{name}.json"
    if truth.exists():
        return truth.read_text()
    run = max((BENCH / "runs").glob(f"*/{name}.json"))  # latest run: folders are named by date
    return json.dumps({"segments": json.loads(run.read_text())["segments"]})


class Handler(BaseHTTPRequestHandler):
    def send(self, body, kind, status=200, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def audio(self, name):
        """The excerpt, with byte ranges: Safari plays nothing without them, others cannot seek."""
        data = (BENCH / "audio" / f"{name}.wav").read_bytes()
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if not m or m.groups() == ("", ""):
            return self.send(data, "audio/wav", headers=[("Accept-Ranges", "bytes")])
        a, b = m.groups()
        start, end = (int(a), min(int(b or len(data) - 1), len(data) - 1)) if a else (len(data) - int(b), len(data) - 1)
        self.send(data[start:end + 1], "audio/wav", 206,
                  [("Accept-Ranges", "bytes"), ("Content-Range", f"bytes {start}-{end}/{len(data)}")])

    def do_GET(self):
        part = self.path.strip("/").split("/")
        if part == [""]:
            return self.send((HERE / "correct.html").read_bytes(), "text/html; charset=utf-8")
        if len(part) == 2 and part[1] in EXCERPTS and part[0] in ("audio", "text"):
            if part[0] == "audio":
                return self.audio(part[1])
            return self.send(start_text(part[1]).encode(), "application/json")
        self.send_error(404)

    def do_PUT(self):
        part = self.path.strip("/").split("/")
        if len(part) != 2 or part[0] != "text" or part[1] not in EXCERPTS:
            return self.send_error(404)
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        segments = [{"start": float(s["start"]), "end": float(s["end"]), "speaker": str(s["speaker"] or "") or None,
                     "text": str(s["text"]), "checked": bool(s["checked"])} for s in data["segments"]]
        (BENCH / "truth").mkdir(exist_ok=True)
        (BENCH / "truth" / f"{part[1]}.json").write_text(json.dumps({"segments": segments}, ensure_ascii=False, indent=1))
        self.send(b"{}", "application/json")


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 8092), Handler)
    print("Correction: http://localhost:8092  (Ctrl-C to stop)")
    server.serve_forever()
