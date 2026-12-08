import os
import sys
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from relaylm.cli.app import app
from relaylm.config.loader import CONFIG_DIR, save_config
from relaylm.router.litellm import master_key

runner = CliRunner()

# Exits 3 only when routed to a loopback proxy, so the test sees the env.
CHILD = [
    sys.executable,
    "-c",
    "import os, sys; "
    "url = os.environ.get('AWS_ENDPOINT_URL_BEDROCK_RUNTIME', ''); "
    "sys.exit(3 if url.startswith('http://127.0.0.1:') else 9)",
]


def _litellm_config() -> None:
    save_config({"router": {"type": "litellm", "host": "127.0.0.1", "port": 4000}})
    master_key()  # setup creates it before the router runs


def test_run_passes_the_childs_exit_code_and_leaves_nothing_behind() -> None:
    _litellm_config()
    before = set(CONFIG_DIR.rglob("*"))
    with patch("relaylm.cloud.run.router_ready", return_value=True):
        result = runner.invoke(app, ["cloud", "run", "--target", "local", "--", *CHILD])
    assert result.exit_code == 3, result.output
    assert "AWS_ENDPOINT_URL_BEDROCK_RUNTIME" not in os.environ
    assert set(CONFIG_DIR.rglob("*")) == before  # no file written


def test_run_without_a_router_says_what_to_do() -> None:
    _litellm_config()
    with patch("relaylm.cloud.run.router_ready", return_value=False):
        result = runner.invoke(app, ["cloud", "run", "--", *CHILD])
    assert result.exit_code == 1
    assert "relaylm setup" in result.output


def test_run_needs_the_litellm_router() -> None:
    save_config({"router": {"type": "none", "port": 8000}})
    result = runner.invoke(app, ["cloud", "run", "--", *CHILD])
    assert result.exit_code == 1
    assert "router" in result.output


def test_unknown_command_exits_127() -> None:
    _litellm_config()
    with patch("relaylm.cloud.run.router_ready", return_value=True):
        result = runner.invoke(app, ["cloud", "run", "--", "no-such-command-xyz"])
    assert result.exit_code == 127
    assert "no-such-command-xyz" in result.output


def test_unsupported_target_is_rejected() -> None:
    result = runner.invoke(app, ["cloud", "run", "--target", "moon", "--", *CHILD])
    assert result.exit_code == 2


def test_openai_flag_routes_the_openai_sdk_too() -> None:
    _litellm_config()
    child = [
        sys.executable,
        "-c",
        "import os, sys; "
        "url = os.environ.get('OPENAI_BASE_URL', ''); "
        "sys.exit(4 if url.endswith('/openai/v1') else 9)",
    ]
    with patch("relaylm.cloud.run.router_ready", return_value=True):
        plain = runner.invoke(app, ["cloud", "run", "--", *child])
        routed = runner.invoke(app, ["cloud", "run", "--openai", "--", *child])
    assert (plain.exit_code, routed.exit_code) == (9, 4)


def test_direct_removes_relaylm_settings_and_needs_no_router(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Left over from `eval "$(relaylm cloud env)"` in this shell.
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "http://127.0.0.1:4100")
    save_config({"router": {"type": "none"}})
    child = [
        sys.executable,
        "-c",
        "import os, sys; "
        "sys.exit(5 if 'AWS_ENDPOINT_URL_BEDROCK_RUNTIME' not in os.environ else 9)",
    ]
    result = runner.invoke(app, ["cloud", "run", "--target", "direct", "--", *child])
    assert result.exit_code == 5, result.output


def test_bedrock_without_credentials_fails_before_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(env: object) -> None:
        raise RuntimeError("No AWS credentials found. Run `aws sso login`.")

    monkeypatch.setattr("relaylm.cloud.forward.Forwarder.from_env", refuse)
    result = runner.invoke(app, ["cloud", "run", "--target", "bedrock", "--", *CHILD])
    assert result.exit_code == 1
    assert "aws sso login" in result.output


def test_env_prints_lines_for_the_shell_and_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_PROFILE", "dev")  # real setup: no placeholder creds
    result = runner.invoke(app, ["cloud", "env", "--shell", "bash", "--port", "4100"])
    assert result.exit_code == 0
    assert "export AWS_ENDPOINT_URL_BEDROCK_RUNTIME='http://127.0.0.1:4100'" in (
        result.stdout
    )
    assert "AWS_ACCESS_KEY_ID" not in result.stdout
    assert "relaylm cloud check" in result.stderr  # the do-not-commit warning
    # Unset only what RelayLM set in this shell, never the developer's own.
    monkeypatch.setenv("AWS_ENDPOINT_URL_BEDROCK_RUNTIME", "http://127.0.0.1:4100")
    unset = runner.invoke(app, ["cloud", "env", "--shell", "powershell", "--unset"])
    assert unset.stdout == (
        "Remove-Item Env:AWS_ENDPOINT_URL_BEDROCK_RUNTIME "
        "-ErrorAction SilentlyContinue\n"
    )


def test_serve_reports_a_busy_port() -> None:
    import socket

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        _litellm_config()
        with patch("relaylm.cloud.run.router_ready", return_value=True):
            result = runner.invoke(app, ["cloud", "serve", "--port", str(port)])
    assert result.exit_code == 1
    assert str(port) in result.output
    assert "--port" in result.output
