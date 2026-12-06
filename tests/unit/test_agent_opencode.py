import json

import pytest

from relaylm.agents import opencode
from relaylm.agents.jsonfile import has_comments

URL, KEY = "http://127.0.0.1:4000/v1", "sk-test"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("relaylm.config.backup.BACKUP_DIR", tmp_path / "backups")
    return tmp_path


def _cfg(home):
    return home / ".config" / "opencode"


def test_creates_new_file(home):
    r = opencode.apply(URL, KEY)
    assert r.status == "written" and r.backup is None
    data = json.loads(r.path.read_text())
    assert r.path == _cfg(home) / "opencode.json"
    assert data["provider"]["relaylm"] == opencode.provider_block(URL, KEY)
    assert "model" not in data


def test_keeps_other_providers_and_keys_and_backs_up(home):
    path = _cfg(home) / "opencode.json"
    path.parent.mkdir(parents=True)
    original = '{"model": "x/y", "provider": {"other": {"npm": "z"}}}'
    path.write_text(original)
    r = opencode.apply(URL, KEY)
    data = json.loads(path.read_text())
    assert data["model"] == "x/y"
    assert data["provider"]["other"] == {"npm": "z"}
    assert "relaylm" in data["provider"]
    assert r.backup is not None and r.backup.read_text() == original


def test_second_run_writes_nothing(home):
    opencode.apply(URL, KEY)
    r = opencode.apply(URL, KEY)
    assert r.status == "unchanged"
    assert not (home / "backups").exists()


def test_jsonc_with_comments_is_left_alone(home):
    path = _cfg(home) / "opencode.jsonc"
    path.parent.mkdir(parents=True)
    original = '{\n  // my settings\n  "model": "x/y"\n}\n'
    path.write_text(original)
    r = opencode.apply(URL, KEY)
    assert r.status == "manual" and r.path == path
    assert '"relaylm"' in r.snippet
    assert path.read_text() == original


def test_set_default_sets_model(home):
    r = opencode.apply(URL, KEY, set_default=True)
    assert json.loads(r.path.read_text())["model"] == "relaylm/relaylm-auto"


def test_remove_undoes_apply(home):
    r = opencode.apply(URL, KEY, set_default=True)
    opencode.remove(r.path)
    data = json.loads(r.path.read_text())
    assert data["provider"] == {} and "model" not in data


def test_config_path_prefers_jsonc_then_json(home):
    base = _cfg(home)
    assert opencode.config_path() == base / "opencode.json"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text("{}")
    assert opencode.config_path() == base / "opencode.json"
    (base / "opencode.jsonc").write_text("{}")
    assert opencode.config_path() == base / "opencode.jsonc"


def test_config_path_respects_xdg(home, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg"))
    assert opencode.config_path() == home / "xdg" / "opencode" / "opencode.json"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": "http://x/*y*/"}', False),
        ('{"a": "say \\"//\\" ok"}', False),
        ('{"a": 1} // trailing', True),
        ('{/* c */ "a": 1}', True),
        ("{}", False),
    ],
)
def test_has_comments(text, expected):
    assert has_comments(text) is expected
