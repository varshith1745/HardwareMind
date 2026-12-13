"""HardwareMind: Streamlit UI. Run with:  streamlit run app.py"""
from __future__ import annotations

import logging
import time
import uuid
from html import escape

import streamlit as st

from agent.agent import HardwareAgent
from agent.conversation import ConversationManager
from agent.llm import OllamaClient
from agent.tool_router import ToolRouter
from config import Settings
from hardware.service import HardwareService

st.set_page_config(page_title="HardwareMind", page_icon="🧠", layout="wide", initial_sidebar_state="expanded")

SUGGESTIONS = [
    "How much RAM do I have?",
    "Which processor is installed?",
    "Is my SSD NVMe or SATA?",
    "What GPU does my laptop have?",
    "How much storage is available?",
    "Show my complete hardware specifications.",
]

CSS = """
<style>
:root{--bg:#0b1020;--panel:#121a30;--panel2:#18223d;--line:#26335a;--text:#e6ebff;--muted:#8d99c4;--blue:#4f8cff;--violet:#8b5cf6;--ok:#34d399;--warn:#fbbf24;--bad:#f87171}
.stApp{background:radial-gradient(1200px 600px at 10% -10%,#1b2450 0%,transparent 60%),radial-gradient(900px 500px at 100% 0%,#2a1b55 0%,transparent 55%),var(--bg);color:var(--text)}
[data-testid="stSidebar"]{background:linear-gradient(180deg,#0e1530,#0b1020);border-right:1px solid var(--line)}
#MainMenu,footer{visibility:hidden}
.hm-hero h1{font-size:2.1rem;margin:0;background:linear-gradient(90deg,var(--blue),var(--violet));-webkit-background-clip:text;background-clip:text;color:transparent;letter-spacing:-.02em}
.hm-hero .sub{color:var(--text);font-weight:600;margin-top:2px}.hm-hero .tag{color:var(--muted);margin-bottom:.8rem}
.hm-card{background:linear-gradient(160deg,var(--panel),var(--panel2));border:1px solid var(--line);border-radius:14px;padding:14px 16px;min-height:132px}
.hm-card .k{color:var(--muted);font-size:.72rem;text-transform:uppercase;letter-spacing:.12em}
.hm-card .v{font-size:1.02rem;font-weight:650;margin:6px 0 4px;line-height:1.3}
.hm-card .d{color:var(--muted);font-size:.82rem;line-height:1.35}
.hm-bar{height:6px;border-radius:6px;background:#0a0f20;margin-top:8px;overflow:hidden}.hm-bar>div{height:100%;background:linear-gradient(90deg,var(--blue),var(--violet))}
.hm-pill{display:inline-block;padding:2px 10px;border-radius:999px;font-size:.74rem;border:1px solid var(--line);margin:2px 4px 2px 0}
.hm-ok{color:var(--ok);border-color:#1f6b52}.hm-warn{color:var(--warn);border-color:#7a5d12}.hm-bad{color:var(--bad);border-color:#7a2b2b}
.hm-chip{display:inline-block;font-size:.74rem;padding:2px 9px;border-radius:8px;background:#141d3a;border:1px solid var(--line);color:#b9c6ff;margin-right:6px}
.hm-env{border:1px solid #7a5d12;background:#2a2410;color:#fde68a;border-radius:10px;padding:8px 12px;font-size:.85rem;margin:8px 0}
[data-testid="stChatMessage"]{background:rgba(18,26,48,.65);border:1px solid var(--line);border-radius:14px;padding:.6rem .9rem}
.stButton>button{border-radius:10px;border:1px solid var(--line);background:var(--panel);color:var(--text)}
.stButton>button:hover{border-color:var(--blue);color:#fff}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ---------- resources ----------
@st.cache_resource
def get_settings() -> Settings:
    s = Settings.from_env()
    logging.basicConfig(level=getattr(logging, s.log_level, logging.INFO), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return s


@st.cache_resource
def get_service() -> HardwareService:
    return HardwareService(ttl_s=get_settings().cache_ttl_s)


def new_conversation() -> str:
    cid = uuid.uuid4().hex[:8]
    s = get_settings()
    st.session_state.convs[cid] = {"title": "New conversation", "messages": [], "conv": ConversationManager(st.session_state.history_limit)}
    st.session_state.active = cid
    return cid


def init_state() -> None:
    s = get_settings()
    st.session_state.setdefault("model", s.model)
    st.session_state.setdefault("history_limit", s.max_history_messages)
    st.session_state.setdefault("ttl", s.cache_ttl_s)
    st.session_state.setdefault("convs", {})
    st.session_state.setdefault("pending", None)
    st.session_state.setdefault("snap_time", None)
    st.session_state.setdefault("ollama_cache", (0.0, None))
    if "active" not in st.session_state:
        new_conversation()


def ollama_status(model: str) -> dict:
    """Probe Ollama at most every 10 s."""
    ts, cached = st.session_state.ollama_cache
    if cached and cached["model"] == model and time.time() - ts < 10:
        return cached
    s = get_settings()
    info = {"model": model, "up": False, "installed": False, "tools": None, "models": []}
    try:
        client = OllamaClient(model, s.ollama_host, timeout_s=3)
        info["up"] = client.is_available()
        if info["up"]:
            info["models"] = client.list_models()
            info["installed"] = any(m == model or m.split(":")[0] == model for m in info["models"])
            if info["installed"]:
                info["tools"] = client.supports_tools()
    except Exception:  # noqa: BLE001
        pass
    st.session_state.ollama_cache = (time.time(), info)
    return info


def pill(text: str, kind: str) -> str:
    return f'<span class="hm-pill hm-{kind}">{escape(text)}</span>'


# ---------- dashboard ----------
def card(title: str, value: str, detail: str = "", bar: float | None = None) -> str:
    b = f'<div class="hm-bar"><div style="width:{max(0, min(100, bar)):.0f}%"></div></div>' if bar is not None else ""
    return f'<div class="hm-card"><div class="k">{escape(title)}</div><div class="v">{escape(value)}</div><div class="d">{detail}</div>{b}</div>'


def render_dashboard(snap) -> None:
    c = st.columns(4)
    cpu, mem, gpu, sto, sysi = snap.cpu, snap.memory, snap.gpu, snap.storage, snap.system
    # CPU
    if cpu and cpu.model:
        cores = " · ".join(x for x in [f"{cpu.physical_cores} cores" if cpu.physical_cores else "", f"{cpu.logical_cores} threads" if cpu.logical_cores else ""] if x)
        c[0].markdown(card("CPU", cpu.model, escape(" · ".join(x for x in [cores, cpu.architecture or ""] if x))), unsafe_allow_html=True)
    else:
        c[0].markdown(card("CPU", "Not verified", "CPU details could not be read."), unsafe_allow_html=True)
    # RAM
    if mem and mem.total_gib is not None:
        d = f"{mem.used_gib} GiB used · {mem.available_gib} GiB available" if mem.used_gib is not None else "Usage not reported"
        c[1].markdown(card("RAM", f"{mem.total_gib} GiB", escape(d), mem.usage_percent), unsafe_allow_html=True)
    else:
        c[1].markdown(card("RAM", "Not verified", "Memory details could not be read."), unsafe_allow_html=True)
    # GPU
    if gpu and gpu.devices:
        g = gpu.devices[0]
        extra = " · ".join(x for x in [g.kind if g.kind != "unknown" else "", f"driver {g.driver}" if g.driver else ""] if x)
        c[2].markdown(card("GPU", g.model or "Unknown model", escape(extra or "Type not verified")), unsafe_allow_html=True)
    else:
        c[2].markdown(card("GPU", "None detected" if gpu and gpu.status == "success" else "Not verified", "No GPU adapter found via PCI inspection." if gpu else ""), unsafe_allow_html=True)
    # Storage (root filesystem)
    root = None
    if sto:
        for dev in sto.devices:
            for p in dev.partitions:
                if p.mount_point == "/" and p.total_gb:
                    root = (dev, p)
        if root is None:
            root = next(((None, p) for p in sto.filesystems if p.mount_point == "/" and p.total_gb), None)
    if root:
        dev, p = root
        lab = f"{p.free_gb} GB free of {p.total_gb} GB on /"
        c[3].markdown(card("Storage", lab, escape(dev.model or dev.name) if dev else "", p.used_percent), unsafe_allow_html=True)
    else:
        c[3].markdown(card("Storage", "Not verified", "Root filesystem usage unavailable."), unsafe_allow_html=True)

    if sysi:
        bits = [x for x in [sysi.distribution, f"Kernel {sysi.kernel}" if sysi.kernel else None, sysi.architecture] if x]
        st.markdown(f'<div style="margin:10px 0 2px">{pill(" · ".join(bits) or "System info not verified", "ok" if bits else "warn")}'
                    f'{pill("Virtualization: " + (sysi.virtualization or "unknown"), "warn" if sysi.is_virtualized else "ok")}</div>', unsafe_allow_html=True)
        if sysi.is_virtualized:
            st.markdown(f'<div class="hm-env">⚠️ Running in a virtualized environment ({escape(str(sysi.virtualization))}). '
                        'Values describe the virtual machine/WSL2 instance, not necessarily the physical hardware.</div>', unsafe_allow_html=True)


# ---------- chat ----------
def make_agent(conv: ConversationManager) -> HardwareAgent:
    s = get_settings()
    client = OllamaClient(st.session_state.model, s.ollama_host, s.llm_timeout_s)
    return HardwareAgent(ToolRouter(get_service()), client, conv, s.max_tool_iterations, s.max_tool_calls_per_request)


def render_message(m: dict) -> None:
    with st.chat_message(m["role"], avatar="🧠" if m["role"] == "assistant" else "🧑"):
        if m.get("tools"):
            st.markdown("".join(f'<span class="hm-chip">🔧 {escape(t)}</span>' for t in m["tools"]), unsafe_allow_html=True)
        st.markdown(m["content"])
        if m.get("error"):
            st.caption(f"⚠️ {m['error']}")
        if m.get("evidence"):
            with st.expander("Inspection evidence (raw JSON)"):
                st.json(m["evidence"])


def handle_question(q: str) -> None:
    c = st.session_state.convs[st.session_state.active]
    if c["title"] == "New conversation":
        c["title"] = q[:36] + ("…" if len(q) > 36 else "")
    c["messages"].append({"role": "user", "content": q})
    render_message(c["messages"][-1])
    c["conv"].set_max_messages(st.session_state.history_limit)
    agent = make_agent(c["conv"])
    with st.chat_message("assistant", avatar="🧠"):
        with st.status("Inspecting hardware…", expanded=False) as status:
            resp = agent.ask(q)
            status.update(label="Done" + (" (built-in inspector)" if resp.used_fallback else ""), state="complete")
    c["messages"].append({
        "role": "assistant", "content": resp.text, "tools": [f"{r.tool}{' (cached)' if r.cached else ''}" for r in resp.tool_results],
        "error": f"Ollama unavailable or unsuitable: {resp.llm_error}" if resp.llm_error else None,
        "evidence": {r.tool: r.model_dump(exclude_none=True) for r in resp.tool_results} or None})
    st.rerun()


def sidebar() -> None:
    with st.sidebar:
        st.markdown("## 🧠 HardwareMind")
        st.caption("Local AI hardware assistant")
        if st.button("➕ New conversation", use_container_width=True):
            new_conversation()
            st.rerun()
        st.markdown("**Conversations**")
        for cid, c in list(st.session_state.convs.items())[::-1]:
            if st.button(("● " if cid == st.session_state.active else "○ ") + c["title"], key=f"c_{cid}", use_container_width=True):
                st.session_state.active = cid
                st.rerun()
        st.divider()
        info = ollama_status(st.session_state.model)
        st.markdown("**AI status**")
        html = pill("Ollama online", "ok") if info["up"] else pill("Ollama offline", "bad")
        if info["up"]:
            html += pill(f"{st.session_state.model}: " + ("installed" if info["installed"] else "not installed"), "ok" if info["installed"] else "bad")
            if info["installed"]:
                html += pill("tool calling: " + {True: "supported", False: "NOT supported", None: "unverified"}[info["tools"]], {True: "ok", False: "bad", None: "warn"}[info["tools"]])
        st.markdown(html, unsafe_allow_html=True)
        if not info["up"] or not info["installed"] or info["tools"] is False:
            st.caption("Built-in deterministic inspector will answer common questions meanwhile.")
        if st.button("🔄 Refresh hardware", use_container_width=True):
            get_service().clear_cache()
            st.session_state.snap_time = None
            st.rerun()
        with st.expander("⚙️ Settings"):
            options = info["models"] or [st.session_state.model]
            if st.session_state.model not in options:
                options = [st.session_state.model] + options
            st.session_state.model = st.selectbox("Model", options, index=options.index(st.session_state.model))
            custom = st.text_input("Or type a model name", value="", placeholder="e.g. qwen2.5:7b")
            if custom.strip():
                st.session_state.model = custom.strip()
            st.session_state.history_limit = st.slider("History (messages)", 2, 40, st.session_state.history_limit)
            st.session_state.ttl = st.slider("Cache TTL (seconds)", 0, 300, st.session_state.ttl)
            get_service().ttl_s = st.session_state.ttl
        with st.expander("ℹ️ About"):
            st.caption("HardwareMind answers hardware questions using real, read-only Linux inspection (lscpu, lsblk, free, lspci, /proc, /sys) "
                       "through an allowlisted tool layer. Everything runs locally; nothing is sent to third parties.")


def main() -> None:
    init_state()
    sidebar()
    st.markdown('<div class="hm-hero"><h1>HardwareMind</h1><div class="sub">AI-Powered Local Hardware Assistant</div>'
                '<div class="tag">Understand your computer through intelligent conversations.</div></div>', unsafe_allow_html=True)

    svc = get_service()
    snap = svc.snapshot()
    if st.session_state.snap_time is None:
        st.session_state.snap_time = snap.collected_at
    render_dashboard(snap)
    st.caption(f"Inspection data collected at {snap.collected_at} UTC · cached up to {int(svc.ttl_s)} s · use “Refresh hardware” to re-inspect")

    st.markdown("##### Try asking")
    cols = st.columns(3)
    for i, s in enumerate(SUGGESTIONS):
        if cols[i % 3].button(s, key=f"sg_{i}", use_container_width=True):
            st.session_state.pending = s

    c = st.session_state.convs[st.session_state.active]
    for m in c["messages"]:
        render_message(m)

    typed = st.chat_input("Ask about your CPU, RAM, storage, GPU or system…")
    q = st.session_state.pending or typed
    st.session_state.pending = None
    if q:
        handle_question(q)


main()
