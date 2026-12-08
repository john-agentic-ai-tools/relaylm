# Research: Local Cloud Stack (013)

## Phase 0 spike: does the router keep structured output? (2026-12-08)

**Question:** `d3-forge-evaluate` sends Claude calls through
`AnthropicBedrockMantle` with `output_config.format` set to a JSON schema. If
those calls go through RelayLM's LiteLLM router (`/v1/messages`), does vLLM
receive a constrained `response_format`, or does the router drop it?

**Method:** the pinned router image (`ghcr.io/berriai/litellm:v1.108.9`)
was configured the way RelayLM configures it: `hosted_vllm/` local model,
the master key, and `use_chat_completions_url_for_anthropic_messages`. It
sat in front of a stub OpenAI-compatible server that records every request
body. Requests were sent with the real SDKs, configured by environment only.

**Results:**

1. **Messages with `output_config.format` are kept.** This request:

   ```python
   AnthropicBedrockMantle(max_retries=0).messages.create(
       model="local", max_tokens=200, system=...,
       messages=[...],
       output_config={"format": {"type": "json_schema", "schema": schema}})
   ```

   was configured only by `ANTHROPIC_BEDROCK_MANTLE_BASE_URL` and
   `ANTHROPIC_AWS_API_KEY` (`anthropic` 2.18.0). It reached the backend as:

   ```json
   {"model": "stub-model", "max_tokens": 200,
    "response_format": {"type": "json_schema", "json_schema": {
      "name": "structured_output", "schema": {...}, "strict": true}}}
   ```

   The reply came back in Messages shape (`stop_reason: end_turn`, a text
   block, usage 10/5). The Mantle client's `Authorization: Bearer` key was
   accepted as the master key.
2. **A named `tool_choice` on `/v1/chat/completions` is kept.** `tools` and
   `tool_choice: {"type": "function", "function": {"name": "reply"}}` reached
   the backend unchanged, and the reply's `tool_calls` came back intact. This
   is the path the Converse translator uses for forced-tool models (Nova 2
   Lite).

**Decision:** the plan's fallback (the proxy translating Messages itself) is
**not needed**. The proxy forwards `/anthropic/v1/messages` to the router's
`/v1/messages`, rewriting only `model` to `local` and the key to the master
key.

**Not covered here:** whether vLLM with the real local model meets the schema
in practice. That is SC-004, measured in the manual verification.

## SDK credential precedence (2026-12-08)

- `botocore` 1.44.20 reads `AWS_BEARER_TOKEN_<SERVICE>` (`botocore/utils.py`),
  so `AWS_BEARER_TOKEN_BEDROCK` switches `bedrock-runtime` clients to
  `Authorization: Bearer`. RelayLM therefore never sets it: the plan's
  placeholder key goes in `ANTHROPIC_AWS_API_KEY`, which only the Mantle
  client reads. A developer's own `AWS_BEARER_TOKEN_BEDROCK` reaches the
  loopback proxy, which uses it for `--target bedrock`.
- `anthropic` 2.18.0 still reads `ANTHROPIC_BEDROCK_MANTLE_BASE_URL` (shown
  by the spike above).

## Dependency update (Phase 0, constitution workflow)

- `uv lock --upgrade`: 30 packages updated. Notable: `typer` 0.25 to 0.29, which
  no longer depends on `click`. `tests/unit/test_cli_setup.py` imported
  `click.testing.Result`, and now imports it from `typer.testing`.
- Added the extra `cloud = ["botocore>=1.44.20"]` (for `--target bedrock`
  re-signing), and `boto3` and `anthropic` to `dev` (contract tests).
- `pip-audit`: no known vulnerabilities.
- `pytest tests`: 437 passed, 9 skipped. `ruff check` and `mypy src` are clean.
