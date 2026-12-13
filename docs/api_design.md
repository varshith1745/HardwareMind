# Internal API design

## Tools (agent/tool_router.py)
All six tools take an optional `{"refresh": bool}` and nothing else (unknown args are rejected).

| Tool | Topic | Returns |
|---|---|---|
| `get_cpu_info` | cpu | `CPUInfo` |
| `get_memory_info` | memory | `MemoryInfo` |
| `get_storage_info` | storage | `StorageInfo` |
| `get_gpu_info` | gpu | `GPUInfo` |
| `get_system_info` | system | `SystemInfo` |
| `get_all_hardware_info` | all | `{cpu, memory, storage, gpu, system}` envelope |

`ToolRouter.execute(name, arguments) -> ToolResult` never raises. `ToolRouter.validate` raises `ValueError` for unknown tool, non-dict args, unknown arg, wrong type.

## ToolResult
```json
{ "tool": "get_memory_info", "status": "success", "data": { "...": "model fields" },
  "error": null, "environment_warning": null, "collected_at": "2026-01-01T12:00:00+00:00",
  "cached": false, "duration_ms": 3.2 }
```

## Models (models/hardware_schema.py): *illustrative values*
```json
// MemoryInfo (illustrative)
{ "status": "success", "total_gib": 15.62, "used_gib": 7.81, "available_gib": 7.81, "free_gib": 1.95,
  "usage_percent": 50.0, "swap_total_gib": 2.0, "swap_used_gib": 0.0,
  "modules": [], "modules_status": "permission_denied", "total_slots": null, "populated_slots": null,
  "max_supported_gib": null, "notes": ["Memory module details ... need root ..."], "sources": ["/proc/meminfo"] }

// StorageDevice (illustrative)
{ "name": "nvme0n1", "model": "Samsung SSD 980 1TB", "size_gb": 1000.2, "device_type": "ssd",
  "interface": "nvme", "interface_confirmed": true, "rotational": false, "read_only": false,
  "partitions": [ { "name": "nvme0n1p2", "mount_point": "/", "filesystem": "ext4", "total_gb": 1000.0, "free_gb": 600.0, "used_percent": 40.0 } ] }

// GPUDevice (illustrative)
{ "vendor": "NVIDIA", "model": "NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile]", "pci_slot": "01:00.0",
  "kind": "dedicated", "driver": "nvidia", "vram_mb": null, "notes": ["VRAM not reliably reported ..."] }
```
Other models: `CPUInfo`, `SystemInfo`, `HardwareSnapshot`, `MemoryModule`, `Partition`, `GPUInfo`, `StorageInfo`. Every model forbids extra fields and uses `Optional` for unknowns.

## Security API (security/command_executor.py)
- `SecureCommandExecutor.run(command, args) -> CommandResult(status: success|not_found|permission_denied|timeout|rejected|error, stdout, stderr, returncode, duration_ms, truncated)`
- `read_text_file(path)`, `list_dir(path)`, `link_target_name(path)`: allowlisted to `/proc`, `/sys`, `/etc/os-release`.
- Extending: add a `CommandSpec` to `ALLOWED_COMMANDS` with an explicit flag/value allowlist and a test in `tests/test_security.py`.

## LLM client (agent/llm.py)
`OllamaClient.chat(messages, tools) -> LLMMessage(content, tool_calls)`; raises `LLMUnavailableError` (connection) or `LLMError` (model/malformed). `supports_tools()` returns `True/False/None(unknown)`.
