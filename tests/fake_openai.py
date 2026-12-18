"""Fake OpenAI-compatible model server for the tests of the OpenHands runner: streams the scripted
answers one after the other and records the requests.

An answer is a dict: {"text": ..., "thinking": ..., "tool": (name, arguments), "usage": (prompt, output)},
or {"status": 500} for an HTTP error. The last answer is repeated when the script is over."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOpenAI:
    def __init__(self, answers):
        self.answers, self.requests = list(answers), []
        self.paths: list[str] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.paths.append(self.path)
                self.send_error(404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with outer._lock:
                    outer.paths.append(self.path)
                    outer.requests.append(body)
                    answer = outer.answers.pop(0) if len(outer.answers) > 1 else outer.answers[0]
                if answer.get("status"):
                    self.send_error(answer["status"])
                    return
                try:
                    (self._stream if body.get("stream") else self._whole)(answer, len(outer.requests))
                except OSError:
                    pass

            def _usage(self, answer):
                prompt, output = answer.get("usage", (100, 20))
                return {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output,
                        "prompt_tokens_details": {"cached_tokens": prompt // 2}}

            def _calls(self, answer, n):
                if not answer.get("tool"):
                    return None
                name, arguments = answer["tool"]
                return [{"index": 0, "id": f"call{n}", "type": "function",
                         "function": {"name": name, "arguments": json.dumps(arguments)}}]

            def _whole(self, answer, n):
                message = {"role": "assistant", "content": answer.get("text", "")}
                data = json.dumps({"id": f"r{n}", "object": "chat.completion", "created": 1, "model": "m",
                                   "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
                                   "usage": self._usage(answer)}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, answer, n):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def chunk(delta, finish=None, **extra):
                    self.wfile.write(b"data: " + json.dumps({
                        "id": f"r{n}", "object": "chat.completion.chunk", "created": 1, "model": "m",
                        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}).encode() + b"\n\n")
                    self.wfile.flush()
                chunk({"role": "assistant", "content": None})
                for word in answer.get("thinking", "").split():
                    chunk({"reasoning_content": word + " "})
                for word in answer.get("text", "").split():
                    chunk({"content": word + " "})
                calls = self._calls(answer, n)
                if calls:
                    chunk({"tool_calls": calls})
                chunk({}, "tool_calls" if calls else "stop", usage=self._usage(answer))
                self.wfile.write(b"data: [DONE]\n\n")

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
