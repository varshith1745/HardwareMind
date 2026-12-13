"""CPU inspector: lscpu + /proc/cpuinfo + /sys/devices/system/cpu."""
from __future__ import annotations

import os
import platform
import re
from typing import Optional

from models.hardware_schema import CPUInfo
from security.command_executor import SecureCommandExecutor

_VENDORS = {"GenuineIntel": "Intel", "AuthenticAMD": "AMD", "HygonGenuine": "Hygon", "ARM": "ARM", "Apple": "Apple"}
_NOTABLE_FLAGS = ("sse4_2", "avx", "avx2", "avx512f", "fma", "aes", "vmx", "svm", "sha_ni", "neon", "asimd")


def parse_lscpu(text: str) -> dict[str, str]:
    """Parse ``lscpu`` 'Key: value' output into a dict (first occurrence wins)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key, val = key.strip(), val.strip()
        if key and key not in out:
            out[key] = val
    return out


def _int(v: Optional[str]) -> Optional[int]:
    try:
        return int(str(v).strip()) if v not in (None, "") else None
    except ValueError:
        return None


def _float(v: Optional[str]) -> Optional[float]:
    try:
        return float(str(v).replace(",", ".").strip()) if v not in (None, "") else None
    except ValueError:
        return None


def parse_cpuinfo(text: str) -> dict[str, str]:
    """Extract the first processor's fields plus logical processor count from /proc/cpuinfo."""
    info: dict[str, str] = {}
    count = 0
    for line in text.splitlines():
        if re.match(r"^processor\s*:", line):
            count += 1
        if ":" in line:
            k, _, v = line.partition(":")
            info.setdefault(k.strip(), v.strip())
    info["_count"] = str(count)
    return info


def _inspect_windows() -> CPUInfo:
    """Collect CPU details on Windows using the registry, platform, and psutil."""
    import winreg
    import psutil

    notes: list[str] = []
    sources: list[str] = ["winreg", "psutil"]
    vendor = model = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            try:
                model = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip() or None
            except OSError:
                pass
            try:
                v_raw = str(winreg.QueryValueEx(key, "VendorIdentifier")[0]).strip()
                vendor = _VENDORS.get(v_raw, v_raw) if v_raw else None
            except OSError:
                pass
    except OSError:
        notes.append("Windows registry CPU key could not be read.")

    physical = psutil.cpu_count(logical=False)
    logical = psutil.cpu_count(logical=True) or os.cpu_count()
    freq = psutil.cpu_freq()
    cur = round(freq.current, 1) if freq and freq.current else None
    max_mhz = round(freq.max, 1) if freq and freq.max else None
    notes.append("CPU instruction flags and virtualization support are not collected on Windows.")
    core_missing = [x for x in (model, logical) if x is None]
    return CPUInfo(
        status="partial" if core_missing else "success",
        vendor=vendor, model=model, architecture=platform.machine() or None,
        physical_cores=physical, logical_cores=logical,
        current_mhz=cur, max_mhz=max_mhz,
        virtualization_support=None, virtualization_type=None,
        notable_flags=[], notes=notes, sources=sources,
    )


def inspect(executor: Optional[SecureCommandExecutor] = None) -> CPUInfo:
    ex = executor or SecureCommandExecutor()
    if os.name == "nt" and isinstance(ex, SecureCommandExecutor):
        return _inspect_windows()
    notes: list[str] = []
    sources: list[str] = []
    lscpu: dict[str, str] = {}

    res = ex.run("lscpu")
    if res.ok and res.stdout.strip():
        lscpu = parse_lscpu(res.stdout)
        sources.append("lscpu")
    else:
        notes.append(f"lscpu unavailable ({res.message or res.status.value}); using /proc/cpuinfo")

    cpuinfo: dict[str, str] = {}
    f = ex.read_text_file("/proc/cpuinfo", max_bytes=256 * 1024)
    if f.ok:
        cpuinfo = parse_cpuinfo(f.text)
        sources.append("/proc/cpuinfo")

    if not lscpu and not cpuinfo:
        return CPUInfo(status="unavailable", notes=notes + ["No CPU data source could be read."])

    vendor_raw = lscpu.get("Vendor ID") or cpuinfo.get("vendor_id")
    vendor = _VENDORS.get(vendor_raw, vendor_raw) if vendor_raw else None
    model = (lscpu.get("Model name") or cpuinfo.get("model name") or cpuinfo.get("Hardware") or cpuinfo.get("Model"))
    model = model or None
    if model and model.strip() in ("-", ""):
        model = None
    arch = lscpu.get("Architecture")

    logical = _int(lscpu.get("CPU(s)")) or _int(cpuinfo.get("_count")) or None
    cores_ps, sockets = _int(lscpu.get("Core(s) per socket")), _int(lscpu.get("Socket(s)"))
    physical = cores_ps * sockets if cores_ps and sockets else None
    if physical is None:
        notes.append("Physical core count could not be determined.")

    # Frequencies: sysfs (kHz) first for current, lscpu for max.
    cur = max_mhz = None
    f = ex.read_text_file("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    if f.ok and _float(f.text) is not None:
        cur = _float(f.text) / 1000.0
        sources.append("/sys/devices/system/cpu")
    f = ex.read_text_file("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq")
    if f.ok and _float(f.text) is not None:
        max_mhz = _float(f.text) / 1000.0
    if max_mhz is None:
        max_mhz = _float(lscpu.get("CPU max MHz"))
    if cur is None:
        cur = _float(lscpu.get("CPU MHz")) or _float(cpuinfo.get("cpu MHz"))
    if cur is None:
        notes.append("Current CPU frequency not reported by this system.")

    flags_raw = lscpu.get("Flags") or cpuinfo.get("flags") or cpuinfo.get("Features") or ""
    flagset = set(flags_raw.split())
    notable = [fl for fl in _NOTABLE_FLAGS if fl in flagset]
    virt_support: Optional[bool] = None
    virt_type: Optional[str] = None
    if flagset:
        if "vmx" in flagset:
            virt_support, virt_type = True, "Intel VT-x"
        elif "svm" in flagset:
            virt_support, virt_type = True, "AMD-V"
        else:
            virt_support = False
            notes.append("No hardware virtualization flag (vmx/svm) is exposed; it may be disabled in firmware or hidden by a hypervisor.")
    else:
        notes.append("CPU flags unavailable; virtualization support unknown.")
    if lscpu.get("Hypervisor vendor"):
        notes.append(f"Running under a hypervisor ({lscpu['Hypervisor vendor']}); CPU values may reflect a virtual CPU.")

    core_missing = [x for x in (model, logical) if x is None]
    return CPUInfo(
        status="partial" if core_missing else "success",
        vendor=vendor, model=model, architecture=arch,
        physical_cores=physical, logical_cores=logical,
        current_mhz=round(cur, 1) if cur else None, max_mhz=round(max_mhz, 1) if max_mhz else None,
        virtualization_support=virt_support, virtualization_type=virt_type,
        notable_flags=notable, notes=notes, sources=sources,
    )
