from pathlib import Path

import pytest

from relaylm.cloud.env import (
    PLACEHOLDER,
    cloud_env,
    render_env,
    render_unset,
    strip_env,
)


def test_endpoint_and_marker_always_set(tmp_path: Path) -> None:
    env = cloud_env({"AWS_PROFILE": "dev"}, 4321, home=tmp_path)
    assert env["AWS_ENDPOINT_URL_BEDROCK_RUNTIME"] == "http://127.0.0.1:4321"
    assert env["RELAYLM_CLOUD"] == "1"
    # Only the Bedrock runtime endpoint: S3 and the rest stay on AWS.
    assert "AWS_ENDPOINT_URL" not in env


def test_placeholders_only_when_no_aws_setup(tmp_path: Path) -> None:
    env = cloud_env({}, 1, home=tmp_path)
    assert env["AWS_ACCESS_KEY_ID"] == PLACEHOLDER
    assert env["AWS_SECRET_ACCESS_KEY"] == PLACEHOLDER
    assert env["AWS_REGION"] == "us-east-1"
    assert env["AWS_DEFAULT_REGION"] == "us-east-1"  # the one botocore reads
    assert PLACEHOLDER.startswith("relaylm-local-")


@pytest.mark.parametrize(
    "base",
    [
        {"AWS_ACCESS_KEY_ID": "AKIA"},
        {"AWS_PROFILE": "dev"},
        {"AWS_BEARER_TOKEN_BEDROCK": "tok"},
        {"AWS_WEB_IDENTITY_TOKEN_FILE": "/t"},
        {"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://x"},
    ],
)
def test_real_credentials_are_never_replaced(base: dict, tmp_path: Path) -> None:
    # Placeholders would break the app's real S3 or RDS calls.
    env = cloud_env(base, 1, home=tmp_path)
    assert "AWS_ACCESS_KEY_ID" not in env


def test_aws_config_files_count_as_setup(tmp_path: Path) -> None:
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "config").write_text("[default]\nregion = eu-west-1\n")
    env = cloud_env({}, 1, home=tmp_path)
    # The file's region and credentials stay in charge.
    assert "AWS_ACCESS_KEY_ID" not in env
    assert "AWS_REGION" not in env


def test_config_file_env_override_counts(tmp_path: Path) -> None:
    cfg = tmp_path / "custom"
    cfg.write_text("[default]\n")
    env = cloud_env({"AWS_CONFIG_FILE": str(cfg)}, 1, home=tmp_path / "nohome")
    assert "AWS_ACCESS_KEY_ID" not in env


@pytest.mark.parametrize("var", ["AWS_REGION", "AWS_DEFAULT_REGION"])
def test_region_kept(var: str, tmp_path: Path) -> None:
    env = cloud_env({var: "eu-central-1"}, 1, home=tmp_path)
    assert "AWS_REGION" not in env
    assert "AWS_DEFAULT_REGION" not in env


def test_bearer_token_is_never_set(tmp_path: Path) -> None:
    # botocore switches bedrock-runtime to Bearer auth when it sees one.
    assert "AWS_BEARER_TOKEN_BEDROCK" not in cloud_env({}, 1, home=tmp_path)


def test_mantle_is_routed_with_a_placeholder_api_key(tmp_path: Path) -> None:
    env = cloud_env({"AWS_PROFILE": "dev"}, 4321, home=tmp_path)
    assert env["ANTHROPIC_BEDROCK_MANTLE_BASE_URL"] == "http://127.0.0.1:4321/anthropic"
    # API-key mode: the Mantle client never resolves (possibly expired) SSO.
    assert env["ANTHROPIC_AWS_API_KEY"] == PLACEHOLDER


def test_developers_bearer_token_wins_for_mantle(tmp_path: Path) -> None:
    # It takes precedence over ANTHROPIC_AWS_API_KEY in the Mantle client.
    env = cloud_env({"AWS_BEARER_TOKEN_BEDROCK": "tok"}, 1, home=tmp_path)
    assert "ANTHROPIC_AWS_API_KEY" not in env


def test_openai_is_opt_in(tmp_path: Path) -> None:
    assert "OPENAI_BASE_URL" not in cloud_env({}, 1, home=tmp_path)
    env = cloud_env({}, 4321, home=tmp_path, openai=True)
    assert env["OPENAI_BASE_URL"] == "http://127.0.0.1:4321/openai/v1"
    assert env["OPENAI_API_KEY"] == PLACEHOLDER


def test_openai_keeps_an_existing_key(tmp_path: Path) -> None:
    env = cloud_env({"OPENAI_API_KEY": "sk-real"}, 1, home=tmp_path, openai=True)
    assert "OPENAI_API_KEY" not in env


def test_strip_env_removes_only_relaylm_settings() -> None:
    base = {
        "AWS_ENDPOINT_URL_BEDROCK_RUNTIME": "http://127.0.0.1:4100",
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL": "http://localhost:4100/anthropic",
        "OPENAI_BASE_URL": "https://api.openai.com/v1",  # the developer's own
        "ANTHROPIC_AWS_API_KEY": PLACEHOLDER,
        "AWS_ACCESS_KEY_ID": PLACEHOLDER,
        "AWS_PROFILE": "dev",
        "RELAYLM_CLOUD": "1",
    }
    assert strip_env(base) == {
        "OPENAI_BASE_URL": "https://api.openai.com/v1",
        "AWS_PROFILE": "dev",
    }


def test_render_bash_and_powershell() -> None:
    vars = {"A": "x", "B": "it's"}
    assert render_env(vars, "bash") == "export A='x'\nexport B='it'\"'\"'s'\n"
    assert render_env(vars, "powershell") == "$env:A = 'x'\n$env:B = 'it''s'\n"


def test_render_unset() -> None:
    assert render_unset(["A"], "bash") == "unset A\n"
    assert render_unset(["A"], "powershell") == (
        "Remove-Item Env:A -ErrorAction SilentlyContinue\n"
    )
