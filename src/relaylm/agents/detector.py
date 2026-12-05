import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

Mutator = Callable[[dict[str, Any]], None]


def _detect_claude_code() -> Path | None:
    claude_settings = Path.home() / ".claude" / "settings.json"
    if claude_settings.exists():
        return claude_settings
    return None


def _detect_opencode() -> Path | None:
    opencode_config = Path.home() / ".config" / "opencode" / "opencode.json"
    if opencode_config.exists():
        return opencode_config
    return None


def _update_json(config_path: Path, mutate: Mutator, dry_run: bool) -> str:
    """Apply `mutate` to a JSON file. Returns the action taken.

    Never overwrites a file it cannot parse (JSONC, typos): that would
    destroy the user's settings. Keeps a `.bak` copy before writing.
    """
    try:
        content = json.loads(config_path.read_text())
    except (json.JSONDecodeError, OSError):
        return "Skipped (could not parse; edit it by hand)"
    if not isinstance(content, dict):
        return "Skipped (not a JSON object)"
    mutate(content)
    if dry_run:
        return "Would configure"
    shutil.copy2(config_path, config_path.with_name(config_path.name + ".bak"))
    config_path.write_text(json.dumps(content, indent=2))
    return "Configured"


def _configure_claude_code(
    config_path: Path, endpoint_url: str, model: str, dry_run: bool
) -> str:
    def mutate(content: dict[str, Any]) -> None:
        # Keys older RelayLM versions wrote; Claude Code never read them.
        content.pop("apiProvider", None)
        content.pop("customApiUrl", None)
        env = content.setdefault("env", {})
        # Claude Code appends /v1/messages itself.
        env["ANTHROPIC_BASE_URL"] = endpoint_url.rstrip("/").removesuffix("/v1")
        env["ANTHROPIC_MODEL"] = model

    return _update_json(config_path, mutate, dry_run)


def _configure_opencode(
    config_path: Path, endpoint_url: str, model: str, dry_run: bool
) -> str:
    def mutate(content: dict[str, Any]) -> None:
        content.setdefault("provider", {})["relaylm"] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "RelayLM (local vLLM)",
            "options": {"baseURL": endpoint_url.rstrip("/")},
            "models": {model: {}},
        }
        content["model"] = f"relaylm/{model}"

    return _update_json(config_path, mutate, dry_run)


def detect_and_configure_agents(
    endpoint_url: str, model: str, dry_run: bool = False
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for agent, detect, configure in (
        ("claude-code", _detect_claude_code, _configure_claude_code),
        ("opencode", _detect_opencode, _configure_opencode),
    ):
        path = detect()
        action = configure(path, endpoint_url, model, dry_run) if path else "Not found"
        config_path = str(path) if path else None
        results.append({"agent": agent, "config_path": config_path, "action": action})
    return results
