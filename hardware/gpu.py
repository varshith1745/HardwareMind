"""GPU inspector: lspci (primary), sysfs PCI enumeration (fallback). Vendor-neutral."""
from __future__ import annotations

import os
import re
from typing import Optional

from models.hardware_schema import GPUDevice, GPUInfo
from security.command_executor import SecureCommandExecutor

_VENDOR_IDS = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel", "1a03": "ASPEED",
               "15ad": "VMware", "1af4": "Red Hat (virtio)", "1414": "Microsoft", "1234": "QEMU", "80ee": "VirtualBox"}
_GPU_CLASS = re.compile(r"(VGA compatible controller|3D controller|Display controller)", re.I)
_LINE = re.compile(r"^(?P<slot>[0-9a-fA-F:.]+)\s+(?P<cls>[^:]+?)\s+\[[0-9a-f]{4}\]:\s+(?P<desc>.+?)\s+\[(?P<vid>[0-9a-f]{4}):(?P<did>[0-9a-f]{4})\]")


def _clean_desc(desc: str) -> str:
    return re.sub(r"\s*\(rev [0-9a-f]+\)\s*$", "", desc).strip()


def classify_kind(vendor_id: str, slot: str, cls: str, desc: str) -> tuple[str, list[str]]:
    """Conservative integrated/dedicated classification; 'unknown' when not evidenced."""
    notes: list[str] = []
    if vendor_id == "10de":
        return "dedicated", notes
    if vendor_id == "8086":
        if slot.endswith("00:02.0") or slot.split(":")[-2:] == ["00", "02.0"]:
            return "integrated", notes
        if re.search(r"\bArc\b", desc):
            return "dedicated", notes
    if vendor_id in ("1002", "1022"):
        notes.append("AMD GPUs can be integrated (APU) or dedicated; type not verifiable from lspci alone.")
    return "unknown", notes


def parse_lspci_nn(text: str) -> list[GPUDevice]:
    devices: list[GPUDevice] = []
    for line in text.splitlines():
        if not _GPU_CLASS.search(line):
            continue
        m = _LINE.match(line.strip())
        if not m:
            continue
        vid = m.group("vid").lower()
        kind, notes = classify_kind(vid, m.group("slot"), m.group("cls"), m.group("desc"))
        desc = _clean_desc(m.group("desc"))
        devices.append(GPUDevice(vendor=_VENDOR_IDS.get(vid), model=desc, pci_slot=m.group("slot"), kind=kind, notes=notes))
    return devices


def _read_hex(ex: SecureCommandExecutor, path: str) -> Optional[str]:
    r = ex.read_text_file(path)
    return r.text.strip().lower().removeprefix("0x") if r.ok else None


def _sysfs_gpus(ex: SecureCommandExecutor) -> list[GPUDevice]:
    """Fallback enumeration of display-class PCI devices (vendor/device IDs only, no marketing name)."""
    out: list[GPUDevice] = []
    for slot in ex.list_dir("/sys/bus/pci/devices"):
        base = f"/sys/bus/pci/devices/{slot}"
        cls = _read_hex(ex, f"{base}/class")
        if not cls or not cls.startswith("03"):
            continue
        vid, did = _read_hex(ex, f"{base}/vendor"), _read_hex(ex, f"{base}/device")
        kind, notes = classify_kind(vid or "", slot, "", "")
        notes.append("Model name unavailable without lspci; only PCI IDs are known.")
        out.append(GPUDevice(vendor=_VENDOR_IDS.get(vid or ""), model=f"PCI device {vid}:{did}" if vid else None,
                             pci_slot=slot, kind=kind, notes=notes))
    return out


def _enrich(ex: SecureCommandExecutor, devices: list[GPUDevice]) -> None:
    """Add driver (sysfs symlink) and VRAM (only where the kernel reports it, e.g. amdgpu)."""
    for d in devices:
        if not d.pci_slot:
            continue
        slot = d.pci_slot if d.pci_slot.count(":") >= 2 else f"0000:{d.pci_slot}"
        base = f"/sys/bus/pci/devices/{slot}"
        d.driver = ex.link_target_name(f"{base}/driver")
        vram = ex.read_text_file(f"{base}/mem_info_vram_total")
        if vram.ok and vram.text.strip().isdigit():
            d.vram_mb = int(vram.text.strip()) // (1024 * 1024)


def _inspect_windows() -> GPUInfo:
    """Enumerate display adapters on Windows via the registry."""
    import winreg

    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    devices: list[GPUDevice] = []
    notes: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            idx = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, idx)
                    idx += 1
                except OSError:
                    break
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, sub) as sk:
                        def _val(name: str):
                            try:
                                return winreg.QueryValueEx(sk, name)[0]
                            except OSError:
                                return None

                        desc = _val("DriverDesc")
                        if not desc:
                            continue
                        pnp = str(_val("MatchingDeviceId") or "")
                        m = re.search(r"VEN_([0-9A-Fa-f]{4})", pnp)
                        vid = m.group(1).lower() if m else ""
                        vendor = _VENDOR_IDS.get(vid) or (_val("ProviderName") and str(_val("ProviderName")))
                        kind, dev_notes = classify_kind(vid, "", "", str(desc))
                        vram_bytes = _val("HardwareInformation.qwMemorySize") or _val("HardwareInformation.MemorySize")
                        vram_mb = int(vram_bytes) // (1024 * 1024) if isinstance(vram_bytes, int) and vram_bytes > 0 else None
                        if vram_mb is None:
                            dev_notes.append("VRAM not reported in Windows registry for this adapter.")
                        drv = _val("DriverVersion")
                        devices.append(GPUDevice(
                            vendor=vendor, model=str(desc).strip(), driver=str(drv) if drv else None,
                            vram_mb=vram_mb, kind=kind, notes=dev_notes,
                        ))
                except OSError:
                    continue
    except OSError:
        notes.append("Windows display adapter registry key could not be read.")

    if not devices:
        return GPUInfo(status="unavailable", devices=[], notes=notes + ["No GPU adapter found in Windows registry."], sources=["winreg"])
    return GPUInfo(status="success", devices=devices, notes=notes, sources=["winreg"])


def inspect(executor: Optional[SecureCommandExecutor] = None) -> GPUInfo:
    ex = executor or SecureCommandExecutor()
    if os.name == "nt" and isinstance(ex, SecureCommandExecutor):
        return _inspect_windows()
    notes: list[str] = []
    sources: list[str] = []
    devices: list[GPUDevice] = []

    r = ex.run("lspci", ["-nn"])
    if r.ok:
        devices = parse_lspci_nn(r.stdout)
        sources.append("lspci")
    else:
        notes.append(f"lspci unavailable ({r.message or r.status.value}); falling back to /sys/bus/pci.")
    if not devices:
        devices = _sysfs_gpus(ex)
        if devices:
            sources.append("/sys/bus/pci")
    _enrich(ex, devices)
    if any(d.driver for d in devices):
        sources.append("/sys (driver)")

    ver = ex.read_text_file("/proc/version")
    if not devices and ver.ok and "microsoft" in ver.text.lower():
        notes.append("WSL2 detected: the Windows GPU is exposed through /dev/dxg rather than PCI, so it will not appear here.")

    if not devices:
        status = "unavailable" if not r.ok else "success"
        msg = ("No GPU adapter was found via PCI enumeration. This is normal for some VMs/containers/WSL2 and headless servers."
               if r.ok else "GPU presence could not be verified.")
        return GPUInfo(status=status, devices=[], notes=notes + [msg], sources=sources)
    for d in devices:
        if d.vram_mb is None:
            d.notes.append("VRAM not reliably reported by the kernel for this device; unknown.")
    return GPUInfo(status="success", devices=devices, notes=notes, sources=sources)
