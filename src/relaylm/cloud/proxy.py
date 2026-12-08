"""A loopback HTTP server that answers Bedrock Converse calls with the local model.

It checks no identity, so it never listens off this machine (FR-003). Each
request is translated to a chat completion on RelayLM's router, and the reply
is translated back.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any
from urllib.parse import unquote

from relaylm.cloud import converse
from relaylm.cloud.env import LOOPBACK
from relaylm.cloud.errors import BedrockError, from_upstream, validation

_ROUTE = re.compile(r"^/model/(?P<model>[^/]+)/(?P<op>[a-z-]+)$")
# Long generations queue behind other test workers on one local GPU.
DEFAULT_TIMEOUT = 600.0


class Proxy:
    """`with Proxy(router_url, key) as port:` serves until the block ends."""

    def __init__(
        self,
        router_url: str,
        key: str,
        *,
        port: int = 0,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.router_url = router_url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self.server = ThreadingHTTPServer((LOOPBACK, port), _handler(self))
        self.server.daemon_threads = True

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    def __enter__(self) -> int:
        threading.Thread(
            target=self.server.serve_forever, args=(0.05,), daemon=True
        ).start()  # short poll: shutdown returns quickly
        return self.port

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.server.shutdown()
        self.server.server_close()

    def converse(self, body: dict[str, Any]) -> dict[str, Any]:
        request, _ignored = converse.to_openai(body)
        structured = "response_format" in request
        started = time.monotonic()
        completion = self._chat(request)
        latency = int((time.monotonic() - started) * 1000)
        return converse.from_openai(completion, latency, structured).body

    def _chat(self, request: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.router_url}/v1/chat/completions",
            data=json.dumps(request).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                result: dict[str, Any] = json.loads(resp.read())
                return result
        except urllib.error.HTTPError as exc:
            raise from_upstream(exc.code, exc.read().decode(errors="replace")) from exc
        except TimeoutError as exc:
            raise BedrockError(
                408, "ModelTimeoutException", "The local model took too long."
            ) from exc
        except (urllib.error.URLError, ConnectionError, OSError) as exc:
            raise BedrockError(
                503,
                "ServiceUnavailableException",
                "RelayLM's router is not reachable. Is `relaylm setup` running?",
            ) from exc


def _handler(proxy: Proxy) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass  # the call log (not stderr) is where calls are recorded

        def _send(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            try:
                match = _ROUTE.match(self.path.split("?", 1)[0])
                if match is None:
                    raise BedrockError(
                        404,
                        "UnknownOperationException",
                        f"{self.path} is not served by the RelayLM local stack.",
                    )
                if match["op"] != "converse":
                    raise validation(
                        f"{match['op']} is not supported by the RelayLM local stack "
                        "(Converse only)."
                    )
                _model = unquote(match["model"])  # every model id is the local one
                try:
                    body = json.loads(raw or b"{}")
                except ValueError as exc:
                    raise validation("The request body is not valid JSON.") from exc
                reply = proxy.converse(body)
            except BedrockError as err:
                self._send(err.status, err.body(), err.headers())
                return
            self._send(
                200, json.dumps(reply).encode(), {"Content-Type": "application/json"}
            )

    return Handler
