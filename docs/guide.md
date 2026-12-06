# RelayLM User Guide

## Table of Contents

- [Hardware Requirements](#hardware-requirements)
- [Installation](#installation)
- [Container Runtime](#container-runtime)
- [Basic Setup](#basic-setup)
- [Provider Configuration](#provider-configuration)
- [Agent Configuration](#agent-configuration)
- [Configuration Management](#configuration-management)
- [Troubleshooting](#troubleshooting)

---

## Hardware Requirements

### Minimum Requirements

| Component | Requirement |
|-----------|-------------|
| RAM | 8 GB (16 GB recommended for larger models) |
| CPU | 4 cores |
| Disk | 10 GB free for model storage |
| Container Runtime | Podman or Docker |

### GPU Recommendations

Local inference needs an NVIDIA GPU:

- **NVIDIA**: Any CUDA-compatible GPU with 4 GB+ VRAM. More VRAM means
  RelayLM can pick a larger model automatically. Quantized (4-bit AWQ)
  models need an Ampere or newer GPU (RTX 30xx and later).
- **AMD, Apple Silicon, no GPU**: not supported. RelayLM runs the CUDA
  vLLM image only; `relaylm setup` stops early and points you at a cloud
  provider instead.

You do not need to pre-classify your hardware. At setup time RelayLM
measures **free** GPU memory (not just total), looks up architectural
numbers for each candidate model in its curated registry, and picks the
largest one that fits with a usable context window — see [Auto-Sizing](#auto-sizing).

### Checking Your System

```bash
# Check RAM (Linux)
grep MemTotal /proc/meminfo

# Check CPU cores
nproc

# Check NVIDIA GPU total and free memory
nvidia-smi --query-gpu=memory.total,memory.free --format=csv,noheader,nounits
```

On WSL2, use the same Linux commands inside the distro. `nvidia-smi` works
when the Windows-side NVIDIA CUDA on WSL driver is installed.

---

## Installation

### Via pip (recommended)

```bash
pip install relaylm
```

### Via uv

```bash
uv tool install relaylm
```

### From source

```bash
pip install git+https://github.com/john-agentic-ai-tools/relaylm.git
```

### Verify installation

```bash
relaylm --help
```

You should see the list of available commands: `setup`, `agents`, `providers`, `config`.

### Windows (WSL2)

Native Windows Python is not supported. Install and run RelayLM inside a WSL2
Linux distro on Windows 10 22H2+ or Windows 11.

1. **Enable WSL2 and install Ubuntu** (Windows PowerShell, as administrator):

   ```powershell
   wsl --install -d Ubuntu
   ```

   Restart when prompted, then finish the Ubuntu first-run setup.

2. **Install a container runtime**:

   - *Recommended*: install [Docker Desktop](https://www.docker.com/products/docker-desktop/)
     on Windows and enable WSL integration for your distro
     (Settings → Resources → WSL Integration).
   - *Alternative*: install Podman inside the distro: `sudo apt install podman`.

3. **Install RelayLM inside the distro**:

   ```bash
   pip install relaylm
   ```

4. **GPU passthrough (optional)**: install the
   [NVIDIA CUDA on WSL driver](https://developer.nvidia.com/cuda/wsl) **on the
   Windows host** — do not install the Linux NVIDIA driver inside the distro.
   Verify with `nvidia-smi` inside the distro.

5. **Performance**: clone repositories into the Linux filesystem
   (e.g. `~/code`), not under `/mnt/c/...` — cross-filesystem I/O is 5–10x
   slower.

---

## Container Runtime

RelayLM uses a container runtime (Podman or Docker) to run the vLLM inference server.

### Installing Podman

**Linux (Ubuntu/Debian)**:

```bash
sudo apt update
sudo apt install podman
```

**Linux (Fedora)**:

```bash
sudo dnf install podman
```

**macOS**:

```bash
brew install podman
podman machine init
podman machine start
```

### Installing Docker

**Linux (Ubuntu/Debian)**:

```bash
sudo apt update
sudo apt install docker.io
sudo systemctl enable --now docker
```

**Linux (Fedora)**:

```bash
sudo dnf install docker
sudo systemctl enable --now docker
```

**macOS**: Download Docker Desktop from [docker.com](https://www.docker.com/products/docker-desktop/)

### Verify the Runtime

```bash
podman info
```

or

```bash
docker info
```

RelayLM auto-detects the available runtime. Podman is preferred when both are present.

---

## Basic Setup

### Default Setup

```bash
relaylm setup --yes
```

This runs in non-interactive mode and:

1. Detects your hardware (RAM, CPU, GPU)
2. Selects models appropriate for your system
3. Pulls the vLLM Docker image
4. Starts a vLLM container with the selected models
5. Starts the prompt router (LiteLLM) in front of vLLM
6. Saves configuration to `~/.config/relaylm/config.yml`

After completion, your router is available at `http://127.0.0.1:4000/v1`
(or vLLM directly at `http://127.0.0.1:8000/v1` with `--router none`).

### Setup Options

```bash
relaylm setup [OPTIONS]
```

| Option | Description |
|--------|-------------|
| `--models TEXT` | Model to serve, as a Hugging Face id (overrides auto-detection). One model per setup |
| `--yes` / `--non-interactive` | Auto-accept all prompts |
| `--runtime TEXT` | Force container runtime: `podman` or `docker` |
| `--port INTEGER` | vLLM port (default: 8000) |
| `--router TEXT` | Prompt router: `litellm` (default) or `none` |
| `--router-port INTEGER` | Prompt router port (default: 4000) |
| `--max-model-len INTEGER` | *Advanced.* Override the auto-computed vLLM context length |
| `--max-num-seqs INTEGER` | *Advanced.* Override the default concurrent-sequence cap (1) |
| `--gpu-memory-util FLOAT` | *Advanced.* Override the auto-computed vLLM memory fraction |

The three "advanced" options are explained in
[Advanced Tuning](#advanced-tuning). Most users should not need them —
defaults are auto-computed from your hardware and the selected model.

#### Override Model Selection

```bash
relaylm setup --models "mistralai/Mistral-7B-Instruct-v0.3"
```

#### Force a Specific Runtime

```bash
relaylm setup --runtime docker
```

#### Custom Port

```bash
relaylm setup --port 8080
```

### Auto-Sizing

When you run `relaylm setup` without `--models`, RelayLM picks a model
that actually fits your hardware:

1. **Measures free VRAM** via `nvidia-smi` (not just total — what's
   currently available, after accounting for the desktop session,
   browsers, etc.).
2. **Looks up the curated model registry** at
   `src/relaylm/models/registry.py`. Each entry has real architectural
   numbers (parameter count, layer count, KV heads, head size, dtype)
   used to estimate runtime memory. Quantized entries also store their
   measured download size.
3. **Picks the largest model** whose weights + activations + KV cache at
   a 16,384-token minimum context fit inside 90% of your free VRAM (a
   small safety margin covers measurement drift). Coding agents need that
   much: OpenCode's own prompt and tools are over 8,192 tokens. Only models
   vLLM can make tool calls with are picked, so Gemma 3 is skipped. A
   bigger model wins over a smaller one; at equal size, full precision
   wins over 4-bit when it fits. The model must also fit in your
   *available* RAM while it loads.
4. **Computes vLLM flags** from the resolved model + your VRAM:
   `--gpu-memory-utilization` scales with how much VRAM is actually
   free; `--max-model-len` is sized so the KV cache fits in the
   remaining budget (capped at 32,768 to avoid over-reservation).

#### Quantized models

On most developer GPUs (6–16 GB) the best fit is a 4-bit AWQ build of
Qwen3. A 4B model in 4 bits needs less memory than a 1.7B model in FP16,
and handles a coding agent's tools much better. vLLM detects the format
from the model itself, so no extra flags are needed. What to expect:

| Free VRAM | Expected pick | Needs (16k context) |
|---|---|---|
| ~4–6.5 GB | Qwen3-0.6B (Llama-3.2-1B if your HF account has access) | 3.6 GB |
| ~6.5–11 GB | Qwen3-4B-AWQ | 5.8 GB |
| ~11–16 GB | Qwen3-8B-AWQ | 9.8 GB |
| ~16 GB+ | Qwen3-14B-AWQ | 14.5 GB |

"Needs" is weights + overhead + KV cache; RelayLM keeps 10% spare, so
free VRAM must be about needs / 0.9. A 16 GB card with a desktop running
usually lands just under the 14B line and gets 8B-AWQ.

Models under 3B parameters often invent tool names instead of calling
tools. When setup picks one, it prints a warning: for agent work, add a
cloud provider and use its model.

If you rerun `relaylm setup` while vLLM is running, RelayLM counts the
memory its own container holds as free. If a bigger model now fits, it
switches to it; otherwise it keeps the running container.

Sample output on an 8 GB card with ~7 GB free:

```text
Detected hardware: HardwareProfile(ram=64.0GB (52.3GB available), cpu=16 cores
  x86_64, nvidia=True, compute_cap=8.6, vram_total=[8.0], vram_free=[7.0])
Selected models: ['Qwen/Qwen3-4B-AWQ']
  weights: 2.7 GB (4.0B params, int4)
GPU budget: 6.64 GB (83% of 8.0 GB total, 7.0 GB free)
Runtime allocation: weights 2.7 GB + overhead 0.9 GB + KV cache up to 3.1 GB
Auto-tuned: --max-model-len 22351 --max-num-seqs 1 --gpu-memory-utilization 0.83
```

If no registered model fits, setup exits with a clean error and points
you at [Provider Configuration](#provider-configuration) so you can use
cloud inference instead.

If you pass `--models <hf-id>` for a model **not** in the registry,
RelayLM falls back to heuristic estimates (parameter count parsed from
the name, FP16 assumed) and prints a warning. Auto-sizing will still
work but may be conservative — `--max-model-len` lets you tune.

### Advanced Tuning

You should not normally need these flags. If auto-sizing failed (rare —
report it) or you have a specific workload in mind, you can override:

| Flag | When to reach for it | Example |
|------|---------------------|---------|
| `--max-model-len` | You want longer context than auto-tuning picked (e.g. for long-document tasks) and you have VRAM headroom | `relaylm setup --max-model-len 32768` |
| `--max-num-seqs` | Multiple agents will hit the router concurrently and you want higher throughput | `relaylm setup --max-num-seqs 4` |
| `--gpu-memory-util` | You've freed up VRAM since the last setup and want vLLM to grab more | `relaylm setup --gpu-memory-util 0.92` |

Changing any of these tuning flags recreates the running container
(RelayLM detects the configuration drift and stops + restarts vLLM with
the new flags).

### Hugging Face Token (optional)

vLLM downloads model weights from the Hugging Face Hub. Anonymous downloads
are rate-limited; setting a token enables faster, rate-limit-free downloads
and access to gated models (e.g. some Llama and Mistral releases).

1. **Create a Hugging Face account** at
   [https://huggingface.co/join](https://huggingface.co/join).
2. **Generate an access token**: open
   [https://huggingface.co/settings/tokens](https://huggingface.co/settings/tokens),
   click "Create new token", choose the **Read** role (sufficient for
   downloads), give it a name (e.g. `relaylm`), and copy the value — it
   starts with `hf_`.
3. **Set the `HF_TOKEN` environment variable** in the shell where you'll
   run `relaylm setup`:

   - **Linux / macOS / WSL2** (bash or zsh):

     ```bash
     export HF_TOKEN=hf_xxx...
     # Persist across shells:
     echo 'export HF_TOKEN=hf_xxx...' >> ~/.bashrc
     ```

   - **Windows PowerShell** (only relevant if you ever run RelayLM
     natively on Windows — currently unsupported, see WSL2 above):

     ```powershell
     $env:HF_TOKEN = "hf_xxx..."
     # Persist (new shells only):
     setx HF_TOKEN "hf_xxx..."
     ```

   On WSL2, set the variable **inside the distro**, not in PowerShell —
   `relaylm setup` runs inside WSL2, and PowerShell env vars do not
   propagate unless `WSLENV` is configured.

4. **Run `relaylm setup`** — the token is forwarded to the vLLM container
   automatically. If you omit `--yes`, you will be prompted interactively
   if the env var is not set.

**Gated models**: for models behind a license agreement (e.g.
`meta-llama/...`), visit the model's page on Hugging Face and accept the
license while signed in. The token alone is not enough.
Before starting vLLM, `relaylm setup` checks that your token can download
the model. Auto-selection skips gated models you can't access and picks the
next one that fits. An explicit `--models` choice stops with the steps to
get access.

**Security**: tokens grant read access to your Hugging Face account; treat
them like passwords. The token is exposed in the container's environment
(visible via `docker inspect`), so use a dedicated read-only token rather
than your account's full-access one. Revoke at
[huggingface.co/settings/tokens](https://huggingface.co/settings/tokens)
if it leaks.

---

## Provider Configuration

RelayLM supports external AI providers as fallback or primary inference sources. You can configure Anthropic and OpenAI.

### Adding a Provider

```bash
relaylm providers add anthropic --key sk-ant-...
```

Or for OpenAI:

```bash
relaylm providers add openai --key sk-...
```

### Interactive Mode

If you omit `--key`, you will be prompted securely:

```bash
relaylm providers add anthropic
Enter anthropic API key:
```

### Custom API Base URL

```bash
relaylm providers add openai --key sk-... --base-url https://custom.example.com/v1
```

### Skip Confirmation

```bash
relaylm providers add anthropic --key sk-ant-... --yes
```

### Choose the Cloud Model

Complex prompts go to `claude-sonnet-5-5` (Anthropic) or `gpt-5.6-sol`
(OpenAI) by default. Pick another with `--model`:

```bash
relaylm providers add anthropic --key sk-ant-... --model claude-opus-5-5
```

Adding a provider updates a running router automatically.

### Listing Providers

```bash
relaylm providers list-cmd
```

Example output:

```text
anthropic: enabled=True, key set
openai: enabled=True, no key
```

### Prompt Routing

`relaylm setup` starts a [LiteLLM](https://docs.litellm.ai/docs/proxy/auto_routing)
proxy in front of vLLM. It scores each prompt with a local heuristic (no
extra model call) and picks a tier:

| Tier | Goes to |
|------|---------|
| Simple, medium | Local vLLM model |
| Complex, reasoning | First cloud provider in `fallback.order` (local if none) |

Prompts that contain a "complex" keyword (such as `refactor`, `migrate`,
`root cause`, `race condition`) always go to the cloud provider. You can
change the list in `config.yml`; see
[Routing Keywords](config.md#routing-keywords).

The router serves these model names:

- `relaylm-auto`: automatic routing (use this in your agent)
- `local`: always the local model
- `anthropic` / `openai`: always that provider

It speaks both the OpenAI API (`/v1/chat/completions`) and the Anthropic API
(`/v1/messages`). To run without a router, use `relaylm setup --router none`;
this removes the router container and agents talk to vLLM directly.

The router needs an API key, because it spends your cloud credits and other
users on the same machine can reach `127.0.0.1`. `relaylm setup` creates the
key once, stores it in your keychain (service `relaylm-router`), and prints
it. Give it to your agent as its API key.

---

## Agent Configuration

RelayLM detects supported coding agents on your machine and records them in its own config so the router can route requests to or from them. It does **not** modify the agents' own config files — you wire each agent at the local router endpoint yourself.

### Autoconfig

```bash
relaylm autoconfig
```

This scans for Claude Code (`~/.claude/settings.json` or `claude` on PATH) and OpenCode (`~/.config/opencode/opencode.json` or `opencode.jsonc`, or `opencode` on PATH), creates a timestamped backup of `~/.config/relaylm/config.yml`, and writes an `agents.<name>` entry for each detected agent. The summary shows what was detected, what was written, and where the backup lives.

If no supported agents are detected, the command lists Claude Code and OpenCode as the currently supported tools and exits without changing anything.

### Pointing your agent at the local router

Step-by-step guides: [OpenCode](setup-opencode.md) and
[Claude Code with Anthropic](setup-claude-code.md).

After autoconfig, point each agent at the router endpoint printed by `relaylm setup` (default `http://127.0.0.1:4000/v1`, or `http://127.0.0.1:8000/v1` with `--router none`). Use model `relaylm-auto` with the router, or the served model id without it:

- **Claude Code** — in `~/.claude/settings.json`, set `env.ANTHROPIC_BASE_URL` to the router URL without `/v1` (default `http://127.0.0.1:4000`), `env.ANTHROPIC_AUTH_TOKEN` to the router API key printed by `relaylm setup`, and `env.ANTHROPIC_MODEL` to `relaylm-auto`.
- **OpenCode** — in `~/.config/opencode/opencode.json`, add an OpenAI-compatible provider (`"npm": "@ai-sdk/openai-compatible"`) with `options.baseURL` set to the router URL and `options.apiKey` set to the router API key, list the served model under its `models`, and set `model` to `<provider>/<model-id>`.

### Dry run

```bash
relaylm autoconfig --dry-run
```

Reports what would change without writing.

### Revert

```bash
relaylm autoconfig revert
```

Restores `~/.config/relaylm/config.yml` from the most recent autoconfig backup.

---

## Configuration Management

### View Configuration

```bash
relaylm config show
```

This prints your current configuration with secrets masked.

### Configuration File Location

```bash
relaylm config path
```

Example output:

```text
/home/you/.config/relaylm/config.yml
```

### Backups

RelayLM automatically creates timestamped backups before modifying the configuration. Backups are stored in:

```text
~/.config/relaylm/backups/config-{timestamp}.yml
```

### Listing Backups

```bash
relaylm config restore --list
```

### Restoring a Backup

```bash
relaylm config restore 20260509T172321
```

---

See the [Configuration Reference](config.md) for a complete description of all configuration file fields.

---

## Troubleshooting

### Container Runtime Not Found

**Error**: `No container runtime found (install Podman or Docker)`

**Solution**: Install Podman or Docker (see [Container Runtime](#container-runtime) above) and ensure it's running.

```bash
# Verify runtime is running
podman info
```

### GPU Not Detected

**Error**: No GPU detected when one is installed.

**NVIDIA**:

```bash
# Verify NVIDIA drivers are installed
nvidia-smi
```

If `nvidia-smi` is not found, install NVIDIA drivers and the CUDA toolkit.

### API Key Errors

**Error**: Authentication errors when using provider fallback.

**Solution**: Verify your API key is stored:

```bash
relaylm providers list-cmd
```

If a provider shows "no key", re-add it:

```bash
relaylm providers add anthropic --key sk-ant-...
```

### Port Already in Use

**Error**: `address already in use` or similar port conflict.

**Solution**: Specify a different port:

```bash
relaylm setup --port 8080
```

### vLLM Container Fails to Start

**Error**: `Failed to start vLLM container` or container exits immediately.

**Possible causes**:

- Insufficient disk space for model download
- Container runtime permission issues
- Port already bound by a previous container

**Solutions**:

- Free up disk space
- Run setup with `--runtime podman` or `--runtime docker` explicitly
- Remove any stranded container holding port 8000:
  `docker ps --filter "publish=8000"` then `docker rm -f <id>`

### Container exits with "No available memory for the cache blocks"

This means vLLM loaded the model but had no room left for the KV cache.
First, make sure you're on the current version (auto-sizing computes
both flags from your hardware now). If it still happens:

- Free up VRAM (close GPU-heavy apps on the host) and re-run.
- Try `relaylm setup --max-model-len 16384` to shrink the KV cache (coding
  agents need at least that much).

### Setup Exits with "No local model fits"

**Error**: `No local model fits your available VRAM (X GB free of Y GB
total).`

**Cause**: Your free VRAM is below the minimum any registered model
needs at a usable context length.

**Solutions**:

- Free up VRAM on the host (close other GPU-using apps) and re-run.
- Configure a cloud provider so requests are proxied to Anthropic or
  OpenAI: `relaylm providers add anthropic --key sk-ant-...`.
- If you know your card can handle a specific model, pass it explicitly:
  `relaylm setup --models someone/Foo-7B` (heuristic sizing applies).
