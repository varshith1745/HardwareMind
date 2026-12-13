"""Hardware service: runs inspectors, wraps results in ToolResult, caches with a TTL."""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from models.hardware_schema import HardwareSnapshot, ToolResult
from security.command_executor import SecureCommandExecutor

from . import cpu, gpu, memory, storage, system_info

# topic -> inspector callable(executor) -> model
INSPECTORS: dict[str, Callable] = {
    "cpu": cpu.inspect, "memory": memory.inspect, "storage": storage.inspect,
    "gpu": gpu.inspect, "system": system_info.inspect,
}
_VIRT_WARNING = ("This system is virtualized ({v}). Reported hardware reflects the virtual environment, "
                 "not necessarily the physical machine.")


class HardwareService:
    """Collects hardware data with caching. ``refresh=True`` bypasses the cache."""

    def __init__(self, executor: Optional[SecureCommandExecutor] = None, ttl_s: float = 30.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._ex = executor or SecureCommandExecutor()
        self._ttl = ttl_s
        self._clock = clock
        self._cache: dict[str, tuple[float, ToolResult]] = {}
        self._lock = threading.Lock()

    @property
    def ttl_s(self) -> float:
        return self._ttl

    @ttl_s.setter
    def ttl_s(self, v: float) -> None:
        self._ttl = max(0.0, float(v))

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def get(self, topic: str, refresh: bool = False) -> ToolResult:
        """Return a ToolResult for one topic (cpu|memory|storage|gpu|system)."""
        if topic not in INSPECTORS:
            return ToolResult(tool=topic, status="error", error=f"unknown topic: {topic}")
        now = self._clock()
        with self._lock:
            hit = self._cache.get(topic)
            if hit and not refresh and now - hit[0] < self._ttl:
                return hit[1].model_copy(update={"cached": True})
        t0 = time.monotonic()
        try:
            model = INSPECTORS[topic](self._ex)
            data, status, err = model.model_dump(), model.status, None
        except Exception as exc:  # noqa: BLE001 - an inspector bug must not crash the app
            data, status, err = None, "error", f"{type(exc).__name__} while inspecting {topic}"
        result = ToolResult(tool=topic, status=status, data=data, error=err,
                            duration_ms=round((time.monotonic() - t0) * 1000, 1))
        if topic != "system":
            result.environment_warning = self._env_warning()
        else:
            if data and data.get("is_virtualized"):
                result.environment_warning = _VIRT_WARNING.format(v=data.get("virtualization"))
        with self._lock:
            self._cache[topic] = (now, result)
        return result

    def _env_warning(self) -> Optional[str]:
        sysres = self.get("system")
        if sysres.data and sysres.data.get("is_virtualized"):
            return _VIRT_WARNING.format(v=sysres.data.get("virtualization"))
        return None

    def snapshot(self, refresh: bool = False) -> HardwareSnapshot:
        from models.hardware_schema import CPUInfo, GPUInfo, MemoryInfo, StorageInfo, SystemInfo
        cls = {"cpu": CPUInfo, "memory": MemoryInfo, "storage": StorageInfo, "gpu": GPUInfo, "system": SystemInfo}
        parts = {}
        for topic, model_cls in cls.items():
            r = self.get(topic, refresh=refresh)
            parts[topic] = model_cls.model_validate(r.data) if r.data else None
        return HardwareSnapshot(**parts)

    def get_all(self, refresh: bool = False) -> ToolResult:
        t0 = time.monotonic()
        results = {t: self.get(t, refresh=refresh) for t in INSPECTORS}
        statuses = {r.status for r in results.values()}
        status = "success" if statuses == {"success"} else ("error" if statuses <= {"error", "unavailable"} else "partial")
        env = next((r.environment_warning for r in results.values() if r.environment_warning), None)
        return ToolResult(
            tool="get_all_hardware_info", status=status, environment_warning=env,
            data={t: (r.data if r.data is not None else {"status": r.status, "error": r.error}) for t, r in results.items()},
            duration_ms=round((time.monotonic() - t0) * 1000, 1), cached=all(r.cached for r in results.values()))
