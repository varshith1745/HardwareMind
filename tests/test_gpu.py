from hardware import gpu
from tests.fixtures import *


def test_integrated_and_dedicated_detected():
    ex = FakeExecutor({"lspci": ok("lspci", LSPCI_INTEL_NVIDIA)}, links={"/sys/bus/pci/devices/0000:01:00.0/driver": "nvidia"})
    r = gpu.inspect(ex)
    assert len(r.devices) == 2
    igpu, dgpu = r.devices
    assert (igpu.vendor, igpu.kind) == ("Intel", "integrated")
    assert (dgpu.vendor, dgpu.kind, dgpu.driver) == ("NVIDIA", "dedicated", "nvidia")
    assert "RTX 3050" in dgpu.model and "(rev" not in dgpu.model
    assert dgpu.vram_mb is None  # never fabricated


def test_vram_only_when_reported():
    ex = FakeExecutor({"lspci": ok("lspci", "05:00.0 VGA compatible controller [0300]: AMD/ATI Cezanne [Radeon Vega] [1002:1638]\n")},
                      {"/sys/bus/pci/devices/0000:05:00.0/mem_info_vram_total": str(512 * 1024 * 1024)})
    d = gpu.inspect(ex).devices[0]
    assert d.vram_mb == 512 and d.kind == "unknown"  # AMD type is not guessed


def test_no_gpu_is_not_fabricated():
    r = gpu.inspect(FakeExecutor({"lspci": ok("lspci", LSPCI_NO_GPU)}))
    assert r.devices == [] and r.status == "success"


def test_lspci_missing_uses_sysfs():
    ex = FakeExecutor(dirs={"/sys/bus/pci/devices": ["0000:00:02.0"]},
                      files={"/sys/bus/pci/devices/0000:00:02.0/class": "0x030000\n", "/sys/bus/pci/devices/0000:00:02.0/vendor": "0x8086\n",
                             "/sys/bus/pci/devices/0000:00:02.0/device": "0x46a6\n"})
    r = gpu.inspect(ex)
    assert r.devices[0].vendor == "Intel" and "46a6" in r.devices[0].model


def test_lspci_missing_and_nothing_found_is_unavailable():
    assert gpu.inspect(FakeExecutor()).status == "unavailable"
