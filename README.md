# 🧠 HardwareMind: AI-Powered Local Hardware Q&A Assistant
🚀 Live Demo

Try HardwareMind here:https://hardwaremind-kuzdudsry8hcxtgw3kugiq.streamlit.app/

Ask your Linux machine questions in plain English ("Is my SSD NVMe?", "What about my GPU?") and get answers built from **real, read-only system inspection**, never from the model's imagination. Runs 100% locally with [Ollama](https://ollama.com).

## 1. Introduction
HardwareMind combines an LLM agent with a hardened tool layer. The model chooses *which* predefined inspection tools to call; a router validates the request; a security layer runs only allowlisted read-only commands; results are normalized into Pydantic-validated JSON; the model then explains them in natural language.

## 2. Problem statement
Hardware questions are answered today by memorizing `lscpu`/`lsblk`/`lspci` flags or trusting a chatbot that may hallucinate specs. Users need accurate answers that clearly separate **confirmed**, **unknown** and **unavailable** information, without sending private hardware details to the cloud.

## 3. Objectives
Natural-language chat · real-time inspection · intelligent tool selection · secure read-only execution · structured data · CPU/RAM/GPU/storage/OS detection · verifiable upgrade info only · follow-ups · graceful degradation · local-only AI · privacy-first · tested and documented.

## 4. Features
- Six tools: `get_cpu_info`, `get_memory_info`, `get_storage_info`, `get_gpu_info`, `get_system_info`, `get_all_hardware_info`
- Ollama native tool calling with iteration/call caps, duplicate-call suppression, malformed-response handling
- **Deterministic fallback** that answers from real inspection results when Ollama is down / model lacks tool support
- NVMe vs SATA vs unknown handled honestly; virtual disks never labelled as physical SSDs
- Permission-aware (`dmidecode` never run with sudo; reported as unavailable)
- WSL2/VM detection with explicit warnings
- Hardware snapshot cache with TTL + manual refresh
- Streamlit dashboard: summary cards, chat, tool chips, raw-JSON evidence expander, model/Ollama status

## 5. Technology stack
Python 3 · Pydantic v2 · psutil · Streamlit · Ollama (Python client) · pytest + unittest.mock.

## 6. Architecture
```mermaid
flowchart TD
    U[User] --> UI[Streamlit chat UI]
    UI --> CM[Conversation manager]
    CM --> AG[AI agent / LLM via Ollama]
    AG -->|tool request| TR[Custom tool router]
    TR --> SV[Validation: tool name + args]
    SV --> SVC[Hardware service + TTL cache]
    SVC --> SEC[Secure command executor: allowlist]
    SEC --> INS[CPU / Memory / Storage / GPU / System inspectors]
    INS --> J[Pydantic models → structured JSON]
    J --> TR
    TR -->|tool result| AG
    AG --> A[User-friendly answer]
    AG -.Ollama down.-> FB[Deterministic fallback from real results]
    FB --> A
```
Details: [docs/architecture.md](docs/architecture.md) · [docs/api_design.md](docs/api_design.md) · [docs/testing.md](docs/testing.md).

## 7. Folder structure
```
hardwaremind/
├── app.py  config.py  requirements.txt  pytest.ini  .env.example  .gitignore  README.md
├── hardware/   cpu.py memory.py storage.py gpu.py system_info.py service.py
├── agent/      llm.py tool_router.py prompts.py conversation.py agent.py fallback.py
├── security/   command_executor.py
├── models/     hardware_schema.py
├── tests/      fixtures.py test_*.py
└── docs/       architecture.md api_design.md testing.md demo_and_interview.md
```

## 8. Installation (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip pciutils util-linux procps
# optional, for slot/module details (needs root, which HardwareMind will NOT use):
sudo apt install -y dmidecode

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```
`pciutils` provides `lspci`; without it GPU detection falls back to sysfs IDs only.

## 9. Ollama setup
```bash
curl -fsSL https://ollama.com/install.sh | sh     # installs and starts the service
ollama pull llama3.1:8b                            # a tool-calling capable model
ollama list                                        # verify
```
**Windows 11 + WSL2:** install Ubuntu in WSL2 (`wsl --install -d Ubuntu`), then either install Ollama inside Ubuntu (commands above) *or* install Ollama for Windows and set `OLLAMA_HOST=http://<windows-host-ip>:11434` (mirrored networking makes `127.0.0.1` work). Run the app inside WSL2.

## 10. Model configuration
Set `HARDWAREMIND_MODEL` (env or `.env`) or pick/type a model in the sidebar **Settings**. Good choices: `llama3.1:8b` (default), `qwen2.5:7b`, `llama3.2:3b` (lighter). The sidebar shows whether the model is installed and whether Ollama reports **tool-calling** capability; if not, answers come from the deterministic inspector. See `.env.example` for all options (cache TTL, history size, tool-call limits, log level).

## 11. Running
```bash
source .venv/bin/activate
streamlit run app.py          # opens http://localhost:8501
```
Ollama must be running independently (`ollama serve` if not started as a service).

## 12. Example questions
How much RAM do I have? · How many CPU cores are available? · Which processor is installed? · Is my SSD NVMe? · Which GPU is installed? · How much storage is free? · What operating system am I running? · Can I upgrade my RAM? · *(follow-up)* What about my GPU? · Show all hardware specifications.

## 13. Security implementation
- **LLM never touches a shell.** It can only name one of six predefined tools; names and arguments (only optional `refresh: bool`) are validated.
- **Strict allowlist** (`lscpu, lsblk, free, lspci, uname, dmidecode`), each with an argument allowlist and value regexes; fixed absolute paths; `shell=False`; timeouts; bounded output; minimal environment (`LC_ALL=C`, fixed `PATH`).
- **No privilege escalation.** No sudo/pkexec; `dmidecode` failure is reported as `permission_denied`.
- **Read-only file access** limited to `/proc`, `/sys`, `/etc/os-release` with path normalization (blocks `..` traversal).
- **Privacy:** no serial numbers/UUIDs/hostname collected; logs record metadata only (command, status, duration, size); nothing leaves the machine unless you point `OLLAMA_HOST` elsewhere; no persistence of hardware data (in-memory cache only).
- **Anti-hallucination:** system prompt rules; the agent refuses to trust a model answer to a hardware question that used no tool (falls back to real data); history stores text only, never old tool results.

## 14. Testing
```bash
source .venv/bin/activate
pytest -q
```
118 tests; no root needed; subprocess output is mocked; no dangerous commands are executed. Includes a fake Ollama HTTP server exercising the real client. See [docs/testing.md](docs/testing.md) for the manual checklist.

## 15. Known limitations
- Maximum RAM / free slots / module speeds need `dmidecode` (root) and are often absent in VMs/WSL2; HardwareMind reports them as unknown rather than guessing. It will not give upgrade recommendations without that evidence.
- SSD/HDD detection relies on the kernel's `rotational` flag; behind some RAID controllers or in VMs it is unreliable (virtual disks are labelled `virtual`).
- Integrated vs dedicated is only asserted with evidence (NVIDIA ⇒ dedicated; Intel at 00:02.0 ⇒ integrated); AMD is left `unknown`. VRAM is only shown when the kernel exposes it (e.g. amdgpu).
- Under **WSL2** the Windows GPU appears via `/dev/dxg` (not PCI) and disks/CPU/RAM reflect the VM.
- Answer quality of the LLM depends on the model; small models may need the fallback. Final LLM text is not programmatically fact-checked against tool JSON (see future work).
- Linux only (no macOS/Windows-native inspectors).

## 16. Future improvements
Post-hoc numeric grounding check of LLM answers against tool JSON · NVIDIA/AMD vendor tools (`nvidia-smi`, `rocm-smi`) as optional extra tools · battery/thermal/network inspectors · streaming responses · export a hardware report · optional polkit-based, user-approved privileged read of SMBIOS · richer upgrade-compatibility knowledge base keyed on verified model numbers.
