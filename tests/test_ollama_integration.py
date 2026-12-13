"""Exercises the real `ollama` Python client against a local fake Ollama HTTP server (no real model needed)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent.agent import HardwareAgent
from agent.llm import OllamaClient
from agent.tool_router import ToolRouter
from hardware.service import HardwareService
from tests.fixtures import *

pytest.importorskip("ollama")


def make_server(capabilities):
    state = {"chat_requests": []}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_GET(self):
            self._send({"models": [{"model": "fake:1b", "name": "fake:1b"}]})

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                return self._send({"capabilities": capabilities, "model_info": {}})
            state["chat_requests"].append(req)
            if any(m["role"] == "tool" for m in req["messages"]):
                tool_text = [m for m in req["messages"] if m["role"] == "tool"][-1]["content"]
                total = json.loads(tool_text)["data"]["total_gib"]
                msg = {"role": "assistant", "content": f"You have {total} GiB of RAM."}
            else:
                msg = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_memory_info", "arguments": {}}}]}
            self._send({"model": "fake:1b", "created_at": "2026-01-01T00:00:00Z", "message": msg, "done": True})

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


def test_full_tool_calling_roundtrip_with_real_client():
    srv, state = make_server(["completion", "tools"])
    try:
        client = OllamaClient("fake:1b", host=f"http://127.0.0.1:{srv.server_port}", timeout_s=5)
        assert client.is_available() and client.list_models() == ["fake:1b"] and client.supports_tools() is True
        ex = FakeExecutor(files={"/proc/meminfo": MEMINFO})
        agent = HardwareAgent(ToolRouter(HardwareService(ex)), client)
        r = agent.ask("How much RAM do I have?")
        assert r.text == "You have 15.62 GiB of RAM." and not r.used_fallback
        assert state["chat_requests"][0]["tools"][0]["function"]["name"].startswith("get_")
    finally:
        srv.shutdown()


def test_model_without_tool_capability_is_detected():
    srv, _ = make_server(["completion"])
    try:
        assert OllamaClient("fake:1b", host=f"http://127.0.0.1:{srv.server_port}", timeout_s=5).supports_tools() is False
    finally:
        srv.shutdown()


def test_real_client_connection_refused_is_graceful():
    client = OllamaClient("fake:1b", host="http://127.0.0.1:9", timeout_s=2)
    assert client.is_available() is False and client.supports_tools() is None
    agent = HardwareAgent(ToolRouter(HardwareService(FakeExecutor(files={"/proc/meminfo": MEMINFO}))), client)
    r = agent.ask("How much RAM do I have?")
    assert r.used_fallback and "15.62 GiB" in r.text
