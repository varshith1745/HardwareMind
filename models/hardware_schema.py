"""Pydantic models for normalized hardware data.

Unknown values are always ``None`` (never invented defaults). Each model carries a
``status`` and human-readable ``notes`` explaining limitations.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["success", "partial", "unavailable", "permission_denied", "error"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status = "success"
    notes: list[str] = Field(default_factory=list, description="Limitations / caveats")
    sources: list[str] = Field(default_factory=list, description="Where the data came from")


class CPUInfo(_Base):
    vendor: Optional[str] = None
    model: Optional[str] = None
    architecture: Optional[str] = None
    physical_cores: Optional[int] = Field(None, ge=1)
    logical_cores: Optional[int] = Field(None, ge=1)
    current_mhz: Optional[float] = Field(None, ge=0)
    max_mhz: Optional[float] = Field(None, ge=0)
    virtualization_support: Optional[bool] = None
    virtualization_type: Optional[str] = None
    notable_flags: list[str] = Field(default_factory=list)


class MemoryModule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locator: Optional[str] = None
    size_gib: Optional[float] = None
    type: Optional[str] = None
    speed_mts: Optional[int] = None
    manufacturer: Optional[str] = None
    populated: bool = True


class MemoryInfo(_Base):
    total_gib: Optional[float] = Field(None, ge=0)
    used_gib: Optional[float] = Field(None, ge=0)
    available_gib: Optional[float] = Field(None, ge=0)
    free_gib: Optional[float] = Field(None, ge=0)
    usage_percent: Optional[float] = Field(None, ge=0, le=100)
    swap_total_gib: Optional[float] = Field(None, ge=0)
    swap_used_gib: Optional[float] = Field(None, ge=0)
    modules: list[MemoryModule] = Field(default_factory=list)
    modules_status: Status = "unavailable"
    total_slots: Optional[int] = None
    populated_slots: Optional[int] = None
    max_supported_gib: Optional[float] = Field(None, description="Firmware-reported; only if verifiable")


class Partition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    mount_point: Optional[str] = None
    filesystem: Optional[str] = None
    total_gb: Optional[float] = None
    used_gb: Optional[float] = None
    free_gb: Optional[float] = None
    used_percent: Optional[float] = None


class StorageDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    model: Optional[str] = None
    size_gb: Optional[float] = Field(None, description="Decimal GB (1 GB = 10^9 bytes), as drives are marketed")
    device_type: Literal["ssd", "hdd", "virtual", "unknown"] = "unknown"
    interface: Literal["nvme", "sata", "usb", "virtio", "mmc", "sas", "scsi", "unknown"] = "unknown"
    interface_confirmed: bool = False
    rotational: Optional[bool] = None
    read_only: Optional[bool] = None
    removable: Optional[bool] = None
    partitions: list[Partition] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class StorageInfo(_Base):
    devices: list[StorageDevice] = Field(default_factory=list)
    filesystems: list[Partition] = Field(default_factory=list, description="Fallback when block info is unavailable")


class GPUDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor: Optional[str] = None
    model: Optional[str] = None
    pci_slot: Optional[str] = None
    kind: Literal["integrated", "dedicated", "unknown"] = "unknown"
    driver: Optional[str] = None
    vram_mb: Optional[int] = Field(None, description="Only if reliably reported")
    notes: list[str] = Field(default_factory=list)


class GPUInfo(_Base):
    devices: list[GPUDevice] = Field(default_factory=list)


class SystemInfo(_Base):
    distribution: Optional[str] = None
    kernel: Optional[str] = None
    architecture: Optional[str] = None
    uptime_seconds: Optional[int] = Field(None, ge=0)
    virtualization: Optional[str] = Field(None, description="e.g. 'wsl2', 'kvm', 'docker', 'none detected'")
    is_virtualized: Optional[bool] = None


class HardwareSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    collected_at: str = Field(default_factory=_now)
    cpu: Optional[CPUInfo] = None
    memory: Optional[MemoryInfo] = None
    storage: Optional[StorageInfo] = None
    gpu: Optional[GPUInfo] = None
    system: Optional[SystemInfo] = None


class ToolResult(BaseModel):
    """Envelope returned by every tool call (and fed back to the LLM)."""
    model_config = ConfigDict(extra="forbid")
    tool: str
    status: Status
    data: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    environment_warning: Optional[str] = None
    collected_at: str = Field(default_factory=_now)
    cached: bool = False
    duration_ms: float = 0.0
