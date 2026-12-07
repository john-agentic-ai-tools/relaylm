"""Add the RelayLM provider to OpenCode's global config."""

import json
import os
from pathlib import Path
from typing import Any

from relaylm.agents import jsonfile
from relaylm.models.selector import MIN_CONTEXT_TOKENS
from relaylm.router.litellm import AUTO_MODEL, LOCAL_MODEL, OUTPUT_RESERVE_TOKENS
from relaylm.schemas.autoconfig import AgentConfigResult

NAME = "opencode"
PROVIDER = "relaylm"
DEFAULT_MODEL = f"{PROVIDER}/{AUTO_MODEL}"


def config_path() -> Path:
    """OpenCode reads ``~/.config/opencode`` on every OS, Windows included."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = (Path(xdg) if xdg else Path.home() / ".config") / "opencode"
    if not xdg:
        win_home = jsonfile.wsl_windows_home("opencode", ".config/opencode")
        if win_home is not None:
            base = win_home / ".config" / "opencode"
    for name in ("opencode.jsonc", "opencode.json"):
        if (base / name).exists():
            return base / name
    return base / "opencode.json"


# The local model's window, so OpenCode compacts before it overflows. Auto
# may route to the local model, so it gets the same limit.
# shortcut: assumes setup's default context; read the saved --max-model-len
# if users start changing it.
_LIMIT = {"context": MIN_CONTEXT_TOKENS, "output": OUTPUT_RESERVE_TOKENS}


def provider_block(url: str, key: str) -> dict[str, Any]:
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "RelayLM",
        "options": {"baseURL": url, "apiKey": key},
        "models": {
            AUTO_MODEL: {"name": "RelayLM auto", "limit": _LIMIT},
            LOCAL_MODEL: {"name": "RelayLM local", "limit": _LIMIT},
        },
    }


def apply(url: str, key: str, set_default: bool = False) -> AgentConfigResult:
    path = config_path()
    data = jsonfile.read(path)
    wanted: dict[str, Any] = {"provider": {PROVIDER: provider_block(url, key)}}
    if set_default:
        wanted["model"] = DEFAULT_MODEL
    if data is None:
        return AgentConfigResult(
            agent=NAME,
            status="manual",
            path=path,
            snippet=json.dumps(wanted, indent=2),
        )
    new = {"$schema": "https://opencode.ai/config.json", **data}
    new["provider"] = {**data.get("provider", {}), **wanted["provider"]}
    if set_default:
        new["model"] = DEFAULT_MODEL
    if new == data:
        return AgentConfigResult(agent=NAME, status="unchanged", path=path)
    saved = jsonfile.write(path, new, NAME)
    return AgentConfigResult(agent=NAME, status="written", path=path, backup=saved)


def remove(path: Path) -> None:
    """Undo ``apply`` on a file RelayLM created (no backup to restore)."""
    data = jsonfile.read(path)
    if not data:
        return
    data.get("provider", {}).pop(PROVIDER, None)
    if data.get("model") == DEFAULT_MODEL:
        del data["model"]
    jsonfile.write(path, data, NAME)
