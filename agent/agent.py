"""HardwareAgent: orchestrates LLM <-> router tool calling with strict limits."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

from models.hardware_schema import ToolResult

from . import fallback, prompts
from .conversation import ConversationManager, topics_for_tools
from .llm import ChatBackend, LLMError, LLMUnavailableError
from .tool_router import TOPIC_TO_TOOL, ToolRouter, ollama_tool_schemas

logger = logging.getLogger("hardwaremind.agent")


@dataclass
class AgentResponse:
    text: str
    tool_results: list[ToolResult] = field(default_factory=list)
    used_fallback: bool = False
    llm_error: Optional[str] = None


class HardwareAgent:
    def __init__(self, router: ToolRouter, llm: Optional[ChatBackend], conversation: Optional[ConversationManager] = None,
                 max_iterations: int = 3, max_tool_calls: int = 6) -> None:
        self.router = router
        self.llm = llm
        self.conversation = conversation or ConversationManager()
        self.max_iterations = max(1, max_iterations)
        self.max_tool_calls = max(1, max_tool_calls)

    # ------------------------------------------------------------------
    def ask(self, question: str) -> AgentResponse:
        question = (question or "").strip()
        if not question:
            return AgentResponse("Please ask a question about your hardware.")
        topics = self.conversation.resolve_topics(question)
        self.conversation.add_user(question)
        try:
            if self.llm is None:
                raise LLMUnavailableError("No LLM configured")
            resp = self._run_llm(question, topics)
        except LLMError as exc:
            logger.warning("LLM unavailable, using deterministic fallback: %s", exc)
            resp = self._fallback(question, topics, str(exc))
        self.conversation.add_assistant(resp.text)
        self.conversation.remember(topics_for_tools([r.tool for r in resp.tool_results]) or topics)
        return resp

    # ------------------------------------------------------------------
    def _run_llm(self, question: str, topics: list[str]) -> AgentResponse:
        messages: list[dict] = [{"role": "system", "content": prompts.SYSTEM_PROMPT}]
        hint = prompts.context_hint(self.conversation.last_topics)
        if hint:
            messages.append({"role": "system", "content": hint})
        messages.extend(self.conversation.history())  # already includes current user turn
        tools = ollama_tool_schemas()
        results: list[ToolResult] = []
        seen: set[str] = set()
        nudged = False

        for _ in range(self.max_iterations):
            msg = self.llm.chat(messages, tools)
            if not msg.tool_calls:
                if not results and topics and not nudged:       # hardware question answered without tools
                    nudged = True
                    messages.append({"role": "system", "content": prompts.TOOL_REQUIRED_NUDGE})
                    continue
                if not results and topics:                       # model keeps refusing tools -> never trust it
                    return self._fallback(question, topics, "model did not call any hardware tool")
                if not msg.content:
                    raise LLMError("Malformed LLM response: empty answer")
                return AgentResponse(msg.content, results)

            messages.append({"role": "assistant", "content": msg.content, "tool_calls": [
                {"function": {"name": c.name if isinstance(c.name, str) else str(c.name),
                              "arguments": c.arguments if isinstance(c.arguments, dict) else {}}} for c in msg.tool_calls]})
            for call in msg.tool_calls:
                key = json.dumps([str(call.name), call.arguments], sort_keys=True, default=str)
                if key in seen:
                    continue  # identical repeated call: do not loop
                seen.add(key)
                if len(results) >= self.max_tool_calls:
                    break
                result = self.router.execute(call.name, call.arguments)
                results.append(result)
                messages.append({"role": "tool", "tool_name": str(call.name)[:50],
                                 "content": result.model_dump_json(exclude_none=True)})

        # Iteration budget exhausted: force a final answer without tools.
        messages.append({"role": "system", "content": prompts.FINALIZE_NUDGE})
        final = self.llm.chat(messages, None)
        if not final.content:
            return self._fallback(question, topics, "model returned no final answer")
        return AgentResponse(final.content, results)

    # ------------------------------------------------------------------
    def _fallback(self, question: str, topics: list[str], reason: str) -> AgentResponse:
        """Deterministic answer from real inspection results (no LLM)."""
        if not topics:
            return AgentResponse(
                "I can answer questions about your CPU, RAM, storage, GPU and operating system using real system inspection. "
                "The language model is currently unavailable, so please ask about one of those (for example: “How much RAM do I have?”).",
                used_fallback=True, llm_error=reason)
        if "all" in topics:
            names = ["get_all_hardware_info"]
        else:
            names = [TOPIC_TO_TOOL[t] for t in dict.fromkeys(topics) if t in TOPIC_TO_TOOL]
        if "upgrade" in question.lower() and "get_memory_info" not in names and "get_all_hardware_info" not in names:
            names.append("get_memory_info")
        results = [self.router.execute(n, {"refresh": True}) for n in names[: self.max_tool_calls]]
        text = fallback.format_results(results, question)
        text += "\n\n_(Answered by HardwareMind's built-in inspector because the language model was unavailable.)_"
        return AgentResponse(text, results, used_fallback=True, llm_error=reason)
