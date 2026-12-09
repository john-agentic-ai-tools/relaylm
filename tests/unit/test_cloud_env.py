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


def _aws(home: Path, config: str, credentials: str | None = None) -> None:
    (home / ".aws").mkdir()
    (home / ".aws" / "config").write_text(config)
    if credentials is not None:
        (home / ".aws" / "credentials").write_text(credentials)


SSO_ONLY = """\
[sso-session corp]
sso_start_url = https://corp.awsapps.com/start
sso_region = us-east-1

[profile dev]
sso_session = corp
sso_account_id = 111111111111
sso_role_name = Dev
region = eu-west-1
"""


def test_static_default_profile_counts_as_setup(tmp_path: Path) -> None:
    _aws(
        tmp_path,
        "[default]\nregion = eu-west-1\n",
        "[default]\naws_access_key_id = AKIA\naws_secret_access_key = s\n",
    )
    env = cloud_env({}, 1, home=tmp_path)
    # The file's region and credentials stay in charge.
    assert "AWS_ACCESS_KEY_ID" not in env
    assert "AWS_REGION" not in env


def test_sso_only_config_gets_placeholders(tmp_path: Path) -> None:
    # botocore finds no credentials here and fails before sending anything.
    _aws(tmp_path, SSO_ONLY)
    env = cloud_env({}, 1, home=tmp_path)
    assert env["AWS_ACCESS_KEY_ID"] == env["AWS_SECRET_ACCESS_KEY"] == PLACEHOLDER
    assert env["AWS_DEFAULT_REGION"] == "us-east-1"


def test_default_sso_profile_without_a_cached_token_gets_placeholders(
    tmp_path: Path,
) -> None:
    _aws(tmp_path, SSO_ONLY.replace("[profile dev]", "[default]"))
    env = cloud_env({}, 1, home=tmp_path)
    assert env["AWS_ACCESS_KEY_ID"] == PLACEHOLDER
    assert "AWS_REGION" not in env  # the profile's own region is used


FUTURE = "2999-01-01T00:00:00Z"
PAST = "2000-01-01T00:00:00Z"


def _token(home: Path, **fields: str) -> None:
    import hashlib
    import json

    cache = home / ".aws" / "sso" / "cache"
    cache.mkdir(parents=True)
    name = f"{hashlib.sha1(b'corp').hexdigest()}.json"
    (cache / name).write_text(json.dumps(fields))


def test_default_sso_profile_with_a_live_login_counts_as_setup(
    tmp_path: Path,
) -> None:
    _aws(tmp_path, SSO_ONLY.replace("[profile dev]", "[default]"))
    _token(tmp_path, accessToken="t", expiresAt=FUTURE)
    assert "AWS_ACCESS_KEY_ID" not in cloud_env({}, 1, home=tmp_path)


@pytest.mark.parametrize(
    "token",
    [
        {"accessToken": "t", "expiresAt": PAST},  # expired, nothing to refresh it
        {
            "accessToken": "t",
            "expiresAt": PAST,
            "refreshToken": "r",
            "registrationExpiresAt": PAST,  # the refresh client expired too
        },
    ],
)
def test_aws_profile_with_an_expired_sso_login_gets_placeholders(
    token: dict, tmp_path: Path
) -> None:
    # The profile stays set in the shell for live Bedrock runs; botocore
    # would raise TokenRetrievalError before sending anything.
    _aws(tmp_path, SSO_ONLY)
    _token(tmp_path, **token)
    env = cloud_env({"AWS_PROFILE": "dev"}, 1, home=tmp_path)
    assert env["AWS_ACCESS_KEY_ID"] == PLACEHOLDER
    assert "AWS_REGION" not in env  # the profile's own region is used


def test_expired_sso_login_that_can_refresh_counts_as_setup(tmp_path: Path) -> None:
    _aws(tmp_path, SSO_ONLY)
    _token(
        tmp_path,
        accessToken="t",
        expiresAt=PAST,
        refreshToken="r",
        registrationExpiresAt=FUTURE,
    )
    assert "AWS_ACCESS_KEY_ID" not in cloud_env(
        {"AWS_PROFILE": "dev"}, 1, home=tmp_path
    )


@pytest.mark.parametrize(
    "base",
    [
        {"AWS_PROFILE": "dev"},
        {"AWS_DEFAULT_PROFILE": "dev"},
        # botocore reads AWS_DEFAULT_PROFILE first, so `other` is ignored.
        {"AWS_DEFAULT_PROFILE": "dev", "AWS_PROFILE": "other"},
    ],
)
def test_aws_profile_with_static_keys_counts_as_setup(
    base: dict[str, str], tmp_path: Path
) -> None:
    _aws(
        tmp_path,
        "[profile other]\nregion = eu-west-1\n",
        "[dev]\naws_access_key_id = AKIA\naws_secret_access_key = s\n",
    )
    assert "AWS_ACCESS_KEY_ID" not in cloud_env(base, 1, home=tmp_path)


def test_region_only_default_profile_gets_placeholder_keys(tmp_path: Path) -> None:
    _aws(tmp_path, "[default]\nregion = eu-west-1\n")
    env = cloud_env({}, 1, home=tmp_path)
    assert env["AWS_ACCESS_KEY_ID"] == PLACEHOLDER
    assert "AWS_REGION" not in env


def test_config_file_env_override_counts(tmp_path: Path) -> None:
    cfg = tmp_path / "custom"
    cfg.write_text("[default]\ncredential_process = get-creds\n")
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


def test_strip_env_keeps_a_developers_own_variable_with_the_prefix() -> None:
    assert strip_env({"MY_TOKEN": PLACEHOLDER}) == {"MY_TOKEN": PLACEHOLDER}
