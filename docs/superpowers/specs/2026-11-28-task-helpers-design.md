# Task helpers: guided tasks, copy and open, read the file

Date: 2026-11-28 · Status: Yoshi asked for deep research into what would make Clicky help him *do* things, the 3
most useful features, a plan and the build. He approved the three features and their approaches in chat ("Yes, build
them"). Details marked *(call)* are Claude's and are listed for Yoshi to check in the final report.
Research: `docs/research/2026-11-28-task-help-features.md` (notes in `docs/research/task-help-notes/`).

## Intent
Clicky is a good teacher, but it stops at explaining. For hands-on jobs (connecting an MCP server to an AI app,
installing a CLI and fixing PATH, adding an SSH key to GitHub, configuring an editor, sketching a project's
architecture) it should help Yoshi get the job done. The research says how:

- **Guide, don't drive.** Step-by-step guidance beat a do-it-for-you copilot on task completion (88.5% vs 35% in
  Google Sheets, CHI 2025), and full computer-use agents finish about 44% of long workflows and take tens of minutes.
  The human clicks; Clicky brings knowledge and checking.
- **Check at defined moments.** Models judge "is this step done?" badly when watching continuously (23% best) and
  much better when asked at a fixed moment with task context. So: the user says or taps "done", Clicky takes a fresh
  screenshot and checks the step.
- **Hand over exact text.** The strings that break setup tasks (escaped Windows paths, exact key names, commands)
  can't be spoken reliably, so they must be copyable.
- **Read what the screen hides.** Most setup failures live off-screen: the config file the app really loads, a JSON
  syntax error, the log. Architecture sketches need the real code.

## Goals
1. **Guided task mode.** For a multi-step job, Clicky keeps a checklist (goal, steps, current step, what the screen
   shows when the current step is done) in a small pinned **task panel**. It speaks and points at one step at a time.
   **Done / Repeat / Back** buttons (or saying "done", "next", "say that again") move it along. "Done" triggers one
   normal turn with fresh screenshots and the task state, in which the model checks the step against its expected
   result and either gives the next step or explains what's different and adds fix steps.
2. **Copy and open.** The model can offer exact text to copy (a command, a config block, a path) and places to open
   (a web page, a Windows Settings page, a folder, a text file). Each appears as a button in the task panel showing
   exactly what it will copy or open. Nothing happens until the user clicks. Opening goes through a Python allowlist.
3. **Read the file.** The model can ask to read a file or folder. The user taps to allow it. Python reads it, hides
   anything that looks like a secret, runs deterministic checks (JSON/TOML syntax with line and column, referenced
   paths exist, programs in a command field are on PATH) and sends the result to the model in a follow-up turn. A
   folder becomes a compact **project map** (tree, manifests, README, internal import links) so the model can sketch
   a grounded architecture with the existing diagram and scene tags.
4. **General.** Nothing is specific to MCP, Claude Desktop or any one app (Yoshi: "do not overfit"). Prompt examples
   use varied, neutral tasks.
5. **Both backends.** Works the same on `api` (Worker: Claude or GPT models; Yoshi runs `gpt-6.1-terra`) and
   `subscription` (`claude -p`). No new dependency.

## Non-goals
- Clicky clicking, typing, pasting into apps, writing files or running commands.
- Watching the screen continuously or advancing a step without the user saying "done".
- A diagram that persists and is edited by voice across turns (ranked 4th; a later project).
- Tool use inside the model call (the CLI's Read/Glob/Grep tools or an API tool loop).
- Keeping a task across a Clicky restart.
- YAML syntax checks (PyYAML isn't installed; adding it isn't worth a dependency) *(call)*.

## Anti-goals (a failure even if it works)
- **Any side effect without a click.** A model tag alone must never copy, open or read anything. Enforced in Python
  (tested), not by the prompt.
- **Clicky sounding surer than its check.** Confirmations must say what it can see ("i can see the new server in the
  list"), and when unsure it asks.
- **Leaking secrets.** File contents sent to the model have secret-looking values hidden; private-key and credential
  files are refused outright.
- **Opening something that runs code.** No executables, scripts, shortcuts or arbitrary URL schemes.
- **Overfitting** to the examples in this document.
- Slower answers for ordinary questions, or the panel stealing keyboard focus or appearing in screenshots.

## Constraints
- AGENTS.md rules hold: Qt objects on the GUI thread, network and file work off it (AsyncRunner loop, file reads in a
  worker thread), signals across threads; every overlay window capture-excluded; clickable windows (card, chips, now
  the task panel) never take keyboard focus; timers only while something animates; `visuals.py` limits match the
  prompt's stated limits and every prompt example parses (tested); `tests/test_end_to_end.py` keeps passing.
- **The system prompt must stay fixed.** The subscription backend pre-starts `claude -p` with the prompt written to a
  file, so per-turn context (task state, file contents) goes in the user message, never the system prompt.
- 15 s answer rule unchanged. A turn with a file report is a normal turn; reading happens before the request.
- Paid API cap ~US$10/month: file reports are size-capped (~24 KB of text per read) *(call)*.

## Approaches considered (picked in chat)
**Guided tasks**
- A. **Task state from tags, kept by the controller, shown in a pinned panel** (chosen). The model writes the goal,
  the plan, the current step and its expected result as tags; the controller keeps the state and sends it with every
  turn; the panel shows it until the task ends.
- B. Prompt-only "one step at a time" with a Done follow-up chip: no checklist, the task falls out of the 10-exchange
  history, no reliable check prompt.
- C. A separate planning call before the first step: an extra round trip on the first answer, which the 15 s rule
  can't afford.

**Copy and open**
- A. **`<copy>` blocks (like `<scene>` blocks) and an `[OPEN:]` tag, shown as buttons that display the payload**
  (chosen). Blocks keep JSON, brackets, quotes and backslashes exact.
- B. Copying automatically: overwrites the clipboard with no click. C. Follow-up chips: one short line each, can't
  show a multi-line config.

**Read the file**
- A. **Python reads it (both backends, fast, Clicky does the masking and checks)** (chosen).
- B. The CLI's read-only tools: subscription only (Yoshi uses the API backend), slower, can't mask what the model sees.

## Design

### The task panel (`clicky/task_panel.py`) *(call: one new window rather than pinning the lesson card)*
The lesson card is cleared on every reply (`clear_visuals` in `app.py`) and fades after 20 s, so it can't hold a
task. A separate small window does, and it is also the home for copy/open/read buttons, inside or outside a task.

- Frameless, always on top, `Tool`, `WindowDoesNotAcceptFocus`, `WA_ShowWithoutActivating`, capture-excluded (like
  `FollowUpChips`). Takes clicks, never focus. Dragged by its title bar. Docked by default at the **bottom-right** of
  the screen the task started on (above the taskbar, growing upward), so the lesson card keeps its usual top-right
  spot; about 340 px wide; height fits content up to ~70% of the screen, then the action area scrolls with the wheel
  *(call; moved from top-right while planning, because the card's dodge only knows top-right and top-left)*.
- **The lesson card keeps out of the panel's way** *(call, from the builder check)*: while the panel is visible its
  geometry is a keep-out rect for every lesson card, using the same dodge the card already uses for screen marks
  (`LessonCard.avoid` / `_dodge_marks`). It is held separately from mark rects, so marks clearing
  (`forget_marks`) doesn't drop it; it is updated when the panel moves or resizes and removed when it hides.
- **Task section** (only while a task is active): the goal as the title; numbered steps, done steps ticked and
  greyed, the current step bold with an accent bar and, under it in small text, "you'll see: <expected result>";
  buttons **Done**, **Repeat**, **Back**; an **x** in the title bar that ends the task (asks nothing, no model call).
- **Actions section**: one row per action, newest reply's first.
  - Copy: a label line ("copy · paste into the terminal"), the exact text in a monospace box (up to 8 lines shown,
    then "… N more lines"), a **Copy** button. After a click the button reads "Copied" for ~1.5 s (single-shot timer).
  - Open: "open · <label>" and what it opens (the URL's domain, "Windows Settings: <page>", or the path), an
    **Open** button. A target that fails the allowlist is shown greyed with the reason; its button is disabled.
  - Read: "read · <path>" and a **Read** button. When the path doesn't exist, the row says "not found" and keeps
    **Read** (it sends the not-found report, which shows where things really are) and adds **Choose…**: a file picker
    when the target looks like a file (it has an extension), a folder picker otherwise. For `?` only **Choose…**
    (folder picker) is shown. Taking focus is fine for a dialog the user asked for *(call, from the builder check)*.
- **Lifecycle** *(call)*:
  - A task stays until its last step is confirmed (`[TASKDONE:]`: all ticked, "done" shown, then the panel fades
    after 20 s unless hovered), the user ends it (x), or the tray's "Forget" clears history.
  - Actions from a reply replace the previous reply's actions. A reply with no actions leaves the old ones (so
    "where do I paste this?" still has the button).
  - With no task, the panel hides 2 minutes after its actions last changed (not while hovered), on the x, or on
    "Clear screen" (Esc / tray). Esc and "Clear screen" never end a task.
- Clicking a button: Done/Repeat/Back emit `step_command(str)`, which the app connects to
  `CompanionController.ask_typed` with the fixed texts "done", "say that step again", "go back a step" *(call)*. Copy
  and Open act in the panel (GUI thread). Read emits `read_requested(path)`.
- **No disk access on the GUI thread** *(follow-up, 2026-11-29: a slow or disconnected drive such as a mapped `Z:`
  must not freeze Clicky)*. Text-only checks (scheme, allowlist, drive-absolute, network, short name, `?`) decide at
  once. Whether a local target exists, and whether it is a folder, is looked up by a few daemon worker threads owned by
  the panel (`_DiskCheckWorker`; daemon so a stuck stat never holds up quitting); results return through a queued
  signal and land only if their token is still the row's newest check. A new reply, hiding or closing forgets them all:
  checks still queued never run, running ones land nowhere. Only (panel key, token, result) cross threads; callbacks
  stay on the GUI thread, so no worker keeps the panel alive. A checker bug counts as "missing" (read) or "couldn't
  check" (open) instead of leaving the row waiting.
  Read rows show "checking…" with **Read** enabled until the answer, then as above; the status line under the path is
  always reserved (blank once found), so rows keep their height. An 8.3 short name is refused on the text (Choose…
  only), like Open rows and the reader. Open rows show "checking…" with **Open** disabled. Pressing Read checks the
  text only (the reader re-checks everything in its own thread); pressing Open on a local target re-checks it in the
  background and opens only if that answer is ok, still current and arrives within 5 s (else "took too long — try
  again"); after 200 ms without an answer the row shows "checking…" (one-shot timer, so fast disks never flicker).
  Links and Settings pages open at once. The runner is a constructor parameter (`run_in_background`) so tests can hold
  or run checks synchronously.

### Tags and blocks the model writes (`clicky/tasks.py`, parsed with `visuals.find_tags`)
All are stripped from speech like every other tag. Limits are per reply and must match the prompt (tested):

| Tag | Meaning | Limits *(call)* |
|---|---|---|
| `[TASK:goal]` | starts a task (replaces any task in progress) | 1; ≤ 60 chars |
| `[PLAN:step; step; step]` | the whole checklist, in order | 1; 2–8 steps, each ≤ 40 chars |
| `[CURRENT:n]` | the step the user should do now (1-based); earlier steps show as done | 1 |
| `[CHECK:what the screen shows when the current step is done]` | expected result, used for the next check | 1; ≤ 90 chars |
| `[TASKDONE:short wrap-up]` | the task is finished | 1; ≤ 60 chars |
| `[OPEN:label\|target]` | an Open button | 3; label ≤ 40, target ≤ 300 |
| `[READ:path]` | a Read button (`?` = let the user choose a folder) | 2; ≤ 300 chars |
| `<copy label="..." how="...">exact text</copy>` | a Copy button | 3; text ≤ 4000 chars, label ≤ 50 |

- `how` is one of `replace` (replace the whole file), `add` (add to what's there), `run` (paste into a terminal),
  `paste` (anywhere); unknown → `paste`. Shown as plain words on the button row.
- `[PLAN]` is always the full list. To add fix steps the model resends the whole plan with them inserted and
  `[CURRENT]` pointing at the first fix step. Steps before `[CURRENT]` are shown done; a `[PLAN]` without
  `[CURRENT]` sets the current step to 1 on a new task, otherwise keeps the old number (clamped to the plan).
- `[CURRENT]`/`[CHECK]`/`[PLAN]` without an active task and without `[TASK]` in the same reply are ignored.
- Copy blocks go at the very end of the reply, like scene blocks. **The spoken part now ends at the first `<scene`
  or `<copy`** (`_StreamingReply`); `visible_text`, `extract_scene_blocks`' callers and the remembered text strip
  `<copy>` blocks (complete or half-streamed) the same way scene blocks are stripped, so they're never spoken or shown
  in the bubble. A `<copy>` inside the spoken part is cut there like a scene (the prompt forbids it).
- Pure functions: `parse_task_reply(text) -> TaskUpdate` (goal, plan, current, check, done, each optional) and
  `parse_actions(full_text) -> tuple[Action, ...]`. Malformed or over-limit items are dropped, never raised.

### Task state and the turn context (`clicky/tasks.py`, controller)
- `TaskState` (pure, frozen): goal, steps, current index, expected result, finished flag.
  `apply(state | None, update) -> TaskState | None`.
- The controller owns `self.task` (GUI thread). In `_on_reply_ready` it applies the reply's `TaskUpdate` (parsed from
  the spoken part, so a task tag after a deadline cut is lost with the cut, like other tags) and emits
  `task_changed(TaskState | None)`. At `_on_reply_complete` it parses the full text for actions and emits
  `actions_ready(tuple[Action, ...])` (copy blocks come after the speech, so the buttons appear a moment after the
  voice starts *(call)*).
- Every request while a task is active carries a **task context** text block after the transcript (in the user
  message, so the system prompt stays fixed). It is built on the GUI thread when the question is asked and passed
  into `_respond` (the asyncio thread never reads `self.task`). Format *(call)*:
  ```
  (clicky's note, not said by the user) task in progress: <goal>
  steps: 1. <step> (done) 2. <step> (current; when it's done the screen shows: <check>) 3. <step> ...
  ```
- **Back** is applied locally before the turn (current − 1, at least 1) so the context already says which step;
  Done and Repeat change nothing locally. The model decides whether Done advances (`[CURRENT:n+1]`) after checking.
- History stores the transcript and the heard reply as today; the task context and file reports are not stored, only
  the one-line summary for reads (below).
- `forget()` also ends the task (emits `task_changed(None)`).

### Copy and open (`clicky/actions.py`, pure; panel does the Qt call)
- `Action` (frozen): kind (`copy` | `open` | `read`), label, payload, how (copy), plus for open/read a resolved
  target and a display string, or a refusal reason.
- `resolve_open_target(target) -> OpenTarget | Refusal`, allowlist *(call)*:
  - `https://` URLs (and `http://localhost` / `127.0.0.1`); display = host. No other schemes except:
  - `ms-settings:` followed by `[a-z0-9-]*`; display = "Windows Settings: <page>".
  - Local paths after expanding `%VARS%` and `~`: an existing folder (opens in File Explorer), or an existing file
    whose extension is in a text/document allowlist (`.txt .md .json .jsonc .toml .yaml .yml .ini .cfg .conf .log
    .csv .xml .env .properties .gitconfig` and extensionless dotfiles like `.gitignore`), opened with its default
    app. Anything else, including `.exe .bat .cmd .ps1 .vbs .js .py .msi .lnk .url .reg .hta`, is refused. Missing
    paths are refused ("not found").
- The panel calls `QGuiApplication.clipboard().setText(payload)` or `QDesktopServices.openUrl(QUrl...)` only inside a
  button's click handler, re-validating the target at click time.

### Read the file (`clicky/file_reader.py`, pure Python, runs in a worker thread)
`read_for_model(path_text) -> FileReport` (text to send + a one-line summary + whether it worked). Never raises.

- **Resolve**: expand `%VARS%` and `~`. Missing → report "not found at <path>" plus the closest existing parent
  folder and its entries (up to 30), which is itself useful ("it's not where you think").
- **Refuse** (report says why, sends no content): private keys and certificates (`id_rsa*`, `id_ed25519*`,
  `id_ecdsa*`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, `*.ppk`), password stores (`*.kdbx`), `.git-credentials`, browser
  profile stores (`Login Data`, `Cookies`, `Web Data`), Windows credential folders. Binary files (NUL in the first
  8 KB) are described by size only.
- **Encoding** *(call, added while planning)*: decode UTF-8 (with or without BOM), UTF-16 with a BOM (what
  Windows PowerShell 5.1's `>` writes), else cp1252 with replacement. A UTF-8 BOM or UTF-16 on a `.json`/`.toml`
  file is reported as a check line ("starts with a byte-order mark / is UTF-16; some apps can't read that").
- **Text files**: up to 64 KB read; files over that send the first 300 lines, or for `.log` / `.txt` logs the last
  200 lines *(call)*. Line numbers prefixed so the model can say "line 12".
- **Masking** before anything leaves *(call, narrowed after the builder check so paths survive)*:
  - values of keys or variables whose name contains one of these **whole words** (names split on `_ - .`, spaces
    and camelCase): `key`, `apikey`, `token`, `secret`, `password`, `passwd`, `pwd`, `auth`, `authorization`,
    `credential(s)`, `cookie`, `session`, `private`, `bearer` — in JSON, TOML/INI/.env `name = value`, YAML-style
    `name: value` and command-line `--token value`. So `api_key`, `GITHUB_TOKEN` and `clientSecret` are hidden;
    `keybindings` and `author` are not (no whole-word match); `sessionStart` and `primaryKey` are (whole words
    `session`, `key`), an accepted over-hiding of the odd identifier;
  - well-known token shapes anywhere (`sk-…`, `sk-ant-…`, `ghp_…`, `gho_…`, `github_pat_…`, `xox[abp]-…`, `AKIA…`,
    `AIza…`, `glpat-…`, `hf_…`, JWT-looking `eyJ…​.…​.…`);
  - any other unbroken run of 32+ characters from `[A-Za-z0-9_+=-]` that mixes letters and digits and contains no
    `/`, `\`, `.` or `:` (so paths, URLs and dotted names are never hidden by this rule);
  - in a `.env` file every value is hidden.
  Hidden values become `‹hidden: 40 chars›`. The report says how many values were hidden.
- **Checks** (each adds a line to the report):
  - `.json` / `.jsonc`: `json.loads`; on failure "JSON error at line L, column C: <message>" plus that line. If it
    fails and the file has `//` or `/* */` comments, say so (fine for apps that accept comments, not for strict JSON).
  - `.toml`: `tomllib`, same reporting.
  - In parsed JSON/TOML: every string value that is an absolute Windows path (or starts with `%VAR%`/`~`) is checked
    for existence; every value under a key named `command` that is a bare program name is checked with
    `shutil.which` ("on PATH for Clicky: yes/no"; Clicky's PATH may differ from other apps', and the report says so).
    Capped at 20 checks *(call)*.
- **Folders → project map** (budget ~24 KB, ~400 files parsed at most, a few seconds at most) *(call)*:
  - Tree to depth 3, skipping `.git node_modules .venv venv env __pycache__ dist build out .next target coverage
    .pytest_cache .ruff_cache .mypy_cache .tox .idea` and other dot-folders except `.github` and `.vscode`; folders
    over 25 entries are summarised ("… 120 more files: 110 .py, 10 .json").
  - Manifests, summarised not dumped: `package.json` (name, scripts, dependency names), `pyproject.toml` (name,
    dependencies, scripts), `requirements*.txt` (names), `Cargo.toml`, `go.mod`, `*.csproj` (package references),
    `docker-compose.y*ml` (service names, by line scan), `Dockerfile` (`FROM` lines), `.env.example` (names only).
    `README*`: first 60 lines.
  - Internal import links: Python via `ast` (imports that resolve to a module inside the folder), JS/TS via regex for
    relative `import … from './x'` / `require('./x')`. Grouped by top-level module or folder, with counts, up to 80
    links. Files that fail to parse are skipped.
  - All of it masked like a file.
- **The follow-up turn**: the panel's Read emits `read_requested(path)`. The app calls a new
  `CompanionController.read_and_ask(path)`, which works like `ask_typed`: it captures the screens, then on the runner
  loop reads the file in `asyncio.to_thread` and runs `_respond` with the transcript "(you asked to read <path>)" and
  the report appended after it, in the same place as the task context. The history stores the transcript as
  "(read <path>: <one-line summary>)" rather than the contents.
- A folder chosen with **Choose…** is read the same way.

### Prompt (`clicky/prompts.py`)
A new section, "helping the user do things", in the same lowercase voice *(call wording)*:
- When the user wants to *do* something **on their computer** that takes several steps they'll carry out themselves
  (set up, install, connect, configure, fix an error), run it as a task: `[TASK]`, `[PLAN]`, then speak only the
  first step, point at where to click, and give `[CURRENT:1]` and `[CHECK:…]`. Short jobs of one to three easy
  steps stay as today's all-at-once answer, and so do jobs away from the computer (cooking, a workout), whose steps a
  screenshot can't check. If they ask for all the steps at once, give them.
- **Shape of a task turn** *(call, from the builder check; consistent with the existing rule "for a quick practical
  question, skip the card and just help" and with Yoshi's visual-first decision of 2026-11-09)*: speak one to three
  sentences for the step (the 4-to-8-sentence rule is for explanations); always mark the step's target on screen
  (`[POINT]`, `[CIRCLE]` or `[UNDERLINE]`), so something is always drawn; **no `[STEP]` tags and no `[FOLLOWUP]`
  in a task turn** (the panel is the checklist and has its own buttons); a lesson card only when the step needs an
  idea explained (what PATH is, why a restart matters), with a short drawing or a note. The existing
  "4 to 8 sentences" and "draw throughout" lines stay, with this exception stated next to them.
- When the turn has a task note and the user says done / next / okay / finished (or taps Done): compare the
  screenshot with the step's check. If it matches, say briefly what you see that confirms it, then give the next step
  with `[CURRENT:n+1]` and its `[CHECK]`. If it doesn't, say what's different and how to fix it (insert fix steps
  into a full `[PLAN]` if it needs more than one action). If you can't tell from the screen, say so and ask. Never
  claim it worked without naming what you see. After the last step, `[TASKDONE:…]`.
- Exact text (commands, config, paths, keys' names) never goes in speech: put it in a `<copy>` block at the end, say
  what it does before offering it, and say where it goes ("add it inside the servers list").
- `[OPEN:]` for the exact page, Settings page or folder; `[READ:]` when the answer depends on a file or folder
  you can't fully see (a config file, a log, a project) — say why, the user taps to allow it. Never ask to read keys,
  passwords or credential files. When a turn carries a file report, answer from it and quote line numbers.
- To sketch a project's architecture, read the folder first, then draw with `[DIAGRAM]` / a node map using only
  modules and folders that appear in the project map, at most 8 boxes (big projects: the top level only, offer to
  zoom into one part).
- Examples: two new examples (a multi-step task start, and a check after "done"), on neutral tasks unlike the
  research examples, with a `<copy>`, `[OPEN]` and `[READ]` between them; every example parses (tested).
  The limits line gains the new caps.

### App wiring (`clicky/app.py`)
- Create `TaskPanel`; connect `controller.task_changed → panel.set_task`, `controller.actions_ready →
  panel.set_actions`, `panel.step_command → controller.ask_typed`, `panel.read_requested → controller.read_and_ask`,
  `panel.task_closed → controller.end_task`. Raise the buddy above the panel on `appeared`. Close it at shutdown.
- `build_clear_controls`: clearing hides loose actions (no task) and counts a visible panel as "something visible";
  it never ends a task.

### Tests
- `tests/test_tasks.py`: tag parsing and limits (incl. malformed, over-limit, missing task), `apply` rules (new task,
  re-plan with fix steps, Back clamp, TASKDONE), task context text.
- `tests/test_actions.py`: copy block parsing (brackets, quotes, backslashes, multi-line, half-streamed), `how`
  values, open allowlist (each accepted kind, each refused kind incl. `.exe`, `.ps1`, `file:` URLs, `javascript:`,
  unknown schemes, missing paths), **a reply's tags alone cause no clipboard or open call** (panel with a fake
  clipboard/opener: only a click does).
- `tests/test_file_reader.py`: masking (each token shape, key names, `.env`, long runs, short values untouched),
  refusals, binary, size caps/tail, JSON/TOML errors with line/column, path and PATH checks, project map on a temp
  folder (tree skipping, manifest summaries, Python and JS import links, budget cap), not-found report.
- `tests/test_task_panel.py` (offscreen): renders task + actions, button clicks emit/act, focus flags and capture
  exclusion set, lifecycle (replace actions, keep on empty, hide timer only without a task, clear never ends a task).
- `tests/test_controller.py`: task context reaches the request body (both builders), Back applied before the turn,
  `task_changed`/`actions_ready` emitted, `read_and_ask` sends the report and stores only the summary, `forget` ends
  the task, spoken part ends at `<copy`.
- `tests/test_prompts.py` (or existing prompt tests): new limits match, examples parse, no example names the
  research's own example apps *(call: guards the "don't overfit" rule)*.
- `tests/test_end_to_end.py` unchanged and passing.
- **Live probe** (needed: this depends on the model following the prompt; see MEMORY correction 2026-11-08): a
  scratchpad script sends 4–6 varied "help me do X" questions with real screenshots through the Worker on Yoshi's
  model, plus a "done" turn with a task note, and counts: task started when it should (and not for a quick
  question), one step per reply, CHECK present, copy blocks well-formed, no exact strings in speech. Costs a few
  cents.

## Left to the builder
Panel colours, fonts, sizes and exact spacing (match the card's and chips' look); the wording of fixed texts; how
the project-map summary is laid out inside its budget; module boundaries inside the files named above; which
existing tests to extend versus new files.
