import json

import pytest

from relaylm.cloud.errors import BedrockError, from_upstream


def _litellm(message: str) -> str:
    return json.dumps({"error": {"message": message, "type": "None", "code": "400"}})


def test_context_overflow_is_a_validation_error_naming_the_local_limit() -> None:
    text = _litellm(
        "This model's maximum context length is 32768 tokens. However, you "
        "requested 40000 tokens."
    )
    err = from_upstream(400, text)
    assert (err.status, err.code) == (400, "ValidationException")
    assert "local model" in err.message
    assert "32768" in err.message


@pytest.mark.parametrize(
    ("status", "code", "out"),
    [
        (400, "ValidationException", 400),
        (422, "ValidationException", 400),
        (429, "ThrottlingException", 429),
        (500, "ServiceUnavailableException", 503),
        (502, "ServiceUnavailableException", 503),
        (401, "InternalServerException", 500),
    ],
)
def test_status_mapping(status: int, code: str, out: int) -> None:
    err = from_upstream(status, _litellm("boom"))
    assert (err.status, err.code) == (out, code)
    assert "boom" in err.message


def test_non_json_upstream_body_is_kept_as_message() -> None:
    assert "plain text" in from_upstream(500, "plain text").message


def test_wire_format_is_what_botocore_parses() -> None:
    err = BedrockError(400, "ValidationException", "bad")
    assert err.headers() == {
        "Content-Type": "application/json",
        "x-amzn-ErrorType": "ValidationException",
    }
    assert json.loads(err.body()) == {"message": "bad"}
