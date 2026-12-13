"""Thin Ollama client wrapper with error normalization and tool-support checking."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

logger = logging.getLogger("hardwaremind.llm")


class LLMError(Exception):
    """Generic LLM failure (bad model, malformed response...)."""


class LLMUnavailableError(LLMError):
    """Ollama server cannot be reached."""


@dataclass
class ToolCallRequest:
    name: Any
    arguments: Any


@dataclass
class LLMMessage:
    content: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)


class ChatBackend(Protocol):
    def chat(self, messages: list[dict], tools: Optional[list[dict]] = None) -> LLMMessage: ...


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def parse_response(resp: Any) -> LLMMessage:
    """Convert an Ollama chat response (object or dict) to LLMMessage; raise LLMError if malformed."""
    msg = _get(resp, "message")
    if msg is None:
        raise LLMError("Malformed LLM response: missing 'message'")
    content = _get(msg, "content", "") or ""
    if not isinstance(content, str):
        raise LLMError("Malformed LLM response: content is not text")
    calls: list[ToolCallRequest] = []
    raw_calls = _get(msg, "tool_calls") or []
    if not isinstance(raw_calls, (list, tuple)):
        raise LLMError("Malformed LLM response: tool_calls is not a list")
    for c in raw_calls:
        fn = _get(c, "function")
        if fn is None:
            raise LLMError("Malformed LLM response: tool call without function")
        args = _get(fn, "arguments", {})
        if hasattr(args, "items") and not isinstance(args, dict):
            args = dict(args)
        calls.append(ToolCallRequest(_get(fn, "name"), args))
    return LLMMessage(content=content.strip(), tool_calls=calls)


class OllamaClient:
    """Local Ollama chat client (no data leaves the machine unless OLLAMA_HOST points elsewhere)."""

    def __init__(self, model: str, host: str = "http://127.0.0.1:11434", timeout_s: int = 120, client: Any = None) -> None:
        self.model = model
        self.host = host
        if client is None:
            import ollama
            client = ollama.Client(host=host, timeout=timeout_s)
        self._client = client

    # ---- errors --------------------------------------------------
    @staticmethod
    def _wrap(exc: Exception) -> LLMError:
        name = type(exc).__name__
        try:
            import ollama
            if isinstance(exc, ollama.ResponseError):
                return LLMError(f"Ollama error ({getattr(exc, 'status_code', '?')}): {str(exc)[:200]}")
        except ImportError:  # pragma: no cover
            pass
        if isinstance(exc, (ConnectionError, OSError, TimeoutError)) or name in ("ConnectError", "ReadTimeout", "ConnectTimeout", "RemoteProtocolError"):
            return LLMUnavailableError(f"Cannot reach Ollama at its configured host ({name}).")
        return LLMError(f"Unexpected LLM failure: {name}")

    # ---- API -------------------------------------------------------
    def chat(self, messages: list[dict], tools: Optional[list[dict]] = None) -> LLMMessage:
        try:
            resp = self._client.chat(model=self.model, messages=messages, tools=tools or None,
                                     options={"temperature": 0.1})
        except Exception as exc:  # noqa: BLE001
            raise self._wrap(exc) from exc
        return parse_response(resp)

    def is_available(self) -> bool:
        try:
            self._client.list()
            return True
        except Exception:  # noqa: BLE001
            return False

    def list_models(self) -> list[str]:
        try:
            resp = self._client.list()
            models = _get(resp, "models", []) or []
            return sorted({_get(m, "model") or _get(m, "name") for m in models if (_get(m, "model") or _get(m, "name"))})
        except Exception:  # noqa: BLE001
            return []

    def supports_tools(self) -> Optional[bool]:
        """True/False if Ollama reports capabilities, None if it cannot be determined."""
        try:
            info = self._client.show(self.model)
        except Exception:  # noqa: BLE001
            return None
        caps = _get(info, "capabilities")
        if caps is None:
            return None
        return "tools" in list(caps)
