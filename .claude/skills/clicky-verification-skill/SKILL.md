---
name: clicky-verification-skill
description: Verify Clicky for Windows (Python + PySide6 push-to-talk, screen-aware voice buddy; a tray app with click-through overlays, no web UI). Use to prove a change works before calling it done or merging: the offscreen end-to-end test, a no-cost render of a reply's cards and scenes to PNG, a read-only health check of the live app, and the live model probes. Reach for it whenever you changed anything under clicky/ or the prompt.
---

# Verifying Clicky

Clicky has no URL or CLI: the user holds **Win+Alt**, talks, and sees/hears an answer. Three things can be driven honestly
by an agent, cheapest first. Run from the checkout you are verifying (a worktree is fine). Python is the main checkout's
venv: `$PY = C:\Users\yoshi\Downloads\clicky-windows\.venv\Scripts\python` (worktrees have no venv; set `PYTHONPATH` to the
worktree root so its code is the one imported).

## Setup (paste once per PowerShell session, from the checkout being verified)
```powershell
$PY = "C:\Users\yoshi\Downloads\clicky-windows\.venv\Scripts\python"
$env:PYTHONPATH = (Get-Location).Path
```
Tested 2026-12-09 from a worktree: every command below runs as written and needs no Worker URL, keys or network
(except the live probes in section 3).

## Isolation (read first)
Clicky is single-instance (`QLockFile` `%TEMP%\clicky.lock`). **You cannot start a second copy beside the user's live one**, and
you must never kill or restart it for a proof: the user's session is theirs. Everything below therefore runs offscreen in
its own process (`QT_QPA_PLATFORM=offscreen`, no windows, no mic, no speakers) or reads the live app without touching it.
The live app runs from the **main checkout** on `feat/initial-app`; a worktree's change is not live until merged and
`Restart-Clicky.bat` runs (ask the user before restarting).

## Launch
There is nothing to start for the offscreen drives: no server, no ports, no data dir (tests build their own fakes). The
tests need no Worker URL or keys. Teardown: nothing is left running.
For the *live* app, the user starts it (double-click `Clicky.bat`; logs in a terminal with `$PY -m clicky`). Ready =
the log line `Clicky started (version <commit> (<branch>), ...)` in `%LOCALAPPDATA%\Clicky\clicky.log`, and the tray icon.

## Doctor (run first, read-only)
```powershell
& $PY .claude\skills\clicky-verification-skill\scripts\doctor.py
```
Checks: one Clicky process (or two: the venv launcher plus the app; more means a stray copy), the lock file, the last
start line in the log (Worker URL stripped), that the running commit equals the main checkout's HEAD, and that the Kokoro
voice model exists. Exit 1 on any FAIL. It never reads the settings file or any key. A FAIL on "running build" only means
the live app is behind: fine for offscreen proofs, relevant only if you claim the change is live.

## Drive

### 1. Offscreen end to end (always; free)
```powershell
& $PY -m pytest -q -p no:cacheprovider                    # whole suite, ~1 min
& $PY -m pytest -q -p no:cacheprovider tests/test_end_to_end.py tests/test_controller.py tests/test_gui_smoke.py
& $PY -m ruff check clicky tests scripts ; & $PY -m ruff format --check clicky tests scripts
```
`tests/test_end_to_end.py` is the contract with the Worker and AssemblyAI: real `WorkerServices`, httpx and websockets
against a local fake Worker (`/chat`, `/chat-openai`, `/tts`, `/transcribe-token`) and fake AssemblyAI; only mic,
screens and speaker are fake. `tests/test_controller.py` drives the state machine `idle → listening → processing →
responding → idle` with fake services. Those fakes are the production boundary, so this is a legitimate proof.

### 2. Render what a reply looks like (free, offscreen)
Write a reply with Clicky's tags to a file, then:
```powershell
& $PY .claude\skills\clicky-verification-skill\scripts\render_reply.py --reply reply.txt --out "$env:LOCALAPPDATA\Clicky\verification\$(Get-Date -Format yyyyMMdd-HHmmss)"
```
It parses the reply with `visuals.parse_visual_reply`, feeds heading/note/step/formula events into a real `LessonCard`,
waits 3 s for the timed reveal, grabs `card.png`, paints every `<scene name=...>` at mid-time to `scene-<name>.png`, and
writes `report.txt` (events with fractions, card title and blocks, per-scene parse result). It **exits 1** and says why for a missing reply file, a scene that fails to parse, or a reply that drew nothing, so a blank card can't pass; exit 0 still needs you to look at the PNGs. **Open the PNGs**: a report that
says "parsed" with an empty card is a failure. Handles for tags: `[STEP:title|sub-line|sketch]`, `[CARD:title]`,
`[ANIMATE:name]` + `<scene name="name">{json}</scene>` (see `clicky/prompts.py` for the full tag list and limits).

### 3. Live model probes (costs API credit or subscription usage: ask the user first)
```powershell
& $PY scripts\check_drawing.py --env <path-to-main-checkout-settings-file> --save <folder>   # 5 questions: visuals per sentence, timing
& $PY scripts\check_tasks.py   --env <path-to-main-checkout-settings-file> --save <folder>   # guided-task rules; --self-test and --replay <folder> cost nothing
```
Pass the settings file by path only: never open or print it. Compare against a baseline run of the same script on the
unchanged code (model replies vary; one failing expectation that the baseline also fails is variance, not a regression).
`CLICKY_BACKEND` and `CLICKY_MODEL` pick the route.

### 4. The real user path (only with the user present)
Hold Win+Alt, ask, release. No agent can do this unattended (mic, global hotkey, click-through overlays that are
excluded from screen capture, so even a screenshot cannot show the buddy). Ask the user to do it and report what they saw;
say plainly in your report that this step was not run by you.

## Evidence
Proof = command output **and** artifacts, kept under `%LOCALAPPDATA%\Clicky\verification\<timestamp>\`: pytest summary
line (`N passed`), the `report.txt` plus PNGs from render_reply, probe output files, doctor output. State the commit
(`git rev-parse --short HEAD`) the proof ran on. Standards: exercise the real controller and parsers, never a setter
that skips them; capture the action and the resulting state (events parsed *and* pixels drawn); check side effects where
a feature has them (reminders: `%LOCALAPPDATA%\Clicky\reminders.json`; guided task panel paths exist). Mocks only at the
existing boundary (Worker, AssemblyAI, mic, speaker). The `mock` voice engine is silent: it proves flow, not sound.
Report what was **not** verified (live sound, the hotkey, cache hits against the real API).

## Cleanup
Offscreen runs leave no processes. Delete nothing in `%LOCALAPPDATA%\Clicky\verification\` (that is the evidence).
Remove only scratch you made (your own reply.txt). Never `Stop-Process` by name: the live Clicky is the user's.
If a test run hangs, stop the one PID you started.

## Helpers
- `scripts/doctor.py [--repo <main checkout>]`: read-only health check, shown above.
- `scripts/render_reply.py --reply <file> --out <folder>`: reply to PNGs and a report, shown above.
- Existing repo tools: `scripts/check_drawing.py`, `scripts/check_tasks.py`, `Restart-Clicky.bat`.

## Feature map
`features/README.md` indexes what to prove per feature; a proof that drives one convenient feature is incomplete when
the change touches another.
