# Plan: Use llama.cpp below 24 GB of VRAM, including CPU-only machines

Branch: `010-cpu-backend` (created). This plan is saved as `specs/010-cpu-backend/plan.md`, following `specs/009-agent-config/plan.md`.

## Context

`relaylm setup` fails on any machine without an NVIDIA GPU. `select_model` (`src/relaylm/models/selector.py:39`) only budgets against free VRAM, so it returns `None`. Setup then prints "No local model fits" and exits (`src/relaylm/cli/app.py:238`). The dev laptop has an i7-7600U (2 cores / 4 threads, AVX2), 14 GB RAM (about 9 GB free) and only Intel graphics, so it can't run RelayLM at all.

Mid-size cards are poorly served today too: vLLM runs fp16 weights, so an 8 GB card gets a ~3B model. A 4-bit GGUF of a model twice that size would fit.

**Decisions (user):**
- **Backend:** llama.cpp server with GGUF models from Hugging Face.
- **Threshold:** use llama.cpp whenever GPU 0 has **less than 24 GB of VRAM**, or there's no NVIDIA GPU. vLLM stays for cards with 24 GB or more.

llama.cpp, like vLLM, serves one model per container through an OpenAI-style `/v1` API. That means the vLLM manager, the router and the agent configs barely change.

## Decisions

| Question | Decision | Why |
|---|---|---|
| Backend choice | `pick_backend(hw)`: `"vllm"` if `primary_gpu_vram_gb >= 24` (total VRAM on GPU 0, the card we size for), else `"llamacpp"`. Constant `VLLM_MIN_VRAM_GB = 24`. No `--backend` flag. | User's rule. Total VRAM, not free, so the choice doesn't flip with whatever else is running. |
| llama.cpp images | `ghcr.io/ggml-org/llama.cpp:server-cuda` with an NVIDIA GPU, `:server` without one. On GPU: all layers on the GPU (`-ngl 999`) with `CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES=0`. | llama.cpp splits a model across all visible GPUs by default, but we size for GPU 0 only. |
| Models | Official Qwen3 GGUF repos only (ungated, and llama.cpp handles their tool calls with `--jinja`). 0.6B/1.7B use `Q8_0` (the only quant Qwen publishes for those); 4B/8B/14B use `Q4_K_M`. Checked on HF: file sizes 0.60 / 1.71 / 2.33 / 4.68 / 8.38 GB. | No gated repos and no third-party re-uploads. |
| Memory budget | GPU: free VRAM × 0.90 (same as today). CPU: `MemAvailable` × 0.90, not `MemTotal`. | The desktop and browser already use about 5 GB on this laptop. |
| CPU size cap | CPU only: `params_b <= cpu_cores` (logical cores). 4 threads → 4B. No cap on GPU. | Prompt reading time grows with model size; 8B on 2 cores is unusable. A rough rule, marked as a `shortcut:` comment. |
| KV-cache sizing | New `kv_dim` field (KV heads × head_dim = 1024 for every Qwen3 model), used only for GGUF sizing. vLLM sizing is left as it is. | Today's formula uses `hidden_size`, which overstates Qwen3's KV cache 2.5×. |
| Context | Fixed at 16384 (`MIN_CONTEXT_TOKENS`), or `--max-model-len` if given. | Agents need 16k. |
| Thinking | `--reasoning-budget 0`: Qwen3 doesn't "think" before answering. | Thinking tokens cost minutes on CPU. |
| `--models` on llama.cpp | Only registry models that have a GGUF build; anything else gets an error that lists them. `--gpu-memory-util` and `--max-num-seqs` are ignored with a one-line note. | Arbitrary GGUF repos would need filename discovery. Skipped. |
| Model cache | Reuse the existing `~/.cache/huggingface` mount, with `LLAMA_CACHE=/root/.cache/huggingface/llama.cpp`. | No new host folder. |
| Router config | `local` keeps using `hosted_vllm/<name>` at `relaylm-vllm:8000`. llama.cpp listens on port 8000 and gets the same network alias. | LiteLLM's `hosted_vllm` provider is plain OpenAI-compatible, and llama.cpp ignores the `model` field. Zero router changes (checked during verification). |
| Existing users with cards under 24 GB | Re-running setup switches them from vLLM to llama.cpp. The image is part of the container signature, so the existing recreate prompt (or `--yes`) handles it. If the saved model has no GGUF build (e.g. Mistral), setup removes the old container and makes a fresh selection, so no manual cleanup is needed. | Documented in the guide. |

Expected picks: this laptop → Qwen3-4B (~5.1 GB against an ~8 GB RAM budget). 8 GB card with 6.7 GB free → Qwen3-4B. 12 GB card → Qwen3-8B. 16 GB card → Qwen3-14B (~11.4 GB). 24 GB card → vLLM, as today.

## Changes

1. **`src/relaylm/hardware/detector.py`**
   - `_read_meminfo()` also returns `MemAvailable` (falls back to the total on macOS / no `/proc`).
   - `HardwareProfile` gets `ram_available_gb` (defaults to `ram_gb`, so existing callers and tests keep working).

2. **`src/relaylm/models/registry.py`**
   - `ModelSpec` gets `gguf: str | None = None` (`"<repo>/<file>.gguf"`), `gguf_gb: float = 0.0` (file size) and `kv_dim: int = 0`.
   - `gguf_runtime_gb(context_tokens)` = `gguf_gb` + fp16 KV cache (`2 × kv_dim × layers × 2 bytes × tokens`) + 0.5 GB overhead.
   - Set the three new fields on the five Qwen3 entries.

3. **`src/relaylm/models/selector.py`**
   - `VLLM_MIN_VRAM_GB = 24` and `pick_backend(hardware) -> Literal["vllm", "llamacpp"]`.
   - `select_model(hardware, *, backend=..., ...)` has two paths:
     - **vLLM:** unchanged.
     - **llama.cpp:** budget is free VRAM if there's a GPU, else `ram_available_gb`, times `safety_margin`. Candidates are entries with `gguf` (plus `params_b <= cpu_cores` on CPU), the fit test is `gguf_runtime_gb(min_context) <= budget`, and the `is_available` hook is the same.

4. **`src/relaylm/models/access.py`** — `check_access(model_id, token, filename="config.json")`. On llama.cpp, setup probes the GGUF file itself, so a gated or missing GGUF is caught before any download.

5. **`src/relaylm/container/vllm.py`**
   - `LLAMACPP_IMAGE = "ghcr.io/ggml-org/llama.cpp:server"` and `LLAMACPP_CUDA_IMAGE = "...:server-cuda"`.
   - `build_llamacpp_args(specs, *, gpu, overrides) -> ResolvedVLLMArgs`:
     - flags: `--hf-repo R --hf-file F --host 0.0.0.0 --port 8000 -c <ctx> -np 1 --jinja --reasoning-budget 0`, plus `-ngl 999` when `gpu`
     - fills `max_model_len`, `weights_gb` and `max_num_seqs=1`
     - sets `util=0` and `kv_budget_gb` = KV size
   - `VLLMManager(..., backend="vllm" | "llamacpp", gpu=bool)` picks the image, the argument builder and a `label` ("vLLM" / "llama.cpp").
   - `start_container` for llama.cpp: set `LLAMA_CACHE`, and on GPU also `CUDA_DEVICE_ORDER` and `CUDA_VISIBLE_DEVICES=0`; `gpu` is passed through to `run_container`.
   - Containers keep the same labels, so `find_existing` / `reconcile` still allow only one local server at a time. Switching backend recreates the container because the image is part of the signature.
   - `_signature` uses the backend's own argument list.
   - The recreate prompt text uses `label`.
   - `wait_until_ready` is unchanged: llama.cpp answers `/v1/models` with 503 until the model has loaded.

6. **`src/relaylm/cli/app.py` (`setup`)**
   - `backend = pick_backend(hardware)`. Print `Backend: llama.cpp (GPU 0 has 8.0 GB < 24 GB VRAM)` or `(no NVIDIA GPU)`. Build the manager with the backend and `gpu=hardware.has_nvidia_gpu`.
   - Replace the hardcoded "vLLM" in progress and error messages with `manager.label`. The "~10 GB" pull note is shown for vLLM only.
   - The no-fit message mentions available RAM on CPU, VRAM on GPU.
   - Keep-saved-model path (`app.py:215`): if the saved spec can't run on the chosen backend (no `gguf`), fall through to fresh selection. `reconcile` removes the old container before it starts the new one.
   - `--models` on llama.cpp: reject names without `gguf` and list the valid ones; probe access on the GGUF file. Auto-selection's `_available` does the same.
   - After start: print a llama.cpp line, `weights X GB (Q4_K_M GGUF), context 16384 tokens, all layers on GPU|CPU`, in place of the vLLM budget lines.
   - The router, config save and autoconfig are unchanged.

7. **Docs**
   - `README.md` intro and Quick Start: "vLLM on GPUs with 24 GB of VRAM or more, llama.cpp otherwise (including CPU-only machines)".
   - `docs/guide.md`: a new "Backends" section covering the 24 GB rule, which models get picked, and the switch for existing users of smaller cards. Plus a CPU subsection: generation ~6–10 tok/s for 4B on 2 cores, long agent prompts take minutes on the first turn, and keeping a cloud provider for hard prompts is recommended.

## Tests (pytest, existing files and styles)

- `tests/unit/test_model_selector.py`:
  - `pick_backend`: no GPU → llamacpp, 8 GB → llamacpp, 23.9 GB → llamacpp, 24 GB → vllm
  - llama.cpp on CPU (4 cores, 9 GB free) picks Qwen3-4B
  - 2 cores caps it at 1.7B
  - 1 GB free returns `None`
  - llama.cpp on GPU: 16 GB free picks 14B, 6.7 GB free picks 4B
  - non-GGUF entries are never picked by llama.cpp
  - existing vLLM tests pass `backend="vllm"` explicitly and stay green
- `tests/unit/test_hardware_detector.py`: `MemAvailable` is parsed from a fake meminfo.
- `tests/unit/test_vllm_manager.py`:
  - `build_llamacpp_args` flags with and without GPU (`-ngl`), and the `max_model_len` override
  - `start_container` picks the CUDA vs CPU image and sets the CUDA env vars only on GPU
  - the signature differs between backends
- `tests/unit/test_cli_setup.py`:
  - CPU setup and 8 GB GPU setup (mocked, as the existing tests do) both start llama.cpp; a 24 GB setup still starts vLLM
  - `--models meta-llama/Llama-3.2-3B-Instruct` on llama.cpp exits with the list of valid models
  - a saved non-GGUF model with the container running leads to fresh selection
- `check_access` with `filename` builds the right URL.

## Verification

1. `uv run pytest`, `uv run ruff check .` and `uv run mypy src`, all clean.
2. On this laptop (CPU path): `uv run relaylm setup --yes`.
   - Expect "Backend: llama.cpp (no NVIDIA GPU)", Qwen3-4B, the `:server` image, about 2.3 GB downloaded, then ready.
   - `podman logs` shows `n_ctx = 16384`.
3. Requests through the router (`http://127.0.0.1:4000/v1`):
   - a short prompt with model `local`, then the same with `relaylm-auto`; both answer
   - a request with `tools` returns `tool_calls`
4. Read prompt and generation tok/s from the llama.cpp logs and put the real numbers in the docs.
5. Re-run `relaylm setup --yes`: it reuses the running container.
6. **GPU path (CUDA image, `-ngl`) can't be tested on this laptop.** Unit tests cover the args. Someone with an NVIDIA card under 24 GB needs to run step 2 before release.

## Out of scope (named, not built)

- A `--backend` override flag.
- Partial GPU offload when a model doesn't fit fully in VRAM.
- Cloud-only setup when no local model fits.
- Arbitrary GGUF repos in `--models`.
- Fixing the vLLM KV-cache overestimate.
- Renaming the `relaylm-vllm` network alias and the `VLLMManager` class.

## Found during verification

- Rootless Podman 5 starts containers on its "pasta" network, which can't be
  attached to `relaylm` afterwards (`podman network connect` fails). This was
  an existing bug that broke the router on Podman for vLLM too. Fix: the model
  server container joins `relaylm` with alias `relaylm-vllm` when it starts,
  and the network is part of the container signature, so containers from
  before the fix are replaced once. `connect_network` is deleted.
- Measured on the dev laptop (Qwen3-4B Q4_K_M, 4 threads): about 18 prompt
  tokens/s, 6 generated tokens/s for short prompts and 2.7 for a 4k-token
  prompt. A 16k agent prompt takes about 15 minutes on the first turn.
