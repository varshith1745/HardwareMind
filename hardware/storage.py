"""Storage inspector: lsblk (JSON) + /proc/mounts-style filesystem usage via psutil."""
from __future__ import annotations

import json
import os
import re
from typing import Callable, Optional

from models.hardware_schema import Partition, StorageDevice, StorageInfo
from security.command_executor import SecureCommandExecutor

LSBLK_COLUMNS = "NAME,MODEL,SIZE,TYPE,ROTA,TRAN,RO,RM,FSTYPE,MOUNTPOINT"
_IGNORED_PREFIXES = ("loop", "ram", "zram", "sr", "fd")
_VIRTUAL_MODEL_HINTS = ("virtual", "qemu", "vbox", "vmware", "msft")
UsageFn = Callable[[str], tuple[int, int, int]]  # path -> (total, used, free) bytes


def _default_usage(path: str) -> tuple[int, int, int]:
    import psutil
    u = psutil.disk_usage(path)
    return u.total, u.used, u.free


def _truthy(v) -> Optional[bool]:
    if v is None:
        return None
    return str(v).lower() in ("1", "true", "yes")


def _gb(b: Optional[int]) -> Optional[float]:
    return round(b / 1e9, 2) if b is not None else None


def classify_interface(name: str, tran: Optional[str]) -> tuple[str, bool]:
    """Return (interface, confirmed). Never guesses SATA vs NVMe without evidence."""
    t = (tran or "").lower()
    if t == "nvme" or name.startswith("nvme"):
        return "nvme", True
    if t in ("sata", "ata"):
        return "sata", True
    if t == "usb":
        return "usb", True
    if t in ("sas", "scsi", "fc", "iscsi"):
        return ("sas" if t == "sas" else "scsi"), True
    if name.startswith("vd"):
        return "virtio", True
    if name.startswith("mmcblk"):
        return "mmc", True
    return "unknown", False


def _walk_partitions(node: dict, usage_fn: UsageFn, out: list[Partition]) -> None:
    mp = node.get("mountpoint")
    if mp is None and node.get("mountpoints"):
        mp = next((m for m in node["mountpoints"] if m), None)
    if mp or (node.get("fstype") and node.get("type") != "disk"):
        p = Partition(name=node.get("name", "?"), mount_point=mp, filesystem=node.get("fstype"))
        if mp and mp.startswith("/"):
            try:
                total, used, free = usage_fn(mp)
                p.total_gb, p.used_gb, p.free_gb = _gb(total), _gb(used), _gb(free)
                p.used_percent = round(used / total * 100, 1) if total else None
            except Exception:  # noqa: BLE001 - mount may vanish or be inaccessible
                pass
        out.append(p)
    for child in node.get("children") or []:
        _walk_partitions(child, usage_fn, out)


def parse_lsblk_json(text: str, usage_fn: UsageFn = _default_usage) -> list[StorageDevice]:
    data = json.loads(text)
    devices: list[StorageDevice] = []
    for node in data.get("blockdevices", []):
        name = node.get("name", "")
        if node.get("type") != "disk" or name.startswith(_IGNORED_PREFIXES):
            continue
        model = (node.get("model") or "").strip() or None
        rota = _truthy(node.get("rota"))
        interface, confirmed = classify_interface(name, node.get("tran"))
        notes: list[str] = []
        virtual = interface == "virtio" or (model and any(h in model.lower() for h in _VIRTUAL_MODEL_HINTS))
        if virtual:
            dtype = "virtual"
            notes.append("Virtual disk: the underlying physical medium (SSD/HDD) is not visible from inside the VM.")
        elif rota is True:
            dtype = "hdd"
        elif rota is False:
            dtype = "ssd"
            if interface == "unknown":
                notes.append("Non-rotational (SSD/flash), but the interface (NVMe/SATA) could not be confirmed.")
        else:
            dtype = "unknown"
        parts: list[Partition] = []
        _walk_partitions({**node, "type": "disk"}, usage_fn, parts)
        size = node.get("size")
        devices.append(StorageDevice(
            name=name, model=model, size_gb=_gb(int(size)) if size is not None else None,
            device_type=dtype, interface=interface, interface_confirmed=confirmed,
            rotational=rota, read_only=_truthy(node.get("ro")), removable=_truthy(node.get("rm")),
            partitions=parts, notes=notes))
    return devices


def _windows_filesystems(usage_fn: UsageFn) -> list[Partition]:
    import psutil

    filesystems: list[Partition] = []
    try:
        for p in psutil.disk_partitions(all=False):
            part = Partition(name=p.device, mount_point=p.mountpoint, filesystem=p.fstype)
            try:
                total, used, free = usage_fn(p.mountpoint)
                part.total_gb, part.used_gb, part.free_gb = _gb(total), _gb(used), _gb(free)
                part.used_percent = round(used / total * 100, 1) if total else None
            except Exception:  # noqa: BLE001
                pass
            filesystems.append(part)
    except Exception:  # noqa: BLE001
        pass
    return filesystems


def _inspect_windows(usage_fn: UsageFn) -> StorageInfo:
    """Collect disk models/interfaces from Windows registry and filesystems via psutil."""
    import winreg

    devices: list[StorageDevice] = []
    notes: list[str] = []
    sources: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\disk\Enum") as key:
            count = winreg.QueryValueEx(key, "Count")[0]
            for i in range(int(count)):
                try:
                    raw = str(winreg.QueryValueEx(key, str(i))[0])
                except OSError:
                    continue
                low = raw.lower()
                m_prod = re.search(r"Prod_([^\\&]+)", raw, re.I)
                m_ven = re.search(r"Ven_([^\\&]+)", raw, re.I)
                prod = m_prod.group(1).replace("_", " ").strip() if m_prod else None
                ven = m_ven.group(1).replace("_", " ").strip() if m_ven else None
                if "nvme" in low:
                    interface, confirmed, dtype, rota = "nvme", True, "ssd", False
                elif any(h in low for h in _VIRTUAL_MODEL_HINTS):
                    interface, confirmed, dtype, rota = "unknown", False, "virtual", None
                elif "usbstor" in low:
                    interface, confirmed, dtype, rota = "usb", True, "unknown", None
                else:
                    interface, confirmed, dtype, rota = "unknown", False, "unknown", None
                model = f"{ven} {prod}".strip() if (ven and ven.lower() != "nvme" and prod) else (prod or raw)
                devices.append(StorageDevice(
                    name=f"disk{i}", model=model, device_type=dtype,
                    interface=interface, interface_confirmed=confirmed, rotational=rota,
                ))
            if devices:
                sources.append("winreg")
    except OSError:
        notes.append("Windows disk enumeration registry key could not be read.")

    filesystems = _windows_filesystems(usage_fn)
    if filesystems:
        sources.append("psutil")
    if devices or filesystems:
        if devices and filesystems:
            notes.append("Capacities on mounted volumes are decimal GB; per-disk physical capacity is not reported by Windows registry.")
        return StorageInfo(
            status="success" if devices else "partial",
            devices=devices, filesystems=filesystems, sources=sources, notes=notes,
        )
    return StorageInfo(status="unavailable", notes=notes + ["No storage information could be collected."])


def inspect(executor: Optional[SecureCommandExecutor] = None, usage_fn: UsageFn = _default_usage) -> StorageInfo:
    ex = executor or SecureCommandExecutor()
    if os.name == "nt" and isinstance(ex, SecureCommandExecutor):
        return _inspect_windows(usage_fn)
    notes: list[str] = []
    r = ex.run("lsblk", ["-J", "-b", "-o", LSBLK_COLUMNS])
    devices: list[StorageDevice] = []
    if r.ok:
        try:
            devices = parse_lsblk_json(r.stdout, usage_fn)
        except (ValueError, TypeError, KeyError) as exc:
            notes.append(f"lsblk output could not be parsed ({type(exc).__name__}).")
    else:
        notes.append(f"lsblk unavailable ({r.message or r.status.value}).")

    if devices:
        return StorageInfo(status="success", devices=devices, sources=["lsblk"],
                           notes=notes + ["Capacities are decimal GB (as marketed); filesystem sizes exclude formatting overhead."])

    # Fallback: mounted filesystems only (no device model/interface info).
    filesystems: list[Partition] = []
    try:
        import psutil
        for p in psutil.disk_partitions(all=False):
            part = Partition(name=p.device, mount_point=p.mountpoint, filesystem=p.fstype)
            try:
                total, used, free = usage_fn(p.mountpoint)
                part.total_gb, part.used_gb, part.free_gb = _gb(total), _gb(used), _gb(free)
                part.used_percent = round(used / total * 100, 1) if total else None
            except Exception:  # noqa: BLE001
                pass
            filesystems.append(part)
    except Exception:  # noqa: BLE001
        pass
    if filesystems:
        notes.append("No block devices reported; showing mounted filesystems only. Drive model, SSD/HDD type and interface are unknown.")
        return StorageInfo(status="partial", filesystems=filesystems, sources=["psutil"], notes=notes)
    return StorageInfo(status="unavailable", notes=notes + ["No storage information could be collected."])
