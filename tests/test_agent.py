import pytest

from agent import fallback
from agent.agent import HardwareAgent
from agent.conversation import ConversationManager, detect_topics
from agent.llm import LLMError, LLMMessage, LLMUnavailableError, OllamaClient, ToolCallRequest, parse_response
from agent.tool_router import ToolRouter
from hardware.service import HardwareService
from tests.fixtures import *


class ScriptedLLM:
    """Returns pre-programmed LLMMessages (or raises), recording what it was sent."""

    def __init__(self, script):
        self.script, self.calls = list(script), []

    def chat(self, messages, tools=None):
        self.calls.append((list(messages), tools))
        item = self.script.pop(0) if self.script else LLMMessage("done")
        if isinstance(item, Exception):
            raise item
        return item


def make_agent(llm, **kw):
    ex = FakeExecutor({"lscpu": ok("lscpu", LSCPU_INTEL), "lsblk": ok("lsblk", LSBLK_JSON), "lspci": ok("lspci", LSPCI_INTEL_NVIDIA), "uname": ok("uname", "6.8.0\n")},
                      {"/proc/meminfo": MEMINFO, "/etc/os-release": OS_RELEASE, "/proc/uptime": "10 1\n"})
    return HardwareAgent(ToolRouter(HardwareService(ex, ttl_s=0)), llm, **kw)


def call(name, args=None):
    return LLMMessage("", [ToolCallRequest(name, args or {})])


def test_llm_selects_tool_then_answers_from_result():
    llm = ScriptedLLM([call("get_memory_info"), LLMMessage("You have 15.62 GiB of RAM.")])
    r = make_agent(llm).ask("How much RAM do I have?")
    assert r.text == "You have 15.62 GiB of RAM." and [t.tool for t in r.tool_results] == ["get_memory_info"]
    tool_msg = [m for m in llm.calls[1][0] if m["role"] == "tool"][0]
    assert "15.62" in tool_msg["content"]  # real tool result returned to LLM


def test_multiple_tool_calls_in_one_turn():
    llm = ScriptedLLM([LLMMessage("", [ToolCallRequest("get_cpu_info", {}), ToolCallRequest("get_gpu_info", {})]), LLMMessage("ok")])
    assert len(make_agent(llm).ask("cpu and gpu?").tool_results) == 2


def test_invalid_tool_from_llm_is_rejected_and_reported_back():
    llm = ScriptedLLM([call("exec_shell", {"cmd": "rm -rf /"}), LLMMessage("I can't do that.")])
    r = make_agent(llm).ask("delete everything")
    assert r.tool_results[0].status == "error"
    assert "Invalid tool request" in [m for m in llm.calls[1][0] if m["role"] == "tool"][0]["content"]


def test_infinite_tool_loop_is_stopped():
    llm = ScriptedLLM([call("get_cpu_info")] * 10 + [LLMMessage("final")])
    agent = make_agent(llm, max_iterations=3)
    r = agent.ask("cpu?")
    assert len(llm.calls) <= 4 and len(r.tool_results) == 1   # identical repeats deduped; budget enforced
    assert r.text


def test_tool_call_cap():
    names = ["get_cpu_info", "get_memory_info", "get_gpu_info", "get_storage_info"]
    llm = ScriptedLLM([LLMMessage("", [ToolCallRequest(n, {}) for n in names]), LLMMessage("x")])
    assert len(make_agent(llm, max_tool_calls=2).ask("everything").tool_results) == 2


def test_ollama_down_uses_real_data_fallback():
    r = make_agent(ScriptedLLM([LLMUnavailableError("down")])).ask("How much RAM do I have?")
    assert r.used_fallback and "15.62 GiB" in r.text and r.llm_error


def test_no_llm_configured_fallback():
    assert make_agent(None).ask("Which processor is installed?").text.count("i7-12700H") == 1


def test_malformed_response_falls_back():
    r = make_agent(ScriptedLLM([LLMError("Malformed LLM response")])).ask("What GPU do I have?")
    assert r.used_fallback and "RTX 3050" in r.text


def test_empty_answer_without_tools_for_hardware_question_does_not_trust_model():
    llm = ScriptedLLM([LLMMessage("You have 64 GB of RAM."), LLMMessage("You have 64 GB of RAM.")])
    r = make_agent(llm).ask("How much RAM do I have?")
    assert r.used_fallback and "64 GB" not in r.text and "15.62" in r.text


def test_non_hardware_chat_needs_no_tool():
    r = make_agent(ScriptedLLM([LLMMessage("Hello! Ask me about your hardware.")])).ask("hello")
    assert r.text.startswith("Hello") and not r.tool_results


def test_parse_response_malformed():
    for bad in [{}, {"message": None}, {"message": {"content": 5}}, {"message": {"content": "", "tool_calls": "x"}}, {"message": {"tool_calls": [{"nofn": 1}]}}]:
        with pytest.raises(LLMError):
            parse_response(bad)
    m = parse_response({"message": {"content": "hi", "tool_calls": [{"function": {"name": "get_cpu_info", "arguments": {}}}]}})
    assert m.tool_calls[0].name == "get_cpu_info"


def test_ollama_client_maps_connection_error():
    class Boom:
        def chat(self, **kw):
            raise ConnectionError("refused")
    with pytest.raises(LLMUnavailableError):
        OllamaClient("m", client=Boom()).chat([{"role": "user", "content": "x"}])


def test_supports_tools_detection():
    class C:
        def __init__(self, caps): self.caps = caps
        def show(self, m): return {"capabilities": self.caps} if self.caps is not None else {}
    assert OllamaClient("m", client=C(["completion", "tools"])).supports_tools() is True
    assert OllamaClient("m", client=C(["completion"])).supports_tools() is False
    assert OllamaClient("m", client=C(None)).supports_tools() is None


# ---- follow-ups & conversation ------------------------------------------------
def test_follow_up_resolution_in_fallback():
    a = make_agent(None)
    assert "15.62 GiB" in a.ask("How much RAM do I have?").text
    r2 = a.ask("How much is currently available?")
    assert "7.81 GiB" in r2.text and r2.tool_results[0].tool == "get_memory_info"
    r3 = a.ask("What about my GPU?")
    assert r3.tool_results[0].tool == "get_gpu_info" and "RTX 3050" in r3.text


def test_follow_up_refreshes_data_rather_than_reuse_history():
    a = make_agent(None)
    a.ask("How much RAM do I have?")
    a.router._service._ex.files["/proc/meminfo"] = MEMINFO.replace("MemAvailable:    8192000", "MemAvailable:    4096000")
    assert "3.91 GiB" in a.ask("how much is available?").text


def test_llm_gets_context_hint_and_no_stale_tool_results():
    llm = ScriptedLLM([call("get_memory_info"), LLMMessage("a"), call("get_memory_info"), LLMMessage("b")])
    a = make_agent(llm)
    a.ask("How much RAM do I have?")
    a.ask("And how much is free?")
    msgs = llm.calls[2][0]
    assert any("memory" in m["content"] and m["role"] == "system" for m in msgs[1:3])
    assert not any(m["role"] == "tool" for m in msgs)  # history never carries old tool data


def test_history_is_bounded():
    c = ConversationManager(max_messages=4)
    for i in range(10):
        c.add_user(f"q{i}"); c.add_assistant(f"a{i}")
    h = c.history()
    assert len(h) <= 4 and h[0]["role"] == "user" and h[-1]["content"] == "a9"


@pytest.mark.parametrize("q,expected", [
    ("How much RAM do I have?", ["memory"]), ("How many CPU cores are available?", ["cpu"]), ("Which GPU is installed?", ["gpu"]),
    ("Is my SSD NVMe?", ["storage"]), ("What operating system am I running?", ["system"]), ("Show all hardware specifications", ["all"]),
    ("Can I upgrade my RAM?", ["memory"]), ("Can I upgrade?", ["all"]), ("hello", [])])
def test_topic_detection(q, expected):
    assert detect_topics(q) == expected


# ---- fallback honesty ---------------------------------------------------------
def test_fallback_nvme_answers_directly_and_never_guesses():
    a = make_agent(None)
    t = a.ask("Is my SSD NVMe?").text
    assert "Yes, confirmed: nvme0n1 is NVMe" in t and "sdc" in t and "NOT confirmed" in t


def test_upgrade_question_does_not_invent_capacity():
    a = make_agent(None)
    t = a.ask("Can I upgrade my RAM?").text
    assert "could not be verified" in t and "maximum" in t.lower() and "64" not in t


def test_all_hardware_covers_everything():
    t = make_agent(None).ask("Show all hardware specifications").text
    for s in ("i7-12700H", "15.62 GiB", "nvme0n1", "RTX 3050", "Ubuntu 24.04.1"):
        assert s in t


def test_unverifiable_phrase():
    assert fallback.UNVERIFIED in fallback.format_results([], "x")
