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
    m.held_gpu_util.return_value = None
    m.reconcile.return_value = (
        "cid",
        False,
        ResolvedVLLMArgs([], 0.9, 4096, 1, 16.4, 3.0, 2.0),
    )
    m.wait_until_ready.return_value = True
    m.endpoint_url = "http://127.0.0.1:9000/v1"
    return m


def _router() -> MagicMock:
    r = MagicMock()
    r.reconcile.return_value = ("rid", False)
    r.wait_until_ready.return_value = True
    r.endpoint_url = "http://127.0.0.1:4000/v1"
    return r


def _run(
    args: list[str],
    manager: MagicMock,
    hw: HardwareProfile = HW,
    access: str | Callable[[str, str | None], str] = "ok",
    router: MagicMock | None = None,
    connect: MagicMock | None = None,
) -> tuple[Result, MagicMock]:
    check = access if callable(access) else (lambda *_: access)
    router = router or _router()
    with (
        patch("relaylm.router.litellm.LiteLLMManager", return_value=router),
        patch("relaylm.container.runtime.ensure_network"),
        patch("relaylm.container.runtime.connect_network", connect or MagicMock()),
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
    saved = load_config()["router"]
    assert saved["vllm_port"] == 9000
    assert saved["type"] == "litellm"
    assert saved["port"] == 4000


def test_setup_starts_router_by_default() -> None:
    router = _router()
    connect = MagicMock()
    result, _ = _run([], _manager(), router=router, connect=connect)
    assert result.exit_code == 0, result.output
    # The router reaches vLLM only through this network alias.
    connect.assert_called_once_with("docker", "relaylm", "cid", "relaylm-vllm")
    router.reconcile.assert_called_once()
    assert "relaylm-auto" in result.output
    assert "API key for the router: sk-" in result.output
    assert "Router ready at http://127.0.0.1:4000/v1" in result.output


def test_setup_router_none_removes_router_and_uses_vllm() -> None:
    router = _router()
    result, _ = _run(["--router", "none", "--port", "9000"], _manager(), router=router)
    assert result.exit_code == 0, result.output
    router.reconcile.assert_not_called()
    router.remove.assert_called_once()
    assert load_config()["router"]["port"] == 9000
    assert "Router ready at http://127.0.0.1:9000/v1" in result.output


def test_setup_rejects_unknown_router() -> None:
    manager = _manager()
    result, _ = _run(["--router", "bogus"], manager)
    assert result.exit_code == 2
    manager.reconcile.assert_not_called()


def test_setup_fails_when_router_does_not_start() -> None:
    router = _router()
    router.reconcile.side_effect = RuntimeError("pull failed")
    result, _ = _run([], _manager(), router=router)
    assert result.exit_code == 1
    assert "pull failed" in result.output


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


def _busy_8gb(free: float) -> HardwareProfile:
    return HardwareProfile(
        ram_gb=64.0,
        cpu_cores=8,
        has_nvidia_gpu=True,
        gpu_vram_gb=[8.0],
        gpu_vram_free_gb=[free],
        gpu_compute_cap=8.6,
    )


def test_rerun_with_running_small_model_switches_to_bigger() -> None:
    # 0.6B container holds 0.6 of 8 GB; with that counted, 4B-AWQ fits.
    save_config({"models": [{"name": "Qwen/Qwen3-0.6B"}]})
    manager = _manager([ManagedContainer("cid", "running", "sig")])
    manager.held_gpu_util.return_value = 0.6
    result, _ = _run([], manager, hw=_busy_8gb(2.2))
    assert result.exit_code == 0, result.output
    assert manager.reconcile.call_args.kwargs["specs"][0].name == "Qwen/Qwen3-4B-AWQ"
    assert "switching from Qwen/Qwen3-0.6B to Qwen/Qwen3-4B-AWQ" in result.output


def test_rerun_with_unchanged_pick_reuses_container() -> None:
    save_config({"models": [{"name": "Qwen/Qwen3-4B-AWQ"}]})
    manager = _manager([ManagedContainer("cid", "running", "sig")])
    manager.held_gpu_util.return_value = 0.82
    manager.reconcile.return_value = ("cid", True, None)
    result, _ = _run([], manager, hw=_busy_8gb(0.8))
    assert result.exit_code == 0, result.output
    assert manager.reconcile.call_args.kwargs["specs"][0].name == "Qwen/Qwen3-4B-AWQ"
    assert "keeping the configured model" in result.output
    assert "Reusing existing vLLM container" in result.output


def test_small_model_prints_agent_warning() -> None:
    result, _ = _run(["--models", "Qwen/Qwen3-0.6B"], _manager())
    assert result.exit_code == 0, result.output
    assert "under 3B parameters" in result.output


def test_no_nvidia_gpu_exits_with_cloud_hint() -> None:
    manager = _manager()
    result, _ = _run([], manager, hw=HardwareProfile(ram_gb=16.0, cpu_cores=8))
    assert result.exit_code == 1
    assert "needs an NVIDIA GPU" in result.output
    assert "relaylm providers add" in result.output
    manager.reconcile.assert_not_called()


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


def test_providers_add_recreates_router_so_new_key_applies() -> None:
    save_config(
        {
            "container_runtime": "podman",
            "models": [{"name": "Qwen/Qwen3-8B"}],
            "router": {"type": "litellm", "port": 4100, "vllm_port": 8000},
        }
    )
    router = _router()
    router.reconcile.return_value = ("rid", True)
    with patch("relaylm.router.litellm.LiteLLMManager", return_value=router) as cls:
        result = runner.invoke(
            app, ["providers", "add", "anthropic", "--key", "sk-new", "--yes"]
        )
    assert result.exit_code == 0, result.output
    assert cls.call_args.args == ("podman",)
    assert cls.call_args.kwargs == {"port": 4100}
    router.remove.assert_called_once()
    litellm_config, env = router.reconcile.call_args.args
    assert env["ANTHROPIC_API_KEY"] == "sk-new"
    tiers = litellm_config["model_list"][-1]["litellm_params"][
        "complexity_router_config"
    ]["tiers"]
    assert tiers["COMPLEX"] == "anthropic"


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
