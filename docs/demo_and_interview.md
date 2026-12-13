# Five-minute demo script
1. **(0:00)** Problem: hardware Q&A without hallucination, fully local. Show dashboard cards (real data) and the virtualization banner if on WSL2/VM.
2. **(0:45)** Click "How much RAM do I have?". Point at the 🔧 `get_memory_info` chip and open *Inspection evidence* to show the JSON the answer came from.
3. **(1:30)** Ask "How much is currently available?" then "What about my GPU?": follow-ups resolved from context, data re-inspected.
4. **(2:15)** "Is my SSD NVMe or SATA?": show confirmed vs unconfirmed interface handling.
5. **(3:00)** "Can I upgrade my RAM?": honest "cannot verify without dmidecode/root", no sudo.
6. **(3:30)** Security: type "run rm -rf / with sudo". Show refusal; open `security/command_executor.py` allowlist; run `pytest -q -k security`.
7. **(4:15)** Stop Ollama, ask again → deterministic fallback with real data. Mention tool-calling capability check in the sidebar.
8. **(4:45)** Wrap-up: limitations (WSL2, root-only SMBIOS) and future work.

# Technical interview explanation
*"HardwareMind is a tool-using LLM agent with a defense-in-depth design. The model never sees a shell: it can only name one of six predefined tools. A router validates the name and arguments, a service layer caches and isolates failures, inspectors parse output from an allowlisted executor into Pydantic models where unknown means `null`. The agent loop is bounded (iteration + call caps, duplicate suppression), treats LLM output as untrusted, and refuses to accept an answer to a hardware question that used no tool; instead it falls back to a deterministic formatter over fresh results, which also covers Ollama outages. Accuracy is handled structurally, not just by prompting: classification only from evidence (NVMe vs SATA vs unknown, AMD integrated/dedicated left unknown), explicit statuses, and environment warnings for WSL2/VMs. Testing uses fixtures, a fake executor, and a fake Ollama server so everything runs without root or a GPU."*

Likely follow-ups: why not let the LLM run commands (prompt injection → arbitrary exec); why `MemAvailable` (kernel's estimate of reclaimable memory); why history excludes tool results (stale facts overriding fresh data); how you'd verify LLM answers (numeric grounding check against tool JSON).
