"""Fake OpenAI-compatible backend for the e2e routing test.

One container answers for both upstreams. The Host header says which one
LiteLLM picked, and the reply text names it, so the test can see the route.
Stdlib only: it runs in a bare python:alpine image.
"""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def _backend(self) -> str:
        host = self.headers.get("Host", "")
        return (
            "ROUTED-CLOUD" if host.startswith("relaylm-cloud-stub") else "ROUTED-LOCAL"
        )

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        data = {"object": "list", "data": [{"id": "stub", "object": "model"}]}
        self._send(200, json.dumps(data).encode(), "application/json")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(length) or b"{}")
        text = self._backend()
        print(json.dumps({"backend": text, "model": req.get("model")}), flush=True)
        base = {"id": "stub-1", "created": int(time.time()), "model": "stub"}
        if not req.get("stream"):
            body = {
                **base,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            }
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        chunks = [
            {"role": "assistant", "content": text},
            {},
        ]
        out = b""
        for i, delta in enumerate(chunks):
            chunk = {
                **base,
                "object": "chat.completion.chunk",
                "choices": [
                    {
                        "index": 0,
                        "delta": delta,
                        "finish_reason": "stop" if i == len(chunks) - 1 else None,
                    }
                ],
            }
            out += b"data: " + json.dumps(chunk).encode() + b"\n\n"
        out += b"data: [DONE]\n\n"
        self._send(200, out, "text/event-stream")

    def log_message(self, *_args: object) -> None:
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
