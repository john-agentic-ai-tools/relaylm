import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from relaylm.cli.app import app
from relaylm.cloud.check import scan
from relaylm.cloud.env import cloud_env, render_env

runner = CliRunner()

CLEAN = {
    "app/settings.py": (
        'BEDROCK = "https://bedrock-runtime.us-east-1.amazonaws.com"\n'
        'ENDPOINT = os.environ.get("AWS_ENDPOINT_URL_BEDROCK_RUNTIME")\n'
    ),
    "docker-compose.yml": (
        "services:\n  app:\n    environment:\n"
        "      DATABASE_URL: postgresql://localhost:5432/app\n"
        "      OPENAI_BASE_URL: https://api.openai.com/v1\n"
    ),
    "AGENTS.md": (
        "Set AWS_ENDPOINT_URL_BEDROCK_RUNTIME only through `relaylm cloud run`.\n"
    ),
}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _planted(root: Path) -> None:
    pasted = render_env(cloud_env({}, 4100, home=root / "nohome"), "bash")
    _write(
        root,
        {
            ".env": pasted,
            "Dockerfile": (
                "FROM python:3.12\n"
                "ENV AWS_ENDPOINT_URL_BEDROCK_RUNTIME http://localhost:4100\n"
            ),
            "template.yaml": (
                "Resources:\n  Fn:\n    Properties:\n      Environment:\n"
                "        Variables:\n"
                "          ANTHROPIC_BEDROCK_MANTLE_BASE_URL: "
                '"http://127.0.0.1:4100/anthropic"\n'
            ),
            "ci.ps1": "$env:OPENAI_BASE_URL = 'http://[::1]:4100/openai/v1'\n",
            "config.json": '{"AWS_ENDPOINT_URL_BEDROCK_RUNTIME": "http://127.0.0.1:1"}\n',
        },
    )


def test_clean_repo_has_no_hits(tmp_path: Path) -> None:
    _write(tmp_path, CLEAN)
    assert scan([tmp_path]) == []


def test_planted_settings_are_found_with_file_and_line(tmp_path: Path) -> None:
    _write(tmp_path, CLEAN)
    _planted(tmp_path)
    hits = {(h.path.name, h.line) for h in scan([tmp_path])}
    assert ("Dockerfile", 2) in hits
    assert ("template.yaml", 6) in hits
    assert ("ci.ps1", 1) in hits
    assert ("config.json", 1) in hits
    env_lines = {line for name, line in hits if name == ".env"}
    pasted = (tmp_path / ".env").read_text().splitlines()
    # Endpoint, Mantle URL, marker, placeholder key and credentials; a region
    # is an ordinary value, not a RelayLM setting.
    expected = {i for i, text in enumerate(pasted, 1) if "REGION" not in text}
    assert env_lines == expected
    assert not {name for name, _ in hits} & {"settings.py", "docker-compose.yml"}


def test_reasons_name_what_was_found(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {"a.env": "RELAYLM_CLOUD=1\nKEY=relaylm-local-placeholder\n"},
    )
    reasons = [h.reason for h in scan([tmp_path])]
    assert any("marker" in r for r in reasons)
    assert any("placeholder" in r for r in reasons)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_in_git_only_tracked_files_count(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _write(
        tmp_path, {"tracked.env": "RELAYLM_CLOUD=1\n", "local.env": "RELAYLM_CLOUD=1\n"}
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "tracked.env"], check=True)
    assert [h.path.name for h in scan([tmp_path])] == ["tracked.env"]


def test_explicit_files_are_scanned_as_given(tmp_path: Path) -> None:
    # pre-commit passes the staged files themselves.
    _write(tmp_path, {"x.env": "RELAYLM_CLOUD=1\n", "y.txt": "nothing\n"})
    hits = scan([tmp_path / "x.env", tmp_path / "y.txt"])
    assert [h.path.name for h in hits] == ["x.env"]


def test_binary_and_vendored_files_are_skipped(tmp_path: Path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\0RELAYLM_CLOUD=1")
    _write(tmp_path, {".venv/lib/x.py": "RELAYLM_CLOUD=1\n"})
    assert scan([tmp_path]) == []


def test_cli_exits_1_and_lists_hits(tmp_path: Path) -> None:
    _write(tmp_path, {"a.env": "RELAYLM_CLOUD=1\n"})
    result = runner.invoke(app, ["cloud", "check", str(tmp_path)])
    assert result.exit_code == 1
    assert "a.env:1:" in result.stdout


def test_cli_exits_0_when_clean(tmp_path: Path) -> None:
    _write(tmp_path, CLEAN)
    result = runner.invoke(app, ["cloud", "check", str(tmp_path)])
    assert result.exit_code == 0, result.output
