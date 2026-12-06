import pytest

from relaylm.hardware.detector import HardwareProfile
from relaylm.models.registry import REGISTRY, ModelSpec, find
from relaylm.models.selector import (
    resolve_specs,
    select_model,
    validate_models,
)


def _hardware(
    *,
    free_vram: float,
    total_vram: float,
    ram: float = 32.0,
    ram_available: float | None = None,
    compute_cap: float | None = 8.6,
) -> HardwareProfile:
    return HardwareProfile(
        ram_gb=ram,
        cpu_cores=8,
        has_nvidia_gpu=True,
        gpu_vram_gb=[total_vram],
        gpu_vram_free_gb=[free_vram],
        ram_available_gb=ram_available,
        gpu_compute_cap=compute_cap,
    )


def _ungated(spec: ModelSpec) -> bool:
    # Most users have no Llama license on their HF account.
    return not spec.name.startswith("meta-llama/")


class TestSelectModel:
    def test_picks_largest_fitting_model_on_24gb_card(self) -> None:
        hp = _hardware(free_vram=22.0, total_vram=24.0, ram=64.0)
        chosen = select_model(hp)
        assert chosen is not None
        # Should pick something in the 7-14B range, not a 0.6B.
        assert chosen.params_b >= 4.0

    def test_picks_small_model_on_8gb_card_with_6gb_free(self) -> None:
        hp = _hardware(free_vram=6.7, total_vram=8.0)
        chosen = select_model(hp)
        assert chosen is not None
        # 14B and 7B don't fit in 6.7 * 0.9 = 6 GB budget.
        assert chosen.params_b < 5.0

    def test_skips_unavailable_models(self) -> None:
        hp = _hardware(free_vram=22.0, total_vram=24.0, ram=64.0)
        best = select_model(hp)
        assert best is not None
        fallback = select_model(hp, is_available=lambda s: s.name != best.name)
        assert fallback is not None
        assert fallback.name != best.name
        assert fallback.params_b <= best.params_b

    def test_skips_models_without_tool_calling(self) -> None:
        # 8 GB card shared with another app: gemma-3-1b fits but can't call tools.
        hp = _hardware(free_vram=4.1, total_vram=8.0, ram=32.0)
        gemma = find("google/gemma-3-1b-it")
        assert gemma is not None and gemma.min_runtime_gb(16384) < 4.1 * 0.9
        chosen = select_model(hp)
        assert chosen is not None and chosen.name == "Qwen/Qwen3-0.6B"

    def test_returns_none_when_no_gpu(self) -> None:
        hp = HardwareProfile(ram_gb=16.0, cpu_cores=8)
        assert select_model(hp) is None

    def test_returns_none_when_vram_too_tight(self) -> None:
        hp = _hardware(free_vram=1.0, total_vram=2.0, ram=8.0)
        # Even Qwen3-0.6B needs ~2 GB runtime; 1.0 * 0.9 = 0.9 budget.
        assert select_model(hp) is None

    def test_skips_models_violating_ram_minimum(self) -> None:
        # Plenty of VRAM but tiny RAM → only small-RAM models qualify.
        hp = _hardware(free_vram=24.0, total_vram=24.0, ram=4.0)
        chosen = select_model(hp)
        assert chosen is not None
        assert chosen.min_ram_gb <= 4.0

    # The VRAM -> model table in docs/guide.md ("Auto-Sizing").
    @pytest.mark.parametrize(
        ("free", "expected"),
        [
            (5.0, "Qwen/Qwen3-0.6B"),
            (6.6, "Qwen/Qwen3-4B-AWQ"),
            (7.0, "Qwen/Qwen3-4B-AWQ"),  # RTX 3060 Ti 8 GB dev box
            (11.0, "Qwen/Qwen3-8B-AWQ"),
            (15.5, "Qwen/Qwen3-8B-AWQ"),  # 16 GB card: 14B-AWQ is just over
            (16.2, "Qwen/Qwen3-14B-AWQ"),
            (22.0, "Qwen/Qwen3-14B-AWQ"),
        ],
    )
    def test_vram_table(self, free: float, expected: str) -> None:
        hp = _hardware(free_vram=free, total_vram=24.0, ram=64.0)
        chosen = select_model(hp, is_available=_ungated)
        assert chosen is not None and chosen.name == expected

    def test_docs_table_needs_column(self) -> None:
        needs = {
            "Qwen/Qwen3-0.6B": 3.6,
            "Qwen/Qwen3-4B-AWQ": 5.8,
            "Qwen/Qwen3-8B-AWQ": 9.8,
            "Qwen/Qwen3-14B-AWQ": 14.5,
        }
        for name, gb in needs.items():
            spec = find(name)
            assert spec is not None
            assert round(spec.min_runtime_gb(16384), 1) == gb, name

    def test_pre_ampere_gpu_gets_no_awq(self) -> None:
        hp = _hardware(free_vram=11.0, total_vram=12.0, ram=64.0, compute_cap=7.5)
        chosen = select_model(hp, is_available=_ungated)
        assert chosen is not None and chosen.quant is None

    def test_unknown_compute_cap_allows_awq(self) -> None:
        hp = _hardware(free_vram=7.0, total_vram=8.0, compute_cap=None)
        chosen = select_model(hp, is_available=_ungated)
        assert chosen is not None and chosen.name == "Qwen/Qwen3-4B-AWQ"

    def test_equal_params_prefers_fp16_when_it_fits(self) -> None:
        hp = _hardware(free_vram=40.0, total_vram=48.0, ram=128.0)
        chosen = select_model(hp, is_available=lambda s: s.params_b <= 4.0)
        assert chosen is not None and chosen.name == "Qwen/Qwen3-4B"

    def test_low_available_ram_excludes_model_that_fits_vram(self) -> None:
        # 8B-AWQ fits 11 GB of VRAM but needs ~9.3 GB of free RAM to load.
        hp = _hardware(free_vram=11.0, total_vram=12.0, ram=64.0, ram_available=8.0)
        chosen = select_model(hp, is_available=_ungated)
        assert chosen is not None and chosen.name == "Qwen/Qwen3-4B-AWQ"


class TestResolveSpecs:
    def test_resolves_known_name_from_registry(self) -> None:
        out = resolve_specs(["Qwen/Qwen3-0.6B"])
        assert len(out) == 1
        # Same identity as the registry entry.
        assert out[0] in REGISTRY

    def test_falls_back_to_heuristic_for_unknown_name(self) -> None:
        out = resolve_specs(["someone/UnknownModel-7B"])
        assert len(out) == 1
        spec = out[0]
        assert isinstance(spec, ModelSpec)
        assert spec.params_b == 7.0  # parsed from "7B"

    def test_skips_empty_entries(self) -> None:
        out = resolve_specs(["", "  ", "Qwen/Qwen3-0.6B"])
        assert len(out) == 1
        assert out[0].name == "Qwen/Qwen3-0.6B"


class TestValidateModels:
    def test_valid_models_pass(self) -> None:
        assert validate_models(["Qwen/Qwen3-0.6B", "mistralai/Mistral-7B"]) == []

    def test_invalid_models_are_reported(self) -> None:
        invalid = validate_models(["not-a-model", "also-bad", "", "Qwen/Qwen3-0.6B"])
        assert "not-a-model" in invalid
        assert "also-bad" in invalid
        assert "" in invalid
        assert "Qwen/Qwen3-0.6B" not in invalid

    def test_empty_model_list(self) -> None:
        assert validate_models([]) == []
