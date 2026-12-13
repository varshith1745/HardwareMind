import pytest

from agent.tool_router import TOOL_DEFS, ToolRouter, ollama_tool_schemas
from hardware.service import HardwareService
from tests.fixtures import *


@pytest.fixture
def router():
    ex = FakeExecutor({"lscpu": ok("lscpu", LSCPU_INTEL), "lsblk": ok("lsblk", LSBLK_JSON), "lspci": ok("lspci", LSPCI_INTEL_NVIDIA), "uname": ok("uname", "6.8.0\n")},
                      {"/proc/meminfo": MEMINFO, "/etc/os-release": OS_RELEASE, "/proc/uptime": "10 1\n"})
    return ToolRouter(HardwareService(ex, ttl_s=60))


def test_six_tools_defined_with_schemas():
    assert [t.name for t in TOOL_DEFS] == ["get_cpu_info", "get_memory_info", "get_storage_info", "get_gpu_info", "get_system_info", "get_all_hardware_info"]
    for s in ollama_tool_schemas():
        assert s["type"] == "function" and s["function"]["description"] and s["function"]["parameters"]["type"] == "object"


def test_each_tool_returns_structured_result(router):
    for t in TOOL_DEFS:
        r = router.execute(t.name)
        assert r.tool == t.name and r.status in ("success", "partial") and isinstance(r.data, dict)


def test_memory_values_come_from_inspection(router):
    assert router.execute("get_memory_info").data["total_gib"] == 15.62


@pytest.mark.parametrize("name", ["rm -rf /", "get_cpu_info; ls", "run_shell", "", None, 42, "GET_CPU_INFO", ["get_cpu_info"]])
def test_invalid_tool_names_rejected(router, name):
    r = router.execute(name)
    assert r.status == "error" and "Invalid tool request" in r.error


@pytest.mark.parametrize("args", [{"command": "ls"}, {"path": "/etc/shadow"}, {"refresh": "yes"}, "ls -la", ["x"], {"refresh": True, "x": 1}])
def test_invalid_arguments_rejected(router, args):
    assert router.execute("get_cpu_info", args).status == "error"


def test_valid_args_none_and_refresh(router):
    assert router.execute("get_cpu_info", None).status == "success"
    assert router.execute("get_cpu_info", {"refresh": True}).cached is False


def test_cache_ttl_and_refresh():
    t = [0.0]
    ex = FakeExecutor(files={"/proc/meminfo": MEMINFO})
    svc = HardwareService(ex, ttl_s=30, clock=lambda: t[0])
    assert svc.get("memory").cached is False
    t[0] = 10
    assert svc.get("memory").cached is True
    assert svc.get("memory", refresh=True).cached is False
    t[0] = 100
    assert svc.get("memory").cached is False


def test_virtualization_warning_attached():
    ex = FakeExecutor({"lscpu": ok("lscpu", LSCPU_WSL)}, {"/proc/version": "Linux version 5.15-microsoft-standard-WSL2", "/proc/meminfo": MEMINFO})
    r = ToolRouter(HardwareService(ex)).execute("get_memory_info")
    assert r.environment_warning and "wsl2" in r.environment_warning


def test_inspector_exception_becomes_error_result(monkeypatch):
    import hardware.service as s
    monkeypatch.setitem(s.INSPECTORS, "cpu", lambda ex: 1 / 0)
    r = ToolRouter(HardwareService(FakeExecutor())).execute("get_cpu_info")
    assert r.status == "error" and "ZeroDivisionError" in r.error
