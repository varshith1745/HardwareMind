"""RAM inspector: /proc/meminfo (primary), free (fallback), dmidecode (optional, usually root-only)."""
from __future__ import annotations

import os
import re
from typing import Optional

from models.hardware_schema import MemoryInfo, MemoryModule
from security.command_executor import CommandStatus, SecureCommandExecutor

GIB = 1024 ** 3


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse /proc/meminfo into bytes."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+(?:\(\w+\))?):\s+(\d+)(?:\s*kB)?", line)
        if m:
            out[m.group(1)] = int(m.group(2)) * 1024
    return out


def parse_free_bytes(text: str) -> dict[str, int]:
    """Parse ``free -b`` into the same key names as /proc/meminfo."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "Mem:" and len(parts) >= 7:
            out.update(MemTotal=int(parts[1]), MemFree=int(parts[3]), MemAvailable=int(parts[6]))
        elif parts and parts[0] == "Swap:" and len(parts) >= 4:
            out.update(SwapTotal=int(parts[1]), SwapFree=int(parts[3]))
    return out


def _size_to_gib(text: str) -> Optional[float]:
    m = re.match(r"^\s*(\d+)\s*(MB|GB|TB|kB)\b", text or "")
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return {"kB": n / 1024 ** 2, "MB": n / 1024, "GB": float(n), "TB": n * 1024.0}[unit]


def parse_dmidecode_memory(text: str) -> dict:
    """Parse ``dmidecode -t memory``. Serial numbers are deliberately ignored."""
    modules: list[MemoryModule] = []
    array: dict[str, Optional[float]] = {"max_gib": None, "slots": None}
    for block in re.split(r"\n\s*\n", text):
        fields = {}
        for line in block.splitlines():
            if ":" in line and not line.startswith("Handle"):
                k, _, v = line.partition(":")
                fields[k.strip()] = v.strip()
        if "Memory Device" in block[:80]:
            size_raw = fields.get("Size", "")
            populated = bool(re.match(r"^\d", size_raw))
            speed = re.match(r"^(\d+)", fields.get("Configured Memory Speed", fields.get("Speed", "")))
            mfr = fields.get("Manufacturer")
            modules.append(MemoryModule(
                locator=fields.get("Locator"), size_gib=_size_to_gib(size_raw) if populated else None,
                type=fields.get("Type") if populated and fields.get("Type") not in ("Unknown", None) else None,
                speed_mts=int(speed.group(1)) if populated and speed else None,
                manufacturer=mfr if mfr and not re.match(r"(?i)^(unknown|not specified|0000|\[empty\])", mfr) else None,
                populated=populated))
        elif "Physical Memory Array" in block[:80]:
            array["max_gib"] = _size_to_gib(fields.get("Maximum Capacity", ""))
            n = fields.get("Number Of Devices", "")
            array["slots"] = int(n) if n.isdigit() else None
    return {"modules": modules, **array}


def _gib(b: Optional[int]) -> Optional[float]:
    return round(b / GIB, 2) if b is not None else None


def _inspect_windows() -> MemoryInfo:
    """Collect RAM details on Windows using psutil."""
    import psutil

    vm = psutil.virtual_memory()
    used = vm.total - vm.available
    swap_total = swap_used = None
    try:
        sm = psutil.swap_memory()
        swap_total, swap_used = sm.total, sm.used
    except Exception:  # noqa: BLE001 - PDH performance counters may be disabled
        pass

    notes = [
        "Total RAM is what the OS can use (slightly below installed capacity). Figures are GiB (1024^3 bytes). Used = total - available.",
        "Memory module details (slots, speed, max capacity) are not collected on Windows.",
    ]
    return MemoryInfo(
        total_gib=_gib(vm.total),
        used_gib=_gib(used),
        available_gib=_gib(vm.available),
        free_gib=_gib(getattr(vm, "free", None)),
        usage_percent=round(used / vm.total * 100, 1) if vm.total else None,
        swap_total_gib=_gib(swap_total),
        swap_used_gib=_gib(swap_used),
        modules_status="unavailable",
        notes=notes,
        sources=["psutil"],
    )


def inspect(executor: Optional[SecureCommandExecutor] = None) -> MemoryInfo:
    ex = executor or SecureCommandExecutor()
    if os.name == "nt" and isinstance(ex, SecureCommandExecutor):
        return _inspect_windows()
    notes: list[str] = []
    sources: list[str] = []
    mem: dict[str, int] = {}

    f = ex.read_text_file("/proc/meminfo")
    if f.ok:
        mem = parse_meminfo(f.text)
        sources.append("/proc/meminfo")
    if "MemTotal" not in mem:
        r = ex.run("free", ["-b"])
        if r.ok:
            mem = parse_free_bytes(r.stdout)
            sources.append("free")
    if "MemTotal" not in mem:
        return MemoryInfo(status="unavailable", notes=["Neither /proc/meminfo nor free produced memory data."])

    total = mem["MemTotal"]
    avail = mem.get("MemAvailable")
    used = total - avail if avail is not None else None
    if avail is None:
        notes.append("MemAvailable not reported; used/available figures unavailable.")
    swap_t, swap_f = mem.get("SwapTotal"), mem.get("SwapFree")
    info = MemoryInfo(
        total_gib=_gib(total), used_gib=_gib(used), available_gib=_gib(avail), free_gib=_gib(mem.get("MemFree")),
        usage_percent=round(used / total * 100, 1) if used is not None and total else None,
        swap_total_gib=_gib(swap_t), swap_used_gib=_gib(swap_t - swap_f) if swap_t is not None and swap_f is not None else None,
        sources=sources,
    )
    notes.append("Total RAM is what the OS can use (slightly below installed capacity). Figures are GiB (1024^3 bytes). Used = total - available.")

    d = ex.run("dmidecode", ["-t", "memory"])
    if d.status == CommandStatus.SUCCESS:
        parsed = parse_dmidecode_memory(d.stdout)
        if parsed["modules"] or parsed["slots"]:
            info.modules = parsed["modules"]
            info.modules_status = "success"
            info.total_slots = int(parsed["slots"]) if parsed["slots"] else (len(parsed["modules"]) or None)
            info.populated_slots = sum(1 for m in parsed["modules"] if m.populated) if parsed["modules"] else None
            info.max_supported_gib = parsed["max_gib"]
            info.sources.append("dmidecode")
            notes.append("Slot/capacity data is firmware-reported (SMBIOS); treat the maximum capacity as an indication, not a guarantee.")
        else:
            info.modules_status = "unavailable"
            notes.append("dmidecode returned no memory-module data (common in VMs/WSL2). Slot count and maximum supported RAM are unknown.")
    elif d.status == CommandStatus.PERMISSION_DENIED:
        info.modules_status = "permission_denied"
        notes.append("Memory module details (slots, speed, max capacity) need root via dmidecode; HardwareMind never escalates privileges, so they are unknown.")
    elif d.status == CommandStatus.NOT_FOUND:
        info.modules_status = "unavailable"
        notes.append("dmidecode is not installed; memory slot and module details are unknown.")
    else:
        info.modules_status = "error"
        notes.append("dmidecode could not be run; memory slot details are unknown.")
    info.notes = notes
    return info
