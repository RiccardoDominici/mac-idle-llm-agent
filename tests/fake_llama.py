"""Fake llama-server for the KV checkpoint tests: only `POST /slots/<n>?action=save|restore`, with the
answers of the real one ({"n_saved": N, ...} / {"n_restored": N, ...}). It writes real files in its
`--slot-save-path` folder, so the atomic rename and the disk accounting are exercised for real."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


class FakeLlama:
    def __init__(self, folder: Path, tokens: int = 1000, bytes_per_token: int = 10):
        self.folder, self.tokens, self.bytes_per_token = Path(folder), tokens, bytes_per_token
        self.requests: list[tuple[str, str]] = []       # (action, filename), in order of arrival
        self.status = 200                               # answer every request with this HTTP status
        self.hold = threading.Event()                   # while cleared, a save waits (a busy slot)
        self.hold.set()
        self.half_file = False                          # on failure, leave a partial file behind
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                u = urlsplit(self.path)
                action = (parse_qs(u.query).get("action") or [""])[0]
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                name = body.get("filename", "")
                outer.requests.append((action, name))
                answer, status = {"error": {"message": "refused"}}, outer.status
                if not u.path.startswith("/slots/0") or "/" in name:
                    status = 400
                elif action == "save":
                    outer.hold.wait(30)
                    if status == 200:
                        outer.folder.mkdir(parents=True, exist_ok=True)
                        (outer.folder / name).write_bytes(b"k" * (outer.tokens * outer.bytes_per_token))
                        answer = {"id_slot": 0, "filename": name, "n_saved": outer.tokens,
                                  "n_written": outer.tokens * outer.bytes_per_token, "timings": {"save_ms": 1.0}}
                    elif outer.half_file:
                        (outer.folder / name).write_bytes(b"half")
                elif action == "restore" and status == 200:
                    if (outer.folder / name).is_file():
                        size = (outer.folder / name).stat().st_size
                        answer = {"id_slot": 0, "filename": name, "n_restored": size // outer.bytes_per_token,
                                  "n_read": size, "timings": {"restore_ms": 1.0}}
                    else:
                        status = 400
                data = json.dumps(answer).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def actions(self) -> list[str]:
        return [a for a, _ in self.requests]

    def close(self) -> None:
        self.hold.set()
        self.http.shutdown()
        self.http.server_close()
