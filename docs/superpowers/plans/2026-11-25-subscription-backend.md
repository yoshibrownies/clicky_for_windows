# Subscription Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tray "Pay with: Subscription / API key" switch; Subscription answers through the local `claude` CLI.

**Architecture:** New `clicky/claude_cli_client.py` turns the existing Claude request body into a `claude -p` stream-json
run and yields the same TextDelta/StreamFinished events. `WorkerServices` holds the current backend and a pre-started
spare CLI process; `stream_reply` routes by backend. Tray + `app.py` wire the switch.

**Tech Stack:** Python 3.13, asyncio subprocesses, PySide6, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-subscription-backend-design.md`

## Global Constraints
- `CLICKY_BACKEND` values `subscription` | `api`, default `api`.
- Never read or pass the Claude Code login token; only run the `claude` executable. No API keys anywhere.
- Never fall back to the Worker when the subscription fails: raise `ChatStreamError` with a plain message.
- No Worker changes; `tests/test_end_to_end.py` keeps passing unchanged.
- Subscription models: `claude-opus-5-5` "Claude Opus 5.5", `claude-sonnet-5-5` "Claude Sonnet 5.5", `claude-haiku-5-5` "Claude Haiku 5.5".
- Asyncio work on AsyncRunner's loop; Qt only on GUI thread (AGENTS.md).

## Review Focus
- `claude` not installed / not on PATH (also `~/.local/bin/claude.exe`) → spoken error "Claude Code isn't installed", no crash.
- Login expired (`Failed to authenticate` result text) → message says to run `claude auth login`.
- Usage limit hit (result `is_error` with limit text) → message says the subscription limit is reached; no Worker call.
- Esc mid-answer → CLI process killed (no orphan `claude.exe`).
- Model/effort changed while a spare waits → spare discarded, next question uses the new settings.

---

### Task 1: Settings

**Files:** Modify `clicky/config.py`; Test `tests/test_config.py`

**Produces:** `BACKENDS = ("api", "subscription")`, `DEFAULT_BACKEND = "api"`, `SUBSCRIPTION_MODELS: dict[str, str]`,
`Settings.backend: str = DEFAULT_BACKEND`, `models_for_backend(backend: str) -> dict[str, str]`
(`AVAILABLE_MODELS` for api, `SUBSCRIPTION_MODELS` for subscription).

- [ ] Tests: `test_backend_defaults_to_api`, `test_backend_subscription_read_case_insensitive` (`"Subscription"` → `"subscription"`),
  `test_bad_backend_raises_config_error`, `test_models_for_backend` (subscription keys all start `claude-`; api == AVAILABLE_MODELS).
- [ ] Run `.venv\Scripts\python -m pytest tests/test_config.py -q` → FAIL.
- [ ] Implement in `load_settings` (same pattern as `CLICKY_VOICE`).
- [ ] Rerun → PASS. Commit `feat(config): CLICKY_BACKEND and subscription models`.

### Task 2: CLI client (pure parts + stream)

**Files:** Create `clicky/claude_cli_client.py`; Test `tests/test_claude_cli_client.py`

**Consumes:** `build_chat_request_body` output shape, `TextDelta`, `StreamFinished`, `ChatStreamError` from `claude_client.py`.

**Produces:**
- `find_claude_executable() -> str | None` (`shutil.which("claude")`, else `~/.local/bin/claude.exe` if it exists).
- `build_cli_command(executable: str, *, model: str, effort: str, system_prompt_file: Path) -> list[str]` — flags exactly as
  the spec's command, with `--system-prompt-file <path>` (check `claude --help`; fall back to `--system-prompt` text if no file flag).
- `build_cli_input(request_body: dict) -> bytes` — one JSON line `{"type":"user","message":{"role":"user","content":[...]}}`:
  first a text block `"Earlier conversation:\nUser: …\nYou: …"` (omitted when no history), then the body's last user content blocks unchanged.
- `parse_cli_event(line: bytes) -> TextDelta | StreamFinished | ChatStreamError | None` — `stream_event` with
  `text_delta` → TextDelta; `result` success → StreamFinished(stop_reason or "end_turn"); `result` with `is_error` →
  ChatStreamError via `friendly_cli_error(text)`; other lines/invalid JSON → None.
- `friendly_cli_error(text: str) -> str` — "authenticate"/"login" → "Claude sign-in expired: run claude auth login in a terminal.";
  "limit" → "Your Claude subscription limit is reached for now."; else `"Claude Code failed: " + text[:200]`.
- `CliProcess` (wraps `asyncio.subprocess.Process`, records model/effort) and
  `async start_cli_process(executable, model, effort, workdir: Path, system_prompt: str) -> CliProcess`
  (writes the prompt file in workdir, starts with stdin/stdout/stderr PIPE, `creationflags=CREATE_NO_WINDOW`, cwd=workdir).
- `async stream_cli_chat(process: CliProcess, request_body: dict) -> AsyncIterator[ChatStreamEvent]` — write input, close stdin,
  yield parsed events, exactly one StreamFinished; raise ChatStreamError if stdout ends without a result; kill the process in `finally`
  (covers cancellation from Esc).

- [ ] Tests (fake stream-json lines, a fake process object with `stdin`/`stdout`/`kill`/`wait`):
  `test_command_has_no_tools_and_no_persistence` (`"--tools", ""`, `--no-session-persistence`, `--strict-mcp-config`, `--model`, `--effort` present);
  `test_input_flattens_history_and_keeps_images` (image block base64 unchanged, history text contains "User: hi" and "You: hello");
  `test_input_without_history_has_no_earlier_block`;
  `test_parse_text_delta`, `test_parse_result_success`, `test_parse_login_error_message`, `test_parse_limit_error_message`, `test_parse_ignores_junk`;
  `test_stream_yields_text_then_one_finished`, `test_stream_without_result_raises`, `test_stream_kills_process_on_cancel`;
  `test_find_executable_returns_none_when_missing` (monkeypatch which + home).
- [ ] Run → FAIL. Implement. Run → PASS. Commit `feat: claude CLI client for subscription answers`.

### Task 3: Services routing + spare process

**Files:** Modify `clicky/services.py`; Test `tests/test_services_backend.py`

**Consumes:** Task 1 settings; Task 2 functions.

**Produces:** `WorkerServices.backend` (str), `set_backend(backend: str) -> None`, `async prepare_cli(model: str, effort: str) -> None`
(starts a spare if backend is subscription and none matches model/effort; kills a mismatched one), `stream_reply` routes:
subscription → takes the spare (or starts one now), then schedules `prepare_cli` for the next question after the stream ends;
raises ChatStreamError("Claude Code isn't installed…") when `find_claude_executable()` is None. `aclose` kills the spare.
Workdir `%LOCALAPPDATA%\Clicky\cli` (created). Constructor gains optional `start_process` hook for tests.

- [ ] Tests with a fake `start_process`: `test_api_backend_uses_worker` (existing route untouched),
  `test_subscription_uses_spare_and_prepares_next`, `test_mismatched_spare_is_replaced`, `test_missing_cli_raises_clear_error`,
  `test_set_backend_api_kills_spare`.
- [ ] Run → FAIL. Implement. Full suite `.venv\Scripts\python -m pytest -q` → PASS. Commit `feat(services): route answers to the claude CLI on subscription`.

### Task 4: Tray + wiring

**Files:** Modify `clicky/tray.py`, `clicky/app.py`; Test `tests/test_gui_smoke.py`, `tests/test_app_helpers.py`

**Produces:** `ClickyTray(..., backends: Mapping[str,str] | None, selected_backend: str)`, signal `backend_selected(str)`,
`ClickyTray.set_models(models: Mapping[str,str], selected_model: str) -> None` (rebuilds the Model submenu).
Labels: "Pay with" → "Subscription (no API credits)" / "API key". `app.py`: `choose_model_for_backend(backend, current_model) -> str`
(current if in `models_for_backend(backend)` else its first key); on `backend_selected`: `runner.submit` → `services.set_backend`,
`controller.set_model(new)`, `tray.set_models(...)`, then `runner.submit(services.prepare_cli(model, effort))`; also prepare on
model/effort change and at startup.

- [ ] Tests: `test_tray_backend_menu_emits` (offscreen, trigger "Subscription" → `["subscription"]`), `test_set_models_replaces_menu`,
  `test_choose_model_for_backend` (gpt on subscription → `claude-opus-5-5`; claude model kept; claude on api → `gpt-6.1-terra`).
- [ ] Run → FAIL. Implement. Full suite + `ruff check .` + `ruff format --check .` → PASS. Commit `feat(tray): Pay with switch`.

### Task 5: Docs + live check

**Files:** Modify `README.md` (settings table row, "Pay with" in the tray row, a "Use your Claude subscription" setup note: install/sign in with `claude auth login`), `AGENTS.md` (one Rules bullet).

- [ ] Write docs. Commit `docs: subscription backend`.
- [ ] After Yoshi runs `claude auth login`: run `scripts/check_drawing.py`-style live probe on subscription (3 questions) and record
  time to first text with a warm spare; check the CLI's `init` event for loaded plugins. Report numbers; no claims without them.
