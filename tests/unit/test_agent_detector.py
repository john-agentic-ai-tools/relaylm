import json
from pathlib import Path

from relaylm.agents.detector import (
    _configure_claude_code,
    _configure_opencode,
    _detect_opencode,
    detect_and_configure_agents,
)

URL = "http://localhost:8000/v1"
MODEL = "Qwen/Qwen3-8B"


class TestDetectOpenCode:
    def test_no_opencode_config_returns_none(self) -> None:
        assert _detect_opencode() is None


class TestConfigureClaudeCode:
    def test_sets_base_url_and_model_keeping_other_keys(self, tmp_path: Path) -> None:
        config_path = tmp_path / "settings.json"
        config_path.write_text(
            json.dumps({"theme": "dark", "env": {"FOO": "1"}, "customApiUrl": "old"})
        )
        action = _configure_claude_code(config_path, URL, MODEL, dry_run=False)
        content = json.loads(config_path.read_text())
        assert action == "Configured"
        assert content["theme"] == "dark"
        assert content["env"] == {
            "FOO": "1",
            "ANTHROPIC_BASE_URL": "http://localhost:8000",
            "ANTHROPIC_MODEL": MODEL,
        }
        assert "customApiUrl" not in content

    def test_keeps_backup(self, tmp_path: Path) -> None:
        config_path = tmp_path / "settings.json"
        original = json.dumps({"theme": "dark"})
        config_path.write_text(original)
        _configure_claude_code(config_path, URL, MODEL, dry_run=False)
        assert (tmp_path / "settings.json.bak").read_text() == original

    def test_dry_run_does_not_write(self, tmp_path: Path) -> None:
        config_path = tmp_path / "settings.json"
        original = json.dumps({"model": "claude-sonnet-4-20250514"})
        config_path.write_text(original)
        action = _configure_claude_code(config_path, URL, MODEL, dry_run=True)
        assert action == "Would configure"
        assert config_path.read_text() == original

    def test_unparseable_file_is_left_alone(self, tmp_path: Path) -> None:
        # Regression: this used to be replaced with {} + two keys, wiping
        # every user setting.
        config_path = tmp_path / "settings.json"
        original = '{"theme": "dark",}'
        config_path.write_text(original)
        action = _configure_claude_code(config_path, URL, MODEL, dry_run=False)
        assert action.startswith("Skipped")
        assert config_path.read_text() == original


class TestConfigureOpenCode:
    def test_adds_provider_and_model(self, tmp_path: Path) -> None:
        config_path = tmp_path / "opencode.json"
        config_path.write_text(json.dumps({"theme": "x"}))
        _configure_opencode(config_path, URL + "/", MODEL, dry_run=False)
        content = json.loads(config_path.read_text())
        assert content["theme"] == "x"
        assert content["model"] == f"relaylm/{MODEL}"
        provider = content["provider"]["relaylm"]
        assert provider["options"]["baseURL"] == URL
        assert MODEL in provider["models"]

    def test_unparseable_file_is_left_alone(self, tmp_path: Path) -> None:
        config_path = tmp_path / "opencode.json"
        original = '{ // jsonc comment\n "model": "x" }'
        config_path.write_text(original)
        action = _configure_opencode(config_path, URL, MODEL, dry_run=False)
        assert action.startswith("Skipped")
        assert config_path.read_text() == original


class TestDetectAndConfigureAgents:
    def test_returns_results_when_no_agents_found(self) -> None:
        results = detect_and_configure_agents(URL, MODEL, dry_run=True)
        assert [r["agent"] for r in results] == ["claude-code", "opencode"]
        assert all(r["action"] == "Not found" for r in results)
