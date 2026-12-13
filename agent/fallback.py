"""Deterministic answers built ONLY from real tool results (used when Ollama is unavailable)."""
from __future__ import annotations

import re
from typing import Any, Optional

from models.hardware_schema import ToolResult

UNVERIFIED = "I couldn't verify this information from the available system inspection tools."


def _n(v: Any, unit: str = "", nd: int = 2) -> Optional[str]:
    if v is None:
        return None
    return f"{v:.{nd}f}".rstrip("0").rstrip(".") + (f" {unit}" if unit else "")


def format_memory(d: dict, q: str) -> str:
    if d.get("total_gib") is None:
        return f"Memory: {UNVERIFIED}"
    lines = []
    avail_q = re.search(r"\b(available|free|left|used|usage)\b", q, re.I)
    if avail_q and d.get("available_gib") is not None:
        lines.append(f"About {_n(d['available_gib'], 'GiB')} of RAM is currently available "
                     f"({_n(d['used_gib'], 'GiB')} used, {d['usage_percent']}% of {_n(d['total_gib'], 'GiB')} total).")
    else:
        s = f"Your system has {_n(d['total_gib'], 'GiB')} of usable RAM"
        if d.get("available_gib") is not None:
            s += f", with about {_n(d['available_gib'], 'GiB')} currently available ({d['usage_percent']}% in use)"
        lines.append(s + ".")
    if d.get("swap_total_gib"):
        lines.append(f"Swap: {_n(d['swap_total_gib'], 'GiB')} total, {_n(d['swap_used_gib'], 'GiB')} used.")
    mods = [m for m in d.get("modules", []) if m.get("populated")]
    if d.get("modules_status") == "success" and (mods or d.get("total_slots")):
        desc = ", ".join(f"{_n(m.get('size_gib'), 'GiB')} {m.get('type') or ''}".strip() for m in mods)
        lines.append(f"Memory modules (firmware-reported): {d.get('populated_slots')} of {d.get('total_slots')} slots populated" + (f" ({desc})" if desc else "") + ".")
        if d.get("max_supported_gib"):
            lines.append(f"Firmware reports a maximum capacity of {_n(d['max_supported_gib'], 'GiB')}; confirm against your motherboard/laptop manual before buying.")
    elif re.search(r"upgrade|slot|maximum|max", q, re.I):
        lines.append("Slot count, module details and maximum supported RAM could not be verified "
                     f"(status: {d.get('modules_status')}). Those need dmidecode, which usually requires root, and HardwareMind never escalates privileges. "
                     "I can't give a reliable RAM-upgrade recommendation without that evidence.")
    return " ".join(lines)


def format_cpu(d: dict, q: str) -> str:
    if not d.get("model") and not d.get("logical_cores"):
        return f"CPU: {UNVERIFIED}"
    parts = []
    if d.get("model"):
        parts.append(f"Your processor is {d['model']}" + (f" ({d['vendor']})" if d.get("vendor") and d["vendor"] not in d["model"] else "") + ".")
    cores = []
    if d.get("physical_cores"):
        cores.append(f"{d['physical_cores']} physical core(s)")
    if d.get("logical_cores"):
        cores.append(f"{d['logical_cores']} logical processor(s)/threads")
    if cores:
        parts.append("It exposes " + " and ".join(cores) + ".")
    if d.get("architecture"):
        parts.append(f"Architecture: {d['architecture']}.")
    if d.get("current_mhz"):
        parts.append(f"Current frequency: {_n(d['current_mhz'] / 1000, 'GHz')}" + (f" (max {_n(d['max_mhz'] / 1000, 'GHz')})" if d.get("max_mhz") else "") + ".")
    if d.get("virtualization_support") is True:
        parts.append(f"Hardware virtualization is available ({d.get('virtualization_type')}).")
    elif d.get("virtualization_support") is False:
        parts.append("No hardware virtualization flag is exposed to this system.")
    return " ".join(parts)


def format_storage(d: dict, q: str) -> str:
    devs = d.get("devices") or []
    if not devs:
        fs = d.get("filesystems") or []
        if fs:
            return "Block-device details are unavailable, but mounted filesystems are: " + "; ".join(
                f"{p['mount_point']} ({p.get('free_gb')} GB free of {p.get('total_gb')} GB)" for p in fs if p.get("total_gb")) + "."
        return f"Storage: {UNVERIFIED}"
    lines = []
    want = "nvme" if re.search(r"nvme", q, re.I) else ("sata" if re.search(r"\bsata\b", q, re.I) else None)
    if want:
        match = [d for d in devs if d["interface"] == want and d["interface_confirmed"]]
        unconfirmed = [d for d in devs if not d["interface_confirmed"]]
        label_w = "NVMe" if want == "nvme" else "SATA"
        if match:
            lines.append(f"Yes, confirmed: {', '.join(d['name'] for d in match)} {'is' if len(match) == 1 else 'are'} {label_w}.")
        elif unconfirmed:
            lines.append(f"I could not confirm any {label_w} drive, and {len(unconfirmed)} device(s) have an unverified interface.")
        else:
            lines.append(f"No {label_w} drive was detected; the interface(s) reported are: "
                         + ", ".join(sorted({d['interface'] for d in devs})) + ".")
    iface_q = re.search(r"nvme|sata|interface|ssd|hdd|type", q, re.I)
    space_q = re.search(r"free|available|space|left|capacity|how much", q, re.I)
    for dev in devs:
        label = dev["name"] + (f" ({dev['model']})" if dev.get("model") else "")
        kind = {"ssd": "SSD/flash (non-rotational)", "hdd": "hard disk (rotational)", "virtual": "virtual disk", "unknown": "unknown type"}[dev["device_type"]]
        if dev["interface_confirmed"]:
            iface = {"nvme": "NVMe", "sata": "SATA", "usb": "USB", "virtio": "virtio (virtual)", "mmc": "eMMC/SD", "sas": "SAS", "scsi": "SCSI"}[dev["interface"]]
            iface_txt = f"confirmed {iface} interface"
        else:
            iface_txt = "interface NOT confirmed (could be SATA, NVMe or other; the system did not report it)"
        line = f"{label}: {_n(dev.get('size_gb'), 'GB')}, {kind}, {iface_txt}."
        if not iface_q and space_q:
            line = f"{label}: {_n(dev.get('size_gb'), 'GB')}."
        for p in dev.get("partitions", []):
            if p.get("mount_point") and p.get("free_gb") is not None:
                line += f" {p['mount_point']}: {_n(p['free_gb'], 'GB')} free of {_n(p['total_gb'], 'GB')} ({p['used_percent']}% used)."
        lines.append(line)
        for n in dev.get("notes", []):
            lines.append("  Note: " + n)
    return "\n".join(lines)


def format_gpu(d: dict, q: str) -> str:
    devs = d.get("devices") or []
    if not devs:
        return ("No GPU adapter could be verified. " + " ".join(d.get("notes", []))).strip()
    lines = []
    for g in devs:
        s = f"GPU: {g.get('model') or 'unknown model'}" + (f" (vendor: {g['vendor']})" if g.get("vendor") else "")
        s += f", {g['kind']}" if g["kind"] != "unknown" else ", integrated/dedicated type not verifiable"
        s += f", driver: {g['driver']}" if g.get("driver") else ", driver not reported"
        s += f", VRAM: {g['vram_mb']} MB." if g.get("vram_mb") else ", VRAM not reliably reported."
        lines.append(s)
    return "\n".join(lines)


def format_system(d: dict, q: str) -> str:
    parts = []
    if d.get("distribution"):
        parts.append(f"You are running {d['distribution']}")
    if d.get("kernel"):
        parts.append(f"kernel {d['kernel']}")
    if d.get("architecture"):
        parts.append(f"on {d['architecture']}")
    s = (", ".join(parts) + ".") if parts else f"System: {UNVERIFIED}"
    if d.get("uptime_seconds") is not None:
        h, m = divmod(d["uptime_seconds"] // 60, 60)
        s += f" Uptime: {h} h {m} min."
    s += f" Virtualization: {d.get('virtualization')}."
    return s


_FORMATTERS = {"cpu": format_cpu, "memory": format_memory, "storage": format_storage, "gpu": format_gpu, "system": format_system}
_TITLES = {"cpu": "CPU", "memory": "Memory", "storage": "Storage", "gpu": "GPU", "system": "System"}


def format_results(results: list[ToolResult], question: str) -> str:
    """Build a plain-language answer strictly from tool results."""
    if not results:
        return UNVERIFIED
    sections: list[str] = []
    warnings: list[str] = []
    for r in results:
        if r.environment_warning and r.environment_warning not in warnings:
            warnings.append(r.environment_warning)
        if r.tool == "get_all_hardware_info" and r.data:
            for topic in ("cpu", "memory", "storage", "gpu", "system"):
                d = r.data.get(topic) or {}
                if d.get("status") in ("error", "unavailable") and len(d) <= 2:
                    sections.append(f"**{_TITLES[topic]}**: {UNVERIFIED}")
                else:
                    sections.append(f"**{_TITLES[topic]}**: {_FORMATTERS[topic](d, question)}")
            continue
        topic = {"get_cpu_info": "cpu", "get_memory_info": "memory", "get_storage_info": "storage",
                 "get_gpu_info": "gpu", "get_system_info": "system"}.get(r.tool)
        if topic is None or r.data is None:
            sections.append(f"{r.tool}: {r.error or UNVERIFIED}")
            continue
        sections.append(_FORMATTERS[topic](r.data, question))
    text = ("\n\n".join(sections) if len(results) > 1 or results[0].tool == "get_all_hardware_info" else sections[0])
    if warnings:
        text += "\n\n⚠️ " + warnings[0]
    return text
