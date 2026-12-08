import json
import os
import sys
from pathlib import Path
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
    assert "relaylm cloud setup" in result.output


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


def test_run_ends_with_a_summary_that_flags_zero_calls() -> None:
    _litellm_config()
    with patch("relaylm.cloud.run.router_ready", return_value=True):
        result = runner.invoke(app, ["cloud", "run", "--", *CHILD])
    # CHILD makes no model call: a hint that the app may not read the variable.
    assert "no model calls" in result.stderr


def _log_records() -> None:
    from relaylm.cloud.log import LOG_FILE

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"run": "old", "target": "local", "model": "m0", "input_tokens": 1,
         "output_tokens": 1, "latency_ms": 1},
        {"run": "new", "target": "local", "model": "deepseek.v3.2",
         "input_tokens": 1000, "output_tokens": 1000, "latency_ms": 10,
         "schema_miss": True},
    ]  # fmt: skip
    LOG_FILE.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_log_shows_the_last_run_by_default(tmp_path: Path) -> None:
    _log_records()
    result = runner.invoke(app, ["cloud", "log"])
    assert result.exit_code == 0, result.output
    assert "deepseek.v3.2" in result.stdout
    assert "m0" not in result.stdout
    everything = runner.invoke(app, ["cloud", "log", "--run", "all"])
    assert "m0" in everything.stdout


def test_log_with_prices(tmp_path: Path) -> None:
    _log_records()
    prices = tmp_path / "prices.yml"
    prices.write_text("deepseek.v3.2: {input: 1.0, output: 2.0}\n")
    result = runner.invoke(app, ["cloud", "log", "--prices", str(prices)])
    assert "est. $3.00 avoided" in result.stdout


def test_log_when_empty() -> None:
    from relaylm.cloud.log import LOG_FILE

    LOG_FILE.unlink(missing_ok=True)
    result = runner.invoke(app, ["cloud", "log"])
    assert result.exit_code == 0
    assert "No calls logged" in result.output
