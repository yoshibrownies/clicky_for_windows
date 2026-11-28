# Subscription backend (pay with your Claude subscription instead of API credits)

## Why
Yoshi doesn't want to pay for API credits per question. His Claude Pro/Max subscription already covers Claude Code,
so Clicky should be able to answer through it, and switch back to the API keys (Worker) easily.

## Goals
- Tray menu "Pay with": **Subscription** / **API key**. Starting choice from `.env`: `CLICKY_BACKEND=subscription|api`
  (default `api`, so nothing changes until chosen).
- Subscription mode answers through the official `claude` CLI on this PC (headless `claude -p`), same prompt,
  screenshots, history and streaming behaviour as today.
- The rest of Clicky doesn't know which backend answered (same TextDelta / StreamFinished events).

## Non-goals / anti-goals
- Never extract the Claude Code login token or call Anthropic directly with it (against Anthropic's terms).
- Never fall back to paid API credits silently. If the subscription fails, Clicky says why (e.g. "Claude sign-in expired:
  run claude auth login") and stays on Subscription.
- No Worker changes. No GPT in subscription mode.

## Approaches (Yoshi picked A)
- **A. Fresh CLI per question, one spare pre-started** (picked): clean per-question context, history stays Clicky's own;
  the ~3.5 s startup is paid before the question.
- B. One long-running CLI conversation: faster later turns but duplicates history (breaks "history = what you heard")
  and keeps old screenshots in context. Rejected.
- C. Auto-fallback subscription → API: risks silent spending. Rejected.

## Design
- `clicky/claude_cli_client.py`: builds the CLI command and stream-json input; parses stream-json output into
  TextDelta / StreamFinished; maps errors (not signed in, usage limit, CLI missing) to ChatStreamError with a
  plain message.
  - Command: `claude -p --input-format stream-json --output-format stream-json --include-partial-messages --verbose
    --tools "" --strict-mcp-config --setting-sources "" --no-session-persistence --system-prompt <Clicky prompt>
    --model <model> --effort <effort>`, run from a neutral folder (`%LOCALAPPDATA%\Clicky\cli`) so no project
    CLAUDE.md loads. The prompt goes through a file if it's too long for the Windows command line.
  - Input: one user message = Clicky's history turns flattened into the message plus this turn's screenshots + transcript
    (the CLI takes one new turn per process; history is passed as labelled text, which is all Clicky keeps anyway).
  - Spare process: started on the asyncio loop at startup and after each use, with the current model/effort; thrown
    away and restarted if model or effort changes. Killed on Esc / interrupt and on quit.
- `config.py`: `CLICKY_BACKEND`, `SUBSCRIPTION_MODELS` (Opus 5.5, Sonnet 5.5, Haiku 5.5). `CLICKY_WORKER_URL` is still
  required (transcription token, ElevenLabs).
- `services.stream_reply` picks the CLI client when the backend is subscription; controller builds the Claude request
  body as now and the CLI client converts it.
- Tray: "Pay with" submenu; the Model menu shows the models for the chosen backend; switching backend picks that
  backend's first model if the current one doesn't fit.
- Tests with a fake CLI process (no real CLI or network). `test_end_to_end.py` unchanged.

## Left to the builder / to verify live
- Which plugins/hooks still load under `--setting-sources ""` (probe showed 4 plugins) and whether they add context or
  delay; disable further if possible.
- Real time-to-first-word with a warm spare, against the 15 s rule. Needs Yoshi to run `claude auth login` first.
- Whether the CLI accepts the screenshots as base64 image blocks over stream-json (expected yes; probe blocked by the
  expired login).
