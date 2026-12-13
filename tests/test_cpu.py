from hardware import cpu
from tests.fixtures import *


def test_intel_parsing():
    ex = FakeExecutor({"lscpu": ok("lscpu", LSCPU_INTEL)}, {"/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq": "1200000\n"})
    r = cpu.inspect(ex)
    assert r.status == "success"
    assert (r.vendor, r.architecture) == ("Intel", "x86_64")
    assert r.model == "12th Gen Intel(R) Core(TM) i7-12700H"
    assert (r.physical_cores, r.logical_cores) == (10, 16)
    assert r.current_mhz == 1200.0 and r.max_mhz == 4700.0
    assert r.virtualization_support is True and r.virtualization_type == "Intel VT-x"
    assert "avx2" in r.notable_flags


def test_arm_without_flags_for_virt_and_missing_values_are_none():
    r = cpu.inspect(FakeExecutor({"lscpu": ok("lscpu", LSCPU_ARM)}))
    assert r.model == "Cortex-A72" and r.physical_cores == 4
    assert r.max_mhz is None and r.current_mhz is None      # not fabricated
    assert r.virtualization_support is False                  # flags present, no vmx/svm


def test_fallback_to_proc_cpuinfo_when_lscpu_missing():
    cpuinfo = "processor\t: 0\nvendor_id\t: AuthenticAMD\nmodel name\t: AMD Ryzen 5 5600X\nflags\t\t: fpu svm avx2\ncpu MHz\t\t: 3700.0\n\nprocessor\t: 1\n"
    r = cpu.inspect(FakeExecutor(files={"/proc/cpuinfo": cpuinfo}))
    assert r.vendor == "AMD" and r.logical_cores == 2 and r.virtualization_type == "AMD-V"
    assert r.physical_cores is None and any("lscpu unavailable" in n for n in r.notes)


def test_no_sources_is_unavailable():
    assert cpu.inspect(FakeExecutor()).status == "unavailable"


def test_hypervisor_noted():
    r = cpu.inspect(FakeExecutor({"lscpu": ok("lscpu", LSCPU_WSL)}))
    assert any("hypervisor" in n.lower() for n in r.notes)
