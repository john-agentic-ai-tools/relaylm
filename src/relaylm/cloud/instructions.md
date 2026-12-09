## RelayLM local cloud stack: setup instructions for coding agents

Written for RelayLM {version}. These steps make this project's Bedrock model
calls run against a local model during development and tests, with no change
to what ships. Production never uses RelayLM. Do the steps in order and report
the result of each one. Follow the project's own rules for branches, commits
and new dependencies.

What this RelayLM version answers locally:

| API | SDK, call | Supported |
| --- | --- | --- |
| Bedrock Converse | boto3/botocore `bedrock-runtime` `converse`, AWS SDKs | Yes: text, tool use, structured output |
| Mantle Messages | Anthropic SDK `AnthropicBedrockMantle`, `messages.create` | Yes |
| Mantle OpenAI-compatible | OpenAI SDK chat completions against Mantle | Yes, with `--openai` |
| Streaming | `converse_stream`, `stream=True` | No: not supported in this version |
| InvokeModel | `invoke_model` with provider-specific bodies | No: not served |
| Agents, knowledge bases | `bedrock-agent-runtime` | No: not served |
| Images, documents | content blocks in any API | No: rejected with a ValidationException |

RelayLM serves one local model, and it answers every Bedrock model id. The
call log records the id the app asked for, but comparing models only means
something on `--target bedrock`. The local model is often small and may break
a complex schema or limit that the real models follow: `local` checks that
the plumbing and prompts work, and `--target bedrock` checks the model's
behaviour.

### 1. List every model call site

Search the code, config and tests for model calls. For each one, report the
file and line, the SDK, the API (Converse, Mantle Messages, Mantle
OpenAI-compatible, InvokeModel, streaming), and whether it is supported per the
table above. For an unsupported one, give the reason. Stop and ask the user
before going on if nothing is supported.

### 2. Check that each endpoint comes from the environment

RelayLM redirects a client only through the SDK's
standard environment variable:

- botocore and the AWS SDKs: `AWS_ENDPOINT_URL_BEDROCK_RUNTIME`
- Anthropic Mantle client: `ANTHROPIC_BEDROCK_MANTLE_BASE_URL`
- OpenAI SDK: `OPENAI_BASE_URL`

A client built with no explicit endpoint already reads its variable: leave it
alone. When a client's endpoint is hardcoded (for example `endpoint_url=` or
`base_url=` set to a literal), propose the smallest change that makes it come
from that variable or from the app's existing settings, and wait for approval.
The change must never name RelayLM in application code.

### 3. Never write RelayLM settings into tracked files

Do not add RelayLM endpoints, placeholder keys, `relaylm cloud env` output or
any variable block to a tracked file: not `.env`, Dockerfiles, compose files,
CI config, infrastructure templates, test fixtures or docs. RelayLM sets them
for one process at a time with `relaylm cloud run`, so nothing needs storing.

### 4. Add the leak guard

Add `relaylm cloud check` to the project's pre-commit config, or as a CI step
if there is no pre-commit config. It exits 1 when a RelayLM setting appears in
a tracked file. In CI, install RelayLM first, pinned to this version:
`pip install relaylm=={version}` (the check needs no extra). A pre-commit
entry:

```yaml
- repo: local
  hooks:
    - id: relaylm-cloud-check
      name: relaylm cloud check
      entry: relaylm cloud check
      language: system
      pass_filenames: false
```

### 5. Document the three targets

In the project's developer docs, show the project's own command that makes
real model calls, run each way, as
`relaylm cloud run --target local|bedrock|direct -- <command>`. If its unit
tests stub the model client, use the command that calls the model for real
instead: a live eval, an integration test or a probe script.

- `local`: the local model answers. No AWS cost, no AWS session needed.
- `bedrock`: calls go to AWS with the developer's own session, still logged.
- `direct`: RelayLM is out of the path, exactly as in production.

Add `--openai` when the project uses the OpenAI-compatible API. Mention that
the developer runs `relaylm cloud setup` once first. RelayLM sets only the
endpoint variables, plus placeholder credentials (and a region if none is
set) when botocore could find no credentials, as with SSO profiles alone or
an `AWS_PROFILE` whose SSO login has expired. Variables the app reads itself,
such as `AWS_REGION`, must be set as usual, even for `local`: say so if the
app needs them.

### 6. Verify with one real call

1. Run the smallest command that makes one real model call, with
   `relaylm cloud run --target local -- <command>`. If it says to run
   `relaylm cloud setup`, ask the developer to run `relaylm cloud setup`:
   it starts a local model server, so don't start it yourself.
2. Run `relaylm cloud log --calls` and confirm the call appears.
3. Confirm the reply passed the project's own check of it: the
   structured-output schema it asked for, or the assertions of the eval or
   test you ran. If the reply reached the app but broke its schema or
   limits, the wiring works: report it as a limit of the local model, to be
   checked with `--target bedrock`, not as a RelayLM failure.
4. Run `relaylm cloud check` and report its output. It must find nothing.

Report the call sites from step 1, any changes made, and the results of this
step.
