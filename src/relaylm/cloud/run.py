"""`relaylm cloud run`: one command, routed to the local stack for its lifetime.

The variables live only in the child's environment and no file is written,
so nothing RelayLM-specific can end up in what ships (FR-009).
"""

import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from relaylm.cloud.env import cloud_env
from relaylm.cloud.proxy import Proxy


def router_target(config: Mapping[str, Any]) -> tuple[str, str]:
    """(router URL, master key) from RelayLM's config, or RuntimeError."""
    from relaylm.router.litellm import ROUTER_PORT, local_host, master_key

    router = config.get("router") or {}
    if router.get("type") != "litellm":
        raise RuntimeError(
            "The local cloud stack needs RelayLM's LiteLLM router. "
            "Run `relaylm setup` (without `--router none`) first."
        )
    host = local_host(router.get("host", "127.0.0.1"))
    return f"http://{host}:{router.get('port', ROUTER_PORT)}", master_key()


def router_ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/health/liveliness", timeout=3) as resp:
            return bool(200 <= resp.status < 300)
    except (urllib.error.URLError, ConnectionError, OSError, TimeoutError):
        return False


def run(cmd: Sequence[str], config: Mapping[str, Any], *, openai: bool = False) -> int:
    """Run `cmd` with its Bedrock calls answered locally; return its exit code.

    Raises RuntimeError when the stack isn't ready, FileNotFoundError when
    `cmd` doesn't exist.
    """
    url, key = router_target(config)
    if not router_ready(url):
        raise RuntimeError(
            f"RelayLM's router is not answering at {url}. Run `relaylm setup` first."
        )
    with Proxy(url, key) as port:
        env = {**os.environ, **cloud_env(os.environ, port, openai=openai)}
        try:
            return subprocess.run(list(cmd), env=env, check=False).returncode
        except KeyboardInterrupt:
            return 130
