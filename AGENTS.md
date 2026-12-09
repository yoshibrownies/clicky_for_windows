# Clicky for Windows: agent notes

Python 3.13 + PySide6 port of farzaa/clicky. Read `docs/design.md` before changing behaviour.

## Commands
- Tests: `.venv\Scripts\python -m pytest -q` (Qt runs offscreen via `tests/conftest.py`)
- Lint/format: `.venv\Scripts\ruff check .` and `.venv\Scripts\ruff format .`
- Run: `.venv\Scripts\python -m clicky` (needs `CLICKY_WORKER_URL`)
- Live copy: Clicky runs from the main folder on `feat/initial-app`. Sessions work in worktrees; to go live, bring in
  `feat/initial-app`, fast-forward it, then `Restart-Clicky.bat`. The tray "Version" line shows the running commit.

## Rules
- `worker/` is the upstream Worker plus two deliberate changes: an added `/chat-openai` route (OpenAI Chat
  Completions, `OPENAI_API_KEY` secret) and a free-plan-friendly `ELEVENLABS_VOICE_ID` in `wrangler.toml`. Leave the
  upstream routes (`/chat`, `/tts`, `/transcribe-token`) unchanged. The one exception to "the Worker is upstream": `worker/src/dailyCap.ts` + `dailyCounter.ts` (a Durable Object, SQLite-backed) cap `/chat` + `/chat-openai` at 600 requests and `/tts` at 60,000 characters per UTC day, answering HTTP 429 `{error:{type:"daily_limit",message}}` (the app shows that message as is; a daily voice limit stops ElevenLabs for the run). It fails open if the counter is unbound, slow (2 s) or broken. Offline checks: `cd worker; npm run check`. The subscription backend never reaches the Worker, so it is not capped. Deploying needs Yoshi's yes. The Worker forwards no client headers.
- Models: `gpt-*` go to `/chat-openai` (`openai_client.py`), everything else to `/chat` (`claude_client.py`). Both
  yield the same TextDelta/StreamFinished events; OpenAI finish reasons are mapped to Claude's stop-reason names.
- Pay with (`CLICKY_BACKEND`, tray menu): `api` = the Worker routes above; `subscription` = the local `claude` CLI
  (`claude_cli_client.py`, `claude -p` stream-json, no tools/settings, run from `%LOCALAPPDATA%\Clicky\cli`), Claude models
  only, one spare process pre-started by `WorkerServices.prepare_cli`. Never read or pass the Claude Code login token, and
  never fall back to the Worker when the subscription fails. Design: `docs/superpowers/specs/2026-11-25-subscription-backend-design.md`.
- No API keys in the app, repo, tests or logs.
- Threading: Qt objects on the GUI thread only; network on `AsyncRunner`'s loop; cross-thread results go through
  Qt signals. Screen capture (`QScreen.grabWindow`) is GUI-thread only.
- Keep `tests/test_end_to_end.py` passing. It is the contract with the Worker and AssemblyAI protocol.
- Names: descriptive over short (upstream convention). Type hints on public functions.
- Branches `feat/…` / `fix/…`; conventional commits; never commit to `main` directly.
- Visual explanations: the prompt (`prompts.py`) teaches inline tags; `visuals.py` limits (MAX_*) must match the
  prompt's stated limits. Every overlay window (buddy, annotation layer, status pill) must stay click-through; the lesson
  card and follow-up chips take the mouse but never keyboard focus. All are capture-excluded and run timers only while
  something animates. Design: `docs/superpowers/specs/2026-11-05-visual-explanations-design.md`.
- Animations: the model writes `[ANIMATE:name]` plus a `<scene name="name">{json}</scene>` block (`visuals.py`).
  Formulas go ONLY through `expressions.compile_formula` (whitelisted recursive-descent parser) — never `eval`/`exec`.
  Every scene example in `prompts.py` must parse (tested). Design: `docs/superpowers/specs/2026-11-06-animations-and-clear-design.md`.
- Illustrations: scenes also draw `path` (SVG path data via `paths.parse_path_data`, whitelisted, never raises) and `icon`
  (`icons.py` library); up to `MAX_ANIMATIONS` (4) scenes per reply, one per step of the explanation. Prompt icon names must
  match `icons.ICON_NAMES` (tested). Stay general: no topic-specific icons or worked examples (Yoshi: "do not overfit");
  subject-specific drawings come from the model's own `path` sketches. Design: `docs/superpowers/specs/2026-11-07-illustrated-explanations-design.md`.
- Voice: `CLICKY_VOICE=kokoro` (default) makes a WAV locally with Kokoro-82M (`kokoro_voice.py`, in a worker thread via
  `WorkerServices.fetch_speech`; model from `scripts/download_kokoro.py`, never downloaded at run time, looked for in
  `%LOCALAPPDATA%\Clicky\models` then a packaged app's private copy of it (`private_model_dirs`: a download run from a
  Claude desktop app session lands there, unseen by a double-clicked Clicky); `kokoro_onnx`
  imported lazily so tests don't need it). `CLICKY_VOICE=elevenlabs` uses the Worker's `/tts` MP3s. `VoiceOutput`
  (`system_voice.py`) plays either and falls back to Windows' own voice (Qt `QTextToSpeech`, word progress) when the
  voice can't be made; after `quota_exceeded` ElevenLabs isn't asked again until restart. Kokoro speaks sentence by
  sentence when `services.speaks_in_sentences` and the player has `play_clips`: `controller.speech_clips` splits the
  answer (clip 1 = first sentence, or first two if it's under 40 chars; clip 2 one sentence; merging from clip 3), and
  `VoiceOutput.play_clips` / `append_clip` (`append_text` if a clip fails) play them as one answer with one 0-1
  progress. 15 s rule (`ANSWER_DEADLINE_SECONDS`, decided at `ACT_BY_SECONDS` = 14 s): late spoken part → cut after
  the last full sentence (tags after it kept) in the Windows voice; none yet → `HOLDING_LINE`, then the first full
  sentence as soon as it exists (whole answer's voice capped at `HOLDING_VOICE_SECONDS`), or `TOO_SLOW_LINE` after
  `HOLDING_ANSWER_SECONDS` with no history. The timing log's "first sound" is the player's real `started`. Tests use
  the silent `mock` engine and a fake Kokoro. Design: `docs/superpowers/specs/2026-11-07-system-voice-fallback-design.md`,
  `docs/superpowers/specs/2026-11-08-kokoro-local-voice-design.md`.
- Network: `dns_fallback.install_dns_fallback` (called in `app.main` at startup) backs up the system lookup of the Worker host
  with DNS-over-HTTPS (1.1.1.1, then 8.8.8.8) for networks that refuse `*.workers.dev`; other hosts untouched.
  Design: `docs/superpowers/specs/2026-11-07-worker-dns-fallback-design.md`.
- History holds only what you heard: a reply is added when speech ends, or cut at playback progress
  (`visuals.heard_part`) plus `prompts.CUT_OFF_MARKER` when interrupted.
  Design: `docs/superpowers/specs/2026-11-07-interrupt-awareness-design.md`.
- Clearing: Esc (`KeyTapWatcher`) and tray "Clear screen" call `build_clear_controls` in `app.py`. Esc also stops speech (and an answer still on its way) via
  `CompanionController.stop_speaking`; the tray item leaves speech playing. Esc never cancels listening.
- Lesson card (`lesson_card.py`) replaced the notepad and whiteboard. Follow-up chips (`followup_chips.py`) and the card
  (drag by title bar, x to close, wheel to scroll) are the only clickable windows; they must never take keyboard focus.
  The card glides away from screen marks (`LessonCard.avoid`). Design: `docs/superpowers/specs/2026-11-06-movable-card-design.md`. Typed questions go through `CompanionController.ask_typed`.
  Design: `docs/superpowers/specs/2026-11-06-lesson-card-design.md`.
- Steps, rings, links, cards: the prompt teaches `[STEP:]`, `[RING:]`, `[LINK:]`, `[CARD:]` and `|wide`; the STEP/LINK/RING/CARD limits
  (`MAX_STEPS`, `MAX_LINKS`, `MAX_RINGS`, `MAX_CARDS`) in `visuals.py` must match the prompt's stated limits (tested).
  Design: `docs/superpowers/specs/2026-11-09-steps-links-rings-cards-design.md`.
- Draw throughout: the prompt teaches short drawing tags (`MERGE`/`SPLIT`/`EXCHANGE`/`CHANGE`/`COMPARE`, `motions.py`, up to `MAX_MOTIONS` (6), separate
  from full scenes), a sketch on every STEP (any 1-3 words; `icons.find_icon` picks from the Lucide library) and a visual after every
  sentence, all without shortening speech; answers start within 15 s (`ANSWER_DEADLINE_SECONDS`). Every prompt example and sketch word is
  tested. Design: `docs/superpowers/specs/2026-11-09-draw-more-talk-less-design.md`.
- 3D scenes: a scene with `"space"` (x right, y away, z up) is 3D (`scene.Space`, kinds in `REQUIRED_NUMBERS_3D`; 2D-only
  kinds are skipped there). `space.py` (pure, no Qt) turns it into far-to-near flat marks (camera, meshes, lamp, back-face
  culling, painter's algorithm) that `ScenePainter` paints; no GPU, no new dependency. A scene with axes is a 3D graph
  (box stretched to a cube); without axes, true proportions. The fit covers every view in the scene's duration (cached).
  Curves name their parameter `s` and surfaces use `x, y` via `compile_formula(variables=...)`; every other formula stays
  `t, x`. Caps: curves count as plots, `MAX_SURFACES` (2) of `SURFACE_GRID` cells, and the prompt states them (tested).
  Design: `docs/superpowers/specs/2026-11-25-3d-scenes-design.md`.
- Prompt skills and caching: `prompts.py` is a small core plus `SKILL_SECTIONS` (drawings, doing); `skills.py` picks the sections a
  question needs from the user's own words (never from model or screen text) and they follow the core in the system area, so the
  prefix stays cacheable (`claude_client.with_prompt_caching`: two breakpoints, usage logged). The subscription CLI's prompt is fixed
  at start, so `claude_cli_client.build_cli_input` sends everything after the core as a clicky note in the turn. Tests that scan the
  teaching text use `ALL_PROMPT_TEXT`. Design: `docs/superpowers/plans/2026-12-09-sam-features.md`.
- Personal: `personal.py` keeps a name, an answer style and at most 20 short notes (`%LOCALAPPDATA%\Clicky\personal.json`), set by voice
  ("call me …", "be short", "remember …", "forget …", caught in the controller like the goal command, no model) or the tray's
  Answer style / Notes menus. Secrets are refused (`mask_secrets`), tag characters stripped. `about_text` goes in the system area
  (`controller.about_text`), tone and content only.
- Card rows and spotlight: `[ROW:code:a\nb]` and `[ROW:table:a|b;c|d]` (limits `MAX_ROWS` etc. in `visuals.py`, tested against the
  prompt) draw monospace blocks; `[SPOTLIGHT:x,y,r]` lightly dims the screen (`SPOTLIGHT_OPACITY` 0.3, one per reply) with a clear
  circle, in the annotation layer. Gate Yoshi set: remove the spotlight if it adds more than 1 s to a reply (measured 2026-12-09: no
  measurable difference).
- Pointer snap: `pointer_snap.py` moves a point to the centre of the small (under 200x80 px) control under it using Windows UI
  Automation (optional `comtypes`, lazy import; bounding rectangle only, never text; own thread, 0.3 s limit, raw point on any failure;
  `CLICKY_POINTER_SNAP=0` turns it off). Qt logical points are converted with the screen's `device_pixel_ratio`.
- Doing things (Phase C): spoken quick commands (`quick_commands.py`: open app, timer, "remind me in N minutes", stop timer,
  "apply it"/"cancel the change"/"undo that edit") are parsed exactly and run locally by `quick_actions.QuickActions` with no
  model and no screenshot; `False` from the handler lets the model answer. Model-requested actions are `[DO:app|site|search|
  timer|remind]` (`do_tags.py`, closed set, max 3) re-checked by `executor.Executor` (`from_model=True` refuses shells and admin
  tools); every notice repeats what really happened, never a guess. File changes: `<edit path="…">full text</edit>` and
  `[DELETE:path]` (`edit_tags.py`) only make a *proposal* in `file_edit.FileEditor` (off unless `CLICKY_EDIT_FOLDERS` lists
  folders; diff on the card; applies only after a spoken yes; backup first in `%LOCALAPPDATA%\Clicky\backups`; delete goes to the
  Recycle Bin; one undo; secret files, paths outside the folders and links out of them refused). `tests/test_injection.py` holds
  the attack checks: extend it for any new side effect.
