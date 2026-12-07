#!/usr/bin/env bash
# usage: run_vllm.sh <label> <model> <util> [extra vllm flags...]
# Flags as build_vllm_args on 010-quantized-models, minus --enforce-eager (pass it as extra).
set -u
label=$1 model=$2 util=$3; shift 3
dir=$(dirname "$0")
export MSYS_NO_PATHCONV=1
docker rm -f vllmbench >/dev/null 2>&1
docker run -d --name vllmbench --gpus all --ipc=host -p 18001:8000 \
  -v "$(cygpath -m "$HOME" 2>/dev/null || echo "$HOME")/.cache/huggingface":/root/.cache/huggingface \
  -e HF_HOME=/root/.cache/huggingface \
  vllm/vllm-openai:latest \
  --model "$model" --gpu-memory-utilization "$util" --max-model-len 16384 \
  --max-num-seqs 1 --enable-auto-tool-choice --tool-call-parser hermes "$@" >/dev/null || exit 1
for i in $(seq 1 360); do
  curl -sf localhost:18001/v1/models >/dev/null && break
  docker ps -q -f name=vllmbench | grep -q . || { echo "$label: container exited"; docker logs vllmbench 2>&1 | grep -E -i 'error|memory' | tail -8; exit 1; }
  sleep 5
done
echo "$label vram_used_mib=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)"
python "$(cygpath -w "$dir" 2>/dev/null || echo "$dir")/bench.py" http://localhost:18001 "$model" "$label" ${BIG:-}
docker logs vllmbench > "$dir/log_$label.txt" 2>&1
docker rm -f vllmbench >/dev/null
