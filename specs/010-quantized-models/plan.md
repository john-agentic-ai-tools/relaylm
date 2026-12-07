# Plan: Pick a useful local model on small GPUs (quantized models, hardware-aware sizing)

## Context

On an RTX 3060 Ti (8 GB) with 64 GB RAM, `relaylm setup` picked
`Qwen/Qwen3-0.6B`. In OpenCode that model writes made-up tool names
instead of calling tools. Tool calling itself works: vLLM runs with
`--tool-call-parser hermes`, and a direct request with a single tool gets a
real tool call. The model is too small to cope with OpenCode's prompt
and its dozen or so tools. Most developers have 6–12 GB cards, so this is
the common case, not an edge case.

Three causes, from reading `models/registry.py` and `models/selector.py`:

1. **The registry is FP16 only.** On 8 GB the largest FP16 Qwen3 that fits
   with a 16k context is 0.6B. The official 4-bit AWQ builds are 3–4x
   smaller, and Qwen publishes them ungated:

   | Repo | Weights on disk | Layers | KV heads × head_dim |
   |---|---|---|---|
   | `Qwen/Qwen3-4B-AWQ` | 2.67 GB | 36 | 8 × 128 |
   | `Qwen/Qwen3-8B-AWQ` | 6.10 GB | 36 | 8 × 128 |
   | `Qwen/Qwen3-14B-AWQ` | 9.98 GB | 40 | 8 × 128 |

   There is no official `Qwen3-1.7B-AWQ`. All three use the Qwen3 config
   (`hermes` tool parser), and vLLM reads `quantization_config` from
   `config.json` and picks `awq_marlin` on Ampere and newer, so no new
   vLLM flag is needed.

2. **The KV-cache estimate is about 2.5x too high.** `kv_bytes_per_token` uses
   `2 × hidden_size × layers × bytes`, but Qwen3, Llama 3 and Mistral use
   grouped-query attention. The real size is
   `2 × kv_heads × head_dim × layers × kv_bytes`. For Qwen3-4B that is
   147 KB/token, not 368 KB. With a 16k context the estimate is
   off by 3.4 GB, enough to rule out models that fit. The current formula
   also scales KV with weight precision, so an int4 model would get an
   int4 KV cache it does not have: vLLM keeps KV in FP16.

3. **`params_b × bytes_per_param` underestimates quantized weights.** AWQ
   leaves embeddings and the LM head in FP16. Qwen3-4B-AWQ is 2.67 GB on
   disk, not 4.0 × 0.5 = 2.0 GB.

Expected result on the dev box: budget ≈ 0.9 × ~7 GB free = 6.3 GB.
Qwen3-4B-AWQ needs 2.67 + 0.9 overhead + 2.25 KV (16k) = 5.8 GB, so it
fits. 8B-AWQ needs 9.8 GB and does not. The local model goes from 0.6B to
4B.

### RAM and CPU as selection factors

Plain answer first: system RAM cannot stand in for VRAM without a big
speed cost. vLLM's `--cpu-offload-gb` keeps part of the weights in RAM
and streams them over PCIe for **every** forward pass. On PCIe 4.0 x16
(~20 GB/s in practice), 2 GB offloaded adds about 100 ms per generated
token, which caps output at about 8 tokens/s, slow for an agent. Under WSL2 vLLM
cannot use pinned memory, so it is slower again. RAM is still useful:

- **Gate (phase 1):** a model must also fit in *available* RAM while it
  loads (vLLM reads the safetensors into host memory first). Today
  `min_ram_gb` is a hand-written number checked against *total* RAM.
- **Offload tier (phase 2, gated by measurement):** with plenty of free
  RAM (64 GB here) and a model only slightly over the VRAM budget
  (8B-AWQ on 8 GB), offloading the shortfall can beat dropping to a
  smaller model. The trade-off depends on the machine, so RelayLM
  measures it instead of guessing; see phase 2.

CPU architecture matters for *whether* vLLM can run, not for which model:

- x86_64 or arm64 Linux with an NVIDIA GPU (including WSL2, Grace and DGX
  Spark): the CUDA image works.
- macOS (Apple Silicon or Intel) or no NVIDIA GPU: vLLM's GPU image cannot
  run, and its CPU backend is too slow for agents without AVX-512 or AMX. Say
  so plainly and point to cloud-only setup instead of failing later.

## Decisions

| Question | Decision | Why |
|---|---|---|
| Quantization format | AWQ 4-bit, official Qwen repos only. | Smallest official builds, ungated, Marlin kernels on Ampere and newer. FP8 builds are ~2x larger for the same model. |
| Weight size source | Store the measured on-disk size in the registry (`weights_gb`), instead of computing it from params × dtype. | Exact, and covers unquantized embeddings. Heuristic specs keep the formula. |
| Ranking | Sort by `params_b`, then precision (FP16 beats AWQ at equal size). | A 4B AWQ model beats a 1.7B FP16 model for agents; at equal size, prefer higher precision when it fits. |
| Pre-Ampere GPUs (compute capability < 8.0) | Exclude AWQ entries. | `awq_marlin` needs sm80+; the fallback AWQ kernel is slow. Read `compute_cap` from `nvidia-smi`. |
| Already-running container | Count the VRAM held by RelayLM's own vLLM container as free when selecting. | Today, a rerun with vLLM running keeps the saved model, so existing users stay on 0.6B forever. |
| Floor for coding agents | Below 3B, print a warning that tool use will be unreliable and suggest `relaylm/<provider>` for agent work. | Honest about the limit; no silent bad experience. |
| CPU offload | Phase 2, on only when RAM and a measured benchmark agree. | Respects the auto-size principle (no flag to tune) without shipping a slow default. |

## Phase 1 changes

1. **`src/relaylm/models/registry.py`**
   - `ModelSpec` gains `num_kv_heads`, `head_dim`, `kv_dtype="fp16"` and an
     optional `disk_gb` (measured). `weights_gb` returns `disk_gb` when set.
   - `kv_bytes_per_token = 2 × num_kv_heads × head_dim × num_layers ×
     bytes(kv_dtype)`. Fill in `num_kv_heads`/`head_dim` for every existing
     entry from its `config.json`. `heuristic_spec` assumes 8 KV heads ×
     128, which matches every family in the registry.
   - Add `Qwen/Qwen3-4B-AWQ`, `Qwen/Qwen3-8B-AWQ`, `Qwen/Qwen3-14B-AWQ`
     with `dtype="int4"`, `quant="awq"`, `disk_gb` from the table above.
   - `min_ram_gb` becomes derived: `disk_gb × 1.2 + 2`, replacing the
     hand-written values.

2. **`src/relaylm/hardware/detector.py`**
   - `HardwareProfile` gains `ram_available_gb`, `cpu_arch`
     (`platform.machine()`, normalized to `x86_64`/`arm64`) and
     `gpu_compute_cap` (from `nvidia-smi --query-gpu=compute_cap`).

3. **`src/relaylm/models/selector.py`**
   - Skip AWQ specs when `gpu_compute_cap < 8.0`.
   - Check `min_ram_gb` against `ram_available_gb`.
   - Sort key `(params_b, bytes_per_param)` descending.

4. **`src/relaylm/cli/app.py` (`setup`)**
   - When RelayLM's vLLM container is running, select with
     `free + util × total` (util from the saved signature/config) instead
     of keeping the saved model unconditionally. If the pick is unchanged,
     reuse the container as today. If it is bigger, say so and recreate it.
   - On macOS, or when there is no NVIDIA GPU: exit early with
     "vLLM needs an NVIDIA GPU; use a cloud provider:
     `relaylm providers add ...`", instead of the generic VRAM message.
   - After selection, if `params_b < 3`, print the agent-reliability
     warning.

5. **Docs**: `docs/guide.md` model-selection section (quantized models,
   what to expect per VRAM size), `docs/config.md` if `models[]` gains
   `quantization`. Add a VRAM → model table:

   | Free VRAM (16k context) | Expected pick | Needs |
   |---|---|---|
   | under ~6.5 GB | Qwen3-0.6B, with the under-3B warning | 2.9 GB |
   | ~6.5–11 GB | Qwen3-4B-AWQ | 5.8 GB |
   | ~11–16 GB | Qwen3-8B-AWQ | 9.8 GB |
   | ~16 GB+ | Qwen3-14B-AWQ | 14.5 GB |

   "Needs" = weights + overhead + 16k KV with the corrected formula; free
   VRAM ≈ needs / 0.9. FP16 Qwen3-1.7B (6.9 GB) never beats 4B-AWQ
   (5.8 GB), so it stays in the registry only for `--models`. The tests
   assert this table from the sizing code, so docs and code can't drift.

## Phase 2: RAM offload tier (separate PR)

Only considered when the in-VRAM pick is below 8B **and**
`ram_available_gb ≥ 4 × shortfall + 8` **and** not on WSL2, where pinned
memory is unavailable and the measured penalty is much larger.

1. Selector returns an optional `offload_candidate`: the next bigger
   model with `cpu_offload_gb = shortfall + 0.5`.
2. Setup starts it and runs a 64-token decode benchmark against
   `/v1/completions`.
3. Keep it if it reaches ≥ 15 tokens/s; otherwise remove it, start the
   in-VRAM pick, and record the result in `config.yml`
   (`models[0].offload_benchmark`) so later runs skip the test.
4. Check first that vLLM accepts `--cpu-offload-gb` together with AWQ in
   the pinned image. If it does not, drop phase 2.

### Gate result (2026-12-06): accepted, but too slow; phase 2 on hold

Measured on the dev box (RTX 3060 Ti 8 GB, PCIe 4.0, Docker Desktop on
WSL2, `vllm/vllm-openai` v0.34.0), 64-token decode, `bench` as in step 2:

| Run | Decode |
|---|---|
| Qwen3-4B-AWQ, all in VRAM (4k context) | 42.8 tok/s |
| Qwen3-4B-AWQ, `--cpu-offload-gb 1.1` (16k context) | 6.8 tok/s |
| Rerun after reboot (6.9 GB free): 4B-AWQ, all in VRAM (16k context) | 45.3 tok/s |
| Rerun: 4B-AWQ, `--cpu-offload-gb 1.1` (16k context) | 7.5 tok/s |
| Rerun: 8B-AWQ, `--cpu-offload-gb 3.5` (3.36 GB offloaded, 16k) | 2.9 tok/s |

After the reboot, `select_model` on this box picks Qwen3-4B-AWQ
(6.6 GB free at detection), confirming the sizing table.

- vLLM accepts AWQ with offload: `AutoAWQMarlinLinearMethod` plus
  `UVAOffloader`, 1.11 GB offloaded. Step 4 passes.
- vLLM logs "Pinned host memory is not available on this platform", and
  falls back to pageable memory with explicit copies. Docker Desktop runs
  every container in WSL2, so this applies to all Windows users, not
  only those who run RelayLM inside WSL.
- 1.1 GB offloaded costs ~120 ms/token (~9 GB/s effective). The 8B-AWQ
  case (~4.6 GB offloaded at 5.9 GB free) would be under 2 tok/s, so it
  was not run.
- On native Linux with pinned memory (~20 GB/s), 1.1 GB would still cost
  ~55 ms/token, about 13 tok/s: under the 15 tok/s bar. Offload only
  passes for shortfalls under ~0.5 GB, and those are better closed by
  sizing (below).

Decision: don't build the offload tier. On this box the gap between
0.6B and 4B-AWQ is small: 4B-AWQ needs 5.8 GB at 16k context, and the
GPU had 5.9 GB free with the desktop running. vLLM would get
0.69 × 8 = 5.5 GB, enough for about 14k tokens of context. Better
levers, as a follow-up: revisit the selector's double margin (0.90 in
selection on top of 0.95 in `build_vllm_args`), or allow a 12k context
floor for models that miss 16k by a little, after checking OpenCode's
real prompt size.

## Tests (TDD)

- `test_model_registry.py`: KV bytes for Qwen3-4B = 147,456/token;
  AWQ `weights_gb` = `disk_gb`; heuristic spec still sane.
- `test_model_selector.py`:
  - 8 GB card, ~7 GB free, 64 GB RAM → `Qwen/Qwen3-4B-AWQ`.
  - 12 GB → 8B-AWQ; 16 GB → 14B-AWQ; 24 GB → 14B-AWQ.
  - compute_cap 7.5 → no AWQ picked.
  - Equal params → FP16 preferred when it fits.
  - Low available RAM excludes a model that fits in VRAM.
- `test_cli_setup.py`:
  - Rerun with a running 0.6B container on an 8 GB card picks 4B-AWQ and
    recreates the container.
  - Rerun with an unchanged pick reuses it.
  - Under 3B prints the warning.
  - macOS / no GPU exits with the cloud hint.
- `test_hardware_detector.py`: parses `compute_cap`, arch normalization,
  available RAM on Linux (`MemAvailable`) and Windows/WSL.
- `test_vllm_manager.py`: AWQ spec produces no extra flags; the
  signature changes with the model.

## Verification

1. `pytest`, `ruff check`, `mypy src`, docs check.
2. On the dev box (3060 Ti), in WSL and on Windows: `relaylm setup --yes`
   picks `Qwen/Qwen3-4B-AWQ`, vLLM starts, and the logs show
   `awq_marlin`.
3. Ask OpenCode with `relaylm/relaylm-auto` "Explain what this repo does.
   Look at the files first." It calls the file tools, with no made-up
   tool names.
4. Rerun `relaylm setup --yes` with the 0.6B container still running: it
   switches to 4B-AWQ.

## Out of scope

- GGUF / llama.cpp / Ollama backends (better for CPU/GPU split, but a
  second runtime).
- FP8 KV cache (`--kv-cache-dtype fp8`): would give more context, but needs
  per-GPU validation.
- Non-Qwen quantized models, and the non-thinking `Qwen3-*-2507` builds
  (FP8 only, no official AWQ).
- vLLM CPU-only backend.
