# Feature Specification: Local Cloud Stack for Testing Gen AI Apps

**Feature Branch**: `013-local-cloud-stack`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "A new mode that lets RelayLM be used as a local
stack for testing gen AI applications. A developer building a tool that uses
Bedrock (or other cloud inference) in production needs rapid testing and wants
a local model to limit costs. Example: d3-forge-evaluate has a scripted mode,
which is very limited, and a Bedrock mode, which gets costly during prompt
refinement and other trial-and-error work. The mode should let a developer
quickly add RelayLM, use a local model, and have a simple way to switch the
tests so LLM requests go to Bedrock."

## Background

Apps like `d3-forge-evaluate` reach Bedrock through the AWS SDK: `boto3`'s
`bedrock-runtime` Converse API for Nova 2 Lite, gpt-oss-120b and DeepSeek
V3.2, with structured output given either as a JSON schema or as one forced
tool call. Their test options today are:

- **Scripted model**: free and fast, but canned replies can't show whether a
  prompt change works.
- **Live Bedrock**: real answers, but every attempt costs money, and prompt
  refinement means dozens of attempts.

Real model answers at no per-call cost cover the gap between the two. The AWS
SDKs already let a process point a service at another URL through an
environment variable, such as `AWS_ENDPOINT_URL_BEDROCK_RUNTIME`. If RelayLM
answers Bedrock's API on localhost, the app needs **no code change**: one
variable picks local or Bedrock.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run an existing Bedrock app against a local model (Priority: P1)

A developer whose app calls Bedrock Converse runs one RelayLM command. They set
the endpoint variable that RelayLM prints, and run their tests or evaluation
set. Every model call is answered by the local model, in the same request and
response shape Bedrock uses, and nothing reaches AWS.

**Why this priority**: This is the whole value: real model behaviour for free,
without touching the app's code.

**Independent Test**: Start the mode, export the printed variable, and run a
short `boto3` script calling `converse` with the model id `deepseek.v3.2`. It
gets a Converse-shaped reply from the local model, with no AWS credentials or
network access.

**Acceptance Scenarios**:

1. **Given** a machine with RelayLM installed, **When** the developer runs the
   local cloud setup command, **Then** a local model and a Bedrock-compatible
   endpoint start, and the command prints the environment lines that route an
   app to that endpoint.
2. **Given** the endpoint is running and the variable is set, **When** the app
   calls Converse with any Bedrock model id, **Then** the local model answers,
   and the reply carries `output.message.content`, `stopReason` and `usage`
   token counts the way Bedrock's does.
3. **Given** the developer has no AWS credentials, **When** the app's SDK
   client is created and signs the request, **Then** the call still succeeds,
   because the printed environment lines include placeholder credentials and
   a region.
4. **Given** `d3-forge-evaluate` with `EVALUATE_MODEL=bedrock`, **When**
   `python -m evals --live` runs with the variable set, **Then** the run
   completes against the local model without any change to that repo.

---

### User Story 2 - Structured output works like Bedrock's (Priority: P1)

The app asks for a JSON reply, either with a JSON schema
(`outputConfig.textFormat`) or with one tool it forces the model to call
(`toolConfig` + `toolChoice`). The local endpoint returns a reply that fits
the schema, in the same place in the response that Bedrock puts it.

**Why this priority**: Real apps validate the reply against a schema. Replies
that fail it make local testing useless, and this is where small local models
fail most often.

**Independent Test**: Send one Converse request of each kind with a small
schema. Validate the text block (schema case) and the `toolUse.input` block
(forced-tool case) against the schema.

**Acceptance Scenarios**:

1. **Given** a request with `outputConfig.textFormat` of type `json_schema`,
   **When** the local model answers, **Then** the reply's text block is JSON
   that validates against the schema.
2. **Given** a request with one tool and `toolChoice` naming it, **When** the
   local model answers, **Then** the reply holds a `toolUse` block for that
   tool whose `input` validates against the tool's input schema, and
   `stopReason` is `tool_use`.
3. **Given** the reply hits `maxTokens`, **When** it returns, **Then**
   `stopReason` is `max_tokens`, as Bedrock reports it, so the app's own
   failure handling runs.

---

### User Story 3 - Switch the same tests to Bedrock in one step (Priority: P1)

Once a prompt works locally, the developer confirms it on the real model. They
switch the target with one flag on the command that runs their tests, without
editing the app, its test config, or any file in the repo.

The switch lives on the app side. RelayLM never runs in production, so nothing
about it may live in what ships. The app's process alone decides, through
environment variables that RelayLM sets for that one process. There are three
targets:

- `local`: RelayLM's model answers. Free.
- `bedrock`: RelayLM forwards each call to Bedrock, re-signed with the
  developer's own AWS session. The answers are real, and RelayLM's log and
  cost figures still cover every call.
- `direct`: RelayLM sets nothing, and the app talks to AWS exactly as it does
  in production. This is the final check before shipping.

**Why this priority**: Local answers are a proxy. The developer must confirm on
the production model before shipping. A switch that is awkward will be
skipped, and a switch that lives in a file will one day be committed.

**Independent Test**: Run the same script once on each target. The log
(Story 4) shows a local entry, then a Bedrock entry, and no entry for
`direct`. Then check that no file in the app's repo changed.

**Acceptance Scenarios**:

1. **Given** the local stack is running, **When** the developer runs
   `relaylm cloud run --target local -- <test command>`, **Then** the test
   command's model calls are answered locally, and no environment variable
   is left set in the developer's shell afterwards.
2. **Given** the same command with `--target bedrock`, **When** the tests
   run, **Then** every call reaches Bedrock with the developer's AWS session,
   and each call is logged with its real token counts and cost.
3. **Given** `--target direct`, **When** the tests run, **Then** RelayLM adds
   nothing to the environment, and the calls go to AWS without passing
   through RelayLM.
4. **Given** the target is `bedrock` and the developer's AWS session has
   expired, **When** a call is made, **Then** the app gets Bedrock's own
   authentication error, unchanged, and RelayLM never falls back to the
   local model silently.
5. **Given** a test runner that RelayLM can't wrap, such as an IDE's test
   panel, **When** the developer runs `relaylm cloud serve --target local`
   and then `relaylm cloud env`, **Then** RelayLM prints the same variables
   for bash or PowerShell, and warns that they must stay out of committed
   files. The target is chosen by `cloud serve`, since the variables are the
   same for every proxied target.

---

### User Story 3b - A RelayLM setting can't ship by accident (Priority: P1)

Production never uses RelayLM, so a RelayLM endpoint or placeholder key that
reaches a deployed app is a bug. It must be caught before release. If it gets
through anyway, it must fail loudly rather than quietly change where requests
go.

**Why this priority**: The developer asked for this guarantee explicitly. A
quiet misroute in production, such as calls going to a dead localhost URL or
to someone's laptop, is worse than not having the local stack at all.

**Independent Test**: Paste the printed variables into a `.env` file, a
Dockerfile and an IaC template in a sample repo. Run the check command and
confirm it names all three. Then run the app with those variables in a fresh
environment without RelayLM, and confirm the first model call fails with a
clear connection error.

**Acceptance Scenarios**:

1. **Given** a repo, **When** the developer runs `relaylm cloud check` (also
   usable as a pre-commit hook or a CI step), **Then** it lists every tracked
   file that holds a RelayLM endpoint, a RelayLM placeholder key or a RelayLM
   variable block, and exits non-zero.
2. **Given** a leaked setting reaches a deployed app, **When** the app makes
   a model call, **Then** the call fails at once, because the endpoint is a
   loopback address and the key has a fixed, searchable `relaylm-local-`
   prefix that no cloud accepts. The call is never answered by anything
   else.
3. **Given** `relaylm cloud run`, **When** it starts the child process,
   **Then** it writes no file. The variables exist only in that process's
   environment.

---

### User Story 4 - See what each call did (Priority: P2)

While iterating on a prompt, the developer sees for each call the model id
the app asked for, which target and model answered it, the input and output
tokens, how long it took, and whether it hit a structured-output failure.

**Why this priority**: The log makes the local stack trustworthy and shows the
trial-and-error loop at a glance. Testing can be done without it.

**Independent Test**: Make three calls and run the log command. It shows
three entries with the fields above, and no prompt or reply text unless the
developer turned capture on.

**Acceptance Scenarios**:

1. **Given** calls have been made, **When** the developer runs the log
   command, **Then** each call is listed with the requested model id, the
   local model that answered it, its tokens, its latency and its stop reason.
2. **Given** prompt capture is off (the default), **When** calls are logged,
   **Then** no prompt or reply text is stored.

---

### User Story 5 - Estimated Bedrock cost avoided (Priority: P3)

After a session, the developer sees about what the same calls would have cost
on Bedrock for the model ids requested. This makes the saving visible, and
helps plan a test budget before switching to Bedrock.

**Why this priority**: It's motivating and helps planning, but testing works
without it.

**Independent Test**: With a price table entry for `deepseek.v3.2`, make
calls and check that the log summary shows tokens × rate.

**Acceptance Scenarios**:

1. **Given** a price for a requested model id, **When** the summary is shown,
   **Then** it lists the estimated cost of those calls at Bedrock rates.
2. **Given** no price is known for a model id, **When** the summary is shown,
   **Then** that model id's cost shows as unknown, never as zero.

---

### User Story 6 - A coding agent wires up a project (Priority: P2)

The developer asks their coding agent (Claude Code, opencode, or another) to
set up the local stack for the project they're working on. RelayLM gives the
agent step-by-step instructions written for this purpose. The agent finds the
project's model calls, checks they can be redirected without code changes,
adds the leak guard, and proves the set-up works with one local call. The
developer doesn't have to learn the details first.

**Why this priority**: Every project calls models a little differently: a
different SDK, endpoints set in different places, a different test runner.
Clear instructions let an agent do the wiring correctly in minutes, and keep
it from taking the shortcut that ships a RelayLM setting. The feature works
without this story, but every project then has to be set up by hand.

**Independent Test**: In a copy of `d3-forge-evaluate`, give a coding agent
only the output of `relaylm cloud instructions` and the request "set up the
RelayLM local stack". The agent reports both model adapters (Converse and
Mantle), and adds `relaylm cloud check` to pre-commit. It changes no
application code, because both clients already read their endpoint from the
environment. It finishes with a successful call on `--target local`. The repo
then passes `relaylm cloud check`.

**Acceptance Scenarios**:

1. **Given** RelayLM is installed, **When** the developer or an agent runs
   `relaylm cloud instructions`, **Then** RelayLM prints Markdown
   instructions for a coding agent, matching this RelayLM version's
   supported APIs, variables and commands.
2. **Given** the instructions, **When** an agent follows them in a project,
   **Then** it first lists every model call site with its SDK and API
   (Converse, Mantle Messages, Mantle OpenAI-compatible, InvokeModel,
   streaming), and marks each one as supported, or not supported with the
   reason.
3. **Given** a client whose endpoint is hardcoded, **When** the agent reaches
   it, **Then** the instructions have it propose the smallest change that
   makes the endpoint come from the SDK's standard environment variable or
   from the app's existing settings. The change never names RelayLM in the
   application code.
4. **Given** the agent is changing files, **When** it writes anything, **Then**
   the instructions forbid it to put RelayLM endpoints, placeholder keys or
   variable blocks in any tracked file. Instead it adds `relaylm cloud check`
   to the project's pre-commit config or CI, and documents
   `relaylm cloud run --target local|bedrock|direct -- <the project's own
   test command>`.
5. **Given** the wiring is done, **When** the agent verifies it, **Then** the
   instructions have it run one real call through
   `relaylm cloud run --target local`. It confirms the call appears in
   RelayLM's log and that its reply passes the project's own schema
   validation. Last, it runs `relaylm cloud check` and reports the results.
6. **Given** `--write <file>` (for example `AGENTS.md` or `CLAUDE.md`), **When**
   it is run, **Then** RelayLM adds the instructions to that file as one
   clearly marked section, replaces that section on a second run instead of
   adding it again, and the file still passes `relaylm cloud check`.

---

### Edge Cases

- **Context too long**: the app sends more tokens than the local model's
  context holds. The endpoint returns Bedrock's `ValidationException` for an
  over-long input, so the app sees the same error it would see from the cloud.
  The message names the local limit, so the developer knows it's local.
- **The local model can't produce valid JSON** after constrained decoding. The
  reply is returned as produced, so the app's own schema validation fails as
  it would in production. The log marks the call as a schema miss.
- **Unsupported request features** (images, documents, guardrails, prompt
  caching, reasoning settings): requests with images or documents fail with a
  clear `ValidationException` naming the feature. Text-only settings the local
  model can ignore safely, such as guardrail ids and cache points, are
  ignored and logged as ignored.
- **Streaming** (`ConverseStream`) is not supported in v1. The endpoint returns
  a clear error naming the gap rather than a malformed stream.
- **Bedrock's other APIs** (`InvokeModel` with provider-specific bodies, agents,
  knowledge bases) are not served. They return a clear "not supported by the
  RelayLM local stack" error.
- **Local model still loading** when the first call arrives: the call waits
  until the model is ready, or fails with Bedrock's `ServiceUnavailableException`
  after a timeout. It never hangs without limit.
- **Concurrent test workers**: several test processes call at once. Calls queue
  and are answered. None is dropped.
- **Another process on the endpoint's port**: setup fails and names the port
  and the flag that changes it.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: RelayLM MUST offer a local cloud mode, started with one command,
  that runs the local model and a Bedrock-compatible endpoint. It MUST NOT
  run agent autoconfig and MUST NOT change the developer's existing agent
  setup.
- **FR-002**: The endpoint MUST accept Bedrock Runtime Converse requests as the
  AWS SDKs send them (`POST /model/{modelId}/converse`), so an app switches to
  it only by setting the SDK's endpoint URL, with no code change.
- **FR-003**: The endpoint MUST accept requests signed with any credentials,
  including placeholders, and MUST NOT require real AWS credentials in local
  mode. It MUST listen on the loopback interface only, since it checks no
  identity.
- **FR-004**: Every Bedrock model id MUST be answered by the local model by
  default. The developer MAY map specific model ids to specific local models.
- **FR-005**: The endpoint MUST honour the system prompt, multi-turn
  `messages`, `inferenceConfig.maxTokens`, `temperature`, `topP` and
  `stopSequences`.
- **FR-006**: The endpoint MUST support structured output in both forms that
  Converse offers: `outputConfig.textFormat` with a JSON schema (reply in a
  text block), and `toolConfig` with a forced `toolChoice` (reply as that
  tool's `toolUse.input`). The local model MUST be constrained to the schema
  when the backend supports it.
- **FR-007**: Responses MUST carry Bedrock's fields: `output.message`,
  `stopReason` (`end_turn`, `max_tokens`, `tool_use`, `stop_sequence`),
  `usage.inputTokens` / `outputTokens` / `totalTokens`, and
  `metrics.latencyMs`.
- **FR-008**: Errors MUST use Bedrock's error shape and codes
  (`ValidationException`, `ModelTimeoutException`,
  `ServiceUnavailableException`), so the app's own error handling runs as it
  would against the cloud.
- **FR-009**: The target MUST be chosen per process, on the app side:
  - `relaylm cloud run --target local|bedrock|direct -- <command>` runs the
    command with the right variables in its own environment, and writes no
    file.
  - `relaylm cloud env --target ...` prints the same variables for bash or
    PowerShell, for test runners that can't be wrapped.

  The variables are the SDK endpoint overrides
  (`AWS_ENDPOINT_URL_BEDROCK_RUNTIME`, `ANTHROPIC_BEDROCK_MANTLE_BASE_URL`,
  `OPENAI_BASE_URL`) and a placeholder key. A region and placeholder AWS
  credentials are added only when none are set.
- **FR-009a**: With the `bedrock` target, the endpoint MUST forward each call
  to Bedrock with nothing changed except its signature, which it re-signs
  with the developer's AWS session (a profile, SSO, or environment
  credentials). It MUST return Bedrock's replies and errors unchanged, and
  log each call. It MUST NOT answer from the local model when Bedrock fails.
- **FR-009b**: Every placeholder key RelayLM issues MUST start with
  `relaylm-local-`, and every endpoint it prints MUST be a loopback address,
  so that a leaked setting fails at once and is easy to search for.
- **FR-009c**: `relaylm cloud check [path]` MUST scan a repo's tracked files
  for RelayLM endpoints, placeholder keys and variable blocks. It MUST list
  each hit with its file and line, and exit non-zero when there is any hit.
  It MUST work as a pre-commit hook and in CI.
- **FR-010**: Each call MUST be logged with the requested model id, the target
  that answered, the local model, tokens, latency, stop reason and any
  schema miss. Prompt and reply text MUST NOT be stored unless the developer
  turns capture on.
- **FR-011**: The mode MUST share the local model with an existing RelayLM
  setup where one is running, rather than starting a second model server.
- **FR-012**: The endpoint MUST answer concurrent requests from several test
  processes, queueing them rather than rejecting them.
- **FR-013**: The mode MUST cover Bedrock's Mantle endpoint in v1, on both of
  its APIs:
  - **Anthropic Messages**, which `d3-forge-evaluate` uses for Claude through
    the `AnthropicBedrockMantle` client. The client reads its base URL from
    `ANTHROPIC_BEDROCK_MANTLE_BASE_URL`, and an API key from
    `AWS_BEARER_TOKEN_BEDROCK` or `ANTHROPIC_AWS_API_KEY`, which it sends as
    `Authorization: Bearer`. Pointing it at RelayLM's router `/v1/messages`
    therefore needs no code change. The mode MUST honour the Messages
    request's `output_config.format` JSON schema with constrained output.
  - **OpenAI-compatible** (`/openai/v1`: Chat Completions and Responses), for
    apps that use the OpenAI SDK against Mantle. RelayLM's router already
    serves this API, so overriding the base URL is enough.

  Requested Claude and GPT model ids, such as `anthropic.claude-sonnet-5-5`,
  MUST map to the local model, as in FR-004.
- **FR-014**: The mode SHOULD report the estimated Bedrock cost avoided, from a
  price table keyed by model id (Story 5).
- **FR-015**: RelayLM MUST provide setup instructions written for coding
  agents (`relaylm cloud instructions`) that tell an agent how to configure
  the local stack for a given project. They are Markdown, printed to stdout,
  and generated from this RelayLM version, so the APIs, variables and
  commands they name are always current. They MUST tell the agent to do
  these steps in order:
  1. List every model call site, with its SDK and API, and say whether each
     one is supported.
  2. Check that each client's endpoint can be redirected through the SDK's
     standard environment variable. When one can't, propose the smallest
     change, without naming RelayLM in application code.
  3. Never write RelayLM endpoints, keys or variable blocks into tracked
     files.
  4. Add `relaylm cloud check` to the project's pre-commit config or CI.
  5. Document the three targets, using the project's own test command.
  6. Verify the set-up with one local call and a final
     `relaylm cloud check`.
- **FR-015a**: `relaylm cloud instructions --write <file>` MUST add the
  instructions to an agent instruction file (e.g. `AGENTS.md`, `CLAUDE.md`)
  as one marked section. A second run MUST replace that section rather than
  add it again. The section MUST hold no endpoint or key, so the file passes
  `relaylm cloud check`.

### Key Entities

- **Target**: where an app's model calls go: `local` (RelayLM's model) or
  `bedrock` (the real service, with the developer's AWS session).
- **Model mapping**: a Bedrock model id mapped to the local model that answers
  it. The default maps every id to the one local model.
- **Call record**: one logged call, holding the requested model id, the
  target, the answering model, tokens, latency, stop reason, the schema-miss
  flag, and, only when capture is on, the prompt and reply text.
- **Price entry**: a model id with its input and output cost per 1,000 tokens,
  used only for the estimate of cost avoided.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A developer with an existing Bedrock Converse app gets it
  running against a local model in under 5 minutes after RelayLM is
  installed (model download excluded), with no change to the app's code.
- **SC-002**: Switching an app's tests between local and Bedrock takes one
  command, or one pasted line, in each direction.
- **SC-003**: `d3-forge-evaluate`'s evaluation set runs end to end against the
  local stack, with no edits to that repo.
- **SC-004**: With the default local model on a 24 GB GPU, at least 95% of
  structured-output calls in that evaluation set return JSON that passes the
  app's schema validation.
- **SC-005**: A prompt-refinement session of 100 calls in local mode makes
  zero billable Bedrock calls.
- **SC-006**: Using the local stack on any target leaves no file changed in
  the app's repo. `relaylm cloud check` finds every RelayLM setting planted in
  a test repo, with no false positives on that repo's own Bedrock
  configuration.
- **SC-007**: Given only `relaylm cloud instructions`, a coding agent sets up
  `d3-forge-evaluate` in one session with no help from the developer: every
  model call site is found, one local call succeeds, and
  `relaylm cloud check` passes.

## Assumptions

- The first target is Bedrock Runtime's Converse API, because that's what the
  reference app uses for most of its models. OpenAI-compatible apps are
  already served by RelayLM's existing router, so they are not part of this
  feature beyond documentation.
- Apps reach Bedrock through an AWS SDK that honours
  `AWS_ENDPOINT_URL_BEDROCK_RUNTIME` (current `boto3` and AWS SDK for
  JavaScript v3 do), or through the Anthropic SDK's Mantle client, which
  honours `ANTHROPIC_BEDROCK_MANTLE_BASE_URL` (verified in `anthropic` 2.14.0).
  Apps that hardcode the endpoint must expose a setting for it themselves.
- `AWS_BEARER_TOKEN_BEDROCK` is read by the Mantle client ahead of
  `ANTHROPIC_AWS_API_KEY`, and recent `boto3` versions read it too. When
  RelayLM sets a placeholder key it MUST use the variable that wins for the
  developer's setup, and `--target direct` MUST leave whatever the developer
  had untouched. The plan must confirm the precedence against the SDK
  versions it supports.
- To be verified in the plan: that the router's Anthropic Messages route
  passes `output_config.format` on to vLLM as constrained JSON output. If it
  doesn't, RelayLM must translate it.
- A RelayLM in the request path for `--target bedrock` differs slightly from
  production: the signature is redone and the reply passes through a proxy.
  That's why `--target direct` exists, and why the final check before a
  release uses it.
- Local mode is a developer-machine feature for one user. It is not team
  mode, it is not exposed on the network, and it does no authentication.
- Local answers are a proxy for the production model: a passing local run
  doesn't prove the prompt works on Bedrock. The switch exists so the final
  check is made on the real model.
- The mode name and command (working names: "local cloud mode",
  `relaylm cloud ...`) are settled in the plan.
- Streaming, images and documents, Bedrock agents and knowledge bases, and
  non-Bedrock clouds (Vertex AI, Azure OpenAI) are out of scope for v1.
