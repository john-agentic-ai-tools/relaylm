from collections.abc import Callable
from unittest.mock import MagicMock, patch

from click.testing import Result
from typer.testing import CliRunner

from relaylm.cli.app import app
from relaylm.config.loader import load_config, save_config
from relaylm.container.vllm import ManagedContainer, ResolvedVLLMArgs
from relaylm.hardware.detector import HardwareProfile

runner = CliRunner()
HW = HardwareProfile(
    ram_gb=32.0,
    cpu_cores=8,
    has_nvidia_gpu=True,
    gpu_vram_gb=[24.0],
    gpu_vram_free_gb=[22.0],
)


def _manager(existing: list[ManagedContainer] | None = None) -> MagicMock:
    m = MagicMock()
    m.find_existing.return_value = existing or []
    m.reconcile.return_value = (
        "cid",
        False,
        ResolvedVLLMArgs([], 0.9, 4096, 1, 16.4, 3.0, 2.0),
    )
    m.wait_until_ready.return_value = True
    m.endpoint_url = "http://127.0.0.1:9000/v1"
    return m


def _run(
    args: list[str],
    manager: MagicMock,
    hw: HardwareProfile = HW,
    access: str | Callable[[str, str | None], str] = "ok",
) -> tuple[Result, MagicMock]:
    check = access if callable(access) else (lambda *_: access)
    with (
        patch("relaylm.models.access.check_access", side_effect=check),
        patch("relaylm.hardware.detector.detect", return_value=hw),
        patch("relaylm.container.runtime.detect_runtime", return_value="docker"),
        patch("relaylm.container.vllm.VLLMManager", return_value=manager) as cls,
        patch(
            "relaylm.agents.detector.run_autoconfig",
            return_value=MagicMock(summary="agents"),
        ),
    ):
        result = runner.invoke(app, ["setup", "--yes", *args])
    return result, cls


def test_setup_uses_port_and_saves_it() -> None:
    manager = _manager()
    result, ctor = _run(["--port", "9000"], manager)
    assert result.exit_code == 0, result.output
    assert ctor.call_args.kwargs["port"] == 9000
    assert load_config()["router"]["port"] == 9000


def test_setup_rejects_multiple_models() -> None:
    result, _ = _run(["--models", "Qwen/Qwen3-0.6B,Qwen/Qwen3-14B"], _manager())
    assert result.exit_code == 2


def test_setup_exits_cleanly_without_runtime() -> None:
    with (
        patch("relaylm.hardware.detector.detect", return_value=HW),
        patch("relaylm.container.runtime.detect_runtime", return_value=None),
    ):
        result = runner.invoke(app, ["setup"])
    assert result.exit_code == 1
    assert "Install Podman" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_rerun_with_running_container_keeps_saved_model() -> None:
    # Our container holds the VRAM: only 2 GB free, nothing would "fit".
    save_config({"models": [{"name": "Qwen/Qwen3-8B"}]})
    busy = HardwareProfile(
        ram_gb=32.0,
        cpu_cores=8,
        has_nvidia_gpu=True,
        gpu_vram_gb=[24.0],
        gpu_vram_free_gb=[2.0],
    )
    manager = _manager([ManagedContainer("cid", "running", "sig")])
    manager.reconcile.return_value = ("cid", True, None)
    result, _ = _run([], manager, hw=busy)
    assert result.exit_code == 0, result.output
    specs = manager.reconcile.call_args.kwargs["specs"]
    assert [s.name for s in specs] == ["Qwen/Qwen3-8B"]


def test_gated_model_fails_fast_with_steps() -> None:
    manager = _manager()
    result, _ = _run(
        ["--models", "meta-llama/Llama-3.2-1B-Instruct"], manager, access="gated"
    )
    assert result.exit_code == 1
    assert "huggingface.co/meta-llama/Llama-3.2-1B-Instruct" in result.output
    manager.reconcile.assert_not_called()


def test_missing_model_fails_fast() -> None:
    manager = _manager()
    result, _ = _run(["--models", "nobody/NoSuchModel"], manager, access="missing")
    assert result.exit_code == 2
    manager.reconcile.assert_not_called()


def test_auto_selection_skips_gated_models() -> None:
    from relaylm.models.selector import select_model

    best = select_model(HW)
    assert best is not None
    manager = _manager()
    result, _ = _run(
        [],
        manager,
        access=lambda name, _tok: "gated" if name == best.name else "ok",
    )
    assert result.exit_code == 0, result.output
    chosen = manager.reconcile.call_args.kwargs["specs"][0].name
    assert chosen != best.name
    assert f"Skipping {best.name}" in result.output


def test_setup_explains_why_container_exited() -> None:
    manager = _manager()
    manager.wait_until_ready.return_value = False
    with (
        patch("relaylm.container.runtime.container_status", return_value="exited"),
        patch(
            "relaylm.container.runtime.container_logs",
            return_value="OSError: You are trying to access a gated repo.\n",
        ),
    ):
        result, _ = _run(["--models", "Qwen/Qwen3-0.6B"], manager)
    assert result.exit_code == 1
    assert "gated model" in result.output
