# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## More commands
- One file / one test: `.venv\Scripts\python -m pytest tests/test_visuals.py -q` or `... -k "heard_part"`
- Live drawing check (asks the real model 5 questions through the Worker, so it costs API credit; reports visuals per
  sentence and timing): `.venv\Scripts\python scripts/check_drawing.py --save <folder>`
- Worker (only to redeploy): `cd worker; npx wrangler deploy`. Secrets live in Cloudflare, never in `.env`.

## Big picture (one question, end to end)
Two threads: the Qt GUI thread owns every window, screen capture and audio playback; `AsyncRunner` (`async_runner.py`)
runs an asyncio loop for all network work (`services.WorkerServices`). `HotkeyPoller` (`hotkey.py`) runs on its own
thread. Everything crosses threads as queued Qt signals.

1. Hold the hotkey: `CompanionController` (`controller.py`, a QObject state machine `idle → listening → processing →
   responding → idle`) opens an AssemblyAI live session (`transcription.py`) and feeds it the mic (`audio_capture.py`).
2. Release: every monitor is captured (`screens.py`) and `WorkerServices.stream_reply` streams the answer, with the
   system prompt from `prompts.py` and history from `conversation.py`: on the `subscription` backend through the local
   `claude` CLI (`claude_cli_client.py`), otherwise through the Worker via `claude_client.py` or `openai_client.py`
   (picked by model name).
3. While streaming, `visuals.parse_visual_reply` / `visible_text` split the reply into speech plus inline tags
   (`[POINT]`, `[STEP]`, `[CARD]`, `[ANIMATE]` + `<scene>` blocks, motion tags…). `controller.build_visual_plan` turns
   tags into timed events. Scenes are pure data (`scene.py`, `motions.py`, `expressions.py`, `paths.py`, `icons.py`, and
   `space.py` for 3D: no Qt).
4. Speech is cut into sentence clips (`speech_clips`) and played by `VoiceOutput` (`system_voice.py` → `playback.py`
   for Kokoro/ElevenLabs audio, Windows voice as the fallback).
5. `VisualDirector` (`visual_director.py`) advances a `VisualTimeline` (`timeline.py`) from playback progress (or
   estimated time) and sends each due event to its sink: buddy (`overlay.py`), screen marks (`annotations.py`), lesson
   cards (`card_stack.py` / `lesson_card.py`, painting scenes via `scene_painter.py`), then follow-up chips
   (`followup_chips.py`).
6. When speech ends (or is cut off), only the heard part goes into history.

`app.main` wires all of this together (tray, clear controls, Esc handler, DNS fallback). Controller logic is tested
with fakes for the services, mic and player (see `tests/test_controller.py`); the GUI pieces render offscreen.

## Testing & Deployment
General rules: the `coding-testing-deployment` skill. Restart script here: `Restart-Clicky.bat`.
