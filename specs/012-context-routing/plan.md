# Plan: Route by prompt length, and size local context for local-only machines

Branch: `012-context-routing`, cut from `010-cpu-backend` (929a863).

## Context

Manual test on the RTX 3060 Ti: OpenCode on Qwen3-4B with a 16k window
answers fast (6 s a turn), but can't edit code. OpenCode's system prompt and
tools take ~8.8k tokens, which leaves too little room for files and history.
Two problems:

1. **`relaylm-auto` ignores prompt length.** The complexity router picks a
   tier from the wording, so a long but "simple" prompt goes to the local
   model and overflows it. And OpenCode is told auto has a 16k window, so it
   compacts constantly even when the cloud model has 200k.
2. **Local-only machines get 16k** even when there is memory for more.

**Decisions (user, 2026-12-07):**
- `relaylm-auto` sends any prompt too long for the local model to the cloud.
  OpenCode is told auto's window is the cloud model's.
- **A request for `local` stays strictly local**: a too-long one gets a
  context-length error, never the cloud.
- The local model is used for small jobs (titles, short prompts) and for
  subagents that only need a small window.
- **Machines with no cloud key size for context first**: the largest model
  that fits with a 32k context; 16k only if nothing fits at 32k.

## Spike (done): LiteLLM v1.108.9 can route by length

Throwaway router plus the e2e stub, with the local model declared as a
1,000-token window, `enable_pre_call_checks: true` and
`context_window_fallbacks: [{local: [openai]}]`:

| Request | ~60-token prompt | ~3,600-token prompt |
|---|---|---|
| `relaylm-auto`, chat completions | local | **cloud** |
| `relaylm-auto`, chat completions, streamed | local | **cloud** |
| `relaylm-auto`, `/v1/messages` (Claude Code), streamed or not | local | **cloud** |
| `local` | local | cloud (would be an error after item 1) |

The long prompt was rated SIMPLE by the complexity router; the pre-call
check overrode it. `/v1/messages` needs our existing
`use_chat_completions_url_for_anthropic_messages` setting to reach an
OpenAI-style provider.

## Items

| # | Item | How |
|---|---|---|
| 1 | **Length-aware auto routing** | In `build_litellm_config`, when a cloud provider is usable: a second, hidden model group `local-auto` for the same llama.cpp/vLLM server, with `model_info.max_input_tokens`. The complexity tiers point at `local-auto`, not `local`. `router_settings: {enable_pre_call_checks: true, context_window_fallbacks: [{local-auto: [<cloud in fallback order>]}]}`. `local` gets the same `max_input_tokens` but no fallback, so it errors early with a clear message (decision: strictly local). |
| 2 | **Local input limit** | `max_input_tokens = context − output reserve (4096) − 10%`: LiteLLM counts tokens with its own tokenizer, not Qwen's, so leave room. 16k → ~11k, 32k → ~25.8k. The router needs the context, so setup passes `resolved.max_model_len` to `router_inputs`. |
| 3 | **Cloud window for OpenCode** | After the router is up, read `/model/info` for each cloud model's `max_input_tokens` (LiteLLM's model map). OpenCode's `relaylm-auto` limit = the smallest window among the cloud models it can reach. Unknown model (custom name or base URL) → 128k, as a `shortcut:` comment. No cloud provider → auto gets the local context, like `local`. |
| 4 | **Context-first sizing on local-only machines** | Setup checks for a usable cloud key **before** selecting (same keychain check as `router_inputs`). None → `select_model(min_context=32768)`, then 16384 if that finds nothing. llama.cpp gets `-c` from the selection, not the fixed 16384. vLLM's auto `--max-model-len` already fills its budget. Setup prints why: "No cloud provider: sizing for a 32k context". `relaylm providers add` already tells users to rerun setup, which resizes. |
| 5 | **OpenCode: local only for small jobs** | `small_model: relaylm/local` (titles). Default `model`: `relaylm/relaylm-auto` when a cloud provider exists, else `relaylm/local`. Both are set only when the key is absent or already a `relaylm/...` value, so a user's own choice is kept. `summary` and `compaction` stay on auto (they read the whole session). |
| 6 | **Subagents on local (experiment)** | Candidates: OpenCode `agent.explore.model = relaylm/local` and Claude Code `ANTHROPIC_DEFAULT_HAIKU_MODEL = local` (Claude Code uses Haiku for background jobs and its Explore subagent). Both read files, so a 16k local window may overflow, and with strictly-local that's an error. Ship only if the manual test shows they finish typical tasks; otherwise leave them on auto. |
| 7 | **Docs** | Guide: how auto decides (complexity, then length), what `local` guarantees, the sizing rule for local-only machines, and how to read the route from the `x-litellm-model-api-base` header. |

Out of scope (named, not built): a per-request "privacy" switch; routing
by estimated output length; resizing on the fly when a cloud key is added
(rerun setup instead).

## Tests

- `test_litellm_router.py`: with a cloud provider, the config has
  `local-auto` with `max_input_tokens`, tiers point at it, and the fallback
  lists the cloud providers in fallback order; `local` has the limit but no
  fallback. Without a cloud provider: no `local-auto`, no router settings
  (today's config).
- `test_model_selector.py` / `test_cli_setup.py`: no cloud key on the
  3060 Ti profile (6.6 GiB free) → Qwen3-4B at 32k, `-c 32768`; with a key
  → 16k sizing as today. CPU laptop (9 GB, 4 cores) with no key → 4B at 32k
  if it fits in RAM, else 16k.
- `test_agent_opencode.py`: limits per model (auto = cloud window, local =
  local context), `small_model`, the default-model rule keeps a user's own
  model.
- e2e (`tests/e2e/test_opencode_routing.py`, stub, no GPU): local declared
  small; a long simple prompt via auto → cloud stub; the same via `local` →
  4xx context error; a short prompt → local stub. Through OpenCode as well.

## Verification

1. `uv run pytest`, `RELAYLM_E2E=1 uv run pytest tests/e2e`, ruff, mypy.
2. This PC, **no cloud key**: `relaylm setup --yes` → 4B at 32k. In OpenCode,
   one edit task (fix a bug across two files) completes.
3. This PC, **with a cloud key** (`relaylm providers add anthropic --key ...`,
   setup again): 4B or 8B at 16k. In OpenCode on `relaylm-auto`: the first
   turn (~9k tokens) stays local, the turn that crosses ~11k goes to the
   cloud (check the router logs or `x-litellm-model-api-base`), and
   the edit task completes. Titles come from the local model.
4. Item 6: run an explore-heavy task ("find where X is configured") with
   explore on `local`; keep it only if it finishes without context errors.
5. Laptop (no GPU, no key): 4B at 32k if RAM allows; note the first-turn time.

## Order

1 + 2 → 3 → 5 → 4 → 6 → 7. Items 1–3 are the cloud path; 4 is independent.

## Status (2026-12-07)

| # | Item | Commit |
|---|---|---|
| 1, 2 | Length-aware auto routing, strictly-local `local`, input limit | d387d1a, e2e 078b3fc |
| 3, 5 | OpenCode limits from the real windows, `small_model`, default model | 7a9d557 |
| 4 | Context-first sizing on local-only machines | 2204dcd |
| 6 | Subagents on local | Not built: manual experiment, below |
| 7 | Docs | this commit |

Changed from the plan:

- **Item 4 has a 3B floor.** "Largest model that fits at 32k" picked
  Qwen3-0.6B at 32k over Qwen3-4B at 16k on a card with 4.5 GB free. The
  32k pass now only considers models of 3B or more (`AGENT_MIN_PARAMS_B`,
  the same line as the under-3B warning); below that, the 16k pass runs.
- `providers add` now also refreshes the saved windows and the agent
  configs, since adding a key changes what `relaylm-auto` can take.
- LiteLLM reports `claude-sonnet-5-5` at 1M input tokens and
  `gpt-5.6-sol` at 922k, so OpenCode lets a session grow that large on
  auto before it compacts. That is what the user asked for; it can get
  expensive on long sessions.

### Item 6: how to try it

OpenCode, in `~/.config/opencode/opencode.json(c)` (kept by setup, which
only rewrites the `relaylm` provider block):

```json
"agent": { "explore": { "model": "relaylm/local" } }
```

Claude Code, in `~/.claude/settings.json` `env` (setup sets it back to
`relaylm-auto` on the next run):

```json
"ANTHROPIC_DEFAULT_HAIKU_MODEL": "local"
```

Pass: an explore-heavy task ("find where the router port is configured
and list every file that reads it") finishes without a context-length
error. If it passes, add the key to `opencode.apply` / `claude_code.env_block`.
