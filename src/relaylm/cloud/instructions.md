## RelayLM local cloud stack: setup instructions for coding agents

Written for RelayLM {version}. These steps make this project's Bedrock model
calls run against a local model during development and tests, with no change
to what ships. Production never uses RelayLM. Do the steps in order and report
the result of each one.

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
a tracked file. A pre-commit entry:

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

In the project's developer docs, show the project's own test command run each
way, as `relaylm cloud run --target local|bedrock|direct -- <test command>`:

- `local`: the local model answers. No AWS cost, no AWS session needed.
- `bedrock`: calls go to AWS with the developer's own session, still logged.
- `direct`: RelayLM is out of the path, exactly as in production.

Add `--openai` when the project uses the OpenAI-compatible API. Mention that
the developer runs `relaylm cloud setup` once first.

### 6. Verify with one real call

1. Run one test, or one script, that makes a real model call, with
   `relaylm cloud run --target local -- <command>`.
2. Run `relaylm cloud log --calls` and confirm the call appears.
3. Confirm the reply passed the project's own schema or response validation.
4. Run `relaylm cloud check` and report its output. It must find nothing.

Report the call sites from step 1, any changes made, and the results of this
step.
