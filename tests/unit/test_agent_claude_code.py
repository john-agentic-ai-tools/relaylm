import json

import pytest

from relaylm.agents import claude_code

URL, KEY = "http://127.0.0.1:4000/v1", "sk-test"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("relaylm.agents.detector._wsl2_windows_home", lambda: None)
    monkeypatch.setattr("relaylm.config.backup.BACKUP_DIR", tmp_path / "backups")
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"theme": "dark", "env": {"FOO": "1"}}))
    return path


def test_merge_keeps_other_keys_and_backs_up(settings):
    original = settings.read_text()
    r = claude_code.apply(URL, KEY)
    data = json.loads(settings.read_text())
    assert r.path == settings and r.status == "written"
    assert data["theme"] == "dark" and data["env"]["FOO"] == "1"
    assert data["env"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4000"
    assert data["env"]["ANTHROPIC_AUTH_TOKEN"] == KEY
    assert all(data["env"][k] == "relaylm-auto" for k in claude_code.MODEL_KEYS)
    assert r.backup is not None and r.backup.read_text() == original
    assert claude_code.apply(URL, KEY).status == "unchanged"


def test_remove_deletes_only_relaylm_keys(settings):
    claude_code.apply(URL, KEY)
    assert claude_code.remove() is True
    assert json.loads(settings.read_text()) == {"theme": "dark", "env": {"FOO": "1"}}
    assert claude_code.remove() is False
