"""Central configuration, read from environment variables (optionally a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    ollama_host: str = "http://127.0.0.1:11434"
    model: str = "llama3.1:8b"
    cache_ttl_s: int = 30
    max_history_messages: int = 12
    max_tool_iterations: int = 3
    max_tool_calls_per_request: int = 6
    llm_timeout_s: int = 120
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv()
        d = cls()
        return cls(
            ollama_host=os.environ.get("OLLAMA_HOST", d.ollama_host),
            model=os.environ.get("HARDWAREMIND_MODEL", d.model),
            cache_ttl_s=_int("HARDWAREMIND_CACHE_TTL", d.cache_ttl_s),
            max_history_messages=_int("HARDWAREMIND_MAX_HISTORY", d.max_history_messages),
            max_tool_iterations=_int("HARDWAREMIND_MAX_TOOL_ITERATIONS", d.max_tool_iterations),
            max_tool_calls_per_request=_int("HARDWAREMIND_MAX_TOOL_CALLS", d.max_tool_calls_per_request),
            llm_timeout_s=_int("HARDWAREMIND_LLM_TIMEOUT", d.llm_timeout_s),
            log_level=os.environ.get("HARDWAREMIND_LOG_LEVEL", d.log_level).upper(),
        )
