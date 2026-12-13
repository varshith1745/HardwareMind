"""System inspector: /etc/os-release, uname, /proc/uptime, virtualization hints."""
from __future__ import annotations

import os
import platform
import time
from typing import Optional

from models.hardware_schema import SystemInfo
from security.command_executor import SecureCommandExecutor

_DMI_HINTS = {"virtualbox": "virtualbox", "vmware": "vmware", "kvm": "kvm", "qemu": "qemu",
              "hyper-v": "hyper-v", "virtual machine": "hyper-v", "bochs": "bochs", "xen": "xen"}


def parse_os_release(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def detect_virtualization(ex: SecureCommandExecutor, lscpu_hypervisor: Optional[str] = None) -> Optional[str]:
    """Return a virtualization label, ``None`` if none detected."""
    ver = ex.read_text_file("/proc/version")
    low = ver.text.lower() if ver.ok else ""
    if "microsoft" in low or "wsl" in low:
        return "wsl2" if "wsl2" in low or "microsoft-standard" in low else "wsl"
    if os.path.exists("/.dockerenv"):
        return "docker"
    prod = ex.read_text_file("/sys/class/dmi/id/product_name")
    if prod.ok:
        p = prod.text.lower()
        for hint, label in _DMI_HINTS.items():
            if hint in p:
                return label
    if lscpu_hypervisor:
        return lscpu_hypervisor.lower()
    cpuinfo = ex.read_text_file("/proc/cpuinfo", max_bytes=256 * 1024)
    if cpuinfo.ok and " hypervisor" in cpuinfo.text:
        return "hypervisor (unspecified)"
    return None


def _inspect_windows() -> SystemInfo:
    """Collect OS, architecture, uptime, and virtualization hints on Windows."""
    import winreg
    import psutil

    notes: list[str] = []
    sources: list[str] = ["platform", "winreg", "psutil"]
    distro = f"{platform.system()} {platform.release()}".strip()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            dv = winreg.QueryValueEx(key, "DisplayVersion")[0]
            build = winreg.QueryValueEx(key, "CurrentBuild")[0]
            distro = f"{distro} ({dv}, build {build})"
    except OSError:
        pass

    uptime = None
    try:
        uptime = max(0, int(time.time() - psutil.boot_time()))
    except Exception:  # noqa: BLE001
        notes.append("Uptime could not be determined.")

    virt = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
            bio_vals = []
            for name in ("SystemManufacturer", "SystemProductName"):
                try:
                    bio_vals.append(str(winreg.QueryValueEx(key, name)[0]).lower())
                except OSError:
                    pass
            joined = " ".join(bio_vals)
            for hint, label in _DMI_HINTS.items():
                if hint in joined:
                    virt = label
                    break
    except OSError:
        pass

    if virt:
        notes.append(f"Virtualized environment detected ({virt}); hardware details may be virtual.")

    return SystemInfo(
        status="success",
        distribution=distro,
        kernel=platform.version() or platform.release() or None,
        architecture=platform.machine() or None,
        uptime_seconds=uptime,
        virtualization=virt or "none detected",
        is_virtualized=bool(virt),
        notes=notes,
        sources=sources,
    )


def inspect(executor: Optional[SecureCommandExecutor] = None) -> SystemInfo:
    ex = executor or SecureCommandExecutor()
    if os.name == "nt" and isinstance(ex, SecureCommandExecutor):
        return _inspect_windows()
    notes: list[str] = []
    sources: list[str] = []

    distro = None
    for path in ("/etc/os-release", "/usr/lib/os-release"):
        f = ex.read_text_file(path)
        if f.ok:
            osr = parse_os_release(f.text)
            distro = osr.get("PRETTY_NAME") or osr.get("NAME")
            sources.append(path)
            break
    if distro is None:
        notes.append("Linux distribution could not be determined.")

    kernel = arch = None
    r = ex.run("uname", ["-r"])
    if r.ok and r.stdout.strip():
        kernel = r.stdout.strip()
        sources.append("uname")
    else:
        kernel = platform.release() or None
    r = ex.run("uname", ["-m"])
    arch = r.stdout.strip() if r.ok and r.stdout.strip() else (platform.machine() or None)

    uptime = None
    f = ex.read_text_file("/proc/uptime")
    if f.ok:
        try:
            uptime = int(float(f.text.split()[0]))
            sources.append("/proc/uptime")
        except (ValueError, IndexError):
            notes.append("Uptime could not be parsed.")

    hyp = None
    lr = ex.run("lscpu")
    if lr.ok:
        for line in lr.stdout.splitlines():
            if line.startswith("Hypervisor vendor:"):
                hyp = line.split(":", 1)[1].strip()
    virt = detect_virtualization(ex, hyp)
    if virt and virt.startswith("wsl"):
        notes.append("Running inside WSL2: hardware details describe the Linux virtual environment, not necessarily the physical Windows machine.")
    elif virt:
        notes.append(f"Virtualized environment detected ({virt}); hardware details may be virtual.")

    return SystemInfo(
        status="partial" if (distro is None or kernel is None) else "success",
        distribution=distro, kernel=kernel, architecture=arch, uptime_seconds=uptime,
        virtualization=virt or "none detected", is_virtualized=bool(virt), notes=notes, sources=sources)
