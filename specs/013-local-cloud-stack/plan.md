# Plan: Local cloud stack (spec 013)

Once approved, this plan is saved as `specs/013-local-cloud-stack/plan.md`,
next to [spec.md](specs/013-local-cloud-stack/spec.md).

## Context

Teams build apps that call Amazon Bedrock in production (for example
`d3-forge-evaluate`). They need cheap trial and error (prompt refinement,
evaluation runs) on a local model, plus a one-flag switch back to Bedrock.
Nothing RelayLM-specific may reach what ships. The spec settles these points:

- The switch is on the app side and chosen per process.
- There are three targets:
  - `local`: RelayLM's model answers.
  - `bedrock`: RelayLM forwards each call to Bedrock and logs it.
  - `direct`: RelayLM is not in the path at all.
- A leak guard (`relaylm cloud check`) finds RelayLM settings in a repo.
- Coding agents get setup instructions (`relaylm cloud instructions`).

Facts this design relies on:

- **Converse:** `d3-forge-evaluate` uses `boto3` `bedrock-runtime` Converse.
  boto3 reads `AWS_ENDPOINT_URL_BEDROCK_RUNTIME`.
- **Mantle:** it uses `AnthropicBedrockMantle`, which sends Anthropic Messages
  to `<base>/v1/messages`. The installed `anthropic` 2.14.0 reads the base URL
  from `ANTHROPIC_BEDROCK_MANTLE_BASE_URL`, and the key from
  `AWS_BEARER_TOKEN_BEDROCK` or `ANTHROPIC_AWS_API_KEY`, sent as a Bearer
  token.
- **Router:** RelayLM's LiteLLM router already serves `/v1/chat/completions`
  and `/v1/messages`, and Claude Code uses the Messages route. The local model
  is `model_name: "local"`, behind the master key
  (`router/litellm.py::master_key`).

## Architecture

A small **host-side proxy** (stdlib `ThreadingHTTPServer`, the same style as
`tests/e2e/stub_backend.py`) listens on 127.0.0.1 and speaks the cloud APIs:

| Incoming path | Target `local` | Target `bedrock` |
|---|---|---|
| `POST /model/{id}/converse` | Translate to OpenAI chat and send to the router `/v1/chat/completions` (`model: local`), then translate the reply back | Re-sign and forward unchanged to `bedrock-runtime.{region}.amazonaws.com` |
| `POST /anthropic/v1/messages` | Forward to the router `/v1/messages`, with `model: local` and the master key | Re-sign and forward to `bedrock-mantle.{region}.api.aws/anthropic/...` |
| `POST /openai/v1/*` (opt-in) | Forward to the router `/v1/*`, with `model: local` | Forward to `bedrock-mantle.../openai/v1/*` |
| `/model/{id}/converse-stream`, `invoke*`, anything else | Bedrock-shaped error that names the gap | The same |

Why a host process and not a container:

- `--target bedrock` needs the developer's own AWS session (SSO cache, profile).
- It must also run on Windows without building an image.

Why behind the router and not straight to vLLM: we reuse the router's
Messages translation, its model alias and its auth, and only a small Converse
translator is new.

Lifecycle:

- **`relaylm cloud run --target T -- <cmd>`** starts the proxy on a free port
  in a thread. It runs `<cmd>` as a child process with the variables in that
  process's environment only, and returns the child's exit code. It writes no
  file. This is the main path.
- **`relaylm cloud serve --target T [--port 4100]`** runs the proxy in the
  foreground, for IDE test runners. `relaylm cloud env [--unset]
  [--shell bash|powershell]` prints the matching lines.
- **`--target direct`** starts no proxy. It *removes* any RelayLM variables the
  developer's shell may have, then runs `<cmd>`, so the final check is exactly
  production.

Note: the variables for `local` and `bedrock` are identical. The proxy decides
where calls go, so `cloud env` needs no `--target`, only `--unset`. This is a
small spec wording fix: in Story 3, scenario 5 becomes `relaylm cloud env`.

## Environment the child process gets (`cloud/env.py`, pure function)

| Variable | When set |
|---|---|
| `AWS_ENDPOINT_URL_BEDROCK_RUNTIME=http://127.0.0.1:P` | Always |
| `ANTHROPIC_BEDROCK_MANTLE_BASE_URL=http://127.0.0.1:P/anthropic` | Always |
| `OPENAI_BASE_URL=http://127.0.0.1:P/openai/v1` | Only with `--openai`, so an app's real OpenAI use isn't hijacked |
| `ANTHROPIC_AWS_API_KEY=relaylm-local-placeholder` | Only when `AWS_BEARER_TOKEN_BEDROCK` is unset, since that variable takes precedence in the Mantle client |
| `AWS_REGION=us-east-1` | Only when no region is set |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` set to `relaylm-local-...` | Only when no AWS credentials are detectable: no key in the environment, no `AWS_PROFILE`, no `~/.aws/{credentials,config}`. Placeholders would break the app's real S3 or RDS calls otherwise |
| `RELAYLM_CLOUD=1` | Always. It marks the process, and `direct` strips it |

- Only service-specific endpoint variables are set. The global
  `AWS_ENDPOINT_URL` is never set, so S3 and the other AWS services stay
  untouched.

## Modules (new package `src/relaylm/cloud/`)

- **`converse.py`**: pure translation. It is the riskiest logic, so it is
  tested first.
  - The request (Converse to OpenAI chat):
    - `system[].text` is joined into one system message.
    - Text-only `messages[].content[]` becomes OpenAI messages, and assistant
      `toolUse` blocks become `tool_calls`.
    - `inferenceConfig` becomes `max_tokens`, `temperature`, `top_p` and
      `stop`.
    - `outputConfig.textFormat.json_schema` becomes
      `response_format: {type: json_schema, json_schema: {name, schema, strict: true}}`.
      The schema arrives as a JSON string and is parsed.
    - `toolConfig` with a forced `toolChoice.tool` becomes `tools` plus a
      named `tool_choice`.
  - The reply (OpenAI to Converse):
    - The text or `tool_calls` become `output.message.content` with `text`
      or `toolUse {toolUseId, name, input}` blocks.
    - The finish reason maps to `stopReason`: `stop` to `end_turn`, `length`
      to `max_tokens`, `tool_calls` to `tool_use`.
    - `usage` and `metrics.latencyMs` are filled in.
  - Unsupported content (image, document, video) raises a
    `ValidationException`. Guardrail and cache-point settings are dropped, and
    the call is logged as `ignored`.
- **`errors.py`**: router and vLLM failures become Bedrock's error shape
  (body `{"message"}`, header `x-amzn-ErrorType`, the status code):
  - A context overflow (vLLM 400, "maximum context length") becomes a 400
    `ValidationException` naming the local limit.
  - Connection refused, or the router not ready, becomes a 503
    `ServiceUnavailableException`.
  - An upstream timeout becomes a 408 `ModelTimeoutException`.
- **`forward.py`**: the `bedrock` target.
  - When the developer's original environment has `AWS_BEARER_TOKEN_BEDROCK`,
    the call is forwarded with that token as Bearer.
  - Otherwise it is re-signed with SigV4, using botocore's credential chain
    (profiles, SSO, the environment) and `botocore.auth.SigV4Auth`. The
    service is `bedrock` for runtime and `bedrock-mantle` for Mantle.
  - The body goes through byte for byte, and the reply and errors come back
    unchanged.
  - botocore is an **optional extra**, `relaylm[cloud]`. Without it,
    `--target bedrock` fails before starting the child, with `Install
    relaylm[cloud] for --target bedrock`.
  - There is never a fallback to the local model.
- **`proxy.py`**: the HTTP server.
  - It routes the paths in the table above.
  - It sends upstream calls with `urllib.request` and a timeout.
  - Before the child starts, a readiness check for the local target reuses
    `LiteLLMManager.wait_until_ready`.
  - It logs one call record per request.
- **`log.py`**: the call records.
  - Each record is a line in `~/.config/relaylm/cloud/calls.jsonl` with: run
    id, time, target, API, requested model, served model, input and output
    tokens, latency, stop reason, `schema_miss`, `ignored`, and an error code.
  - A lock covers each append within a process. Lines are small single
    appends, so parallel runs don't corrupt the file.
  - Prompt and reply text is logged only with `--capture`.
  - `schema_miss` is set when a structured-output reply doesn't parse as
    JSON. Full JSON Schema validation is left to the app, as the spec says
    ("the app's own validation fails").
- **`check.py`**: `relaylm cloud check [path]`.
  - It scans `git ls-files` (or every file, outside git).
  - It matches the `relaylm-local-` prefix, the three endpoint variables set
    to a loopback value (`127.*`, `localhost`, `[::1]`), and `RELAYLM_CLOUD=`.
  - It prints `file:line: reason` and exits 1 on any hit. A real Bedrock or
    Mantle endpoint is not a hit.
- **`instructions.md`** (package data) plus `relaylm cloud instructions
  [--write FILE]`.
  - The text is rendered with the version and the supported APIs, and follows
    FR-015's six steps.
  - `--write` puts it between `<!-- relaylm:cloud-instructions:start/end -->`
    markers and replaces that block on later runs.
  - The text never contains a loopback value or the key prefix, so the file
    passes `check`. A unit test asserts this.
- **`prices.py`** (P3): `relaylm cloud log [--run ID] [--prices FILE]`.
  - It prints the calls and a summary per model: calls, tokens, latency, and
    schema misses.
  - With a user-supplied price YAML (`model id: {input, output}` per 1k
    tokens), it adds estimated cost. A model with no price shows `unknown`.
  - No price table ships with RelayLM, since packaged prices go stale.

## CLI wiring (`src/relaylm/cli/app.py`)

- Add a `cloud_app = typer.Typer(help=...)`, registered with
  `app.add_typer(cloud_app, name="cloud")`, like `providers_app` and
  `config_app`. Its commands are `setup`, `run`, `serve`, `env`, `check`,
  `instructions` and `log`. Their handlers are thin wrappers around
  `relaylm.cloud.*`.
- **`relaylm cloud setup`** (FR-001, FR-011): it calls the existing `setup`
  with `router="litellm"` and agent autoconfig skipped. The team-mode branch
  that skips `run_autoconfig` gains an `agents: bool` parameter.
  - When vLLM and the router are already running, the existing reuse path
    keeps them as they are.
  - `cloud run` with no running router prints `Run relaylm cloud setup first`
    and exits 1.
- **The model map (FR-004 MAY)**: every requested id goes to `local`, and
  there is no mapping config. RelayLM serves one model, so a map would have
  nothing to choose between.

## Phases (TDD, constitution I; phase 1 per the Development Workflow)

0. **Dependencies and spike.**
   - Update dependencies and run `pip-audit`.
   - Add `relaylm[cloud] = ["botocore>=1.40"]`, and add `boto3` and
     `anthropic` to dev for the contract tests.
   - Spike: send a Messages request with `output_config.format` through the
     running router and confirm that vLLM receives a constrained
     `response_format`.
   - Decision rule: if LiteLLM drops it, `proxy.py` translates
     `output_config.format` into a chat-completions call for that request
     only, reusing the reply mapping of `converse.py`. Record the outcome in
     `research.md`.
1. **US1 and US2, the Converse local path:** `converse.py`, `errors.py`,
   `proxy.py` (Converse only), `env.py`, and `cloud run --target local`.
2. **Mantle:** the Messages route and the opt-in OpenAI route, plus the
   AWS credential-precedence handling in `env.py`.
3. **US3, targets:** `forward.py`, `--target bedrock|direct`, `cloud serve`
   and `cloud env`.
4. **US3b, the leak guard:** `check.py`, plus a sample pre-commit hook entry
   in the docs.
5. **US4 and US5:** `log.py`, `cloud log` and the optional prices.
6. **US6:** `instructions.md` and `cloud instructions [--write]`.
7. **Docs:** a "Local cloud stack" section in `docs/guide.md`, the `cloud`
   commands in `docs/config.md` and the README, and the Story 3 scenario 5
   wording fix in the spec.

## Tests

- **`tests/unit/test_cloud_converse.py`**:
  - Schema requests, forced-tool requests, multi-turn requests and
    stop-reason mapping, each in both directions.
  - Unsupported image and document content.
  - The schema given as a JSON string.
- **`tests/unit/test_cloud_env.py`**:
  - Placeholders only when nothing is set.
  - `AWS_BEARER_TOKEN_BEDROCK` precedence.
  - `--openai` opt-in.
  - `direct` strips RelayLM variables.
  - Bash and PowerShell output.
- **`tests/unit/test_cloud_errors.py`**: each upstream failure maps to its
  Bedrock code, status and header.
- **`tests/unit/test_cloud_check.py`**:
  - Planted `.env`, Dockerfile and CloudFormation hits are found with their
    lines.
  - Real Bedrock endpoints are not flagged.
  - The rendered instructions pass.
- **`tests/unit/test_cloud_instructions.py`**: the six steps are present, and
  `--write` is idempotent and keeps the rest of the file.
- **`tests/unit/test_cloud_forward.py`**: the bearer and SigV4 paths, with a
  stubbed botocore. The body is unchanged, errors pass through, and there is
  no fallback.
- **`tests/contract/test_cloud_sdk.py`** (the real SDKs against the proxy,
  with a stub upstream that reuses the `stub_backend.py` pattern):
  - `boto3.client("bedrock-runtime").converse(...)` with schema output, with
    a forced tool, and with no AWS credentials.
  - `AnthropicBedrockMantle().messages.create(...)` through the environment
    variables only.
  - A `ConverseStream` call gets a clean error.
  These tests prove FR-002 and FR-013 with no code change on the app's side.
- **`tests/unit/test_cli_cloud.py`**:
  - `run` passes the child's exit code through and leaves no file and no
    variable behind.
  - `setup` skips autoconfig.
  - `run` with no router errors.

## Verification

1. `pytest`, `ruff check src tests`, `mypy src`, and the docs gate
   (`pymarkdownlnt` and `codespell`), as CI runs them.
2. **Manually, on the GPU box:** run `relaylm cloud setup --yes`, then, in
   `d3-forge-evaluate`, run
   `relaylm cloud run --target local -- python -m evals --live`. It should
   complete with no edits to that repo (SC-003). Check the schema pass rate
   in `relaylm cloud log` (SC-004 is at least 95%), and confirm that AWS
   billing shows no calls.
3. `relaylm cloud run --target bedrock -- python -m evals.probe` with an SSO
   session: the log shows the bedrock target with real tokens. With an
   expired session, the run gets Bedrock's own auth error.
4. `relaylm cloud run --target direct -- python -m evals.probe`: no new log
   entries.
5. Run `relaylm cloud check` in `d3-forge-evaluate`: it exits 0. Plant
   `relaylm cloud env` output in a `.env` file: it exits 1.
6. Give a fresh agent session only `relaylm cloud instructions` and the
   request to set up `d3-forge-evaluate` (SC-007).

## Out of scope (from the spec)

Streaming, images and documents, InvokeModel, Bedrock agents and knowledge
bases, other clouds, model mapping config, and a packaged price table.
