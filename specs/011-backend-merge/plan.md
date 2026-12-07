# Plan: Bring the useful parts of 010-quantized-models onto the llama.cpp backend

Branch: `011-backend-merge`, cut from `origin/010-cpu-backend` (425aa9b).
Sources: `010-quantized-models` commit 4f490b3, plus its uncommitted gate
results in `specs/010-quantized-models/plan.md`.

## Context

`010-cpu-backend` serves models with llama.cpp below 24 GB of VRAM and on
CPU; `010-quantized-models` kept vLLM on small cards and added 4-bit AWQ
models. We chose llama.cpp below 24 GB and vLLM above it. This branch moves
across what still helps under that split and measures each item against
today's baseline, so the PR keeps only what pays off.

## Baseline (2026-12-07, current code)

RTX 3060 Ti 8 GB, Docker Desktop on WSL2, ~6.7 GB free with the desktop
running. llama.cpp `server-cuda` build 13043; `vllm/vllm-openai:latest`.
16k context, one slot/sequence, flags as each branch builds them. Method:
`bench/` (64-token decode with `ignore_eos`, median of 3; 4k and 14k-token
prompts; two requests at once). Speeds are tokens/s.

| Run | Decode | 4k prompt, total | 14k prompt, total | Decode after 14k | 2 at once (sum) | VRAM used |
|---|---|---|---|---|---|---|
| **A.** llama.cpp 4B Q4_K_M, `-ngl 999` (010-cpu-backend as is) | 96–109 | 1.7–1.9 s | 4.6 s | 66 | 83–89 | 6.65 GB |
| **B.** llama.cpp 8B Q4_K_M, `-ngl 999`, fp16 KV | 65–67 | 5.1 s | **15.0 s** | 32 | 52–55 | 7.9 GB (spills) |
| **C.** llama.cpp 8B Q4_K_M, `-ngl auto` (fit, 1 GiB margin) | 33 | 4.8 s | – | – | 31 | 7.5 GB |
| **D.** llama.cpp 8B Q4_K_M, `-ngl 999`, **q8_0 KV** | **70** | 2.8 s | **7.0 s** | 45 | 62 | 7.1 GB |
| **E.** vLLM 4B-AWQ, `--enforce-eager` (010-quantized-models as is) | 45 | 2.6 s | 5.8 s | – | 45 | 6.83 GB |
| **F.** vLLM 4B-AWQ, CUDA graphs on | **117** | 1.7 s | 4.9 s | – | 119 | 6.86 GB |

The CPU path (i7-7600U, 4B Q4_K_M: ~18 tok/s prompt, ~6 tok/s decode) was
measured on the 010-cpu-backend branch and is not re-run here.

What the numbers say:

1. **vLLM's 45 tok/s came from `--enforce-eager`**, not from vLLM itself.
   With CUDA graphs on (F), it matches llama.cpp (A) using the same VRAM.
   llama.cpp is still right below 24 GB, because it fits bigger models and
   runs on CPU, not because it is faster.
2. **8-bit KV cache makes 8B work on an 8 GB card (D).** It decodes at 70
   tok/s and reads a 14k prompt in 7 s. Today the selector gives this card
   4B.
3. **`-ngl 999` hides a bad fit on Windows (B).** The driver silently spills
   into system RAM: it still works, but a 14k prompt takes 15 s instead of
   7 s. `-ngl auto` (C) avoids the spill, but its 1 GiB margin moves layers
   onto the CPU and halves decode speed.
4. One slot on both backends, so two requests at once just wait in line.

## Items

Each item is its own commit, so the PR can keep or drop it on its own.
"Gain" is what the item must show to be kept.

### From 010-quantized-models

| # | Item | How | Gain to verify |
|---|---|---|---|
| 1 | **Drop `--enforce-eager`** from `build_vllm_args` | New one-line change (it came from cd24cbc, not 4f490b3). The original reason was memory headroom on 8 GB cards at util 0.85, but vLLM now only runs on 24 GB+. Update `test_vllm_manager.py`. | E → F: decode ≥ 2× on the 3060 Ti with `--models Qwen/Qwen3-4B-AWQ` forced on vLLM. Starts at the computed util without OOM. |
| 2 | **GQA-aware KV sizing for vLLM** | Take `kv_bytes_per_token` from 4f490b3 but compute it from cpu-backend's `kv_dim`, not 4f490b3's `num_kv_heads`/`head_dim`, so there is one field. Port `test_model_registry.py` (Qwen3-4B = 147,456 bytes/token). | Unit tests. On 24 GB, the computed `--max-model-len` matches what vLLM reports as KV capacity (within 10%). |
| 3 | **AWQ models on 24 GB+ cards** | Cherry-pick the three Qwen3-AWQ registry entries, `disk_gb`, the precision tiebreak in the sort key, and `gpu_compute_cap` with the "skip AWQ below 8.0" rule. Mark the registry entries so `_select_gguf` never sees them (they have no `gguf`, so it already skips them). | Unit test: 24 GB, 22 GB free → Qwen3-14B-AWQ, not fp16 8B. **Needs a 24 GB card to measure**; until then it ships on unit tests only, or is held back. |
| 4 | **Rerun can switch to a bigger model** | Port `held_gpu_util`/the rerun branch in `app.py`. vLLM: as in 4f490b3. llama.cpp has no util flag: count `gguf_runtime_gb(ctx)` of the running saved model as free. | Run `relaylm setup --yes` twice with the container up: the second run keeps the model (not "No local model fits"). After item 6, a run that saved 4B moves to 8B. |
| 5 | **Under-3B warning** | Cherry-pick the warning in `setup`. More relevant now, since 2-core CPUs are capped at 1.7B. | Unit test in `test_cli_setup.py`. |
| 6 | **Gate results doc** | Commit the gate section on `010-quantized-models` first, then copy it into this spec as the reason vLLM CPU offload was dropped. | – |

Dropped from 4f490b3: "exit early without an NVIDIA GPU" (contradicts the
CPU path); its `ram_available_gb` (cpu-backend has its own: keep that one);
`cpu_arch` (nothing uses it); the VRAM → AWQ model table and the
double-margin follow-up for small cards (llama.cpp covers those now); the
`min_ram_gb` derivation (keep only if item 3 needs it).

### New, from the benchmark

| # | Item | How | Gain to verify |
|---|---|---|---|
| 7 | **q8_0 KV cache on llama.cpp** | Add `-ctk q8_0 -ctv q8_0` in `build_llamacpp_args`. `gguf_kv_gb` uses 1 byte per element (it uses 2 now). Same on CPU. | 3060 Ti selects 8B and gets run D's numbers (decode ≥ 60, 14k prompt ≤ 8 s). A tool call through the router still returns `tool_calls`. CPU laptop: decode not slower than today's 6 tok/s. |
| 8 | **Fix GGUF units and calibrate overhead** | `gguf_gb` holds decimal GB (HF sizes) and gets added to GiB. Store GiB (or convert). Set `_LLAMACPP_OVERHEAD_GB` from measured use: 8B + q8 KV used 5.8 GiB vs formula 6.3 (overhead ≈ 0.3 GiB); 4B + fp16 KV ≈ 5.0 GiB. Keep a margin. | With 6.7 GiB free and margin 0.9, the selector picks 8B (needs ≤ 6.0 GiB). Unit tests updated with the new numbers. |
| 9 | **Avoid silent spill into system RAM** | Try `-ngl auto --fit-target 256` in place of `-ngl 999`: fit only moves layers when the selector was wrong. | Same speed as `-ngl 999` when the model fits (A, D). When forced not to fit (8B + fp16 KV): faster than B's 15 s on the 14k prompt. If neither holds, keep `-ngl 999` and rely on item 8. |

## Order

6 → 1 → 2 → 3 → 8 → 7 → 9 → 4 → 5. Item 1 is independent and has the
biggest measured gain. Items 8 and 7 must land together to change the
8 GB pick. Item 4 needs 8 to be meaningful.

## Verification

1. After each item: `uv run pytest`, `uv run ruff check .`, `uv run mypy src`.
2. After items 1, 7, 8 and 9: re-run the `bench/` row(s) the item affects
   on the 3060 Ti, under the same conditions (free VRAM within ±0.3 GB of
   6.7 GB; note it). Append to the Results table below.
   ```bash
   BIG=1 bash specs/011-backend-merge/bench/run_llama.sh <label> Qwen/Qwen3-8B-GGUF Qwen3-8B-Q4_K_M.gguf <flags>
   BIG=1 bash specs/011-backend-merge/bench/run_vllm.sh  <label> Qwen/Qwen3-4B-AWQ 0.81 [--enforce-eager]
   ```
3. End to end: `relaylm setup --yes` on the 3060 Ti (expect llama.cpp, 8B,
   q8 KV), then a chat request and a `tools` request through the router
   at `:4000`, then OpenCode `tests/e2e/test_opencode_routing.py`.
4. CPU laptop: `relaylm setup --yes` and the bench, for item 7 only.

## Merge decision

Measured on the 3060 Ti unless marked. "Keep?" is a proposal; the PR decides.

| # | Item | Commit | Measured gain | Keep? |
|---|---|---|---|---|
| 1 | Drop eager | 2235df3 | vLLM 4B-AWQ decode 45 → 117 tok/s, same VRAM | Yes |
| 2 | GQA KV sizing (vLLM) | 2445e1f | Qwen3 KV estimate 2.5x smaller; unit tests. No 24 GB card to check `--max-model-len` against vLLM's report | Yes |
| 3 | AWQ on 24 GB+ | 190eaca | Unit tests only: 24 GB / 22 GB free → 14B-AWQ (fp16 8B no longer fits at 16k). **Needs a 24 GB card** | Hold until measured, or ship on tests |
| 4 | Rerun upgrade | c26700d | Unit tests; end-to-end in manual test below | After manual test |
| 5 | Under-3B warning | a7b279b | Unit tests | Yes |
| 6 | Gate results doc | 52b8809 (+498a404 on 010-quantized-models) | – | Yes |
| 7 | q8_0 KV | 2a09a59, 2a5a591 | 8 GB card fits 8B: 70 tok/s, 14k prompt 6.6–7.0 s (4B: ~100 tok/s, 4.6–5.3 s). Cost: ~15% slower on long prompts for the same model. CPU not yet measured | Yes, if the laptop test holds |
| 8 | GGUF units + overhead | dba5ea8 | Estimates within 0.05–0.3 GiB above measured footprints (0.6B–8B). 8B needs 6.84 GiB free, so the 3060 Ti gets 8B only with a light desktop | Yes |
| 9 | Fit instead of `-ngl 999` | – (not built) | 8B that fits: 14–20% slower with fit; misfit: mixed (prompt 15 → 11 s, decode after 14k 32 → 24) | No |

Possible follow-up for 7: use fp16 KV when the chosen model fits with it,
and q8_0 only to fit a bigger model. That gets back the ~15% for 4B on a
busy 8 GB card, but the argument builder would need the free-memory figure.

## Manual test

### This PC (RTX 3060 Ti 8 GB, Windows, Docker Desktop)

Close GPU-heavy apps first, and note free VRAM (`nvidia-smi`).

1. `uv run relaylm setup --yes`. Expect: `Backend: llama.cpp (GPU 0 has 8.0 GB < 24 GB VRAM)`,
   `Qwen/Qwen3-8B` if free VRAM ≥ 6.84 GiB, else `Qwen/Qwen3-4B`; image
   `llama.cpp:server-cuda`. The old vLLM container (if any) is replaced.
2. `docker inspect relaylm-...` args include `-ctk q8_0 -ctv q8_0 -ngl 999 -c 16384`.
   `nvidia-smi`: no more than total VRAM, and the speed below matches the table,
   so nothing spilled into system RAM.
3. Through the router (`http://127.0.0.1:4000/v1`, key from the config):
   a short chat with model `local`, the same with `relaylm-auto`, and a
   request with `tools` that returns `tool_calls`.
4. OpenCode: `uv run pytest tests/e2e/test_opencode_routing.py`, then one
   real agent turn. The first turn should start answering in about 10 s.
5. Rerun: `uv run relaylm setup --yes` again. Expect "keeping the configured
   model" and reuse of the container. If step 1 picked 4B, close more apps
   and rerun: it should switch to 8B (item 4).
6. Optional, item 1: the vLLM path can only be forced with the bench script
   (`bench/run_vllm.sh`), since setup sends 8 GB cards to llama.cpp.

### Linux laptop (no GPU, i7-7600U, 4 threads, 14 GB RAM)

1. `git fetch && git checkout 011-backend-merge`, `uv sync --extra dev`,
   `uv run pytest tests/unit -q`.
2. `uv run relaylm setup --yes`. Expect `Backend: llama.cpp (no NVIDIA GPU)`,
   `Qwen/Qwen3-4B` (cap: 4 threads), image `llama.cpp:server`, args with
   `-ctk q8_0 -ctv q8_0` and no `-ngl`. With fewer than ~4.4 GB available
   it picks 1.7B and prints the under-3B warning.
3. `podman logs <id>`: the server starts with the q8_0 cache (look for
   `type_k = 'q8_0'`, and no error about flash attention, which a quantized
   V cache needs).
4. Speed vs the 010-cpu-backend numbers (~18 tok/s prompt, ~6 tok/s
   decode short, ~2.7 after 4k), against RelayLM's own server (no `big`
   arg: a 14k prompt takes ~15 min on CPU; this run takes ~6 min):
   `python3 specs/011-backend-merge/bench/bench.py http://127.0.0.1:8000 local laptop`
   (use the port `setup` printed). Pass: decode not below ~6 tok/s, and
   `free -g` shows about 1 GB more available than with the fp16 cache.
5. Router chat, `tools` request, and rerun as on the PC (steps 3 and 5).

## Results

Same box and method as the baseline. Free VRAM 6.7–6.9 GiB.

| Run | Decode | 4k prompt, total | 14k prompt, total | Decode after 14k | VRAM used |
|---|---|---|---|---|---|
| vLLM 4B-AWQ, CUDA graphs (item 1) | 117 | 1.7 s | 4.9 s | – | 6.86 GB |
| llama.cpp 4B, q8_0 KV, `-ngl 999` (item 7) | 97 | 2.0 s | 5.3 s | 55 | 5.2 GB |
| llama.cpp 8B, q8_0 KV, `-ngl 999` (item 7) | 70 | 2.8 s | 6.6 s | 48 | 7.2 GB |
| llama.cpp 4B, q8_0 KV, `-fitt 256` (item 9) | 112 | 1.7 s | 5.3 s | 61 | 5.1 GB |
| llama.cpp 8B, q8_0 KV, `-fitt 256` (item 9) | 60 | 3.2 s | 8.4 s | 39 | 7.3 GB |
| llama.cpp 8B, fp16 KV, `-fitt 256` (item 9, misfit) | 48 | 8.0 s | 11.3 s | 24 | 7.8 GB |

Footprints for item 8 (VRAM used after load minus before, 16k context, GiB):
0.6B 2.53 / 1.80, 1.7B 3.68 / 2.91, 4B 4.79 / 3.79, 8B – / 5.8–6.1
(fp16 KV / q8_0 KV). The desktop's own use moved by up to 0.3 GB between runs.
