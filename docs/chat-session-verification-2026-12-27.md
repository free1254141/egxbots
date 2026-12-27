# Chat session context and evidence checks

This note summarizes the local session-context and tool-evidence changes for maintainers. It describes the implementation and offline checks; it makes no deployment claim.

## Responsibilities

- `api/agentic_chat/session_memory.py` validates versioned `chat_state_v1` data. It allowlists compact task fields and can retain the first complete, single-currency portfolio-view snapshot. It strips identity and authority-like fields. Rendered snapshot context is explicitly historical and context only.
- `api/agentic_chat/task_planning.py` prepares a bounded resolver input from recent turns and the latest user request. Resolver output passes through the task allowlist; invalid output falls back to sanitized prior task context. This context cannot authorize tools or portfolio writes.
- `api/agentic_chat/tool_evidence.py` rejects malformed or mismatched stock evidence before synthesis, including invalid financial numbers and symbol mismatches for stock and level tools. It does not prove every natural-language interpretation or replace the output guard.
- `api/agentic_chat/level_evidence.py`, called by `output_guard.py`, checks numeric support and resistance claims against the canonical levels returned in this turn. It scopes checks by symbol and level kind, handles Markdown rows and Arabic digits, replaces unsupported values in place, and returns a warning so the reply is not cached. Portfolio counts, prices, and text that only says levels are unavailable remain intact.

## Trust and persistence boundaries

Structured task context is a bounded interpretation aid, never an authorization signal. Assistant prose and legacy transcript text are not promoted into verified portfolio snapshots or write permission. Current portfolio questions still need current tool evidence, and mutations still pass the existing confirmation path.

For web chat, the router restores state only from assistant messages scoped by both `session_id` and `user_id`, and stores validated nonempty state in assistant message metadata. Anonymous placeholder users and missing session IDs do not persist it. Private Telegram chat uses owner and session identifiers on its bounded history anchor; the database fallback filters the same owner, session, assistant role, and `telegram_private` source. A legacy row without valid versioned state does not become trusted structured context.

These checks have bounded scope. The task resolver remains a model call whose result is sanitized, not a source of market facts. The level guard handles explicit numeric support/resistance claims; other factual claims remain under their existing guards and tool-evidence checks. A previous snapshot may be stale and is labeled accordingly in context.

## Regression checks

Focused regressions live in `api/tests/test_session_memory.py`, `api/tests/test_private_session_memory.py`, `api/tests/test_trial_answer_outcome.py`, `api/tests/test_tool_evidence.py`, `api/tests/test_level_evidence.py`, the portfolio confirmation suites, and `tests/test_chat_completion_contract.py`.

Merged against the HF runtime revision `377bbfdac9dff093c874976b0bd779e909377c77` (GitHub main base `b54bda8207a73fb3005f85ca685299fec5b3dca9`). The final release candidate passed the full 50-suite offline gate: 624 passed, zero failures, three dependency deprecation warnings (67.66 seconds). Compilation covered 86 Python files, the HF manifest covered 36 modules, and architectural contracts passed. The gate now includes the Sameh preference and simulation regressions. The first run had three harness-only failures because AnyIO's pytest plugin was disabled; explicitly enabling that plugin resolved them and the entire gate was rerun. Outbound sockets were blocked and synthetic credentials were used. Live deployment and model behavior require separate verification.
