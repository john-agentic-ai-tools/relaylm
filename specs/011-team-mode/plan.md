# Plan: Team mode for a shared data-center server

## Context
Today `relaylm setup` is built for one developer: vLLM and LiteLLM run in containers, ports are bound to 127.0.0.1, sizing uses GPU 0 only, `max-num-seqs=1`, and the largest model is 14B. Teams want a single command that turns a data-center Linux GPU server into a shared endpoint: vLLM for inference, LiteLLM as the authenticated front door, settings sized from the hardware, and optionally a native install (venv + systemd) instead of Docker/Podman.

Decisions (user-confirmed):
- **Auth:** one shared LiteLLM master key. No virtual keys, no database.
- **Hardware:** tensor parallel across GPUs, and the registry gains models above 14B.
- **Native install:** venv + systemd units, run by relaylm (needs root).
- **Backend:** vLLM only. Cloud providers keep working through LiteLLM as they do now.

## UX
```
relaylm setup --team                 # containers (podman/docker), LiteLLM on 0.0.0.0:4000
sudo relaylm setup --team --native   # Linux only: venvs + systemd, no container runtime
```
- Options: `--bind` (default `0.0.0.0` in team mode) and `--router-port`. The existing `--max-model-len`, `--max-num-seqs` and `--gpu-memory-util` overrides still apply.
- `--native` without `--team`, or on a host that isn't Linux, exits with an error. `--team --router none` is rejected, because LiteLLM is the auth layer.
- **vLLM always stays on 127.0.0.1.** It has no auth, so only LiteLLM is exposed.
- When setup finishes it prints the endpoint (`http://<hostname>:4000`), the master key, and a one-line client example. Agent autoconfig (`run_autoconfig`) is skipped, since the server isn't where the agents run.

## Hardware-derived settings

### Model selection (`src/relaylm/models/selector.py`)
- `select_model(..., tp: int = 1)`: budget = `min(gpu_vram_free_gb[:tp]) * tp * SAFETY_MARGIN`.
- `min_runtime_gb` must count per-GPU overhead × tp. Check `registry.py:44-70` and add a `tp` parameter there.
- New helper `tensor_parallel_size(hw)`: the largest power of two ≤ the GPU count, capped at 8. Every registry model has head counts divisible by 1/2/4/8.
- Team mode passes `min_context=32768`, so shared users get a full-length context.

### vLLM args (`src/relaylm/container/vllm.py::build_vllm_args`)
Two new `VLLMOverrides` fields, `team` and `tensor_parallel_size`, both defaulting to None so existing single-user container signatures don't change. When `team` is set:
- Adds `--tensor-parallel-size tp` when tp > 1.
- `--gpu-memory-utilization` is fixed at 0.90 (vLLM's default; the server is dedicated). Measuring free VRAM would give a different value on every re-run while vLLM holds the GPU, so the unit or container would restart for nothing.
- KV budget = `total_vram*util*tp - weights - overhead - cuda_context*(tp-1)`.
- `--max-num-seqs` = total KV tokens ÷ 8192 (the expected average live context), clamped to 8–256. An override still wins.
- Always a vLLM backend: team mode never picks llama.cpp, which serves one request at a time.
- `max-model-len` keeps the 32768 cap.

Single-user behaviour stays exactly as it is when `team=False`.

### Registry (`src/relaylm/models/registry.py`)
- Add `Qwen/Qwen3-32B` (64 layers, 8 KV heads, head_dim 128) and `Qwen/Qwen3-32B-AWQ`, following the existing 14B entries.

### LiteLLM (`src/relaylm/router/litellm.py::build_litellm_config`)
- New `api_base` param. The default is the current container alias; native mode uses `http://127.0.0.1:8000/v1`.
- Team mode adds `litellm_settings.request_timeout: 600`, because long generations get queued behind the batch.
- `num_workers = clamp(cpu_cores // 4, 1, 8)` is passed as LiteLLM's `--num_workers` CLI arg, both to the container command and to the systemd ExecStart.

## Exposure / secrets
- **`run_container`** (`container/runtime.py:52`) gains `host: str = "127.0.0.1"`. Only the LiteLLM call passes `bind`; vLLM keeps the default.
- **Master key:** unchanged `master_key()`. On a headless server without a keyring it already falls back to a 0600 file (`providers/keychain.py`). Native mode also writes it, with `HF_TOKEN` and provider keys, to `/etc/relaylm/env` (0600) for systemd `EnvironmentFile=`.
- **`config.yml`** gains `mode: team`, `install: native|container`, and `router.host: <bind>`, replacing the hardcoded value at `cli/app.py:466`. Document these in `docs/config.md`.

## Native install: new `src/relaylm/native.py`
1. **Preflight:** Linux, `os.geteuid()==0`, `nvidia-smi` present, and `systemctl` present. Otherwise exit with a clear message.
2. **System user:** `useradd --system --home /var/lib/relaylm relaylm` if it is missing.
3. **Venvs:** two of them, because vLLM and LiteLLM pin conflicting deps.
   - `/opt/relaylm/vllm`: `vllm`
   - `/opt/relaylm/litellm`: `litellm[proxy]==1.108.9`, the same version as the container image tag.

   Use `uv` when it is on PATH, otherwise `python3 -m venv` + pip. Skip the install when the package is already at the pinned version.
4. **Config files:**
   - `/etc/relaylm/litellm.yml` from `build_litellm_config(api_base=127.0.0.1)`.
   - `/etc/relaylm/env` (0600, owned by root, read by systemd).
5. **Units:**
   - `relaylm-vllm.service`: `ExecStart=/opt/relaylm/vllm/bin/vllm serve <build_vllm_args> --host 127.0.0.1 --port 8000`, `User=relaylm`, `Environment=HF_HOME=/var/lib/relaylm/hf CUDA_DEVICE_ORDER=PCI_BUS_ID`, `Restart=on-failure`.
   - `relaylm-litellm.service`: `Requires=/After=relaylm-vllm`, `ExecStart=.../litellm --config /etc/relaylm/litellm.yml --host <bind> --port 4000 --num_workers N`.
6. Run `systemctl daemon-reload`, then `enable --now`, or `restart` when a unit's text changed. That makes re-runs idempotent.
7. **Readiness:** reuse the existing readiness polling (vLLM `/health`, then LiteLLM `wait_until_ready`, which polls `/health/liveliness`) against localhost.

Unit and file rendering are pure functions, so they can be tested. The side effects go through one `_run(cmd)` wrapper around `subprocess.run(check=True)`.

## CLI wiring (`src/relaylm/cli/app.py::setup`)
- Add `--team`, `--native` and `--bind`, plus validation.
- Compute tp from hardware when `team` is set.
- Branch at the launch step:
  - `native`: call `native.install(...)` instead of `VLLMManager.reconcile` + `_start_router`.
  - otherwise: the container path, with `team`/`tp` passed through and `bind` passed to the router container.
- In team mode, skip `run_autoconfig` and print the endpoint summary instead.

## Tests (TDD, existing layout)
- `tests/unit/test_model_selector.py`:
  - 4×80 GB picks Qwen3-32B with tp=4.
  - Uneven free VRAM uses the minimum.
  - `tensor_parallel_size` returns 3 GPUs → 2.
- `tests/unit/test_vllm_manager.py` (or wherever the `build_vllm_args` tests live):
  - The team profile emits TP and clamps max_num_seqs.
  - The single-user output is unchanged (regression).
- `tests/unit/test_litellm_router.py`: `api_base` override and `request_timeout` in team mode.
- `tests/unit/test_native.py` (new):
  - Rendered unit text: localhost vLLM, LiteLLM bound to the bind address, EnvironmentFile.
  - Preflight fails when not root or not Linux.
  - `install` with `_run` mocked issues the expected command sequence and skips a re-install when the version matches.
- `tests/unit/test_cli_setup.py`:
  - `--native` without `--team` errors.
  - `--team --router none` errors.
  - Team mode skips autoconfig, writes `mode: team`, and passes the bind host only to the router.
- `tests/unit/test_container_runtime.py` (or the existing runtime test): the `host` param shows up in `-p`.

## Verification
1. `pytest` (the full unit suite) and `ruff`/`mypy`, as configured in CI.
2. Manual check on a Linux GPU box, container path:
   - `relaylm setup --team --yes`
   - `ss -ltn` shows 4000 on 0.0.0.0 and 8000 on 127.0.0.1.
   - `curl http://<host>:4000/v1/models -H "Authorization: Bearer <key>"` returns 200. Without the key it returns 401.
3. Manual check, native path:
   - `sudo relaylm setup --team --native --yes`
   - `systemctl status relaylm-vllm relaylm-litellm` shows both active.
   - Run the same curl checks.
   - Run setup a second time: no reinstall, and the units aren't restarted.
4. `relaylm info` / `config show` shows `mode: team`.

## Out of scope
Virtual keys / DB, TLS (put a reverse proxy in front), multiple models per server, firewall config, uninstall command, non-NVIDIA GPUs, the CPU offload work from 010 phase 2.
