"""Router-neutral routing policy, read from relaylm's config.

Users set `routing.*` in ~/.config/relaylm/config.yml; each router backend
translates it to its own config, so the settings survive a router swap.
"""

from typing import Any

# A prompt with any of these goes to the cloud model. Chosen because the
# LiteLLM heuristic alone scored hard coding tasks (refactors, migrations,
# concurrency bugs) as SIMPLE/MEDIUM and kept them local.
DEFAULT_COMPLEX_KEYWORDS = (
    "refactor",
    "migrate",
    "migration",
    "architecture",
    "design a",
    "root cause",
    "race condition",
    "deadlock",
    "concurrency",
    "concurrent",
    "distributed",
    "investigate",
    "prove",
    "memory leak",
    "whole codebase",
    "entire codebase",
    "across the codebase",
)


def complex_keywords(config: dict[str, Any]) -> list[str]:
    """`routing.complex_keywords`, or the defaults when unset. [] disables."""
    value = (config.get("routing") or {}).get("complex_keywords")
    if value is None:
        return list(DEFAULT_COMPLEX_KEYWORDS)
    if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
        raise ValueError(
            "routing.complex_keywords in config.yml must be a list of strings"
        )
    return [k.strip() for k in value if k.strip()]
