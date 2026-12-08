"""Bedrock-shaped errors, so an app's own error handling runs as in the cloud."""

import json
import re

_CONTEXT = re.compile(r"maximum context length is (\d+)", re.IGNORECASE)


class BedrockError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def headers(self) -> dict[str, str]:
        # botocore's REST-JSON parser takes the code from this header.
        return {"Content-Type": "application/json", "x-amzn-ErrorType": self.code}

    def body(self) -> bytes:
        return json.dumps({"message": self.message}).encode()


def validation(message: str) -> BedrockError:
    return BedrockError(400, "ValidationException", message)


def _message(text: str) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return str(err["message"])
    return text


def from_upstream(status: int, text: str) -> BedrockError:
    """The Bedrock error for a failed router call."""
    message = _message(text)
    if match := _CONTEXT.search(message):
        return validation(
            f"Input is too long for the local model (RelayLM): its context is "
            f"{match.group(1)} tokens. {message}"
        )
    if status in (400, 422):
        return validation(message)
    if status == 429:
        return BedrockError(429, "ThrottlingException", message)
    if status in (401, 403):
        # Our own key was refused: a RelayLM problem, not the app's.
        return BedrockError(
            500, "InternalServerException", f"RelayLM router refused the key: {message}"
        )
    return BedrockError(503, "ServiceUnavailableException", message)
