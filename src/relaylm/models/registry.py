"""Curated catalog of vLLM-compatible models with real architecture
parameters, used to right-size GPU memory at setup time.

Each entry's numbers come from the model's HF `config.json`
(`num_hidden_layers`, `num_key_value_heads`, `head_dim`). Quantized
entries also carry `disk_gb`, the measured size of their safetensors:
AWQ keeps embeddings and the LM head in FP16, so params × 0.5 bytes
underestimates them.
"""

from dataclasses import dataclass

_BYTES_PER_PARAM: dict[str, float] = {
    "fp32": 4.0,
    "fp16": 2.0,
    "bf16": 2.0,
    "int8": 1.0,
    "int4": 0.5,
}

# vLLM's CUDA context + framework overhead (per-process, model-agnostic).
_CUDA_CONTEXT_GB = 0.5
# Empirical activation/scratch overhead during a profile pass.
_ACTIVATION_OVERHEAD_FRACTION = 0.15


@dataclass(frozen=True)
class ModelSpec:
    """Architectural numbers needed to right-size vLLM at startup."""

    name: str
    params_b: float
    num_layers: int
    # Grouped-query attention: KV size depends on KV heads, not hidden size.
    # 8 × 128 matches every Qwen3, Llama 3 and Mistral entry below.
    num_kv_heads: int = 8
    head_dim: int = 128
    dtype: str = "fp16"
    # vLLM keeps the KV cache in FP16 even for int4 weights.
    kv_dtype: str = "fp16"
    quant: str | None = None
    disk_gb: float | None = None

    @property
    def bytes_per_param(self) -> float:
        return _BYTES_PER_PARAM.get(self.dtype, 2.0)

    @property
    def weights_gb(self) -> float:
        if self.disk_gb is not None:
            return self.disk_gb
        return self.params_b * self.bytes_per_param

    @property
    def min_ram_gb(self) -> float:
        # vLLM reads the safetensors into host memory while loading.
        return self.weights_gb * 1.2 + 2

    @property
    def overhead_gb(self) -> float:
        return _CUDA_CONTEXT_GB + _ACTIVATION_OVERHEAD_FRACTION * self.weights_gb

    @property
    def kv_bytes_per_token(self) -> int:
        kv_bytes = _BYTES_PER_PARAM.get(self.kv_dtype, 2.0)
        return int(2 * self.num_kv_heads * self.head_dim * self.num_layers * kv_bytes)

    def min_runtime_gb(self, context_tokens: int = 2048) -> float:
        kv_gb = (self.kv_bytes_per_token * context_tokens) / 1024**3  # GiB, as VRAM
        return self.weights_gb + self.overhead_gb + kv_gb


# Curated registry. Numbers verified against published HF config.json
# files. Selection sorts by params_b, then precision, descending.
REGISTRY: tuple[ModelSpec, ...] = (
    ModelSpec(name="Qwen/Qwen3-0.6B", params_b=0.6, num_layers=28),
    ModelSpec(name="Qwen/Qwen3-1.7B", params_b=1.7, num_layers=28),
    ModelSpec(name="Qwen/Qwen3-4B", params_b=4.0, num_layers=36),
    ModelSpec(name="Qwen/Qwen3-8B", params_b=8.2, num_layers=36),
    ModelSpec(name="Qwen/Qwen3-14B", params_b=14.8, num_layers=40),
    ModelSpec(
        name="Qwen/Qwen3-4B-AWQ",
        params_b=4.0,
        num_layers=36,
        dtype="int4",
        quant="awq",
        disk_gb=2.67,
    ),
    ModelSpec(
        name="Qwen/Qwen3-8B-AWQ",
        params_b=8.2,
        num_layers=36,
        dtype="int4",
        quant="awq",
        disk_gb=6.10,
    ),
    ModelSpec(
        name="Qwen/Qwen3-14B-AWQ",
        params_b=14.8,
        num_layers=40,
        dtype="int4",
        quant="awq",
        disk_gb=9.98,
    ),
    ModelSpec(name="mistralai/Mistral-7B-Instruct-v0.3", params_b=7.25, num_layers=32),
    ModelSpec(
        name="meta-llama/Llama-3.2-1B-Instruct",
        params_b=1.24,
        num_layers=16,
        head_dim=64,
    ),
    ModelSpec(name="meta-llama/Llama-3.2-3B-Instruct", params_b=3.21, num_layers=28),
    ModelSpec(
        name="google/gemma-3-1b-it",
        params_b=1.0,
        num_layers=26,
        num_kv_heads=1,
        head_dim=256,
    ),
    ModelSpec(
        name="google/gemma-3-4b-it",
        params_b=4.3,
        num_layers=34,
        num_kv_heads=4,
        head_dim=256,
    ),
)

# vLLM tool-call parser per model family. Gemma 3 has none in vLLM, so it
# can't serve coding agents.
_TOOL_PARSERS = (
    ("Qwen/Qwen3", "hermes"),
    ("meta-llama/Llama-3", "llama3_json"),
    ("mistralai/", "mistral"),
)


def tool_parser(name: str) -> str | None:
    for prefix, parser in _TOOL_PARSERS:
        if name.startswith(prefix):
            return parser
    return None


def find(name: str) -> ModelSpec | None:
    """Return the registry entry whose `name` matches exactly."""
    for spec in REGISTRY:
        if spec.name == name:
            return spec
    return None


def heuristic_spec(name: str) -> ModelSpec:
    """Best-effort `ModelSpec` for a model not in the registry.

    Used when the user passes `--models <hf-id>` for an unknown model.
    Conservative defaults (assumes FP16, 8 KV heads × 128, layer count
    scaled by size);
    `params_b` is estimated from a number embedded in the model name
    (e.g. "...-7B-..." → 7.0). Defaults to 1.0 if no hint is found.
    """
    params_b = _params_from_name(name)
    if params_b < 2:
        layers = 24
    elif params_b < 5:
        layers = 28
    elif params_b < 10:
        layers = 32
    else:
        layers = 40
    return ModelSpec(name=name, params_b=params_b, num_layers=layers)


def _params_from_name(name: str) -> float:
    # Find a substring like "7B", "0.6B", "13B" — common across HF ids.
    import re

    m = re.search(r"(\d+(?:\.\d+)?)\s*[Bb]\b", name)
    if m:
        return float(m.group(1))
    return 1.0
