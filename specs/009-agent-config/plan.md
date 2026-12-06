# Plan: Configure coding agents for the router automatically

## Context

`relaylm setup` starts the router, but users still hand-edit their agent's
config: the `relaylm` provider in OpenCode's config file
(`docs/setup-opencode.md` step 5) and the `env` block in Claude Code's
`settings.json` (`docs/setup-claude-code.md` step 4). `relaylm autoconfig`
detects both agents but only records them in RelayLM's own `config.yml`
(`src/relaylm/agents/detector.py:301`). One-command setup is the product
goal, so setup should write the agent config too.

Found while planning: on Windows the detector looks for
`%APPDATA%\opencode\opencode.json`. OpenCode actually uses
`%USERPROFILE%\.config\opencode\opencode.jsonc` (checked on the dev box).
Detection still works through the `opencode` shim on PATH, but the config
path is wrong, and this plan needs the right one.

## Decisions

| Question | Decision | Why |
|---|---|---|
| OpenCode | Automatic during `setup` and `autoconfig` when OpenCode is detected. | No risk: it adds one provider and changes nothing else. |
| OpenCode default model | Not changed. `--set-default` sets `"model": "relaylm/relaylm-auto"`. | Silently switching a user's default model is surprising. |
| Router key in OpenCode config | Written as text into the file. | The key only opens a router on 127.0.0.1, and the keychain keeps the real copy. An `{env:...}` reference would need the user to export a variable, which is a manual step again. |
| Claude Code | Opt-in: `relaylm autoconfig --claude-code`. Setup prints the hint. | Once the env block is in place, every Claude Code session goes through the router, and Claude Code breaks while the router is down. |
| JSONC with comments | If the file has comments, do not rewrite it. Print the snippet and the path instead. | Rewriting would delete the comments. A comment-keeping JSONC writer is not worth a dependency. |
| Revert | `relaylm autoconfig revert` restores agent files from their backups too. | One undo for everything autoconfig wrote. |

## Changes

1. **`src/relaylm/agents/opencode.py`** (new)
   - `config_path() -> Path`: `$XDG_CONFIG_HOME` or `~/.config`, then
     `opencode/`. Prefer an existing `opencode.jsonc`, then
     `opencode.json`. If neither exists, create `opencode.json`. Use this
     path on Windows too. Under WSL2, when only the Windows OpenCode is
     installed (detected via `cmd.exe`/the `%APPDATA%\npm` shim), use the
     Windows user's path through `wslpath`.
   - `provider_block(url, key) -> dict`: the same shape the e2e test and
     the guide use (`npm: @ai-sdk/openai-compatible`, `options.baseURL`,
     `options.apiKey`, `models: {relaylm-auto: ...}`).
   - `apply(url, key, set_default=False) -> Result` does the following:
     - Reads the file. If it has `//` or `/* */` comments outside strings,
       returns `manual` with the snippet.
     - Otherwise sets `provider.relaylm`, plus `model` when
       `set_default` is on, and keeps every other key.
     - Skips the write when nothing changed. Otherwise it copies the
       original to `~/.config/relaylm/backups/opencode-<ts>.json` and
       writes the file.
   - A small comment detector, `_has_comments(text)`, that skips string
     contents. Unit-tested.

2. **`src/relaylm/agents/claude_code.py`** (new)
   - `settings_path()`: `~/.claude/settings.json`, with the WSL2 Windows
     case handled as above.
   - `apply(url, key)` merges into `env`: `ANTHROPIC_BASE_URL` (no
     `/v1`), `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_MODEL`, the three
     `ANTHROPIC_DEFAULT_*_MODEL` keys and `CLAUDE_CODE_SUBAGENT_MODEL`. It
     backs up first and keeps all other keys.
   - `remove()` deletes exactly those env keys. This is for
     `setup --router none` and for revert when no backup exists.

3. **`src/relaylm/agents/detector.py`**
   - Fix `_opencode_config_candidates()` to use the paths from
     `opencode.config_path()`.
   - `run_autoconfig(dry_run, claude_code=False, set_default=False)`:
     after recording the agents, when `config["router"]["type"] ==
     "litellm"`, build the URL from `router.host`/`router.port`, get the
     key with `master_key()`, and call `opencode.apply`. Call
     `claude_code.apply` only when the flag is set. Dry run lists the
     files it would write.
   - Record each written agent file and its backup in
     `config.yml` under `agents.<name>.config_file` /
     `backup_file`.
   - `revert_autoconfig()` also copies those backups back.

4. **`src/relaylm/cli/app.py`**
   - `setup`: move the `run_autoconfig()` call to after
     `config["router"]` is saved. Today it runs before, so it would see
     the old router port. Print one line per agent: "OpenCode: added
     provider relaylm (~/.config/opencode/opencode.json)", or the manual
     snippet. Replace the Claude Code env hint with "Run `relaylm
     autoconfig --claude-code` to route Claude Code too."
   - With `--router none`: remove the Claude Code env keys if RelayLM
     wrote them. Leave the OpenCode provider in place, because it is
     harmless when unused.
   - `autoconfig`: add the `--claude-code` and `--set-default` flags.

5. **Docs**
   - `docs/setup-opencode.md` step 5 becomes "setup did this; here is
     what it wrote". Keep the manual block as a fallback for JSONC files
     with comments.
   - `docs/setup-claude-code.md` step 4 becomes
     `relaylm autoconfig --claude-code`, with the manual block as a
     fallback.
   - Update `docs/guide.md` and `docs/config.md` (`agents.*.config_file`),
     plus the CLI contract in `specs/004-cli-autoconfig/contracts/`. The
     docs-sync test checks the flags.

## Tests (TDD)

- `tests/unit/test_agent_opencode.py`:
  - A new file is created.
  - An existing file keeps its other providers and keys.
  - A second run makes no write and no backup.
  - JSONC with comments returns `manual` and leaves the file untouched.
  - Comment markers inside strings, such as `"http://..."`, are not
    treated as comments.
  - `--set-default` sets `model`.
  - A backup is written before the change.
  - `config_path` handles `.jsonc` and `.json` preference and
    `XDG_CONFIG_HOME`.
- `tests/unit/test_agent_claude_code.py`: merge keeps other `env` keys and
  top-level keys; `remove()` deletes only RelayLM's keys; backup.
- `tests/unit/test_autoconfig_result.py` (existing): writes nothing without a
  router; calls OpenCode apply when the router is litellm; Claude Code only
  with the flag; revert restores agent files.
- `tests/unit/test_cli_setup.py`: autoconfig runs after the router config
  is saved, so it gets the right port.
- `tests/e2e/test_opencode_routing.py`: replace the hand-written
  `_opencode()` config with `opencode.apply()` writing into a temporary
  `XDG_CONFIG_HOME`. That proves the generated config works with real
  OpenCode.

## Verification

1. `pytest`, `ruff check`, `mypy src`, docs check; `RELAYLM_E2E=1 pytest
   tests/e2e`.
2. On Windows and in WSL, run `relaylm setup --yes`. OpenCode then lists
   `relaylm/relaylm-auto` with no manual edits, and
   `opencode run -m relaylm/relaylm-auto "hi"` answers.
3. Run `relaylm autoconfig --claude-code`; `/status` shows the router base
   URL.
4. `relaylm autoconfig revert` restores both files byte for byte.

## Out of scope

- Comment-keeping JSONC edits.
- Agents other than OpenCode and Claude Code.
- Writing project-level agent config.
