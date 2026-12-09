"""The variables that route one process's Bedrock calls to the local proxy.

Only service-specific endpoint variables are set, so the app's other AWS
calls (S3, RDS) are untouched. Placeholder credentials (and a region, if none
is set) are added only when botocore could find no credentials at all, such as
SSO profiles with no default profile: they would otherwise replace the
developer's real ones. `AWS_BEARER_TOKEN_BEDROCK` is never set, because
botocore switches bedrock-runtime to Bearer auth when it sees one.
"""

import configparser
import hashlib
from collections.abc import Mapping
from pathlib import Path

from relaylm.netproxy import proxy_env

# Searchable, and accepted by no cloud: a leaked setting fails at once (FR-009b).
KEY_PREFIX = "relaylm-local-"
PLACEHOLDER = KEY_PREFIX + "placeholder"
MARKER = "RELAYLM_CLOUD"
LOOPBACK = "127.0.0.1"
DEFAULT_REGION = "us-east-1"

_CREDENTIAL_VARS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_PROFILE",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
)


# Keys that give a profile credentials botocore can resolve on its own.
_SOURCES = {
    "aws_access_key_id",
    "credential_process",
    "credential_source",
    "role_arn",
    "web_identity_token_file",
}


def _default_profile(base: Mapping[str, str], home: Path) -> dict[str, str] | None:
    """The default profile's settings from both AWS files; None if unreadable."""
    settings: dict[str, str] = {}
    files = (
        (base.get("AWS_CONFIG_FILE") or home / ".aws" / "config", "profile default"),
        (base.get("AWS_SHARED_CREDENTIALS_FILE") or home / ".aws" / "credentials", ""),
    )
    for path, alias in files:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            parser.read(path, encoding="utf-8")
        except (configparser.Error, UnicodeDecodeError):
            return None
        for section in ("default", alias):
            if parser.has_section(section):
                settings.update(parser[section])
    return settings


def _sso_token_cached(settings: Mapping[str, str], home: Path) -> bool:
    # botocore's cache file name; it may refresh an expired token, so a
    # file at all counts (no network call to find out).
    key = settings.get("sso_session") or settings.get("sso_start_url", "")
    name = hashlib.sha1(key.encode()).hexdigest() + ".json"
    return (home / ".aws" / "sso" / "cache" / name).is_file()


def _has_aws_setup(base: Mapping[str, str], home: Path) -> tuple[bool, bool]:
    """(botocore can find credentials, a region is configured), decided from
    the environment and the AWS files only: no SSO refresh, no network."""
    region = bool(base.get("AWS_REGION") or base.get("AWS_DEFAULT_REGION"))
    if any(base.get(v) for v in _CREDENTIAL_VARS):
        return True, region
    settings = _default_profile(base, home)
    if settings is None:
        return True, region  # a file botocore can't read either: leave it alone
    region = region or "region" in settings
    if _SOURCES & settings.keys():
        return True, region
    if "sso_session" in settings or "sso_start_url" in settings:
        return _sso_token_cached(settings, home), region
    return False, region


def cloud_env(
    base: Mapping[str, str],
    port: int,
    *,
    home: Path | None = None,
    openai: bool = False,
) -> dict[str, str]:
    """Variables to add to `base` for a process routed to the proxy on `port`.

    `openai` also routes the OpenAI SDK; it is opt-in, so an app's real
    OpenAI use isn't sent to the local model unasked.
    """
    url = f"http://{LOOPBACK}:{port}"
    env = {
        "AWS_ENDPOINT_URL_BEDROCK_RUNTIME": url,
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL": f"{url}/anthropic",
        MARKER: "1",
    }
    if not base.get("AWS_BEARER_TOKEN_BEDROCK"):
        # API-key mode, so the Mantle client never resolves (maybe expired)
        # SSO credentials. A developer's bearer token wins in that client.
        env["ANTHROPIC_AWS_API_KEY"] = PLACEHOLDER
    if no_proxy := proxy_env(base).get("NO_PROXY"):
        # The app's SDK must reach the loopback proxy, not the corporate one.
        env["NO_PROXY"] = env["no_proxy"] = no_proxy
    if openai:
        env["OPENAI_BASE_URL"] = f"{url}/openai/v1"
        if not base.get("OPENAI_API_KEY"):
            env["OPENAI_API_KEY"] = PLACEHOLDER  # the SDK refuses to start without one
    has_credentials, has_region = _has_aws_setup(base, home or Path.home())
    if not has_credentials:
        # botocore would fail before sending, and so would every other AWS
        # client in this process: placeholders take nothing away from them.
        env["AWS_ACCESS_KEY_ID"] = PLACEHOLDER
        env["AWS_SECRET_ACCESS_KEY"] = PLACEHOLDER
        if not has_region:
            # botocore reads only AWS_DEFAULT_REGION; apps often read AWS_REGION.
            env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = DEFAULT_REGION
    return env


_ENDPOINTS = (
    "AWS_ENDPOINT_URL_BEDROCK_RUNTIME",
    "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
    "OPENAI_BASE_URL",
)
_LOOPBACK_URL = ("http://127.", "http://localhost", "http://[::1]")


# The only variables RelayLM ever sets to a placeholder.
_PLACEHOLDER_VARS = (
    "ANTHROPIC_AWS_API_KEY",
    "OPENAI_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
)


def relaylm_vars(base: Mapping[str, str]) -> list[str]:
    """Names in `base` that RelayLM set: loopback endpoints, placeholders, marker."""
    return [
        name
        for name, value in base.items()
        if name == MARKER
        or (name in _PLACEHOLDER_VARS and value.startswith(KEY_PREFIX))
        or (name in _ENDPOINTS and value.startswith(_LOOPBACK_URL))
    ]


def strip_env(base: Mapping[str, str]) -> dict[str, str]:
    """`base` without RelayLM's settings: exactly what production would see."""
    drop = set(relaylm_vars(base))
    return {k: v for k, v in base.items() if k not in drop}


def _quote(value: str, shell: str) -> str:
    if shell == "powershell":
        return "'" + value.replace("'", "''") + "'"
    return "'" + value.replace("'", "'\"'\"'") + "'"


def render_env(variables: Mapping[str, str], shell: str) -> str:
    if shell == "powershell":
        return "".join(f"$env:{k} = {_quote(v, shell)}\n" for k, v in variables.items())
    return "".join(f"export {k}={_quote(v, shell)}\n" for k, v in variables.items())


def render_unset(names: list[str], shell: str) -> str:
    if shell == "powershell":
        return "".join(
            f"Remove-Item Env:{n} -ErrorAction SilentlyContinue\n" for n in names
        )
    return "".join(f"unset {n}\n" for n in names)
