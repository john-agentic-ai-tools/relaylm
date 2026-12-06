"""Memory-aware model selection.

Picks the largest registry entry that fits in the detected free VRAM at
a usable minimum context, leaving a safety margin for measurement drift.
"""

from collections.abc import Callable
from typing import Any

from relaylm.hardware.detector import HardwareProfile
from relaylm.models.registry import (
    REGISTRY,
    ModelSpec,
    find,
    heuristic_spec,
    tool_parser,
)

# Cover for short-term VRAM fluctuations between measurement and launch.
SAFETY_MARGIN = 0.90
# Coding agents need this much: OpenCode's prompt and tools alone exceed 8k.
MIN_CONTEXT_TOKENS = 16384
# awq_marlin needs Ampere (sm80) or newer; older GPUs get a slow fallback.
MIN_AWQ_COMPUTE_CAP = 8.0


def select_model(
    hardware: HardwareProfile,
    *,
    min_context: int = MIN_CONTEXT_TOKENS,
    safety_margin: float = SAFETY_MARGIN,
    is_available: Callable[[ModelSpec], bool] = lambda _spec: True,
) -> ModelSpec | None:
    """Return the largest available registry model that fits, or None.

    Only models vLLM can make tool calls with qualify: agents need them.

    `is_available` is only asked about models that fit, so the (network)
    access check runs for as few models as possible.
    """
    free_vram_gb = hardware.primary_gpu_vram_free_gb
    if free_vram_gb <= 0:
        return None

    budget_gb = free_vram_gb * safety_margin
    cap = hardware.gpu_compute_cap
    no_awq = cap is not None and cap < MIN_AWQ_COMPUTE_CAP
    # Bigger model first; at equal size, higher precision first.
    candidates = sorted(
        REGISTRY, key=lambda s: (s.params_b, s.bytes_per_param), reverse=True
    )
    for spec in candidates:
        if (
            spec.min_ram_gb > hardware.ram_available_gb
            or tool_parser(spec.name) is None
        ):
            continue
        if no_awq and spec.quant == "awq":
            continue
        if spec.min_runtime_gb(min_context) <= budget_gb and is_available(spec):
            return spec
    return None


def resolve_specs(model_ids: list[str]) -> list[ModelSpec]:
    """Resolve user-supplied HF ids to ModelSpec, falling back to heuristic."""
    out: list[ModelSpec] = []
    for raw in model_ids:
        name = raw.strip()
        if not name:
            continue
        match = find(name)
        out.append(match if match is not None else heuristic_spec(name))
    return out


def spec_to_config_entry(spec: ModelSpec) -> dict[str, Any]:
    """Render a ModelSpec for storage in `~/.config/relaylm/config.yml`."""
    return {
        "name": spec.name,
        "source": "huggingface",
        "gpu_index": None,
        "args": {},
    }


def validate_models(model_ids: list[str]) -> list[str]:
    invalid: list[str] = []
    for model_id in model_ids:
        model_id = model_id.strip()
        if not model_id or "/" not in model_id:
            invalid.append(model_id)
    return invalid
