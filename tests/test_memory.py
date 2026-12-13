from hardware import memory
from security.command_executor import CommandStatus
from tests.fixtures import *


def test_meminfo_values():
    r = memory.inspect(FakeExecutor(files={"/proc/meminfo": MEMINFO}))
    assert r.total_gib == 15.62 and r.available_gib == 7.81 and r.used_gib == 7.81
    assert r.usage_percent == 50.0 and r.swap_total_gib == 2.0 and r.swap_used_gib == 0.0
    assert r.status == "success"


def test_free_fallback():
    r = memory.inspect(FakeExecutor({"free": ok("free", FREE_B)}))
    assert r.total_gib == 15.62 and "free" in r.sources


def test_dmidecode_modules_and_no_serials():
    ex = FakeExecutor({"dmidecode": ok("dmidecode", DMIDECODE_MEM)}, {"/proc/meminfo": MEMINFO})
    r = memory.inspect(ex)
    assert r.modules_status == "success"
    assert (r.total_slots, r.populated_slots, r.max_supported_gib) == (4, 2, 64.0)
    assert r.modules[0].type == "DDR4" and r.modules[0].speed_mts == 3200 and r.modules[0].manufacturer == "Samsung"
    assert "SECRET" not in r.model_dump_json()


def test_dmidecode_permission_denied_keeps_core_data_and_leaves_unknowns_none():
    ex = FakeExecutor({"dmidecode": fail("dmidecode", CommandStatus.PERMISSION_DENIED)}, {"/proc/meminfo": MEMINFO})
    r = memory.inspect(ex)
    assert r.modules_status == "permission_denied" and r.total_gib == 15.62
    assert r.total_slots is None and r.max_supported_gib is None
    assert any("root" in n for n in r.notes)


def test_no_data_unavailable():
    assert memory.inspect(FakeExecutor()).status == "unavailable"
