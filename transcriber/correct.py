"""Correct the bench excerpts by ear: the corrected passages become the true reference of bench.py.

  python3 transcriber/correct.py      then open http://localhost:8092

Starts from data/bench/truth/<excerpt>.json when it exists, otherwise from the latest bench run.
Only segments ticked "checked" count as truth. Standard library only, listens on this machine only."""
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent / "data" / "bench"
EXCERPTS = ("calm", "voices", "ilan")


def start_text(name):
    truth = BENCH / "truth" / f"{name}.json"
    if truth.exists():
        return truth.read_text()
    run = max((BENCH / "runs").glob(f"*/{name}.json"))  # latest run: folders are named by date
    return json.dumps({"segments": json.loads(run.read_text())["segments"]})


class Handler(SimpleHTTPRequestHandler):
    def send(self, body, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        part = self.path.strip("/").split("/")
        if part == [""]:
            return self.send((HERE / "correct.html").read_bytes(), "text/html; charset=utf-8")
        if len(part) == 2 and part[1] in EXCERPTS and part[0] in ("audio", "text"):
            if part[0] == "audio":
                self.path = f"/audio/{part[1]}.wav"  # served by SimpleHTTPRequestHandler (seeking works)
                return super().do_GET()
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
    server = ThreadingHTTPServer(("127.0.0.1", 8092),
                                 lambda *a: Handler(*a, directory=str(BENCH)))
    print("Correction: http://localhost:8092  (Ctrl-C to stop)")
    server.serve_forever()
