"""The standard proxy variables, for networks where the internet is reached
only through a proxy.

`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and `NO_PROXY` are passed on as set,
in both cases (curl and llama.cpp read only some lowercase names). Loopback
is always added to `NO_PROXY`, so calls between RelayLM's own parts never
reach the proxy.
"""

import hashlib
from collections.abc import Iterable, Mapping

_NAMES = ("http_proxy", "https_proxy", "all_proxy")
NAMES = tuple(n for name in (*_NAMES, "no_proxy") for n in (name.upper(), name))
LOOPBACK = ("localhost", "127.0.0.1", "::1")


def proxy_env(base: Mapping[str, str], bypass: Iterable[str] = ()) -> dict[str, str]:
    """Proxy variables from `base`, `NO_PROXY` extended by loopback and
    `bypass`; empty when no proxy is set."""
    env: dict[str, str] = {}
    for name in _NAMES:
        if value := base.get(name) or base.get(name.upper()):
            env[name.upper()] = env[name] = value
    if not env:
        return {}
    hosts: list[str] = []
    for value in (base.get("no_proxy", ""), base.get("NO_PROXY", "")):
        hosts += [h.strip() for h in value.split(",") if h.strip()]
    hosts += [*LOOPBACK, *bypass]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(dict.fromkeys(hosts))
    return env


def signature(base: Mapping[str, str]) -> str:
    """A short tag that changes with the proxy settings, '' with none: a
    container started without the proxy is replaced once one is set. Hashed,
    because a proxy URL can hold a password and labels are public."""
    env = proxy_env(base)
    if not env:
        return ""
    blob = "|".join(f"{k}={env[k]}" for k in sorted(env))
    return "proxy=" + hashlib.sha1(blob.encode()).hexdigest()[:8]
