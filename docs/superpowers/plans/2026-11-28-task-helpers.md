# Task helpers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clicky guides multi-step computer tasks one checked step at a time, hands over exact text and places with
one click, and reads files/folders (with permission, secrets hidden) so its help and architecture sketches are
grounded.

**Architecture:** New pure modules (`tasks.py`, `actions.py`, `masking.py`, `file_reader.py`, `project_map.py`)
hold all parsing, rules and file work; the controller keeps the task state and adds a per-turn context block to the
user message; a new capture-excluded, never-focused `TaskPanel` window shows the checklist and action buttons and is
the only place a side effect (copy, open, read) can start, always from a click.

**Tech Stack:** Python 3.13, PySide6 (Qt Widgets), pytest (Qt offscreen via `tests/conftest.py`), ruff. No new
dependency.

**Spec:** `docs/superpowers/specs/2026-11-28-task-helpers-design.md` (read it first; this plan argues from it).

## Global Constraints

- Commands (run from the worktree root `C:\Users\yoshi\Downloads\clicky-windows\.claude\worktrees\task-helpers`;
  the venv lives in the main checkout): tests `../../../.venv/Scripts/python -m pytest -q`, lint
  `../../../.venv/Scripts/ruff check .` and `../../../.venv/Scripts/ruff format .`.
- No new dependency. No YAML parsing (PyYAML isn't installed).
- Qt objects on the GUI thread only; file reading runs in `asyncio.to_thread` on the AsyncRunner loop; results cross
  threads as queued Qt signals.
- The system prompt stays a fixed string: task context and file reports go in the **user message** after the
  transcript, never in the system prompt.
- A model tag alone never copies, opens or reads anything: only a click in the panel does (tested).
- Every overlay window is capture-excluded; the panel takes clicks but never keyboard focus
  (`WindowDoesNotAcceptFocus`, `WA_ShowWithoutActivating`); timers only for one-shot flashes/hides.
- Limits (per reply), exact values: task goal ≤ 60 chars; plan 2–8 steps, each ≤ 40 chars; check ≤ 90 chars;
  TASKDONE ≤ 60 chars; copy blocks ≤ 3, each ≤ 4000 chars, label ≤ 50; open buttons ≤ 3, label ≤ 40, target ≤ 300;
  reads ≤ 2, target ≤ 300. Prompt-stated limits must match these constants (tested).
- File reports: read ≤ 64 KB; larger files send the first 300 lines (`.log`/`.txt`: last 200 lines); folder maps
  ≤ 24,000 chars, ≤ 400 files parsed, tree depth 3, ≤ 25 entries listed per folder, ≤ 80 import links; ≤ 20 path/PATH
  checks. Hidden values read `‹hidden: N chars›`.
- **The OS guard hook refuses to write files containing secret-looking literals.** In tests, build token-shaped
  values at runtime from a prefix plus filler (for example `"ghp" + "_" + "x1" * 18`), never as one literal.
- Prompt examples stay general: none mentions MCP, "model context protocol", `claude_desktop` or Claude Desktop
  (Yoshi: "do not overfit"; tested).
- Names descriptive, type hints on public functions, conventional commits ending with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Keep `tests/test_end_to_end.py` passing.

## Review Focus

1. **Windows paths as the model writes them** — single backslashes, `%APPDATA%`, `~`, folder names with spaces,
   forward slashes — must resolve the same in Open and Read (tests in Tasks 2 and 3).
2. **Files Windows tools write**: UTF-16 with BOM (PowerShell 5.1 `>`), UTF-8 with BOM (Notepad), cp1252 — decode
   and parse correctly, and flag the BOM for JSON/TOML (test in Task 3).
3. **A reply cut by the 15 s deadline or interrupted** keeps the previous task state when its task tags fell after
   the cut, and an interrupted turn's actions never appear (test in Task 5).
4. **Huge or deep folders** (thousands of files, `node_modules`-like trees) stay within the map budget and finish in
   a few seconds (test in Task 4).
5. **Stale or dangerous Open targets at click time** — a file deleted since the reply, a UNC path `\\server\share`
   (would leak Windows credentials over SMB), `file:` / `javascript:` URLs — are refused when clicked, not only when
   shown (tests in Tasks 2 and 7).

---

### Task 1: Task tags and task state

**Files:**
- Create: `clicky/tasks.py`
- Modify: `clicky/visuals.py` (`KNOWN_TAG_NAMES`)
- Test: `tests/test_tasks.py`

**Interfaces:**
- Consumes: `clicky.visuals.find_tags(text) -> list[_FoundTag]` (fields `name`, `body`, `closed`), `visuals._truncate`.
- Produces (exact):
  ```python
  MAX_TASK_GOAL = 60; MIN_PLAN_STEPS = 2; MAX_PLAN_STEPS = 8; MAX_PLAN_STEP_TEXT = 40
  MAX_CHECK_TEXT = 90; MAX_TASKDONE_TEXT = 60
  TASK_TAG_NAMES = frozenset({"TASK", "PLAN", "CURRENT", "CHECK", "TASKDONE"})

  @dataclass(frozen=True)
  class TaskUpdate:
      goal: str | None = None
      plan: tuple[str, ...] | None = None
      current: int | None = None   # 1-based, as written
      check: str | None = None
      done: str | None = None      # TASKDONE text ("" allowed)
      def is_empty(self) -> bool: ...

  @dataclass(frozen=True)
  class TaskState:
      goal: str
      steps: tuple[str, ...]
      current: int                 # 0-based index of the step to do now; == len(steps) when finished
      check: str = ""
      finished: bool = False
      finished_text: str = ""

  def parse_task_reply(text: str) -> TaskUpdate
  def apply_task_update(state: TaskState | None, update: TaskUpdate) -> TaskState | None
  def step_back(state: TaskState) -> TaskState
  def task_context_text(state: TaskState | None) -> str
  ```

- [ ] **Step 1: Write the failing tests** in `tests/test_tasks.py`:

```python
def test_parses_a_task_start():
    update = parse_task_reply(
        "[TASK:set up git] [PLAN:check git; set your name; set your email] first [CURRENT:1] "
        "[CHECK:the terminal prints git version]"
    )
    assert update == TaskUpdate(
        "set up git", ("check git", "set your name", "set your email"), 1, "the terminal prints git version", None
    )


def test_first_of_each_tag_wins_and_limits_apply():
    steps = "; ".join(f"s{i}" for i in range(12))
    update = parse_task_reply("[TASK:" + "g" * 80 + "] [TASK:other] [PLAN:" + steps + "]")
    assert len(update.goal) <= MAX_TASK_GOAL and update.goal.startswith("g")
    assert len(update.plan) == MAX_PLAN_STEPS


def test_bad_items_are_dropped_not_raised():
    update = parse_task_reply("[PLAN:only one] [CURRENT:two] [CHECK:] [TASKDONE:]")
    assert update.plan is None and update.current is None and update.check is None and update.done == ""


def test_new_task_starts_at_step_one():
    assert apply_task_update(None, TaskUpdate(goal="g", plan=("a", "b", "c"))) == TaskState("g", ("a", "b", "c"), 0)


def test_tags_without_a_task_are_ignored():
    assert apply_task_update(None, TaskUpdate(plan=("a", "b"), current=2)) is None


def test_current_advances_and_clears_the_old_check():
    state = TaskState("g", ("a", "b", "c"), 0, check="a done")
    assert apply_task_update(state, TaskUpdate(current=2, check="b done")) == TaskState(
        "g", ("a", "b", "c"), 1, "b done"
    )
    assert apply_task_update(state, TaskUpdate(current=2)).check == ""


def test_replan_inserts_fix_steps():
    new = apply_task_update(TaskState("g", ("a", "b", "c"), 1), TaskUpdate(plan=("a", "fix it", "b", "c"), current=2))
    assert new.steps == ("a", "fix it", "b", "c") and new.current == 1


def test_current_is_clamped_to_the_plan():
    state = TaskState("g", ("a", "b"), 0)
    assert apply_task_update(state, TaskUpdate(current=9)).current == 1
    assert apply_task_update(state, TaskUpdate(current=0)).current == 0


def test_taskdone_finishes_with_every_step_done():
    new = apply_task_update(TaskState("g", ("a", "b"), 1), TaskUpdate(done="all set"))
    assert new.finished and new.current == 2 and new.finished_text == "all set"


def test_step_back_stops_at_the_first_step():
    assert step_back(TaskState("g", ("a", "b"), 1)).current == 0
    assert step_back(TaskState("g", ("a", "b"), 0)).current == 0


def test_context_text_names_done_current_and_check():
    text = task_context_text(TaskState("set up git", ("check git", "set name", "set email"), 1, check="no error"))
    assert text.startswith("(clicky's note, not said by the user) task in progress: set up git")
    assert "1. check git (done)" in text
    assert "2. set name (current; when it's done the screen shows: no error)" in text
    assert "3. set email" in text


def test_no_context_without_an_active_task():
    assert task_context_text(None) == ""
    assert task_context_text(TaskState("g", ("a", "b"), 2, finished=True)) == ""


def test_task_tags_never_reach_speech():
    from clicky.visuals import parse_visual_reply

    reply = parse_visual_reply("click here. [TASK:g] [PLAN:a; b] [CURRENT:1] [CHECK:x] [TASKDONE:y]")
    assert reply.spoken_text == "click here." and reply.events == ()
```

- [ ] **Step 2: Run** `../../../.venv/Scripts/python -m pytest tests/test_tasks.py -q` — expect FAIL (module missing).

- [ ] **Step 3: Implement `clicky/tasks.py`** and add `*TASK_TAG_NAMES` to `KNOWN_TAG_NAMES` in `clicky/visuals.py`
  (they produce no visual events: `_parse_tag` already returns None for kinds it doesn't handle).
  Rules from the spec: text is whitespace-collapsed and truncated with `visuals._truncate`; PLAN splits on `;`, drops
  empty steps, truncates each, keeps the first 8, and is dropped below 2; CURRENT must be an int; empty CHECK is
  dropped, empty TASKDONE means `done=""`. `apply_task_update`: a goal starts a new task (current = CURRENT − 1 or
  0, clamped); without a goal and without a state → None; otherwise the plan replaces steps if given, CURRENT moves
  the index (clamped to `[0, len(steps) - 1]`), the check is the new one if given, kept if the index didn't move,
  else `""`; `done` sets `finished=True`, `current=len(steps)`, `finished_text=done`. Context format exactly as the
  test.

- [ ] **Step 4: Run** the test file — expect PASS; then the full suite — expect all pass.

- [ ] **Step 5: Commit** — `feat(tasks): task tags and task state`

---

### Task 2: Copy blocks, Open/Read tags and the open allowlist

**Files:**
- Modify: `clicky/visuals.py` (copy-block patterns, `extract_scene_blocks`, `first_block_start`, `KNOWN_TAG_NAMES`)
- Modify: `clicky/controller.py` (`read_stream`: the spoken part ends at the first block)
- Create: `clicky/actions.py`
- Test: `tests/test_actions.py`, `tests/test_controller.py` (extend)

**Interfaces:**
- Produces in `clicky/visuals.py`:
  ```python
  COPY_BLOCK_PATTERN = re.compile(r"<copy\b([^>]*)>(.*?)</copy\s*>", re.DOTALL | re.IGNORECASE)
  def first_block_start(text: str) -> int   # index of the first "<scene" or "<copy" (any case), -1 if none
  ```
  `extract_scene_blocks` also removes complete copy blocks and an unfinished trailing `<copy…` (and a partial
  `<c`, `<co`, `<cop`, `<copy` at the very end), so `visible_text`, `parse_visual_reply` and remembered text never
  contain them. `OPEN` and `READ` join `KNOWN_TAG_NAMES` (no visual events).
- Produces in `clicky/actions.py`:
  ```python
  MAX_COPIES = 3; MAX_OPENS = 3; MAX_READS = 2; MAX_COPY_TEXT = 4000; MAX_COPY_LABEL = 50
  MAX_OPEN_LABEL = 40; MAX_ACTION_TARGET = 300
  COPY_HOW_WORDS = {"replace": "replace the whole file with it", "add": "add it to what's already there",
                    "run": "paste it into a terminal", "paste": "paste it where it goes"}
  CHOOSE_TARGET = "?"

  @dataclass(frozen=True)
  class Action:
      kind: str          # "copy" | "open" | "read"
      label: str         # copy: label attr; open: label; read: the target as written
      payload: str       # copy: exact text; open/read: target as written
      how: str = ""      # copy only: a COPY_HOW_WORDS key

  @dataclass(frozen=True)
  class OpenTarget:
      ok: bool
      url: str           # https/http URL or ms-settings: URI, or a local path string; "" when refused
      display: str       # host, "Windows Settings: <page>", or the path
      is_local: bool = False
      reason: str = ""   # why it was refused

  def expand_user_path(text: str) -> Path              # %VARS% and ~ expanded, surrounding quotes stripped
  def parse_actions(full_text: str) -> tuple[Action, ...]   # in order of appearance, caps applied per kind
  def resolve_open_target(target: str) -> OpenTarget
  ```

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_actions.py
def test_copy_block_keeps_text_exactly():
    text = 'say this. <copy label="settings" how="add">{"a": ["b"], "path": "C:\\\\Users\\\\me"}\n  next line</copy>'
    (action,) = parse_actions(text)
    assert action == Action("copy", "settings", '{"a": ["b"], "path": "C:\\\\Users\\\\me"}\n  next line', "add")


def test_unknown_how_becomes_paste_and_caps_apply():
    blocks = "".join(f'<copy label="c{i}" how="shout">x{i}</copy>' for i in range(5))
    assert [a.how for a in parse_actions(blocks)] == ["paste"] * MAX_COPIES


def test_open_and_read_tags_become_actions():
    actions = parse_actions("go [OPEN:display settings|ms-settings:display] and [READ:%APPDATA%\\my app\\config.json]")
    assert actions == (
        Action("open", "display settings", "ms-settings:display"),
        Action("read", "%APPDATA%\\my app\\config.json", "%APPDATA%\\my app\\config.json"),
    )


def test_half_streamed_copy_block_is_never_spoken():
    from clicky.visuals import visible_text

    assert visible_text('click run. <copy label="x" how="run">git sta') == "click run."
    assert visible_text("click run. <cop") == "click run."


def test_first_block_start_finds_copy_or_scene():
    from clicky.visuals import first_block_start

    assert first_block_start('ab <COPY label="x">y</copy> <scene name="s">{}</scene>') == 3
    assert first_block_start("no blocks") == -1


def test_https_link_shows_its_host():
    target = resolve_open_target("https://git-scm.com/downloads")
    assert target.ok and target.url == "https://git-scm.com/downloads" and target.display == "git-scm.com"


def test_settings_page():
    assert resolve_open_target("ms-settings:display").display == "Windows Settings: display"
    assert not resolve_open_target("ms-settings:../../x").ok


def test_existing_folder_and_text_file_open(tmp_path, monkeypatch):
    (tmp_path / "my app").mkdir()
    (tmp_path / "my app" / "config.json").write_text("{}")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert resolve_open_target("%APPDATA%\\my app").is_local
    assert resolve_open_target("%APPDATA%/my app/config.json").ok


def test_refuses_programs_scripts_links_and_unc(tmp_path):
    for name in ("run.exe", "a.bat", "a.cmd", "a.ps1", "a.vbs", "a.js", "a.py", "a.lnk", "a.url", "a.reg", "a.msi"):
        (tmp_path / name).write_text("x")
        assert not resolve_open_target(str(tmp_path / name)).ok, name
    for bad in (
        "file:///C:/Windows/notepad.exe",
        "javascript:alert(1)",
        "http://example.com",
        "ftp://x",
        "\\\\server\\share",
        str(tmp_path / "missing.txt"),
    ):
        assert not resolve_open_target(bad).ok, bad
```

Extend `tests/test_controller.py` with `test_spoken_part_ends_at_the_first_copy_block`: `FakeServices(reply_chunks=
("click save. ", '<copy label="x" how="run">git status</copy>'))`, ask via `ask_typed("hi")`, and assert the fetched
speech is `"click save."` (no copy text) and no emitted reply text contains `<copy`.

- [ ] **Step 2: Run** the new tests — expect FAIL.

- [ ] **Step 3: Implement.** In `visuals.py` add the copy patterns, extend `PARTIAL_SCENE_OPENING_AT_END_PATTERN` to
  `<(?:s(?:c(?:e(?:n(?:e)?)?)?)?|c(?:o(?:p(?:y)?)?)?)?$`, strip copy blocks in `extract_scene_blocks`, add
  `first_block_start`. In `controller.py` replace `streaming.text.lower().find("<scene")` with
  `first_block_start(streaming.text)` (`scene_start` keeps its name and now means "first block"). In `actions.py`:
  attributes parsed with `re.findall(r'(\w+)\s*=\s*"([^"]*)"')`; copy text = block body with one leading newline and
  trailing whitespace removed, dropped if empty or over 4000 chars; OPEN body split on the first `|` (missing label →
  the target is the label); READ body is the target. `resolve_open_target`: `https://` with a host → ok (display =
  host); `http://` only for `localhost`/`127.0.0.1`; `ms-settings:` + fullmatch `[a-z0-9-]*`; any other `scheme:`
  (two or more letters before `:`) refused; paths starting `\\` or `//` refused ("network paths aren't opened");
  otherwise a local path via `expand_user_path`: existing dir → ok; existing file whose lower-case suffix is in
  `{".txt", ".md", ".json", ".jsonc", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".log", ".csv", ".xml",
  ".env", ".properties", ".gitconfig"}`, or an extensionless dotfile (`.gitignore`, `.env`) → ok; else refused with a
  reason ("not found", "opens a program", …).

- [ ] **Step 4: Run** the new tests, then the full suite — expect all pass.

- [ ] **Step 5: Commit** — `feat(actions): copy blocks, open and read tags, open allowlist`

---

### Task 3: Secret masking and reading a file

**Files:**
- Create: `clicky/masking.py`, `clicky/file_reader.py`
- Test: `tests/test_masking.py`, `tests/test_file_reader.py`

**Interfaces:**
- Consumes: `clicky.actions.expand_user_path`.
- Produces:
  ```python
  # clicky/masking.py
  def mask_secrets(text: str, *, env_file: bool = False) -> tuple[str, int]   # (masked text, values hidden)
  def hidden_marker(length: int) -> str                                      # "‹hidden: 40 chars›"

  # clicky/file_reader.py
  MAX_READ_BYTES = 64 * 1024; HEAD_LINES = 300; LOG_TAIL_LINES = 200; MAX_PATH_CHECKS = 20
  @dataclass(frozen=True)
  class FileReport:
      text: str        # sent to the model (masked), starts with a header line naming the path
      summary: str     # one line for history/log, e.g. "JSON, 41 lines, valid, 1 value hidden"
      found: bool
  def read_for_model(path_text: str) -> FileReport          # never raises
  def decode_text(raw: bytes) -> tuple[str, str]           # (text, "utf-8" | "utf-8-sig" | "utf-16" | "cp1252")
  def check_structured(path: Path, text: str, encoding: str) -> list[str]
  ```
  Folders: `read_for_model` returns `FileReport(text="", summary="folder", found=True)` for now; Task 4 fills it.

- [ ] **Step 1: Write the failing tests.** Masking (`tests/test_masking.py`):
  - `test_masks_named_values`: in `{"api_key": "abc123", "author": "Ada", "keybindings": "x", "clientSecret": "s3"}`
    the `author` and `keybindings` values stay, `api_key` and `clientSecret` values are hidden, count == 2;
    `app --token hunter2 --verbose` hides `hunter2`; with `env_file=True`, `GITHUB_TOKEN=x1\nNAME=bob` hides both values.
  - `test_masks_token_shapes_anywhere`: for each prefix in `("sk-ant-", "sk-", "ghp_", "gho_", "github_pat_",
    "xoxb-", "AKIA", "AIza", "glpat-", "hf_")`, a value built at runtime as `prefix + "x1" * 20` inside a sentence is
    hidden; a JWT-shaped value built as `".".join("eyJ" + "a" * 12 for _ in range(3))` is hidden.
  - `test_keeps_paths_urls_and_words`: `"command": "C:/Users/name/AppData/Roaming/npm/node_modules/some-package-name/dist/index.js"`
    and `https://example.com/a/very/long/path/with/many/segments/in/it` come back unchanged with count 0;
    `averyveryverylongidentifiernamewithoutdigits` is kept; a 36-char mixed letters+digits run built at runtime is
    hidden; `hidden_marker(40) == "‹hidden: 40 chars›"`.

  File reading (`tests/test_file_reader.py`):

```python
def test_valid_json_report_has_numbered_masked_lines(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{\n  "name": "x",\n  "token": "abc"\n}')
    report = read_for_model(str(path))
    assert report.found and "   2| " in report.text and '"abc"' not in report.text
    assert "JSON is valid" in report.text and "1 value hidden" in report.summary


def test_json_error_gives_line_and_column(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{\n  "a": 1,\n}')
    assert "JSON error at line 3, column 1" in read_for_model(str(path)).text


def test_comments_are_called_out(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{\n  // note\n  "a": 1\n}')
    assert "comments" in read_for_model(str(path)).text


def test_toml_error(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text("[a]\nb = \n")
    assert "TOML error at line 2" in read_for_model(str(path)).text


def test_windows_encodings(tmp_path):
    utf16 = tmp_path / "u16.json"
    utf16.write_bytes('{"a": 1}'.encode("utf-16"))
    bom = tmp_path / "bom.json"
    bom.write_bytes('{"a": 1}'.encode("utf-8-sig"))
    assert "JSON is valid" in read_for_model(str(utf16)).text and "UTF-16" in read_for_model(str(utf16)).text
    assert "byte-order mark" in read_for_model(str(bom)).text
    assert decode_text("café".encode("cp1252")) == ("café", "cp1252")


def test_paths_and_programs_are_checked(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"command": "surely-not-a-real-program-xyz", "args": ["C:\\\\definitely\\\\missing\\\\x.js"]}')
    text = read_for_model(str(path)).text
    assert "surely-not-a-real-program-xyz" in text and "not on PATH" in text
    assert "C:\\definitely\\missing\\x.js" in text and "not found" in text


def test_refused_and_binary_files(tmp_path):
    key = tmp_path / "id_ed25519"
    key.write_text("PRIVATE KEY MATERIAL")
    report = read_for_model(str(key))
    assert "MATERIAL" not in report.text and "won't read" in report.text
    blob = tmp_path / "x.bin"
    blob.write_bytes(b"\x00\x01" * 100)
    assert "binary" in read_for_model(str(blob)).text


def test_big_log_sends_its_tail(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("".join(f"line {i}\n" for i in range(20000)))
    text = read_for_model(str(log)).text
    assert "line 19999" in text and "line 5\n" not in text


def test_missing_file_lists_the_nearest_folder(tmp_path, monkeypatch):
    (tmp_path / "real app").mkdir()
    (tmp_path / "real app" / "config.json").write_text("{}")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    report = read_for_model("%APPDATA%\\my app\\config.json")
    assert not report.found and "not found" in report.text and "real app" in report.text
```

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement** per the spec's "Read the file" section (refusal names, encoding, masking rules, 64 KB /
  head / tail caps, line prefix `f"{n:>4}| "`, checks capped at 20, the PATH line saying Clicky's PATH may differ
  from other apps'). Name-based masking splits key names on `_ - .`, spaces and camelCase and matches whole words
  from the spec's list; the long-run rule is `[A-Za-z0-9_+=-]{32,}` with at least one letter and one digit and no
  `/ \ . :`. `read_for_model` catches `OSError` and reports the error text instead of raising.

- [ ] **Step 4: Run** the two test files, then the full suite — expect all pass.

- [ ] **Step 5: Commit** — `feat(files): read a file for the model with secrets hidden and syntax checks`

---

### Task 4: Project map for folders

**Files:**
- Create: `clicky/project_map.py`
- Modify: `clicky/file_reader.py` (folders go through the map, masked)
- Test: `tests/test_project_map.py`

**Interfaces:**
- Consumes: `masking.mask_secrets`, `file_reader.decode_text`.
- Produces:
  ```python
  MAX_TREE_DEPTH = 3; MAX_DIR_ENTRIES = 25; MAX_PARSED_FILES = 400; MAX_IMPORT_LINKS = 80; MAP_BUDGET_CHARS = 24_000
  SKIPPED_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", "out",
                            ".next", "target", "coverage", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".tox",
                            ".idea"})
  def build_project_map(folder: Path) -> tuple[str, str]   # (map text, summary like "project map: 212 files, 3 manifests, 41 import links")
  ```
  `read_for_model(folder)` → `FileReport(text=masked map under a header "folder <path>: project map", summary=…,
  found=True)`.

- [ ] **Step 1: Write the failing tests** (a small `make_tree(root, {relative_path: content})` helper in the test file):

```python
def test_map_lists_tree_skipping_noise(tmp_path):
    make_tree(
        tmp_path,
        {
            "app/main.py": "from app import db\n",
            "app/db.py": "",
            "node_modules/x/i.js": "",
            ".git/HEAD": "",
            "README.md": "# Demo\nA small app.\n",
        },
    )
    text, summary = build_project_map(tmp_path)
    assert "app/" in text and "main.py" in text and "node_modules" not in text and ".git" not in text
    assert "# Demo" in text and "files" in summary


def test_manifests_are_summarised(tmp_path):
    make_tree(
        tmp_path,
        {
            "package.json": '{"name": "web", "scripts": {"dev": "vite"}, "dependencies": {"react": "1"}}',
            "pyproject.toml": '[project]\nname = "svc"\ndependencies = ["httpx"]\n',
        },
    )
    text, _ = build_project_map(tmp_path)
    for word in ("web", "dev", "react", "svc", "httpx"):
        assert word in text


def test_internal_import_links(tmp_path):
    make_tree(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg import b\nimport os\n",
            "pkg/b.py": "",
            "web/index.ts": "import { x } from './util'\n",
            "web/util.ts": "",
        },
    )
    text, _ = build_project_map(tmp_path)
    assert "pkg.a -> pkg.b" in text and "web/index.ts -> web/util.ts" in text
    assert "-> os" not in text


def test_big_folders_are_summarised_and_budget_holds(tmp_path):
    make_tree(tmp_path, {f"data/f{i}.py": "import json\n" for i in range(3000)})
    started = time.monotonic()
    text, _ = build_project_map(tmp_path)
    assert time.monotonic() - started < 10 and len(text) <= MAP_BUDGET_CHARS and "more files" in text


def test_folder_report_is_masked(tmp_path):
    secret_like = "a1B2" * 10
    make_tree(tmp_path, {"README.md": "token: " + secret_like})
    report = read_for_model(str(tmp_path))
    assert report.found and secret_like not in report.text and "project map" in report.text
```

- [ ] **Step 2: Run** — expect FAIL.

- [ ] **Step 3: Implement** per the spec's project-map bullets. Import links are printed one per line as
  `source -> target (count)` under an `imports` heading (Python by dotted module name, JS/TS by folder-relative path
  with the file's extension); capped at 80; parsing stops after 400 files; the text is cut to the budget at a line
  boundary with a final "… (map cut to fit)" line.

- [ ] **Step 4: Run** the test file, then the full suite — expect all pass.

- [ ] **Step 5: Commit** — `feat(files): project map for folders (tree, manifests, import links)`

---

### Task 5: Controller — task state, turn context, step commands, actions, read and ask

**Files:**
- Modify: `clicky/controller.py`
- Test: `tests/test_controller.py` (extend)

**Interfaces:**
- Consumes: Task 1 (`parse_task_reply`, `apply_task_update`, `step_back`, `task_context_text`, `TaskState`),
  Task 2 (`parse_actions`, `Action`), Task 3 (`read_for_model`, `FileReport`).
- Produces on `CompanionController`:
  ```python
  task_changed = Signal(object)     # TaskState | None
  actions_ready = Signal(object)    # tuple[Action, ...], only when a finished reply has at least one
  task: TaskState | None            # GUI thread only
  STEP_COMMAND_TEXTS = {"done": "done", "repeat": "say that step again", "back": "go back a step"}  # module level
  def handle_step_command(self, kind: str) -> None    # "done" | "repeat" | "back"; ignored without an active task
  def end_task(self) -> None                          # task = None, emits task_changed(None) if it changed
  def read_and_ask(self, path_text: str) -> None      # like ask_typed, with the file report
  ```
  Internal: `_respond(..., context: str = "", remembered_transcript: str | None = None)`; `_ReleaseMarker` gains
  `context: str = ""`; `_run_typed_interaction(..., context: str = "")`; a new internal signal
  `_reply_text_complete = Signal(int, str)` emitted with the full streamed text just before `_reply_complete`.

- [ ] **Step 1: Write the failing tests** (reuse `FakeServices`, `make_controller`, `wait_until`; import
  `COMPANION_SYSTEM_PROMPT`, `TaskState`, `Action`):

```python
def user_text(services, index=0):
    return services.request_bodies[index]["messages"][-1]["content"][-1]["text"]


def test_task_context_goes_in_the_user_message_not_history(runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, recorded = make_controller(runner, services)
    controller.task = TaskState("set up git", ("check git", "set name"), 1, check="no error")
    controller.ask_typed("done")
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert user_text(services).startswith("done\n\n(clicky's note, not said by the user) task in progress: set up git")
    assert services.request_bodies[0]["system"] == COMPANION_SYSTEM_PROMPT
    controller.handle_playback_finished()
    assert controller.history.as_messages()[0]["content"] == "done"


def test_reply_task_tags_update_the_task(runner):
    services = FakeServices(reply_chunks=("open settings. [TASK:g] [PLAN:a; b] [CURRENT:1] [CHECK:c]",))
    controller, _ = make_controller(runner, services)
    changes = []
    controller.task_changed.connect(changes.append)
    controller.ask_typed("help me")
    wait_until(lambda: changes)
    assert changes[-1] == TaskState("g", ("a", "b"), 0, "c") == controller.task


def test_back_is_applied_before_the_turn(runner):
    services = FakeServices(reply_chunks=("ok.",))
    controller, _ = make_controller(runner, services)
    controller.task = TaskState("g", ("a", "b", "c"), 2)
    controller.handle_step_command("back")
    wait_until(lambda: services.request_bodies)
    assert controller.task.current == 1
    assert "go back a step" in user_text(services) and "2. b (current" in user_text(services)


def test_step_commands_need_a_task(runner):
    services = FakeServices()
    controller, _ = make_controller(runner, services)
    controller.handle_step_command("done")
    QCoreApplication.processEvents()
    assert services.request_bodies == []


def test_actions_arrive_after_the_reply(runner):
    services = FakeServices(reply_chunks=("run it. ", '<copy label="status" how="run">git status</copy>'))
    controller, _ = make_controller(runner, services)
    batches = []
    controller.actions_ready.connect(batches.append)
    controller.ask_typed("how")
    wait_until(lambda: batches)
    assert batches[0] == (Action("copy", "status", "git status", "run"),)


def test_read_and_ask_sends_the_report_and_remembers_a_summary(runner, tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"a": 1,}')
    services = FakeServices(reply_chunks=("line one has a trailing comma.",))
    controller, _ = make_controller(runner, services)
    controller.read_and_ask(str(path))
    wait_until(lambda: controller.state is CompanionState.RESPONDING)
    assert user_text(services).startswith(f"(you asked to read {path})") and "JSON error at line 1" in user_text(
        services
    )
    controller.handle_playback_finished()
    remembered = controller.history.as_messages()[0]["content"]
    assert remembered.startswith(f"(read {path}:") and "trailing" not in remembered


def test_forget_ends_the_task(runner):
    controller, _ = make_controller(runner, FakeServices())
    controller.task = TaskState("g", ("a", "b"), 0)
    changes = []
    controller.task_changed.connect(changes.append)
    controller.forget()
    assert controller.task is None and changes == [None]
```

  Plus two more written in the style of this file's existing push-to-talk and Esc tests:
  `test_spoken_question_carries_the_task_context` (press, release → the request's user text ends with the task
  note) and `test_interrupted_reply_shows_no_actions_and_keeps_the_task` (a slow stream with an `[OPEN:]` and a
  `[CURRENT:2]` near its end; `stop_speaking()` before it finishes → `actions_ready` never fires and `controller.task`
  is unchanged).

- [ ] **Step 2: Run** `../../../.venv/Scripts/python -m pytest tests/test_controller.py -q` — expect the new tests to FAIL.

- [ ] **Step 3: Implement** per the spec's "Task state and the turn context" and "The follow-up turn":
  - context = `task_context_text(self.task)` computed on the GUI thread in `handle_push_to_talk_released` (into
    `_ReleaseMarker`), `ask_typed` and `read_and_ask`; `_respond` sends
    `user_transcript = transcript if not context else f"{transcript}\n\n{context}"` and builds `CompanionReply`
    with `transcript=remembered_transcript or transcript`.
  - `_on_reply_ready`, right after the `_is_current` check: if `reply.remember`, apply
    `parse_task_reply(reply.remembered_text)`; when the state changes, set `self.task` and emit `task_changed`.
  - `_reply_text_complete` → `_on_reply_text_complete(generation, text)`: if current, `parse_actions(text)`; emit
    `actions_ready` if non-empty.
  - `read_and_ask(path_text)`: like `ask_typed` (abort current, new generation, PROCESSING, captures,
    `transcript_changed.emit(f"reading {path_text}…")`), then on the loop
    `report = await asyncio.to_thread(read_for_model, path_text)`; transcript `f"(you asked to read {path_text})"`;
    context `report.text` (+ `"\n\n" + task context` when a task is active); remembered transcript
    `f"(read {path_text}: {report.summary})"`; failures go through `_interaction_failed` like typed turns.
  - `handle_step_command`: ignore unless `self.task` exists and isn't finished; "back" applies `step_back` and emits
    `task_changed` first; then `ask_typed(STEP_COMMAND_TEXTS[kind])`. `forget()` calls `end_task()`.

- [ ] **Step 4: Run** `tests/test_controller.py`, `tests/test_end_to_end.py`, then the full suite — expect all pass.

- [ ] **Step 5: Commit** — `feat(controller): task state, turn context, step commands, actions and read-and-ask`

---

### Task 6: Lesson card keep-out rect

**Files:**
- Modify: `clicky/lesson_card.py`, `clicky/card_stack.py`
- Test: `tests/test_lesson_card.py`, `tests/test_card_stack.py` (extend)

**Interfaces:**
- Produces: `LessonCard.set_keep_out(rect: QRect | None) -> None`, `CardStack.set_keep_out(rect: QRect | None) -> None`.

- [ ] **Step 1: Write the failing tests**: (a) a visible card whose rect intersects a keep-out rect glides to a dock
  spot that doesn't (same shape as the existing mark-dodge tests in `tests/test_lesson_card.py`); (b) `forget_marks()`
  leaves the keep-out in force (a later dodge still avoids it); (c) `set_keep_out(None)` removes it;
  (d) `CardStack.set_keep_out` reaches existing cards and a card created afterwards.
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement**: store `self._keep_out: QRect | None`; `_live_marks()` returns the live marks plus the
  keep-out; `set_keep_out` stores it and calls `_dodge_marks()`. `CardStack` stores it, forwards it, and applies it in
  `_make_card`.
- [ ] **Step 4: Run** the two test files, then the full suite — expect all pass.
- [ ] **Step 5: Commit** — `feat(card): keep out of a fixed area (the task panel)`

---

### Task 7: The task panel window

**Files:**
- Create: `clicky/task_panel.py`
- Test: `tests/test_task_panel.py`

**Interfaces:**
- Consumes: `TaskState` (Task 1); `Action`, `resolve_open_target`, `expand_user_path`, `COPY_HOW_WORDS`,
  `CHOOSE_TARGET` (Task 2); `clicky.overlay.exclude_window_from_capture`; `clicky.fonts`.
- Produces:
  ```python
  class TaskPanel(QWidget):
      step_command = Signal(str)      # "done" | "repeat" | "back"
      read_requested = Signal(str)    # a path to read (as written, or as chosen)
      task_closed = Signal()          # the x was clicked while a task was active
      appeared = Signal()
      area_changed = Signal(object)   # QRect (global) while visible, None when hidden
      def __init__(self, *, copy_text: Callable[[str], None] | None = None,
                   open_url: Callable[[QUrl], bool] | None = None,
                   choose_file: Callable[[], str | None] | None = None,
                   choose_folder: Callable[[], str | None] | None = None,
                   loose_hide_seconds: float = 120.0, finished_linger_seconds: float = 20.0) -> None
      def set_task(self, state: TaskState | None) -> None
      def set_actions(self, actions: Sequence[Action]) -> None
      def clear_loose(self) -> None          # Clear screen: hide and drop actions only when there's no active task
      def has_task(self) -> bool             # an unfinished task is shown
      def actions(self) -> tuple[Action, ...]
      def press_step(self, kind: str) -> None
      def press_action(self, index: int) -> None    # Copy / Open / Read of action `index`
      def press_choose(self, index: int) -> None    # Choose… of a read action
      def press_close(self) -> None
  ```
  Defaults: `copy_text` → `QGuiApplication.clipboard().setText`; `open_url` → `QDesktopServices.openUrl`;
  `choose_file`/`choose_folder` → `QFileDialog.getOpenFileName` / `getExistingDirectory` (parent None). Open builds
  `QUrl.fromLocalFile(target.url)` for local targets, `QUrl(target.url)` otherwise.

- [ ] **Step 1: Write the failing tests** (offscreen; reuse the app/`wait_until` helpers other widget tests use):

```python
def test_window_never_takes_focus():
    panel = TaskPanel()
    assert panel.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


def test_tags_alone_cause_no_side_effects():
    copied, opened, reads = [], [], []
    panel = TaskPanel(copy_text=copied.append, open_url=lambda url: opened.append(url) or True)
    panel.read_requested.connect(reads.append)
    panel.set_actions(parse_actions('[OPEN:x|https://example.com] [READ:c:\\x.json] <copy label="a">b</copy>'))
    panel.set_task(TaskState("g", ("a", "b"), 0))
    assert panel.isVisible() and copied == [] and opened == [] and reads == []


def test_copy_open_read_only_on_press(tmp_path):
    copied, opened, reads = [], [], []
    panel = TaskPanel(copy_text=copied.append, open_url=lambda url: opened.append(url.toString()) or True)
    panel.read_requested.connect(reads.append)
    panel.set_actions(
        (
            Action("copy", "a", "git status", "run"),
            Action("open", "x", "https://example.com"),
            Action("read", str(tmp_path), str(tmp_path)),
        )
    )
    for index in range(3):
        panel.press_action(index)
    assert copied == ["git status"] and opened == ["https://example.com"] and reads == [str(tmp_path)]


def test_open_revalidates_at_click_time(tmp_path):
    note = tmp_path / "n.txt"
    note.write_text("x")
    opened = []
    panel = TaskPanel(open_url=lambda url: opened.append(url) or True)
    panel.set_actions((Action("open", "n", str(note)),))
    note.unlink()
    panel.press_action(0)
    assert opened == []


def test_missing_read_target_offers_read_and_choose(tmp_path):
    reads = []
    panel = TaskPanel(choose_file=lambda: str(tmp_path / "picked.json"), choose_folder=lambda: str(tmp_path))
    panel.read_requested.connect(reads.append)
    panel.set_actions((Action("read", "c:\\nope\\x.json", "c:\\nope\\x.json"), Action("read", "?", "?")))
    panel.press_action(0)
    panel.press_choose(0)
    panel.press_choose(1)
    assert reads == ["c:\\nope\\x.json", str(tmp_path / "picked.json"), str(tmp_path)]


def test_step_buttons_and_close():
    commands, closed = [], []
    panel = TaskPanel()
    panel.step_command.connect(commands.append)
    panel.task_closed.connect(lambda: closed.append(1))
    panel.set_task(TaskState("g", ("a", "b"), 0))
    for kind in ("done", "repeat", "back"):
        panel.press_step(kind)
    panel.press_close()
    assert commands == ["done", "repeat", "back"] and closed == [1] and not panel.isVisible()


def test_lifecycle():
    panel = TaskPanel(loose_hide_seconds=0.05)
    panel.set_task(TaskState("g", ("a", "b"), 0))
    panel.set_actions((Action("copy", "a", "x", "paste"),))
    panel.set_actions(())  # a reply with no actions keeps the old ones
    assert panel.actions() == (Action("copy", "a", "x", "paste"),)
    panel.clear_loose()
    assert panel.isVisible()  # clearing never ends a task
    panel.set_task(None)
    wait_until(lambda: not panel.isVisible())  # loose actions hide on their own


def test_area_changed_follows_visibility():
    areas = []
    panel = TaskPanel()
    panel.area_changed.connect(areas.append)
    panel.set_task(TaskState("g", ("a", "b"), 0))
    panel.press_close()
    assert isinstance(areas[0], QRect) and areas[-1] is None
```

- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** per the spec's panel section: layout and painting in the chips' style (`ui_font`; the mono
  font the card uses for code for copy text; soft green/white palette); mouse handlers hit-test and call the
  `press_*` methods; title-bar drag; bottom-right dock on the screen under the cursor when first shown, growing
  upward; capture exclusion on first show; "Copied" flash for 1.5 s; a finished task shows all ticked and "done",
  then hides after `finished_linger_seconds` unless hovered; loose actions hide after `loose_hide_seconds` unless
  hovered; `area_changed` on show, move, resize and hide; disabled Open rows show `OpenTarget.reason`.
- [ ] **Step 4: Run** the test file, then the full suite — expect all pass.
- [ ] **Step 5: Commit** — `feat(panel): task panel with checklist and copy/open/read buttons`

---

### Task 8: Wire the panel into the app

**Files:**
- Modify: `clicky/app.py`
- Test: `tests/test_app_helpers.py`, `tests/test_gui_smoke.py` (extend)

**Interfaces:**
- Consumes: `TaskPanel` (Task 7), controller signals/methods (Task 5), `CardStack.set_keep_out` (Task 6).
- Produces: `build_clear_controls(director, annotation_layer, cards, chips, overlay, panel=None)` — `clear_all` also
  calls `panel.clear_loose()`; `something_visible` also counts `panel.isVisible() and not panel.has_task()`.

- [ ] **Step 1: Write the failing tests**: `build_clear_controls` with a fake panel → `clear_all` calls
  `clear_loose`, and a panel showing an active task doesn't count as "something visible"; existing callers without
  `panel` still work. In `tests/test_gui_smoke.py`, extend the wiring smoke test so the panel's `area_changed` reaches
  `cards.set_keep_out` (follow how that file builds its pieces).
- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement** in `main()`: create `TaskPanel()`; connect `controller.task_changed → panel.set_task`,
  `controller.actions_ready → panel.set_actions`, `panel.step_command → controller.handle_step_command`,
  `panel.read_requested → controller.read_and_ask`, `panel.task_closed → controller.end_task`,
  `panel.area_changed → cards.set_keep_out`, `panel.appeared → overlay.raise_`; pass `panel` to
  `build_clear_controls`; close it in `shut_down`.
- [ ] **Step 4: Run** the two test files, then the full suite — expect all pass.
- [ ] **Step 5: Commit** — `feat(app): wire the task panel`

---

### Task 9: Teach it in the prompt

**Files:**
- Modify: `clicky/prompts.py`
- Test: `tests/test_prompts.py` (extend)

**Interfaces:**
- Consumes: the limit constants from Tasks 1 and 2, `parse_task_reply`, `parse_actions`, `visuals.parse_visual_reply`,
  `visuals.first_block_start`, the file's `_prompt_examples()` helper.

- [ ] **Step 1: Write the failing tests**

```python
def test_prompt_task_limits_match_the_parser():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    for phrase in (
        f"a plan of {MIN_PLAN_STEPS} to {MAX_PLAN_STEPS} steps",
        f"up to {MAX_COPIES} copy blocks",
        f"up to {MAX_OPENS} open buttons",
        f"up to {MAX_READS} reads",
        f"up to {MAX_COPY_TEXT} characters",
    ):
        assert phrase in lowered, phrase


def test_task_examples_parse_and_follow_the_task_shape():
    task_examples = [ex for ex in _prompt_examples() if "[TASK:" in ex or "[CURRENT:" in ex]
    assert len(task_examples) >= 2
    for ex in task_examples:
        update = parse_task_reply(ex)
        assert update.current is not None and update.check
        assert "[STEP:" not in ex and "[FOLLOWUP:" not in ex
        assert any(e.kind in ("point", "circle", "underline") for e in parse_visual_reply(ex).events)


def test_examples_use_copy_open_and_read_and_copy_blocks_come_last():
    examples = _prompt_examples()
    assert {a.kind for ex in examples for a in parse_actions(ex)} == {"copy", "open", "read"}
    for ex in examples:
        if "<copy" in ex:
            assert first_block_start(ex) > ex.rfind("]")


def test_prompt_keeps_exact_text_out_of_speech_and_states_the_exception():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "never spoken" in lowered and "4 to 8 sentences" in lowered
    assert "never say it worked without naming what you see" in lowered


def test_task_examples_stay_general():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    for word in ("mcp", "model context protocol", "claude_desktop", "claude desktop"):
        assert word not in lowered, word
```

- [ ] **Step 2: Run** — expect FAIL.
- [ ] **Step 3: Implement**: add a section "helping the user do things" after "marking up the screen", covering every
  bullet of the spec's Prompt section in the existing lowercase voice (start from the draft below and keep its tested
  phrases), add the new caps to the "limits per reply" line, and add three one-line examples on neutral computer
  tasks in the existing `- user asks …: "…"` format (copy text single-line so the example stays on one line):
  1. a task start with a `<copy how="run">` and an `[OPEN:]` (for example setting up git's name and email in a terminal),
  2. a "done" turn where the screen shows an error: names what it sees, gives the fix, keeps `[CURRENT]` on the step,
  3. a request to read a settings file an error dialog points to (`[READ:]` with `%APPDATA%`, says why, waits for the
     tap), with a screen mark on the dialog and `[CURRENT]`/`[CHECK]` only if it is inside a task.

  Draft of the section's key sentences (keep these phrases; wording otherwise free):
  - "when the user wants to do something on their computer that takes several steps they'll carry out themselves
    (install, set up, connect, configure, fix an error), guide it as a task, one step at a time: [TASK:short goal],
    [PLAN:step one; step two; …] (a plan of 2 to 8 steps, each under 40 characters), [CURRENT:1] and
    [CHECK:what the screen shows once this step is done], then speak only that step. jobs of one to three easy steps,
    jobs away from the computer (cooking, exercise), and anyone who asks for all the steps get a normal answer."
  - "a task turn is short: one to three sentences for the step (the 4 to 8 sentences rule is for explanations).
    always show where to act with [POINT], [CIRCLE] or [UNDERLINE]. no [STEP] and no [FOLLOWUP] in a task turn: the
    task panel is the checklist and has done, repeat and back buttons. add a card only when the step needs an idea
    explained, with a short drawing or a note."
  - "when the turn carries "(clicky's note, not said by the user) task in progress" and the user says done, next,
    okay or finished, compare the screenshot with the current step's check. if it matches, say what you can see that
    shows it worked, then give the next step with [CURRENT:n] and its [CHECK]. if not, say what's different and how
    to fix it (more than one action: send the whole [PLAN] again with fix steps inserted and [CURRENT] on the first).
    if you can't tell from the screen, say so and ask. never say it worked without naming what you see. after the
    last step works, [TASKDONE:short wrap-up]."
  - "exact text (a command, a config block, a file path, a setting's exact name) is never spoken or spelled out: put
    it in a copy block at the very end of your reply, after everything you say, like
    <copy label="what it is" how="run">exact text</copy>. how is run, add, replace or paste. say what it does and
    where it goes first. up to 3 copy blocks, each up to 4000 characters; they keep quotes, brackets and backslashes."
  - "[OPEN:label|target] … a web page (https), a windows settings page (ms-settings:…), or a folder or text file …
    up to 3 open buttons … never anything that runs a program." "[READ:path] … when the answer depends on a file or
    folder you can't fully see … say why; the user taps to allow it … [READ:?] lets them pick a folder … up to 2 reads
    … never ask to read keys, passwords or credential files … answer from the file report and say the line number."
  - "to sketch how a project is built, read its folder first, then draw it with [DIAGRAM] or a node map using only
    folders and modules in the project map, at most 8 boxes; for a big project show the top level and offer to zoom
    into one part."
- [ ] **Step 4: Run** `tests/test_prompts.py`, then the full suite — expect all pass.
- [ ] **Step 5: Commit** — `feat(prompt): teach guided tasks, copy/open buttons and reading files`

---

### Task 10: Live probe

**Files:**
- Create: `scripts/check_tasks.py`

**Interfaces:**
- Consumes: the same pieces `scripts/check_drawing.py` uses (`load_settings`, request builders,
  `WorkerServices.stream_reply`, `install_dns_fallback`), plus `parse_task_reply`, `parse_actions`,
  `task_context_text`, `TaskState`.

- [ ] **Step 1: Write the script** in the style of `scripts/check_drawing.py` (never prints the Worker URL; `--env`
  and `--save <folder>` options; optional `--screenshot <png>` attached as the screen image). It asks: three "help me
  do X on my computer" questions on different tasks, one quick practical question ("how do i take a screenshot?"),
  one off-computer how-to ("how do i make pancakes?"), one "sketch how this project is built" carrying a small fake
  project map as the file report, and one "done" turn with a task note. Per answer it prints: task started (yes/no),
  plan length, `[CURRENT]`/`[CHECK]` present, spoken sentences, screen marks, `[STEP]`/`[FOLLOWUP]` in a task turn,
  copy blocks (well-formed, at the end), exact-looking text in speech (backslash paths, `--flags`, quoted strings),
  seconds to the spoken part.
- [ ] **Step 2: Run it** against the real model (a few cents): `../../../.venv/Scripts/python scripts/check_tasks.py
  --save <scratchpad folder>`. Expected: tasks start for the three task questions only; one step per task turn; CHECK
  present; copy blocks parse; no exact strings spoken; the "done" turn names what it sees. Tune the prompt (Task 9)
  and re-run until it holds; re-run `tests/test_prompts.py` after every tweak.
- [ ] **Step 3: Commit** — `chore(scripts): live probe for task mode`
