# Set up OpenCode with RelayLM (free cloud models)

This guide connects OpenCode to the RelayLM router. Simple prompts run on
your local model. Complex ones go to a **free** model from
[OpenCode Zen](https://opencode.ai/docs/zen), so testing costs nothing.

```text
OpenCode ──► RelayLM router (127.0.0.1:4000) ──► local vLLM model   (simple prompts)
                                             └─► OpenCode Zen free  (complex prompts)
```

## Before you start

- RelayLM is installed, and Docker or Podman works.
- OpenCode is installed (`opencode --version`). Tested with v2.4.5.
- You have an NVIDIA GPU, or you accept that the local model may not fit.

## 1. Get a free OpenCode Zen API key

Free Zen models cost nothing, but calls without a key are rate-limited.

1. Sign in at <https://opencode.ai/auth>.
2. Create an API key and copy it.
3. Pick a free model. List the current ones:

   ```bash
   curl -s https://opencode.ai/zen/v1/models | grep -o '"id":"[^"]*free[^"]*"'
   ```

   This guide uses `deepseek-v4.1-flash-free`. Free models change over
   time, so use one from the list.

## 2. Start RelayLM

```bash
relaylm setup
```

When it finishes, it prints three things you need:

```text
Setup complete! Router ready at http://127.0.0.1:4000/v1
Use model 'relaylm-auto' for automatic routing ...
API key for the router: sk-...
```

Copy the router API key. Run `relaylm setup` again at any time to see it
again.

## 3. Add OpenCode Zen as the cloud provider

Zen speaks the OpenAI API, so add it as the `openai` provider with Zen's
base URL:

```bash
relaylm providers add openai \
  --base-url https://opencode.ai/zen/v1 \
  --model deepseek-v4.1-flash-free \
  --key <your Zen API key>
```

The router restarts with the new provider. Expect `Router updated at
http://127.0.0.1:4000/v1`.

Inside the router this provider is named `openai`, even though it is Zen.

## 4. Check the router routes correctly

Send one simple and one complex prompt. Replace `$KEY` with the router API
key from step 2. Use the router key here, not the Zen key.

```bash
KEY=sk-...

# Simple: should stay local
curl -s http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model":"relaylm-auto","messages":[{"role":"user","content":"Reply with the word hello."}]}' \
  | grep -o '"model":"[^"]*"'

# Complex: should go to Zen
curl -s http://127.0.0.1:4000/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model":"relaylm-auto","messages":[{"role":"user","content":"Refactor a Python class to use dependency injection. Keep it short."}]}' \
  | grep -o '"model":"[^"]*"'
```

The `model` field names who answered: your local model (for example
`Qwen/Qwen3-8B`) for the first, and `deepseek-v4.1-flash-free` for the
second.

## 5. Point OpenCode at the router

Open your OpenCode config. On Linux and macOS it is
`~/.config/opencode/opencode.jsonc`; on Windows it is
`%USERPROFILE%\.config\opencode\opencode.jsonc`. Add the `relaylm`
provider and make it the default model:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "relaylm": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "RelayLM",
      "options": {
        "baseURL": "http://127.0.0.1:4000/v1",
        "apiKey": "sk-... (router API key from step 2)"
      },
      "models": {
        "relaylm-auto": { "name": "RelayLM auto" }
      }
    }
  },
  "model": "relaylm/relaylm-auto"
}
```

Check that OpenCode sees it:

```bash
opencode models | grep relaylm
# relaylm/relaylm-auto
```

## 6. Try it

Run each command from a scratch folder. OpenCode may edit files in the
current folder.

```bash
opencode run "Reply with the word hello."
opencode run "Investigate why a Python dict lookup raises KeyError and explain the root cause."
```

To see which backend answered, watch the router log in a second terminal:

```bash
docker logs -f $(docker ps -q --filter label=relaylm.managed=router)
```

## Change what counts as complex

Prompts that contain words such as `refactor`, `migrate`, `root cause` or
`investigate` go to the cloud. To change the list, see
[Routing Keywords](config.md#routing-keywords).

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `401` from the router | OpenCode or curl is not sending the router API key. Use the key `relaylm setup` printed, not the Zen key. |
| `429` from Zen | The Zen key is missing or wrong. Run step 3 again with the right `--key`. |
| Complex prompt stays local | The prompt has no complex keyword, and the scorer rated it simple. Add a keyword to `routing.complex_keywords`. |
| Simple prompt fails with a context-length error | OpenCode's system prompt plus tools is larger than the local model's context. Use a model with a longer context, or pin `relaylm/openai` for this work. |
| A free model disappears | Zen rotates free models. Pick another from step 1 and run step 3 again. |
