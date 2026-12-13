# Architecture

```mermaid
flowchart TD
    U[User] --> UI[app.py: Streamlit UI]
    UI --> CM[agent/conversation.py: bounded history, topic memory]
    CM --> AG[agent/agent.py: tool-calling loop]
    AG <--> LLM[agent/llm.py: Ollama client]
    AG -->|name + args| TR[agent/tool_router.py: validate + dispatch]
    TR --> SVC[hardware/service.py: TTL cache, ToolResult envelope]
    SVC --> INS[hardware/*.py inspectors]
    INS --> SEC[security/command_executor.py]
    SEC --> OS[(lscpu, lsblk, free, lspci, uname, dmidecode, /proc, /sys)]
    INS --> M[models/hardware_schema.py]
    M --> SVC --> TR --> AG
    AG -.LLM unavailable.-> FB[agent/fallback.py]
    FB --> TR
```

## Layers and responsibilities
| Layer | Responsibility | Trust boundary |
|---|---|---|
| UI | Render dashboard/chat; never inspects hardware directly except via service snapshot | user input is plain text |
| Conversation | Keeps ≤N user/assistant messages + last topics; resolves "it/that/what about" | stores no tool data |
| Agent | Runs LLM↔tool loop with caps; decides fallback | **LLM output is untrusted** |
| Router | Allowlists tool names, validates args | rejects everything else |
| Service | Cache (TTL, refresh), error isolation, virtualization warnings | |
| Inspectors | Parse command output → Pydantic models; never invent values | |
| Security | Allowlisted argv execution + read-only file access | only place that spawns processes |

## Tool-calling workflow
1. User asks a question. `ConversationManager.resolve_topics` guesses topics (used for context hints and enforcement; not for restricting the model).
2. Agent sends system prompt + bounded history + tool schemas to Ollama.
3. If the model returns `tool_calls`, each is passed to `ToolRouter.execute` (validated; invalid → error `ToolResult` fed back to the model). Identical repeated calls are skipped; at most `max_tool_calls` run; at most `max_iterations` LLM rounds happen. After the budget, the model is asked once to finalize without tools.
4. Tool results are returned to the model as `role: tool` JSON; the model writes the answer.
5. If the model answers a hardware question **without** calling a tool, it is nudged once; if it still doesn't, the deterministic fallback answers from real data.
6. If Ollama is unreachable, malformed, or the model lacks tool support, the fallback answers from fresh inspection results (`refresh=True`).

## Status model
`success` (core data present) · `partial` (some core fields missing) · `unavailable` (no source readable) · `permission_denied` · `error`. Unknown values are `null`, never defaults. Optional details (e.g. DIMM info) carry their own sub-status (`modules_status`) and a `notes` explanation.

## Design decisions
- **Units:** RAM in GiB (what Linux reports); storage in decimal GB (how drives are sold).
- **`MemAvailable` based usage:** used = total − available.
- **Interface classification** only from evidence (`TRAN`, device-name prefix); otherwise `unknown`.
- **Cache TTL (default 30 s)** keeps chat fast while "Refresh hardware" and the fallback force re-inspection.
