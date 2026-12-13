"""Conversation management: bounded history and follow-up topic resolution.

Only user/assistant text is kept in history. Tool results are NOT stored, so past
answers can never override fresh hardware data.
"""
from __future__ import annotations

import re
from typing import Optional

# topic -> regex of trigger words
_TOPIC_PATTERNS: dict[str, re.Pattern] = {
    "memory": re.compile(r"\b(ram|memory|ddr\d?|dimm|swap|memory slots?|sticks?)\b", re.I),
    "cpu": re.compile(r"\b(cpu|processors?|cores?|threads?|clock speed|ghz|mhz|frequency|intel|ryzen|xeon|virtualization support)\b", re.I),
    "storage": re.compile(r"\b(ssd|hdd|nvme|sata|disks?|storage|drives?|disk space|filesystem|partitions?|mount(ed)?|hard drive)\b", re.I),
    "gpu": re.compile(r"\b(gpu|graphics?|video card|vram|nvidia|radeon|geforce|display adapter)\b", re.I),
    "system": re.compile(r"\b(os|operating system|distro|distribution|ubuntu|debian|fedora|kernel|linux|uptime|wsl2?|virtual machine|vm|hostname)\b", re.I),
}
_ALL = re.compile(r"\b(all|complete|full|entire|everything|overall)\b.*\b(hardware|specs?|specifications?|system|computer|machine|laptop)\b|\bspecs?\b|\bspecifications\b|what('s| is) (in|inside) my (computer|laptop|pc|machine)", re.I)
_UPGRADE = re.compile(r"\b(upgrad\w*|expand|add more|compatible|compatibility|max(imum)? (supported )?(ram|memory))\b", re.I)
_FOLLOWUP = re.compile(r"\b(it|that|this|those|them|what about|how about|and the|currently|available|free|used|how much|how many|which one|is it|are they|and\??$)\b", re.I)


def detect_topics(question: str) -> list[str]:
    """Return hardware topics mentioned in a question (empty if none)."""
    q = question or ""
    found = [t for t, p in _TOPIC_PATTERNS.items() if p.search(q)]
    if _ALL.search(q) and len(found) != 1:
        return ["all"]
    if _UPGRADE.search(q) and not found:
        return ["all"]
    return found


class ConversationManager:
    """Keeps a bounded user/assistant history and the most recent hardware topics."""

    def __init__(self, max_messages: int = 12) -> None:
        self.max_messages = max(2, int(max_messages))
        self._messages: list[dict[str, str]] = []
        self.last_topics: list[str] = []

    def add_user(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})
        self._trim()

    def add_assistant(self, text: str) -> None:
        self._messages.append({"role": "assistant", "content": text})
        self._trim()

    def _trim(self) -> None:
        if len(self._messages) > self.max_messages:
            self._messages = self._messages[-self.max_messages:]
        while self._messages and self._messages[0]["role"] != "user":  # keep turn structure valid
            self._messages.pop(0)

    def history(self) -> list[dict[str, str]]:
        return [dict(m) for m in self._messages]

    def reset(self) -> None:
        self._messages.clear()
        self.last_topics = []

    def resolve_topics(self, question: str) -> list[str]:
        """Topics for this question, resolving follow-ups ('what about it?') from context."""
        topics = detect_topics(question)
        if topics:
            return topics
        if self.last_topics and _FOLLOWUP.search(question or ""):
            return list(self.last_topics)
        return []

    def remember(self, topics: list[str]) -> None:
        if topics:
            self.last_topics = list(topics)

    def set_max_messages(self, n: int) -> None:
        self.max_messages = max(2, int(n))
        self._trim()


def topics_for_tools(tool_names: list[str]) -> list[str]:
    """Map executed tool names back to topics for follow-up memory."""
    m = {"get_cpu_info": "cpu", "get_memory_info": "memory", "get_storage_info": "storage",
         "get_gpu_info": "gpu", "get_system_info": "system", "get_all_hardware_info": "all"}
    return [m[t] for t in tool_names if t in m]
