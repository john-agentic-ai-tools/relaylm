# Why vLLM CPU offload was dropped

Copied from `specs/010-quantized-models/plan.md` (498a404), which tested
vLLM `--cpu-offload-gb` as a way to fit a bigger model on a small card.
llama.cpp now covers small cards, so this is kept as the record of why
vLLM offload is not used.

## Gate result (2026-12-06): accepted, but too slow; phase 2 on hold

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

