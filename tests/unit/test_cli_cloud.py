import os
import sys
from unittest.mock import patch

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
