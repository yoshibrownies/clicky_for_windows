# Draw more (same talk): Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Many more drawings per answer (short drawing tags, a large pre-loaded icon library, sketches on every
step, more cards) with the same amount of speech, starting early and never more than 15 s after the question.

**Architecture:** A build script converts the Lucide icon set into a committed JSON library that `icons.py` searches
by meaning. Five short drawing tags are parsed in `visuals.py` and expanded by a new `motions.py` into ordinary
`Scene`s. The controller starts playback once the spoken part and its audio are ready, streams later `<scene>`
blocks to the card as they arrive (cards reserve a slot for them), and enforces a 15 s cut-off.

**Tech Stack:** Python 3.13, PySide6, pytest (offscreen), ruff; Lucide icons (ISC) converted at build time.

**Spec:** `docs/superpowers/specs/2026-11-09-draw-more-talk-less-design.md` (title "Draw more (same talk)…"; read it first).

## Global Constraints
- Tests: `C:\Users\yoshi\Downloads\clicky-windows\.venv\Scripts\python -m pytest -q` from the worktree root (no
  `.venv` in the worktree). Lint: same folder's `ruff check .` and `ruff format .`.
- Spoken length stays as today (≈ 470–810 chars); no new speech-length limit anywhere (Yoshi).
- Never more than **15 s** from question end (push-to-talk released / typed or chip question sent) to first sound or,
  with no voice, the answer shown. `ANSWER_DEADLINE_SECONDS = 15.0`.
- Short drawing tags: `MERGE`, `SPLIT`, `EXCHANGE`, `CHANGE`, `COMPARE`; `MAX_MOTIONS = 6` per reply (separate from
  `MAX_ANIMATIONS = 4`); labels ≤ 24 chars; ≤ 6 parts/boxes/steps per tag; each expands to a 3–6 s scene whose parts
  carry `label`s (so `[RING:x]`/`[HIGHLIGHT:x]` work).
- Pending animation: reserves its slot, never holds the card's write queue; dropped at speech end + 2 s
  (`PENDING_SCENE_GRACE_SECONDS = 2.0`).
- Icons: Lucide (ISC), converted once by `scripts/build_icon_library.py` into `clicky/icon_library.json` + licence
  text `clicky/icon_library_LICENSE.txt`; never downloaded at run time; download verified against the npm
  registry's integrity hash; pinned version recorded in the script. Fallback Tabler (MIT) only if Lucide blocks.
- `visuals.py` `MAX_*` match the prompt's stated limits; every prompt example parses; sketch/icon words used in
  prompt examples resolve to an icon (tested). No topic-specific worked examples beyond one per example need.
- Never `eval`/`exec`; path data only via `paths.parse_path_data`; bad model input is dropped, never raised.
- Qt objects on the GUI thread; network on `AsyncRunner`; cross-thread via Qt signals. `test_end_to_end.py` passes.
- History records only what was heard (`heard_part`); scene JSON stays out of history.
- Conventional commits ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus
1. A reply whose `[ANIMATE:x]` scene never arrives (model stopped, malformed JSON) → card closes the gap after speech
   end + 2 s; nothing else waits (test in Task 4).
2. Model writes a sketch word that matches nothing ("flibbertigibbet") or an empty one → generic marker, no crash
   (test in Task 2).
3. Short drawing tag with a `|` or `:` inside a label, or 7 parts → parsed safely or dropped, never raised (Task 3).
4. Interrupting (push-to-talk again / Esc) while later scenes are still streaming → late scenes are ignored and never
   draw on the next answer's card (test in Task 5).
5. Slow model: no `<scene` and no stream end by 15 s → speak up to the last full sentence (or a holding line); the
   late remainder never starts a second, overlapping answer (test in Task 6).

---

### Task 1: Build the icon library from Lucide

**Files:**
- Create: `clicky/svg_convert.py` (pure, no Qt), `scripts/build_icon_library.py`, `clicky/icon_library.json`,
  `clicky/icon_library_LICENSE.txt`
- Test: `tests/test_svg_convert.py`, `tests/test_icon_library.py`

**Interfaces:**
- Produces: `svg_to_path_data(svg_text: str) -> str | None` — converts one SVG icon (elements `path`, `line`,
  `polyline`, `polygon`, `rect` incl. `rx`, `circle`, `ellipse`; path commands M L H V C S Q T A Z, absolute and
  relative) into path data using only `M L C Z` in the icon's own 24×24 viewBox coordinates (y down, as in SVG);
  arcs/circles/ellipses/rounded corners become cubic curves. Returns `None` for unsupported/empty input. The output
  must parse with `paths.parse_path_data`.
- Produces: `clicky/icon_library.json` = `{"source": "lucide-static@<version>", "icons": {"<name>": {"tags":
  ["..."], "d": "<path data>"}}}`.

- [ ] **Step 1: Write the failing tests** (`tests/test_svg_convert.py`)

```python
def test_line_and_polyline_become_moves_and_lines():
    d = svg_to_path_data(
        '<svg viewBox="0 0 24 24"><line x1="2" y1="3" x2="10" y2="3"/><polyline points="1,1 5,5 9,1"/></svg>'
    )
    assert parse_path_data(d) and d.count("M") == 2


def test_circle_and_rounded_rect_become_closed_curves():
    d = svg_to_path_data(
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><rect x="2" y="2" width="8" height="6" rx="2"/></svg>'
    )
    subpaths = parse_path_data(d)
    xs = [x for sp in subpaths for x, _ in sp]
    assert min(xs) == pytest.approx(2, abs=0.2) and max(xs) == pytest.approx(16, abs=0.2)


def test_arc_command_is_approximated_with_curves():
    d = svg_to_path_data('<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0 1 16 0"/></svg>')
    pts = [p for sp in parse_path_data(d) for p in sp]
    assert pts[0] == pytest.approx((4, 12)) and pts[-1] == pytest.approx((20, 12))
    assert min(y for _, y in pts) == pytest.approx(4, abs=0.3)  # the top of the half circle


def test_relative_and_smooth_commands():
    d = svg_to_path_data('<svg viewBox="0 0 24 24"><path d="m2 2 h4 v4 s2 2 4 0 t4 0 z"/></svg>')
    assert parse_path_data(d)


def test_garbage_returns_none():
    assert svg_to_path_data("<svg") is None and svg_to_path_data('<svg viewBox="0 0 24 24"></svg>') is None
```

`tests/test_icon_library.py`: the committed JSON loads; has ≥ 1,000 icons; names include `coffee`, `database`,
`server`, `flame`, `timer`; every `d` parses with `parse_path_data`; the licence file contains "ISC".

- [ ] **Step 2: Run** `pytest tests/test_svg_convert.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement `svg_to_path_data`** with `xml.etree.ElementTree` (strip namespaces); arc → centre
  parameterisation → ≤ 90° cubic segments; S/T reflect the previous control point.
- [ ] **Step 4: Write `scripts/build_icon_library.py`** (follows `scripts/download_kokoro.py`'s style): fetch npm
  metadata for `lucide-static` at a pinned version at least two weeks old (record it in a constant), download the
  tarball, verify `dist.integrity` (sha512), read `icons/*.svg` and the tags file shipped in the package (if the
  package has no tags file, use names split on `-` as tags), convert, write the JSON (sorted keys, compact) and the
  package's `LICENSE` text. The download is approved by Yoshi for this one build run.
- [ ] **Step 5: Run the script once**, commit its outputs; run `pytest tests/test_svg_convert.py tests/test_icon_library.py -q` → PASS; record the JSON size in the report.
- [ ] **Step 6: Commit** — `feat(icons): Lucide icon library converted to Clicky path data`

---

### Task 2: Find icons by meaning; sketches on every step

**Files:**
- Modify: `clicky/icons.py`, `clicky/visuals.py` (STEP sketch pattern), `clicky/lesson_card.py` (generic marker)
- Test: `tests/test_icons.py`, `tests/test_visuals.py`, `tests/test_lesson_card.py`

**Interfaces:**
- Consumes: `clicky/icon_library.json` (Task 1).
- Produces: `find_icon(words: str) -> str | None` in `icons.py` — returns the best icon name for 1–3 words, or None.
  Scoring (my call, deterministic): exact name (with spaces↔`-`) beats a name containing all words, beats tags
  containing all words, beats any single word matching a name or tag; ties → shorter name. Library loaded lazily
  once.
- Produces: `icon_subpaths(name)` now also accepts any words: hand-made figures first (the 8 existing names), then
  `find_icon` → library outline normalised exactly like the hand-made ones (bottom centre at 0,0, longer side 1,
  y up, so scenes and sketches need no change). Unknown → None (unchanged contract).
- Produces: STEP sketch part accepts 1–3 lowercase words (`[a-z][a-z \-]{0,30}`) or `path:…`.
- Produces: a step with no usable sketch draws `GENERIC_STEP_MARKER` (three small dots in a curve) in the sketch box.

- [ ] **Step 1: Write the failing tests**

```python
def test_find_icon_by_name_tag_and_words():
    assert find_icon("coffee") == "coffee"
    assert find_icon("database") == "database"
    assert find_icon("heat water") in {"flame", "kettle", "heater", "thermometer"}  # whichever the tags give
    assert find_icon("flibbertigibbet") is None and find_icon("") is None


def test_icon_subpaths_accepts_words_and_keeps_hand_made_figures():
    assert icon_subpaths("gear") == icon_subpaths("gear")  # hand-made still wins
    subpaths = icon_subpaths("coffee cup")
    ys = [y for sp in subpaths for _, y in sp]
    xs = [x for sp in subpaths for x, _ in sp]
    assert min(ys) == pytest.approx(0, abs=1e-6) and max(max(xs) - min(xs), max(ys)) == pytest.approx(1, abs=1e-6)


def test_step_sketch_accepts_words():
    assert parse_visual_reply("[STEP:Grind beans||coffee beans]").events[0].text == "Grind beans||coffee beans"


def test_step_without_a_usable_sketch_gets_the_generic_marker(qt_app):
    card = make_card()
    card.add_step("A||flibbertigibbet")
    card.add_step("B||")
    assert (
        card._blocks[0].sketch == GENERIC_STEP_MARKER_SUBPATHS
        and card._blocks[1].sketch == GENERIC_STEP_MARKER_SUBPATHS
    )
```

(Adjust the `heat water` expectation to the set the real tags produce, keeping it a sensible heat-related icon; say
which in the report.)

- [ ] **Step 2: Run** the three test files → FAIL.
- [ ] **Step 3: Implement** as specified; keep `ICON_NAMES` = the 8 hand-made names (prompt tests rely on it) and
  add `LIBRARY_ICON_COUNT` for reporting.
- [ ] **Step 4: Run** the full suite → PASS (scenes using `icon` objects with library words now draw).
- [ ] **Step 5: Commit** — `feat(icons): find pictures by meaning; every step gets a sketch`

---

### Task 3: Short drawing tags expand into scenes

**Files:**
- Create: `clicky/motions.py`
- Modify: `clicky/visuals.py`, `clicky/controller.py` (`build_visual_plan` pass-through), `clicky/visual_director.py`,
  `clicky/app.py` (`route_card_event`)
- Test: `tests/test_motions.py`, `tests/test_visuals.py`, `tests/test_visual_director.py`, `tests/test_app_helpers.py`

**Interfaces:**
- Produces (`visuals.py`): tags `MERGE`, `SPLIT`, `EXCHANGE`, `CHANGE`, `COMPARE` → `VisualEvent(kind="motion",
  label="<tag lower>", text="<body, whitespace-normalised>")`; `MAX_MOTIONS = 6` (own counter).
- Produces (`motions.py`): `expand_motion(kind: str, body: str) -> Scene | None` — builds a scene dict and returns
  `scene.parse_scene(json.dumps(scene_dict))` (reuses all validation). Syntax:
  - `merge`: `a|b|c => result | with: GLUE` (`with:` optional) — parts as text objects slide to centre, glue text
    pops between them, result text fades in; labels = parts + `result`.
  - `split`: `whole => a|b|c | at: MARK` — reverse of merge.
  - `exchange`: `X -> Y: message | Y -> Z: message …` (≤ 6 hops, ≤ 4 distinct boxes) — boxes laid out left→right in
    first-mention order, each with `find_icon(box name)` icon above its label when one exists; each message is a small
    labelled packet travelling along its arrow, one after another; labels = box names + messages.
  - `change`: `name = v1 | name = v2 | …` (≤ 6 values, same name) — one box labelled `name`, its value text swaps step
    by step; label = name.
  - `compare`: `a = 3, b = 7, c = 5` (≤ 6, floats) — bars grow to scale with value labels; labels = names.
  - Duration = clamp(1.2 + 0.8 × parts, 3, 6) seconds. Any parse failure → None.
- Produces: `VisualDirector` routes `motion` events to the existing `card_event` sink; `route_card_event` for
  `motion` calls `cards.play_animation(expand_motion(event.label, event.text))` when not None.

- [ ] **Step 1: Write the failing tests** (`tests/test_motions.py`)

```python
@pytest.mark.parametrize(
    "kind, body, labels",
    [
        ("merge", '"ada"|"ben"|"cara" => "ada, ben, cara" | with: ", "', {'"ada"', '"ben"', '"cara"', "result"}),
        ("split", '"a,b,c" => "a"|"b"|"c" | at: ","', {'"a"', '"b"', '"c"'}),
        (
            "exchange",
            "app -> database: SELECT items | database -> app: 3 rows",
            {"app", "database", "SELECT items", "3 rows"},
        ),
        ("change", "total = 1000 | total = 1050 | total = 1102.50", {"total"}),
        ("compare", "a = 3, b = 7, c = 5", {"a", "b", "c"}),
    ],
)
def test_each_motion_expands_to_a_labelled_scene(kind, body, labels):
    scene = expand_motion(kind, body)
    assert scene is not None and 3 <= scene.duration <= 6
    assert all(scene.has_label(label) for label in labels)


@pytest.mark.parametrize(
    "kind, body",
    [
        ("merge", "no arrow here"),
        ("exchange", "a -> b"),
        ("compare", "a = x"),
        ("change", "a = 1 | b = 2"),
        ("merge", "|".join(["p"] * 7) + " => r"),
        ("nope", "a => b"),
    ],
)
def test_bad_motion_bodies_are_dropped(kind, body):
    assert expand_motion(kind, body) is None


def test_exchange_boxes_get_icons_when_one_matches():
    scene = expand_motion("exchange", "laptop -> database: query | database -> laptop: rows")
    assert sum(obj.kind == "icon" for obj in scene.objects) == 2
```

Plus in `tests/test_visuals.py`: each tag parses to `kind="motion"` with its label; 7 motions → 6 kept; a label with
`:` inside quotes (`"a:b"|"c" => "a:bc"`) still parses (the `=>`/`|`/`with:`/`at:` separators are matched outside
quotes). In `test_app_helpers.py`: a motion event reaches `cards.play_animation` with a Scene; a bad one plays nothing.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** (`motions.py` stays Qt-free; reuse the scene vocabulary — `text`, `rect`, `arrow`,
  `icon`, keyframed `x`/`y`, `start` times — check `scene.py` for exact keys).
- [ ] **Step 4: Run** the full suite → PASS.
- [ ] **Step 5: Render check**: a small script under `scripts/` is NOT added; instead extend
  `tests/test_motions.py` with a test that paints each expanded scene at 25/50/100% into a QImage via `ScenePainter`
  without error and with non-blank pixels.
- [ ] **Step 6: Commit** — `feat: short drawing tags (merge, split, exchange, change, compare)`

---

### Task 4: Cards reserve a slot for scenes still on their way

**Files:**
- Modify: `clicky/visuals.py` (keep `[ANIMATE:x]` without a scene as pending), `clicky/controller.py`
  (pass-through), `clicky/lesson_card.py`, `clicky/card_stack.py`, `clicky/visual_director.py`, `clicky/app.py`
- Test: `tests/test_visuals.py`, `tests/test_lesson_card.py`, `tests/test_card_stack.py`, `tests/test_visual_director.py`

**Interfaces:**
- Produces: an `[ANIMATE:name]` with no scene block yet → `VisualEvent(kind="animate", label=name, text="")`
  (today it is dropped). With a scene: unchanged (`text=json`, and `label=name` added).
- Produces (`LessonCard`): `reserve_animation(name: str) -> None` (queues a zero-reveal placeholder block of
  `ANIMATION_BLOCK_HEIGHT` drawn as a faint panel; does not delay later blocks), `fill_animation(name: str, scene:
  Scene) -> bool` (turns the newest placeholder of that name into a normal animation block starting now; True if
  found), `drop_pending(after: float) -> None` (removes placeholders still unfilled at time `after`; height
  shrinks).
- Produces (`CardStack`): same three methods, routed to the card holding that placeholder (`fill`/`drop` search all
  in-use cards).
- Produces (`VisualDirector`): `animate` events with empty text → `card_event` → `cards.reserve_animation(label)`;
  new public `deliver_scene(name: str, scene_json: str) -> None` (parses and fills; a scene for a name not reserved
  in this reply is ignored); on playback finished, schedules `cards.drop_pending(...)` at
  `PENDING_SCENE_GRACE_SECONDS` later via a single-shot timer, cancelled by `start`/`cancel`.

- [ ] **Step 1: Write the failing tests**

```python
def test_pending_animation_reserves_but_does_not_hold_the_queue(qt_app):
    card = make_card()
    card.add_note("first")
    card.reserve_animation("roll")
    card.add_note("after")
    placeholder, after = card._blocks[1], card._blocks[2]
    assert placeholder.kind == "pending" and after.starts_at <= placeholder.starts_at + 0.01


def test_scene_arriving_fills_its_slot(qt_app):
    card = make_card()
    card.reserve_animation("roll")
    card.add_note("after")
    assert card.fill_animation("roll", parse_scene(SCENE_JSON)) is True
    assert card._blocks[0].kind == "animation" and card._blocks[0].scene is not None


def test_unfilled_placeholder_is_dropped_and_the_gap_closes(qt_app):
    card = make_card()
    card.reserve_animation("roll")
    card.add_note("after")
    before = card._blocks_height()
    card.drop_pending(time.monotonic() + 1)
    assert [b.kind for b in card._blocks] == ["note"] and card._blocks_height() < before


def test_director_delivers_late_scenes_and_ignores_strangers(qt_app):
    seen = []
    director = make_director(card_event=seen.append)  # plus cards double recording reserve/fill
    ...  # start a plan with animate(label="roll", text=""); deliver_scene("roll", json) → fill called once;
    # deliver_scene("other", json) → ignored; after playback finished + 2 s (fake timer), drop_pending called
```

Plus: `parse_visual_reply("see [ANIMATE:roll] go")` yields one animate event with `label="roll"`, `text=""`;
Review Focus 1: a reply whose scene never arrives → after finish + grace the placeholder is gone and later notes
were never delayed.

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** the full suite → PASS.
- [ ] **Step 5: Commit** — `feat(card): scenes still on their way keep a slot and fill in when they arrive`

---

### Task 5: Start playing as soon as the spoken part is ready

**Files:**
- Modify: `clicky/controller.py` (`_respond`, new signal), `clicky/app.py` (wire `scene_arrived` →
  `visual_director.deliver_scene`)
- Test: `tests/test_controller.py`, `tests/test_end_to_end.py` (only if its fake stream needs the new order; must not
  weaken it)

**Interfaces:**
- Consumes: `VisualDirector.deliver_scene` (Task 4).
- Produces: `CompanionController.scene_arrived = Signal(str, str)` (name, scene JSON), emitted on the GUI thread only
  for the current generation, once per complete `<scene name=…>` block that streams in after the reply was emitted.
- Produces: in `_respond`, "spoken part complete" = first `<scene` seen or stream end. Then: build the plan from the
  text before the first `<scene`, await the speech (early fetch as today), emit `_reply_ready` (playback starts), and
  keep consuming the stream, emitting each completed scene block. Scenes already complete before the reply is
  emitted go straight into the plan (as today). Text after the first `<scene` that isn't a scene block is ignored
  (logged at debug). History: `remembered_text` = the spoken part with tags (as today).
- Produces: one INFO log line per answer: `answer timing: spoken part 3.1 s, audio 5.0 s, first sound 5.1 s, reply
  complete 9.8 s` (seconds since question end; "first sound" logged from `_on_reply_ready`/player started).

- [ ] **Step 1: Write the failing tests** (`tests/test_controller.py`, using `FakeServices` with a controllable
  stream that yields chunks then waits on an event)

```python
def test_reply_is_emitted_before_scene_blocks_finish_streaming(qt_app, runner):
    ...
    # stream: 'hi [ANIMATE:a] there <scene name="a">{' ... (blocked) ... '}</scene>'
    # assert visuals_ready fired while the stream is still blocked; the animate event has text "" and label "a";
    # release the stream → scene_arrived("a", json) fires once


def test_late_scenes_from_an_interrupted_answer_are_ignored(qt_app, runner):
    ...
    # emit reply, then interrupt (push-to-talk pressed), then release the stream → no scene_arrived  (Review Focus 4)


def test_scenes_complete_before_the_reply_stay_in_the_plan(qt_app, runner): ...


def test_answer_timing_is_logged(qt_app, runner, caplog): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** the full suite (incl. `test_end_to_end`) → PASS.
- [ ] **Step 5: Commit** — `feat(controller): start speaking and drawing once the spoken part is ready`

---

### Task 6: Never more than 15 seconds

**Files:**
- Modify: `clicky/controller.py`
- Test: `tests/test_controller.py`

**Interfaces:**
- Produces: `ANSWER_DEADLINE_SECONDS = 15.0`, `HOLDING_LINE = "still thinking, one moment."`; the controller takes
  an injectable `monotonic: Callable[[], float] = time.monotonic` and records the question-end time when push-to-talk
  is released or a typed/chip question is sent.
- Produces: in `_respond`, a deadline at question end + 15 s, applied across waiting for the spoken part and for the
  speech audio. At the deadline, if no reply has been emitted:
  - spoken text so far has ≥ 1 complete sentence (`.`, `!`, `?` followed by space/end) → cut there, build the plan
    from that text, speak it with whatever voice can be ready immediately (the early Kokoro/ElevenLabs audio if done,
    else the Windows voice via the existing `speak_text` path), emit the reply; the stream keeps running for scenes
    only; text after the cut is never spoken.
  - otherwise → emit a holding notice spoken with the Windows voice (`speak_text(HOLDING_LINE)`), then continue; when
    the reply is ready it plays normally as the same answer (one history entry).
  - with no voice at all, the answer text is shown by the deadline (same cut rule).

- [ ] **Step 1: Write the failing tests** (fake clock + blocked stream)

```python
def test_cut_off_speaks_up_to_the_last_full_sentence_at_15_s(qt_app, runner):
    ...
    # stream "One. Two three" then blocks; clock passes 15 s → reply emitted with spoken_text == "One."


def test_holding_line_when_no_sentence_is_ready_then_the_answer_follows_once(qt_app, runner):
    ...  # Review Focus 5
    # stream "One two" then blocks; at 15 s player.speak_text(HOLDING_LINE) called once; release stream →
    # exactly one visuals_ready for the answer, and history gets one entry


def test_slow_speech_audio_falls_back_to_the_windows_voice_at_15_s(qt_app, runner):
    ...
    # spoken part done at 2 s, fetch_speech blocks; at 15 s reply emitted with speech_audio None → speak_text(answer)


def test_fast_answers_are_unaffected(qt_app, runner):
    ...
    # everything ready at 3 s → no holding line, normal audio playback
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** the full suite → PASS.
- [ ] **Step 5: Commit** — `feat(controller): answers start within 15 seconds, always`

---

### Task 7: Teach the model to draw throughout (same talk)

**Files:**
- Modify: `clicky/prompts.py`, `AGENTS.md`
- Test: `tests/test_prompts.py`

**Interfaces:**
- Consumes: `MAX_MOTIONS` (Task 3), `find_icon` (Task 2).

- [ ] **Step 1: Write the failing tests**

```python
def test_prompt_teaches_each_short_drawing_tag_with_an_example():
    for tag in ("[MERGE:", "[SPLIT:", "[EXCHANGE:", "[CHANGE:", "[COMPARE:"):
        assert COMPANION_SYSTEM_PROMPT.count(tag) >= 2
    assert f"up to {MAX_MOTIONS} short drawings" in COMPANION_SYSTEM_PROMPT.lower()


def test_prompt_asks_for_a_visual_after_every_sentence_and_sketches_on_every_step():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "every sentence" in lowered and "every step" in lowered and "sketch" in lowered


def test_prompt_does_not_ask_for_shorter_answers():
    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "fewer words" not in lowered and "shorter" not in lowered


def test_example_steps_all_have_sketches_that_resolve_to_icons(): ...
def test_examples_include_a_code_motion_with_a_link_and_a_second_card(): ...
def test_examples_average_at_least_one_visual_per_sentence(): ...
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**: rules for the five tags (syntax, uses, "prefer these over full scenes"); "after every
  sentence or step put a visual"; "every step names its sketch in 1–2 words (any everyday thing — Clicky finds the
  picture)"; "code questions show the code doing its job with a short drawing and link it to the code on screen when
  visible"; "use a second card for a worked example, a comparison or code in action"; keep spoken length as now (no
  length cuts). Examples: `.join` (MERGE + LINK), app↔database (EXCHANGE + RING), a procedure (STEP with a sketch on
  every step), a worked example on a second card (CHANGE). Keep all existing prompt tests passing. `AGENTS.md`: one
  rule line pointing at the spec, `MAX_MOTIONS`, the icon library and the 15 s limit.
- [ ] **Step 4: Run** the full suite → PASS.
- [ ] **Step 5: Commit** — `feat(prompt): draw throughout with short drawings and sketches, same amount of talk`

---

### Task 8: Live check and the speech-timing decision

**Files:**
- Create: `scripts/check_drawing.py` (dev tool; reads the Worker URL from `.env` like the app; never prints it)
- Test: none (dev script); results go in the report

**Interfaces:**
- Produces: `python scripts/check_drawing.py` — asks the live model (current `CLICKY_MODEL`/effort) these questions
  with no screenshot: "how do I make a cup of pour-over coffee, step by step?", "explain what python's str.join does,
  like ', '.join(names)", "how does a web app's code talk to a database?", "explain compound interest, then show me a
  worked example with real numbers", "how does a for loop add up a list?". For each it prints: visuals per sentence,
  steps with/without a sketch that resolves, motion count, card count, spoken chars, time to spoken part complete and
  to reply complete, and the Kokoro synthesis time of the spoken text (if the Kokoro model is installed).

- [ ] **Step 1: Write and run the script.** Targets: visuals/sentence ≥ 1 on average; all steps sketched; code
  questions include a motion; the worked-example question opens a second card; spoken chars within ≈ 470–810;
  spoken-part time + Kokoro time < 15 s on every question.
- [ ] **Step 2: If a model-behaviour target misses**, tune the prompt (Task 7 tests must stay green) and re-run — up
  to three rounds; then report the numbers and what still misses.
- [ ] **Step 3: Decide Task 9.** If spoken-part time + Kokoro time ≥ 12 s on any question (3 s margin), Task 9 is
  required; otherwise record "sentence-by-sentence speech not needed" with the numbers.
- [ ] **Step 4: Commit** — `chore: live drawing check script` (+ any prompt tuning, as `fix(prompt): …`)

---

### Task 9 (only if Task 8 requires it): Speak sentence by sentence

**Files:**
- Modify: `clicky/controller.py`, `clicky/system_voice.py` (`VoiceOutput`), `clicky/services.py`
- Test: `tests/test_controller.py`, `tests/test_system_voice.py`

**Interfaces:**
- Produces: `VoiceOutput.play_clips(first: bytes, clip_text_lengths: list[int])` starts clip 1 immediately;
  `VoiceOutput.append_clip(audio: bytes)` (GUI thread, via a controller signal as each later clip is made) queues the
  next clip; one `started`, one `finished`, and one combined
  `progress` 0..1 across clips (weighted by each clip's text length until its duration is known), so `heard_part`,
  history cut-offs and visual timing are unchanged.
- Produces: the controller splits the spoken text into sentences, synthesises the first, starts playback, and
  synthesises the rest in order in the worker thread.

- [ ] **Step 1: Failing tests**: combined progress is monotonic and reaches 1.0 exactly once; `finished` fires once
  after the last clip; interrupting stops all clips; heard fraction at a mid-clip interrupt maps to the right text.
- [ ] **Step 2–4:** run → FAIL, implement, full suite → PASS; re-run `scripts/check_drawing.py` timing → < 15 s.
- [ ] **Step 5: Commit** — `feat(voice): speak sentence by sentence so the first words come sooner`
