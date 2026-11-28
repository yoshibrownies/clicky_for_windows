# Step lists, links, rings, wide and multiple cards: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add numbered step rows with sketches, cursor-traced rings on card items, cursor-drawn links from a card item
to the real screen, wide cards and up to three cards per reply.

**Architecture:** New inline tags parsed in `visuals.py`, mapped in `controller.build_visual_plan`, dispatched by
`VisualDirector` to a new `CardStack` that owns up to three `LessonCard`s. Rings and links are queued on the card as
blocks, so they draw after the writing before them and the existing pen → buddy path moves the cursor along them.
A link's screen part is drawn by `AnnotationLayer` using the same pure geometry (`card_strokes.py`) and start time.

**Tech Stack:** Python 3.13, PySide6, pytest (Qt offscreen via `tests/conftest.py`), ruff.

**Spec:** `docs/superpowers/specs/2026-11-09-steps-links-rings-cards-design.md` (read it first).

## Global Constraints
- Run tests: `.venv\Scripts\python -m pytest -q`; lint: `.venv\Scripts\ruff check .` and `.venv\Scripts\ruff format .`.
  (In a worktree with no `.venv`, use `C:\Users\yoshi\Downloads\clicky-windows\.venv\Scripts\python`.)
- `visuals.py` `MAX_*` must match the limits stated in `prompts.py`; every prompt example must parse; prompt icon names
  must be in `icons.ICON_NAMES`.
- Limits: `MAX_STEPS = 8`, `MAX_LINKS = 4` (separate from `MAX_MARKS`), `MAX_RINGS = 6`, `MAX_CARDS = 3`;
  `[HIGHLIGHT]` unchanged (4). Step text ≤ 40 chars, sub-line ≤ 50, sketch path data ≤ 300 chars.
- Widths: `CARD_WIDTH = 420` (normal), `WIDE_CARD_WIDTH = 680`.
- Colours: rings green `GREEN = QColor(47, 158, 103)` (card accent); links, their target box and step-number circles
  coral red `QColor(244, 63, 94, 235)` (`annotations.CIRCLE_COLOR`).
- Overlays: marks layer click-through; cards take the mouse but never focus; all capture-excluded; timers only
  while something animates. Qt objects on the GUI thread only.
- Paths only via `paths.parse_path_data`, icons via `icons.icon_subpaths`; never `eval`/`exec`. Never raise on bad
  model input: drop it.
- `tests/test_end_to_end.py` keeps passing. Conventional commits on this branch; commit message ends with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus
1. Card dragged while a link is up → line start follows the item (test in Task 5).
2. `[RING:step 3]` spoken before step 3 is written → ring still lands on step 3 (test in Task 4).
3. Item named in RING/LINK that doesn't exist → ring skipped silently; link starts from the card edge facing the
   target (tests in Task 4).
4. Esc / "Clear screen" / new question with 3 cards and links up → all cards and links go at once (test in Task 6).
5. A fourth `[CARD]`, a ninth `[STEP]`, a fifth `[LINK]` → dropped, earlier ones unaffected (test in Task 1); content
   after a dropped `[CARD]` lands on the last card (test in Task 6).

---

### Task 1: Parse STEP, LINK, RING, CARD and `TITLE|wide`

**Files:**
- Modify: `clicky/visuals.py`, `clicky/controller.py` (`build_visual_plan`, `ScreenVisualEvent.kind` comment)
- Test: `tests/test_visuals.py`, `tests/test_controller.py`

**Interfaces:**
- Produces (`VisualEvent` / `ScreenVisualEvent`, no new fields):
  - `kind="step"`, `text="Mix dough|Knead until smooth|rectangle"` (always three `|`-separated parts after
    normalising; empty parts allowed; sketch is an icon name or `path:<data>`).
  - `kind="ring"`, `text=<item name>`.
  - `kind="link"`, `text=<item name>`, `box=(l,t,r,b)` (screenshot px in `VisualEvent`, global logical px in
    `ScreenVisualEvent`), `screen_number` like CIRCLE.
  - `kind="card"`, `text=<title>`, `label="wide"` or `""`.
  - `kind="title"`: `text=<topic>`, `label="wide"` when written `[TITLE:topic|wide]`.
  - Constants `MAX_STEPS = 8`, `MAX_LINKS = 4`, `MAX_RINGS = 6`, `MAX_CARDS = 3`, `MAX_STEP_TEXT = 40`,
    `MAX_STEP_SUBLINE = 50`, `MAX_SKETCH_PATH = 300`.

- [ ] **Step 1: Write the failing tests** (in `tests/test_visuals.py`)

```python
def test_step_tag_normalises_to_three_parts():
    reply = parse_visual_reply(
        "first [STEP:Mix dough|Knead until smooth|rectangle] then [STEP:Cut + roll||triangle] [STEP:Bake]"
    )
    steps = [e.text for e in reply.events if e.kind == "step"]
    assert steps == ["Mix dough|Knead until smooth|rectangle", "Cut + roll||triangle", "Bake||"]


def test_step_sketch_path_kept_and_long_path_dropped():
    ok = parse_visual_reply("[STEP:Fold|in thirds|path:M 0 0 L 1 0 L 1 1 Z]").events[0].text
    assert ok.endswith("|path:M 0 0 L 1 0 L 1 1 Z")
    long_path = "path:M 0 0 " + "L 1 1 " * 80
    assert parse_visual_reply(f"[STEP:Fold||{long_path}]").events[0].text == "Fold||"


def test_link_tag_has_item_and_box():
    event = parse_visual_reply("this [LINK:step 2:100,200,300,260] here").events[0]
    assert (event.kind, event.text, event.box, event.screen_number) == ("link", "step 2", (100, 200, 300, 260), None)
    assert parse_visual_reply("[LINK:Chill overnight:10,20,90,60:screen2]").events[0].screen_number == 2


def test_bad_link_and_empty_ring_dropped():
    assert parse_visual_reply("[LINK:step 2:1,2,3] [LINK::1,2,30,40] [RING:  ]").events == ()


def test_card_and_wide_title():
    events = parse_visual_reply("[TITLE:croissants|wide] a [CARD:worked example] b [CARD:more|wide]").events
    assert [(e.kind, e.text, e.label) for e in events] == [
        ("title", "croissants", "wide"),
        ("card", "worked example", ""),
        ("card", "more", "wide"),
    ]


def test_new_tag_limits():
    text = " ".join(f"s [STEP:step {i}] [RING:step {i}] [LINK:step {i}:1,1,50,50] [CARD:c{i}]" for i in range(10))
    kinds = [e.kind for e in parse_visual_reply(text).events]
    assert kinds.count("step") == MAX_STEPS == 8
    assert kinds.count("ring") == MAX_RINGS == 6
    assert kinds.count("link") == MAX_LINKS == 4
    assert kinds.count("card") == MAX_CARDS == 3


def test_links_do_not_use_up_marks():
    marks = " ".join(f"[CIRCLE:{i},1,{i + 40},40]" for i in range(MAX_MARKS))
    reply = parse_visual_reply(marks + " [LINK:step 1:1,1,50,50]")
    assert sum(e.kind == "link" for e in reply.events) == 1


def test_heard_part_keeps_reached_new_tags():
    text = "one [STEP:a] two [RING:a] three [LINK:a:1,1,40,40] four [CARD:b] five six seven eight"
    assert "[CARD:b]" in heard_part(text, 0.75) and "[STEP:a]" in heard_part(text, 0.75)
```

And in `tests/test_controller.py`: `test_link_box_is_mapped_to_the_screen_and_keeps_its_item` — a capture with image
1000×500 on geometry `QRect(0, 0, 2000, 1000)`; `[LINK:step 1:100,100,200,150]` → one `ScreenVisualEvent` with
`kind="link"`, `text="step 1"`, `box=(200, 200, 400, 300)`; and `test_step_ring_card_pass_through_with_label` —
`[CARD:x|wide]` → `kind="card"`, `label="wide"`; `[STEP:a]`, `[RING:a]` pass through with their text.

- [ ] **Step 2: Run them to see them fail**

Run: `.venv\Scripts\python -m pytest tests/test_visuals.py tests/test_controller.py -q`
Expected: the new tests FAIL (unknown kinds dropped).

- [ ] **Step 3: Implement**

In `visuals.py`: add the four names to `KNOWN_TAG_NAMES`; `_parse_tag` handles them. `STEP`: split body on `|` into
at most 3 parts, collapse whitespace, truncate text/sub-line with "…" like notes, drop empty text; sketch kept if
it is a non-empty icon-like word (`[a-z_]{1,24}`, validity checked later by the card) or `path:` + ≤ 300 chars,
otherwise blanked. `LINK`: `rpartition`-style parse: optional `:screenN` (reuse `_split_screen_suffix`), then the last
`:`-separated part is the 4 numbers (reuse `_parse_box_tag` rules: right-left ≥ 2, bottom-top ≥ 2, non-negative),
everything before it is the item (non-empty, ≤ 40 chars). `RING`: text ≤ 40 chars, non-empty. `CARD` and `TITLE`:
a trailing `|wide` (case-insensitive) sets `label="wide"`; title text limits unchanged (TITLE 40, CARD 40).
Add `link` to the `limits`/`counts` with its own counter (not `"marks"`). `VisualEvent.kind` comment lists the new
kinds. In `controller.build_visual_plan`: `step`, `ring`, `card` join the pass-through tuple; pass-through events now
also copy `label` (so `title`/`card` keep `"wide"`); `link` goes through the box branch and keeps `text=event.text`.

- [ ] **Step 4: Run tests to see them pass**

Run: `.venv\Scripts\python -m pytest -q`
Expected: all PASS (including `test_end_to_end.py`).

- [ ] **Step 5: Commit** — `feat(visuals): parse STEP, LINK, RING, CARD and wide titles`

---

### Task 2: Pure stroke geometry and item matching (`card_strokes.py`)

**Files:**
- Create: `clicky/card_strokes.py` (no Qt imports)
- Test: `tests/test_card_strokes.py`

**Interfaces:**
- Produces:
  - `Point = tuple[float, float]`; `Box = tuple[float, float, float, float]` (left, top, right, bottom).
  - `link_points(start: Point, target: Box, seed: int, segments: int = 32) -> list[Point]` — gentle quadratic curve
    from `start` to the point on the target box's edge nearest `start` (outside the box by 4 px), bowed sideways by
    8% of the length (sign from `seed`), ±1.2 px wobble.
  - `rounded_box_points(target: Box, seed: int, padding: float = 6.0, radius: float = 10.0) -> list[Point]` — a
    closed rounded rectangle around the box, starting at the corner nearest the link's end side, overshooting its
    start by ~6% like a hand stroke.
  - `ring_points(box: Box, seed: int) -> list[Point]` — same as `annotations.ellipse_points` (move that function here
    and re-export it from `annotations` so existing imports keep working).
  - `partial_polyline(points, progress)` — move here from `annotations` too (re-export there).
  - `fit_subpaths(subpaths: list[list[Point]], box: Box, y_up: bool = True) -> list[list[Point]]` — scale to fit the
    box keeping aspect ratio, centred; `y_up` flips like scene `path` objects (same convention as the prompt teaches).
  - `match_item(name: str, items: list[tuple[str, str]]) -> int | None` — `items` are `(kind, text)` in card order
    (kinds `"step"`, `"note"`, `"label"`); `"step N"` → index of the N-th step; else exact case-insensitive text
    match; else case-insensitive prefix match (≥ 3 chars); newest match wins; `None` otherwise.
  - `nearest_edge_anchor(card: Box, target: Box) -> Point` — middle of the card side facing the target's centre.

- [ ] **Step 1: Write the failing tests**

```python
def test_link_ends_on_the_target_edge_facing_the_start():
    points = link_points((0, 100), (300, 80, 400, 120), seed=1)
    assert points[0] == (0, 100)
    end_x, end_y = points[-1]
    assert 292 <= end_x <= 300 and 80 <= end_y <= 120


def test_link_bows_sideways_by_seed():
    up = link_points((0, 0), (400, -10, 500, 10), seed=1)
    down = link_points((0, 0), (400, -10, 500, 10), seed=2)
    assert (up[16][1] > 0) != (down[16][1] > 0)


def test_rounded_box_surrounds_the_target_and_closes():
    pts = rounded_box_points((100, 100, 200, 150), seed=3)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert min(xs) < 100 and max(xs) > 200 and min(ys) < 100 and max(ys) > 150
    assert math.dist(pts[0], pts[-1]) < 40


def test_fit_subpaths_keeps_aspect_and_flips_y():
    fitted = fit_subpaths([[(0, 0), (2, 1)]], (0, 0, 64, 32))
    assert fitted[0][0] == pytest.approx((0, 32)) and fitted[0][1] == pytest.approx((64, 0))


def test_match_item_rules():
    items = [("step", "Mix dough"), ("note", "chill overnight"), ("step", "Chill overnight"), ("label", "rain")]
    assert match_item("step 2", items) == 2
    assert match_item("CHILL OVERNIGHT", items) == 2  # newest exact match
    assert match_item("mix", items) == 0  # prefix
    assert match_item("rain", items) == 3
    assert match_item("step 5", items) is None and match_item("xy", items) is None


def test_nearest_edge_anchor_faces_target():
    assert nearest_edge_anchor((0, 0, 400, 300), (900, 100, 950, 150)) == (400, 150)
    assert nearest_edge_anchor((500, 0, 900, 300), (0, 100, 50, 150)) == (500, 150)


def test_annotations_reexports_still_work():
    from clicky.annotations import ellipse_points, partial_polyline as old

    assert old is partial_polyline and ellipse_points((0, 0, 10, 10), seed=1) == ring_points((0, 0, 10, 10), seed=1)
```

- [ ] **Step 2: Run to see them fail** — `.venv\Scripts\python -m pytest tests/test_card_strokes.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** the functions above in `clicky/card_strokes.py`; in `annotations.py` replace the two
  moved functions with `from clicky.card_strokes import partial_polyline, ring_points as ellipse_points`.
- [ ] **Step 4: Run all tests** — `.venv\Scripts\python -m pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat: shared stroke geometry for links, boxes, rings and sketches`

---

### Task 3: Card width per instance, and step rows with sketches

**Files:**
- Modify: `clicky/lesson_card.py`
- Test: `tests/test_lesson_card.py`

**Interfaces:**
- Consumes: `card_strokes.fit_subpaths`, `paths.parse_path_data`, `icons.icon_subpaths`.
- Produces on `LessonCard`:
  - `__init__(..., wide: bool = False)`; property `card_width -> int` (420 or 680); `set_wide(wide: bool) -> None`
    (only before the first block; resizes; ignored afterwards).
  - `add_step(spec: str) -> None` — `spec` as produced by Task 1 (`"text|sub|sketch"`).
  - `items() -> list[tuple[str, str]]` — `(kind, text)` for steps (`"step"`), notes (`"note"`) and every scene object
    label in animation blocks (`"label"`), in card order, for `match_item`.
  - Module constants `WIDE_CARD_WIDTH = 680`, `STEP_NUMBER_DIAMETER = 20`, `SKETCH_BOX = (64, 32)`,
    `STEP_SUBLINE_STYLE` sizes: step text 16 px / line 26; sub-line 13 px / line 20.

- [ ] **Step 1: Write the failing tests**

```python
def test_wide_card_is_wider_and_wraps_later(qapp):
    normal, wide = LessonCard(max_height=600), LessonCard(max_height=600, wide=True)
    assert wide.card_width == 680 and normal.card_width == 420
    text = "a fairly long note that will wrap on a narrow card but not on a wide one"
    normal.add_note(text)
    wide.add_note(text)
    assert len(wide._blocks[0].lines) < len(normal._blocks[0].lines)
    assert wide.width() == 680 + 2 * SHADOW


def test_steps_number_themselves_per_card(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough|Knead until smooth|rectangle")
    card.add_step("Chill overnight||")
    assert [(b.kind, b.step_number) for b in card._blocks] == [("step", 1), ("step", 2)]
    assert card.items() == [("step", "Mix dough"), ("step", "Chill overnight")]


def test_step_with_sub_line_is_taller_and_bad_sketch_is_dropped(qapp):
    card = LessonCard(max_height=600)
    card.add_step("A|has a sub line|")
    card.add_step("B||not_an_icon")
    card.add_step("C||path:M 0 0 L")
    assert card._blocks[0].height > card._blocks[1].height
    assert card._blocks[1].sketch is None and card._blocks[2].sketch is None


def test_step_sketch_from_icon_and_path(qapp):
    card = LessonCard(max_height=600)
    card.add_step(f"A||{ICON_NAMES[0]}")
    card.add_step("B||path:M 0 0 L 2 0 L 2 1 Z")
    assert card._blocks[0].sketch and card._blocks[1].sketch


def test_step_paints_and_pen_moves_along_text(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough|Knead|rectangle")
    card.grab()  # paints without error
    start = card._pen_position(card._blocks[0].starts_at + 0.05)
    later = card._pen_position(card._blocks[0].starts_at + 0.2)
    assert later.x() > start.x()
```

- [ ] **Step 2: Run to see them fail** — `.venv\Scripts\python -m pytest tests/test_lesson_card.py -q` → new tests FAIL.
- [ ] **Step 3: Implement.** Replace every use of `CARD_WIDTH` inside `LessonCard` (wrapping, `resize`, `_reset`)
  with `self.card_width`. `_Block` gains `step_number: int = 0`, `sub_lines: list[str]`, `sketch: list[list[Point]] |
  None` (already fitted to `SKETCH_BOX` at its origin). A step block: left column is the number circle (coral red
  outline, number inside, `ui_font` 12), text wraps to `card_width - 2*PADDING_X - number column - (sketch box + 12
  if sketch)`; sub-line in soft ink under it. Reveal = text+sub-line typed like a note (`speed` 1.0); the sketch
  draws by `paths.partial_subpaths` over the last 0.4 s of the reveal, ink outline + `NODE_FILL`. Pen: during typing
  → text pen (generalise `_text_pen` to step blocks); during the sketch → current tip of the sketch stroke.
  `TEXT_STYLES` gains `"step": (16, Normal, 26, 1.0)` and `"subline": (13, Normal, 20, 1.0)`.
- [ ] **Step 4: Run all tests** → PASS. Then `ruff check .` and `ruff format .` clean.
- [ ] **Step 5: Commit** — `feat(card): wide cards and numbered step rows with sketches`

---

### Task 4: Rings and link blocks queued on the card

**Files:**
- Modify: `clicky/lesson_card.py`
- Test: `tests/test_lesson_card.py` (rings/links), keep `tests/test_highlight.py` passing unchanged

**Interfaces:**
- Consumes: `card_strokes.match_item`, `ring_points`, `link_points`, `rounded_box_points`, `partial_polyline`,
  `nearest_edge_anchor`.
- Produces on `LessonCard`:
  - `ring(item: str) -> None` — queues a zero-height `"ring"` block (`reveal_seconds = RING_DRAW_SECONDS = 0.6`).
  - `link(item: str, box: tuple[int, int, int, int]) -> None` — queues a zero-height `"link"` block
    (`reveal_seconds = LINK_DRAW_SECONDS + LINK_BOX_SECONDS = 0.5 + 0.4`), `box` in global logical px.
  - `link_started = Signal(object)` — emitted once when a link block's turn comes, with `LinkRequest(card=self,
    item=str, box=tuple, seed=int, started_at=float)` (frozen dataclass in `lesson_card.py`).
  - `anchor_for(item: str, toward: tuple[int,int,int,int]) -> QPoint` — global point: the item's row edge facing the
    target at its vertical middle; if the item doesn't resolve (or is scrolled out of view), the card's nearest edge
    (`nearest_edge_anchor`).
  - `item_rect(item: str) -> QRectF | None` — local rect of a step row, note block, or scene object (via
    `ScenePainter` label rects for the newest animation having the label).
  - Module constants `RING_DRAW_SECONDS = 0.6`, `RING_WIDTH = 2.6`, `LINK_DRAW_SECONDS = 0.5`,
    `LINK_BOX_SECONDS = 0.4`.

- [ ] **Step 1: Write the failing tests**

```python
def test_ring_waits_for_its_step_to_be_written(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough||")
    card.add_step("Chill overnight||")
    card.add_step("Enclose butter||")
    card.ring("step 3")  # spoken before step 3 is written
    ring = card._blocks[-1]
    assert ring.kind == "ring" and ring.starts_at >= card._blocks[2].starts_at + card._blocks[2].reveal_seconds - 1e-6
    assert card.item_rect("step 3") is not None


def test_pen_follows_the_ring_tip(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough||")
    card.ring("Mix dough")
    ring = card._blocks[-1]
    a, b = card._pen_position(ring.starts_at + 0.1), card._pen_position(ring.starts_at + 0.4)
    assert a != b and card.item_rect("Mix dough").adjusted(-40, -40, 40, 40).contains(b)


def test_ring_on_unknown_item_draws_nothing(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough||")
    card.ring("nonsense")
    assert card.resolved_rings(time.monotonic() + 5) == []


def test_rings_stay_until_card_clears(qapp):
    card = LessonCard(max_height=600)
    card.add_step("A||")
    card.ring("A")
    assert len(card.resolved_rings(time.monotonic() + 30)) == 1
    card._reset()
    assert card.resolved_rings(time.monotonic()) == []


def test_link_block_emits_once_when_its_turn_comes(qapp):
    card = LessonCard(max_height=600)
    seen = []
    card.link_started.connect(seen.append)
    card.add_step("Mix dough||")
    card.link("Mix dough", (1500, 300, 1600, 380))
    card._tick()
    assert seen == []  # step still being written
    link = card._blocks[-1]
    with patch("clicky.lesson_card.time.monotonic", return_value=link.starts_at + 0.01):
        card._tick()
        card._tick()
    assert len(seen) == 1 and seen[0].item == "Mix dough" and seen[0].box == (1500, 300, 1600, 380)


def test_anchor_faces_target_and_falls_back_to_card_edge(qapp):
    card = LessonCard(max_height=600)
    card.add_step("Mix dough||")
    card.move(100, 100)
    right = card.anchor_for("Mix dough", (2000, 0, 2100, 50))
    missing = card.anchor_for("nope", (2000, 0, 2100, 50))
    assert right.x() >= card.geometry().left() + card.card_width - 40
    assert missing.x() == card.geometry().left() + SHADOW + card.card_width


def test_pen_follows_link_tip_off_the_card(qapp):
    card = LessonCard(max_height=600)
    card.add_step("A||")
    card.move(0, 0)
    card.link("A", (1500, 300, 1600, 380))
    link = card._blocks[-1]
    tip = card.mapToGlobal(card._pen_position(link.starts_at + LINK_DRAW_SECONDS * 0.9).toPoint())
    assert tip.x() > card.geometry().right()
```

(`resolved_rings(now) -> list[QRectF]` is a small public helper returning the rects of rings that have started and
resolved; it is what painting uses.)

- [ ] **Step 2: Run to see them fail** → FAIL.
- [ ] **Step 3: Implement.** Ring/link blocks have `height = 0` and contribute no `BLOCK_GAP` (adjust `_blocks_height`
  and `_block_tops` to skip zero-height blocks). Ring blocks resolve their item when they start (`match_item` over
  `items()`, then `item_rect`), store the result on the block (`ring_rect`), and paint `ring_points` in `GREEN` with
  `partial_polyline` by eased progress; full ring afterwards until reset. A ring on a moving scene object re-reads
  `item_rect` each frame while that animation plays. `_pen_position`: an unfinished ring/link block, if it is the
  newest started moving block, gives the stroke tip (rings: local; links: `mapFromGlobal` of the tip of
  `link_points(anchor, box, seed)` during the line phase, then of `rounded_box_points` during the box phase). In
  `_tick`, emit `link_started` once per link block (flag on the block) when `now >= starts_at`. Seeds: a running
  counter per card. `_reset` clears all.
- [ ] **Step 4: Run all tests** → PASS (incl. `test_highlight.py`).
- [ ] **Step 5: Commit** — `feat(card): rings and links wait their turn and the pen traces them`

---

### Task 5: Links on the marks layer

**Files:**
- Modify: `clicky/annotations.py`
- Test: `tests/test_annotations.py`

**Interfaces:**
- Consumes: `LinkRequest` (Task 4), `card_strokes.link_points`, `rounded_box_points`.
- Produces on `AnnotationLayer`:
  - `add_link(request, anchor: Callable[[], QPoint]) -> None` — draws on the layer window of the target's screen, and
    also on the anchor's screen's window when different (each gets the full points in its own local coordinates).
  - `refresh_links() -> None` — re-reads every live link's anchor, rebuilds its points, repaints once (connect to
    each card's `moved`).
  - `remove_links_of(card) -> None` — removes that card's links at once (card faded/closed/cleared).
  - Links fade with marks (`finish`/`clear` already schedule fades for every `_Mark`), and count for `emptied`.

- [ ] **Step 1: Write the failing tests**

```python
def test_link_draws_line_then_box(qapp):
    layer = AnnotationLayer()
    anchor = QPoint(100, 100)
    layer.add_link(
        LinkRequest(card=None, item="A", box=(500, 80, 600, 120), seed=1, started_at=time.monotonic()), lambda: anchor
    )
    window = layer.visible_windows()[0]
    kinds = [m.kind for m in window.marks]
    assert kinds == ["link_line", "link_box"]
    line, box = window.marks
    assert box.started_at == pytest.approx(line.started_at + LINK_DRAW_SECONDS)
    assert line.color == CIRCLE_COLOR


def test_link_start_follows_the_anchor(qapp):
    layer = AnnotationLayer()
    anchor = {"p": QPoint(100, 100)}
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: anchor["p"])
    anchor["p"] = QPoint(150, 300)
    layer.refresh_links()
    line = layer.visible_windows()[0].marks[0]
    origin = layer.visible_windows()[0].screen_geometry.topLeft()
    assert line.points[0] == (150 - origin.x(), 300 - origin.y())


def test_remove_links_of_a_card_leaves_other_marks(qapp):
    layer = AnnotationLayer()
    card = object()
    layer.add_link(LinkRequest(card, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    layer.add_mark(SimpleNamespace(kind="circle", box=(10, 10, 60, 40)))
    layer.remove_links_of(card)
    assert [m.kind for m in layer.visible_windows()[0].marks] == ["circle"]


def test_links_fade_with_marks_after_the_reply(qapp):
    layer = AnnotationLayer(linger_seconds=4.0)
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    layer.finish()
    assert all(m.fade_at is not None for m in layer.visible_windows()[0].marks)
```

- [ ] **Step 2: Run to see them fail** → FAIL.
- [ ] **Step 3: Implement.** `_Mark` gains `kind: str = ""` (`"underline"`, `"circle"`, `"link_line"`, `"link_box"`),
  `owner: object | None = None`, `link_id: int = 0`. `add_link` stores `(request, anchor, link_id)` in
  `self._links`, makes the two marks (line width 2.4, `CIRCLE_COLOR`; box `started_at = request.started_at +
  LINK_DRAW_SECONDS`, `draw_seconds = LINK_BOX_SECONDS`), starts the timer. `refresh_links` recomputes the line
  marks' points from the anchor (box unchanged), calls `update()` on affected windows (no timer needed). `add_mark`
  sets `kind` on the marks it creates. Remove `_links` entries whose marks are gone in `_tick`.
- [ ] **Step 4: Run all tests** → PASS.
- [ ] **Step 5: Commit** — `feat(marks): links from a card item to the screen, attached as the card moves`

---

### Task 6: `CardStack`: up to three cards per reply

**Files:**
- Create: `clicky/card_stack.py`
- Test: `tests/test_card_stack.py`

**Interfaces:**
- Consumes: `LessonCard` (Tasks 3–4).
- Produces:
  - `place_beside(previous: QRect, size: QSize, available: QRect, gap: int = 16) -> QPoint` — right of `previous`
    top-aligned if it fits in `available`; else left; else below `previous` (clamped into `available`).
  - `class CardStack(QObject)`, `__init__(card_factory: Callable[[bool], LessonCard] = lambda wide: LessonCard(wide=wide))`;
    signals `writing_point(object)`, `faded()` (last card gone), `appeared()`, `moved()`, `closed()`,
    `link_started(object)`, `card_faded(object)` (a card gone: carries it, for `remove_links_of`).
  - Methods (route to the current = newest card unless stated): `set_title(text, wide=False)` (first card; `wide`
    applies via `set_wide` before content), `open_card(title, wide=False)` (new card placed by `place_beside` next
    to the current one, ignored beyond `MAX_CARDS`, extra content then goes to the last card),
    `add_heading/add_note/add_formula/add_step/set_diagram/play_animation/highlight/ring/link`; `ring`/`link` resolve
    on the newest card whose `items()` match (`match_item`), else the current card; `finish()`, `clear()`,
    `start_reply()`, `set_enabled(bool)`, `forget_marks()`, `avoid(rect)` (all cards); `cards() -> list[LessonCard]`;
    `is_visible() -> bool`; `last_geometry() -> QRect | None` (for chips); `anchor_for(card, item, toward) -> QPoint`.
  - All cards share the first card's fade: `finish()` calls `finish()` on each; `faded` when every card is gone.
    A new reply (`start_reply` + first content) begins with a single card again.

- [ ] **Step 1: Write the failing tests**

```python
def test_place_beside_right_then_left_then_below():
    avail = QRect(0, 0, 1920, 1080)
    assert place_beside(QRect(100, 50, 444, 400), QSize(444, 300), avail) == QPoint(560, 50)
    assert place_beside(QRect(1400, 50, 444, 400), QSize(444, 300), avail) == QPoint(940, 50)
    assert place_beside(QRect(700, 50, 704, 400), QSize(704, 300), avail).y() == 50 + 400 + 16


def test_open_card_adds_up_to_three_and_routes_content(qapp):
    stack = CardStack()
    stack.add_note("first")
    stack.open_card("second", wide=True)
    stack.add_step("Mix||")
    stack.open_card("third")
    stack.open_card("fourth")
    stack.add_note("still third")
    cards = stack.cards()
    assert len(cards) == 3 and cards[1].card_width == 680 and cards[1].title == "second"
    assert cards[2].content_blocks()[-1] == ("note", "still third")


def test_ring_goes_to_the_card_that_has_the_item(qapp):
    stack = CardStack()
    stack.add_step("Mix dough||")
    stack.open_card("other")
    stack.ring("Mix dough")
    assert stack.cards()[0]._blocks[-1].kind == "ring"


def test_clear_removes_every_card_and_reports_each(qapp):
    stack = CardStack()
    gone = []
    stack.card_faded.connect(gone.append)
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    stack.open_card("c")
    stack.add_note("c")
    for card in stack.cards():
        card._reset()
    assert len(gone) == 3 and not stack.is_visible()


def test_new_reply_starts_with_one_card(qapp):
    stack = CardStack()
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    for card in stack.cards():
        card._reset()
    stack.start_reply()
    stack.add_note("fresh")
    assert len([c for c in stack.cards() if c.isVisible()]) == 1
```

- [ ] **Step 2: Run to see them fail** → FAIL.
- [ ] **Step 3: Implement** `card_stack.py`. Forward each card's signals (`writing_point`, `moved`, `appeared`,
  `link_started`) to the stack's; on each card's `faded` emit `card_faded(card)` and, when none visible, `faded`;
  `closed` from any card → `closed`. Spare cards beyond the first are hidden and reused on later replies.
- [ ] **Step 4: Run all tests** → PASS.
- [ ] **Step 5: Commit** — `feat: CardStack holds up to three cards beside each other`

---

### Task 7: Wire it up (director, app, clear controls, chips)

**Files:**
- Modify: `clicky/visual_director.py`, `clicky/app.py`
- Test: `tests/test_visual_director.py`, `tests/test_app_helpers.py`, `tests/test_gui_smoke.py`

**Interfaces:**
- Consumes: `CardStack` (Task 6), `AnnotationLayer.add_link/refresh_links/remove_links_of` (Task 5).
- Produces:
  - `VisualDirector(..., card_event: Callable[[object], None] | None = None)` — events of kind `"title"`, `"card"`,
    `"step"`, `"ring"`, `"link"` go to `card_event(event)`; `"heading"`, `"formula"`, `"highlight"` still go to
    `card_text`.
  - `build_clear_controls(director, annotation_layer, cards: CardStack, chips, overlay)` and
    `chips_anchor(cards: CardStack)` take the stack (`cards.is_visible()`, `cards.last_geometry()`).

- [ ] **Step 1: Write the failing tests**

```python
def test_director_routes_new_card_events(qapp):
    seen = []
    director = make_director(card_event=seen.append)  # existing test helper extended with the new sink
    events = [ScreenVisualEvent(kind=k, fraction=0.0, text="x") for k in ("title", "card", "step", "ring")]
    events.append(ScreenVisualEvent(kind="link", fraction=0.0, text="x", box=(1, 1, 50, 50)))
    director.start(VisualPlan("hi", tuple(events), has_audio=True))
    assert [e.kind for e in seen] == ["title", "card", "step", "ring", "link"]


def test_clear_all_clears_every_card_and_link(qapp):
    stack = CardStack()
    layer = AnnotationLayer()
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    clear_all, visible = build_clear_controls(FakeDirector(), layer, stack, FakeChips(), FakeOverlay())
    clear_all()
    QTest.qWait(300)
    assert not stack.is_visible()


def test_chips_sit_under_the_last_card(qapp):
    stack = CardStack()
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    assert chips_anchor(stack) == stack.cards()[1].geometry()
```

(Use the fakes the existing `test_app_helpers.py` already defines; extend them only as needed.)

- [ ] **Step 2: Run to see them fail** → FAIL.
- [ ] **Step 3: Implement.** In `app.py`: `card = LessonCard()` → `cards = CardStack()`; `add_card_text` routes
  heading/formula/highlight to `cards`; new `card_event(event)`: `title` → `cards.set_title(event.text, event.label ==
  "wide")`, `card` → `cards.open_card(event.text, event.label == "wide")`, `step` → `cards.add_step`, `ring` →
  `cards.ring`, `link` → `cards.link(event.text, event.box)` plus `cards.avoid(QRect(...))` for the target box (as
  `add_mark` does). Connect `cards.link_started` → `annotation_layer.add_link(request, lambda r=request:
  cards.anchor_for(r.card, r.item, r.box))` then `overlay.raise_()`; `cards.moved` → `annotation_layer.refresh_links`
  and `chips_follow_card`; `cards.card_faded` → `annotation_layer.remove_links_of`. Every other `card.` use
  (`writing_point`, `faded`, `appeared`, `closed`, `forget_marks`, `start_reply`, `finish`, `clear`,
  `tray.notepad_toggled` → `set_enabled`, shutdown `close`) moves to the stack. `diagram=cards.set_diagram`,
  `note=cards.add_note`, `play_animation` → `cards.play_animation`.
- [ ] **Step 4: Run all tests** → PASS (incl. `test_end_to_end.py`, `test_gui_smoke.py`).
- [ ] **Step 5: Commit** — `feat: route steps, rings, links and extra cards through the director and app`

---

### Task 8: Teach the model (prompt), then check it live

**Files:**
- Modify: `clicky/prompts.py`, `AGENTS.md` (one rule line)
- Test: `tests/test_prompts.py`

**Interfaces:**
- Consumes: `MAX_STEPS`, `MAX_LINKS`, `MAX_RINGS`, `MAX_CARDS`, `icons.ICON_NAMES`.

- [ ] **Step 1: Write the failing tests**

```python
def test_prompt_teaches_steps_links_rings_cards_with_examples():
    for tag in ("[STEP:", "[LINK:", "[RING:", "[CARD:"):
        assert COMPANION_SYSTEM_PROMPT.count(tag) >= 2, f"{tag} needs a rule and an example"
    assert "|wide" in COMPANION_SYSTEM_PROMPT


def test_prompt_limits_match_the_parser():
    from clicky.visuals import MAX_CARDS, MAX_LINKS, MAX_RINGS, MAX_STEPS

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    for phrase in (
        f"up to {MAX_STEPS} steps",
        f"up to {MAX_LINKS} links",
        f"up to {MAX_RINGS} rings",
        f"at most {MAX_CARDS} cards",
    ):
        assert phrase in lowered


def test_example_steps_rings_links_parse_and_use_real_icons():
    import re
    from clicky.icons import ICON_NAMES
    from clicky.visuals import parse_visual_reply

    examples = re.findall(r'^- user asks[^"]*"(.*)"\s*$', COMPANION_SYSTEM_PROMPT, flags=re.MULTILINE)
    events = [e for ex in examples for e in parse_visual_reply(ex).events]
    kinds = {e.kind for e in events}
    assert {"step", "ring", "link"} <= kinds
    for e in events:
        if e.kind == "step" and e.text.split("|")[2] and not e.text.split("|")[2].startswith("path:"):
            assert e.text.split("|")[2] in ICON_NAMES


def test_an_example_uses_a_still_scene_as_a_node_map():
    assert "node map" in COMPANION_SYSTEM_PROMPT.lower()
```

- [ ] **Step 2: Run to see them fail** → FAIL.
- [ ] **Step 3: Implement.** Add rules next to the card tags (wording general, no topic-specific content):
  `[STEP:text|smaller line|sketch]` "numbers the next step on the card … up to 8 steps … sketch is a figure name from
  the list or path:… (y up), optional"; `[RING:item]` "your cursor draws a ring around a step (`step 2`), a note, or
  an animation object's label on the card, the moment you talk about it … up to 6 rings"; `[LINK:item:x1,y1,x2,y2]`
  "your cursor draws a line from that card item to the thing on screen inside the box, and boxes it; use it when
  something on the card explains something visible … up to 4 links"; `[CARD:title]` / `|wide` "a second card for a
  separate part, at most 3 cards; add |wide to TITLE or CARD for a node map or steps with sketches"; and one line:
  "a node map is a still scene (nothing moves) with labelled circles and arrows placed where they belong; use it
  when how things sit relative to each other matters". Add one example using STEP (with an icon sketch from
  `ICON_NAMES`) + RING + LINK on visible screen content, and one with a still-scene node map + RING + `|wide`.
  Keep the prompt's existing examples passing. `AGENTS.md`: add one rule line pointing to the spec and stating the
  STEP/LINK/RING/CARD limits must match the prompt.
- [ ] **Step 4: Run all tests + lint** — `.venv\Scripts\python -m pytest -q`, `ruff check .`, `ruff format --check .` → PASS/clean.
- [ ] **Step 5: Live check.** Run Clicky from this worktree (`.venv\Scripts\python -m clicky`, `CLICKY_WORKER_URL`
  set as in the main folder) and ask (a) a step-by-step procedure question with something relevant on screen, (b) a
  "how do these things relate" question. Confirm: steps write with numbers and sketches; the cursor traces rings and
  draws links; links stay attached while dragging the card; Esc clears everything. Take screenshots and compare with
  the reference frames (`Example_vid_1.mov` ≈ 14 s, `example_vid_2.mov` ≈ 27 s). Report what doesn't match.
- [ ] **Step 6: Commit** — `feat(prompt): teach steps, rings, links, wide and extra cards`
