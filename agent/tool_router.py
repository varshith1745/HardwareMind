"""Custom tool router: the only way the LLM can reach hardware inspection.

The LLM names a predefined tool; the router validates name and arguments, then
dispatches to ``HardwareService`` (which goes through the secure executor).
No tool accepts free-form commands or paths.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

from hardware.service import HardwareService
from models.hardware_schema import ToolResult

logger = logging.getLogger("hardwaremind.router")

# Optional arguments each tool accepts, with expected types.
_ARG_SCHEMA = {"refresh": bool}


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    topic: str  # service topic, or "all"


TOOL_DEFS: tuple[ToolDef, ...] = (
    ToolDef("get_cpu_info", "Get CPU details: vendor, model, architecture, physical/logical core counts, current and max frequency, virtualization support. Use for questions about the processor.", "cpu"),
    ToolDef("get_memory_info", "Get RAM details: total, used, available and free memory, usage percentage, swap, and (if readable) memory modules, slot counts and maximum supported capacity. Use for RAM/memory questions and RAM upgrade questions.", "memory"),
    ToolDef("get_storage_info", "Get storage details: each disk's model, capacity, SSD/HDD type, interface (NVMe/SATA/USB), read-only state, and mounted filesystem free/used space. Use for disk, SSD, NVMe, SATA and free-space questions.", "storage"),
    ToolDef("get_gpu_info", "Get GPU/graphics adapter details: vendor, model, integrated vs dedicated, driver and VRAM if reliably reported. Use for graphics card questions.", "gpu"),
    ToolDef("get_system_info", "Get operating system details: Linux distribution, kernel version, architecture, uptime and virtualization (e.g. WSL2, VM). Use for OS questions or to check whether hardware is virtual.", "system"),
    ToolDef("get_all_hardware_info", "Get CPU, memory, storage, GPU and system information in a single call. Use for full hardware specifications or broad/multi-component questions.", "all"),
)
TOOLS_BY_NAME = {t.name: t for t in TOOL_DEFS}
TOPIC_TO_TOOL = {t.topic: t.name for t in TOOL_DEFS}


def ollama_tool_schemas() -> list[dict[str, Any]]:
    """Tool definitions in Ollama/OpenAI function-calling format."""
    return [{
        "type": "function",
        "function": {
            "name": t.name, "description": t.description,
            "parameters": {"type": "object", "properties": {
                "refresh": {"type": "boolean", "description": "Force a fresh inspection instead of using recent cached data."}},
                "required": []},
        },
    } for t in TOOL_DEFS]


class ToolRouter:
    """Validates and dispatches tool calls."""

    def __init__(self, service: HardwareService) -> None:
        self._service = service

    @staticmethod
    def validate(name: Any, arguments: Any) -> tuple[ToolDef, dict[str, Any]]:
        if not isinstance(name, str) or name not in TOOLS_BY_NAME:
            raise ValueError(f"unknown tool: {str(name)[:50]!r}")
        if arguments is None or arguments == "":
            arguments = {}
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be an object")
        clean: dict[str, Any] = {}
        for k, v in arguments.items():
            if k not in _ARG_SCHEMA:
                raise ValueError(f"unexpected argument: {str(k)[:30]!r}")
            if not isinstance(v, _ARG_SCHEMA[k]):
                raise ValueError(f"argument {k} must be {_ARG_SCHEMA[k].__name__}")
            clean[k] = v
        return TOOLS_BY_NAME[name], clean

    def execute(self, name: Any, arguments: Any = None) -> ToolResult:
        """Validate then run a tool. Never raises; invalid requests yield an error ToolResult."""
        try:
            tool, args = self.validate(name, arguments)
        except ValueError as exc:
            logger.warning("invalid tool request: %s", exc)
            return ToolResult(tool=str(name)[:50], status="error", error=f"Invalid tool request: {exc}. Valid tools: {', '.join(TOOLS_BY_NAME)}")
        refresh = bool(args.get("refresh", False))
        logger.info("tool call: %s refresh=%s", tool.name, refresh)
        if tool.topic == "all":
            return self._service.get_all(refresh=refresh)
        result = self._service.get(tool.topic, refresh=refresh)
        return result.model_copy(update={"tool": tool.name})
