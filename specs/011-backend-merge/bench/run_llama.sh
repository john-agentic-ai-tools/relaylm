#!/usr/bin/env bash
# usage: run_llama.sh <label> <hf-repo> <hf-file> [extra llama-server flags...]
# Same image/env/mount as VLLMManager on 010-cpu-backend, but its own name and port. Git Bash or Linux.
set -u
label=$1 repo=$2 file=$3; shift 3
dir=$(dirname "$0")
export MSYS_NO_PATHCONV=1
docker rm -f llamabench >/dev/null 2>&1
docker run -d --name llamabench --gpus all -p 18000:8000 \
  -v "$(cygpath -m "$HOME" 2>/dev/null || echo "$HOME")/.cache/huggingface":/root/.cache/huggingface \
  -e HF_HOME=/root/.cache/huggingface -e LLAMA_CACHE=/root/.cache/huggingface/llama.cpp \
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0 \
  ghcr.io/ggml-org/llama.cpp:server-cuda \
  --hf-repo "$repo" --hf-file "$file" --host 0.0.0.0 --port 8000 \
  -c 16384 -np 1 --jinja --reasoning-budget 0 "$@" >/dev/null || exit 1
for i in $(seq 1 360); do
  curl -sf localhost:18000/v1/models >/dev/null && break
  docker ps -q -f name=llamabench | grep -q . || { echo "$label: container exited"; docker logs llamabench 2>&1 | tail -20; exit 1; }
  sleep 5
done
echo "$label vram_used_mib=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)"
docker logs llamabench 2>&1 | grep -E -i 'offloaded|n_ctx  |fit|CUDA0 (model|KV)' | head -8
python "$(cygpath -w "$dir" 2>/dev/null || echo "$dir")/bench.py" http://localhost:18000 local "$label" ${BIG:-}
docker logs llamabench > "$dir/log_$label.txt" 2>&1
docker rm -f llamabench >/dev/null
