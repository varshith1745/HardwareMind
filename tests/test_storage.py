from hardware import storage
from models.hardware_schema import StorageInfo
from tests.fixtures import *


def usage(path):
    return (1000 * 10**9, 400 * 10**9, 600 * 10**9)


def inspect_default():
    return storage.inspect(FakeExecutor({("lsblk"): ok("lsblk", LSBLK_JSON)}), usage_fn=usage)


def test_filters_non_physical_and_parses():
    r = inspect_default()
    assert [d.name for d in r.devices] == ["nvme0n1", "sda", "sdb", "sdc"]
    assert r.devices[0].size_gb == 1000.2


def test_nvme_vs_sata_distinguished():
    d = {x.name: x for x in inspect_default().devices}
    assert (d["nvme0n1"].interface, d["nvme0n1"].device_type, d["nvme0n1"].interface_confirmed) == ("nvme", "ssd", True)
    assert (d["sda"].interface, d["sda"].device_type) == ("sata", "ssd")
    assert (d["sdb"].interface, d["sdb"].device_type) == ("sata", "hdd")


def test_unknown_interface_not_guessed():
    d = {x.name: x for x in inspect_default().devices}
    assert d["sdc"].interface == "unknown" and d["sdc"].interface_confirmed is False
    assert any("could not be confirmed" in n for n in d["sdc"].notes)


def test_partition_usage():
    root = next(p for p in inspect_default().devices[0].partitions if p.mount_point == "/")
    assert root.free_gb == 600.0 and root.used_percent == 40.0 and root.filesystem == "ext4"


def test_virtual_disk_not_called_ssd():
    js = '{"blockdevices":[{"name":"vda","model":null,"size":10000000000,"type":"disk","rota":false,"tran":null,"ro":false,"rm":false}]}'
    d = storage.parse_lsblk_json(js, usage)[0]
    assert d.device_type == "virtual" and d.interface == "virtio"


def test_bad_json_and_missing_lsblk_degrade():
    r = storage.inspect(FakeExecutor({"lsblk": ok("lsblk", "not json")}), usage_fn=usage)
    assert r.status in ("partial", "unavailable") and any("parsed" in n or "No block" in n for n in r.notes)
    r2 = storage.inspect(FakeExecutor(), usage_fn=usage)
    assert isinstance(r2, StorageInfo) and any("lsblk unavailable" in n for n in r2.notes)
