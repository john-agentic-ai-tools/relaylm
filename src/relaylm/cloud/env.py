"""The variables that route one process's Bedrock calls to the local proxy.

Only service-specific endpoint variables are set, so the app's other AWS
calls (S3, RDS) are untouched. Placeholder credentials and a region are added
only on a machine with no AWS setup at all: they would otherwise replace the
developer's real ones. `AWS_BEARER_TOKEN_BEDROCK` is never set, because
botocore switches bedrock-runtime to Bearer auth when it sees one.
"""

from collections.abc import Mapping
from pathlib import Path

# Searchable, and accepted by no cloud: a leaked setting fails at once (FR-009b).
PLACEHOLDER = "relaylm-local-placeholder"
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


def _has_aws_setup(base: Mapping[str, str], home: Path) -> bool:
    if any(base.get(v) for v in _CREDENTIAL_VARS):
        return True
    files = (
        base.get("AWS_SHARED_CREDENTIALS_FILE") or home / ".aws" / "credentials",
        base.get("AWS_CONFIG_FILE") or home / ".aws" / "config",
    )
    return any(Path(f).is_file() for f in files)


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
    if openai:
        env["OPENAI_BASE_URL"] = f"{url}/openai/v1"
        if not base.get("OPENAI_API_KEY"):
            env["OPENAI_API_KEY"] = PLACEHOLDER  # the SDK refuses to start without one
    if not _has_aws_setup(base, home or Path.home()):
        env["AWS_ACCESS_KEY_ID"] = PLACEHOLDER
        env["AWS_SECRET_ACCESS_KEY"] = PLACEHOLDER
        if not (base.get("AWS_REGION") or base.get("AWS_DEFAULT_REGION")):
            # botocore reads only AWS_DEFAULT_REGION; apps often read AWS_REGION.
            env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = DEFAULT_REGION
    return env
