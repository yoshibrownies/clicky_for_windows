# Step lists, links to the screen, traced rings, wide and multiple cards

Date: 2026-11-09 · Status: awaiting Yoshi's approval (builder-checked) · Size: project · Approach picked by Yoshi: A (extend the card)

## Intent
Yoshi recorded two reference videos (`~/Downloads/Example_vid_1.mov`, `~/Downloads/example_vid_2.mov`) of a
Clicky-style tutor and asked to replicate how its graphics look and behave. The point is explanations that tie
together what's on the card and what's on the screen, with the cursor visibly doing the drawing, so you can follow
along with your eyes.

What the videos show (frames checked at 1.5 s steps):
- **Video 2 (croissants):** the card is a numbered step list: a circled number, a step line, an optional smaller line
  under it, and a small hand-drawn sketch on the right of some steps. As each step is spoken, a red triangle cursor
  draws a slightly curved red line from the step out to something off the card (there, a photo pinned on the
  desktop).
- **Video 1 (Bayesian network):** the card shows nodes the model placed itself (Rain top left, Sprinkler top right,
  Wet grass bottom middle, arrows between), plus a "label …… value" row and a footnote. When a node is mentioned, the
  cursor flies into the card and traces a green ring around it; the ring stays. A rounded box is also drawn around
  something on the real screen.

## Goals
1. **Step lists** on the card, numbered, each with an optional sub-line and an optional small sketch.
2. **Links**: a hand-drawn line from a card item (a step, a note, a scene object) to a spot on the real screen, with
   the target boxed, drawn by the cursor, and staying attached when the card moves.
3. **Nodes where the model wants them**: a still diagram with positioned nodes and arrows, drawn on the card.
4. **Cursor drawing inside the card**: rings traced around card items (nodes, steps), with the buddy cursor at the
   tip of the stroke, as it already is for handwriting.
5. **Bigger cards and more than one card**: the model can ask for a wide card, and can open a second or third card
   beside the first.

## Non-goals
- Photos. Yoshi: only worth it when the picture is a real existing diagram or detail that teaches something. Left
  for a later design (likely Wikimedia Commons search, free, no key). Nothing in this design should block adding a
  `[PHOTO:…]` card item later.
- Topic-specific icons, worked examples or layouts (Yoshi: "do not overfit"). Everything stays general.
- A free-form whole-screen "board" (approach B, rejected).
- Changing the Worker or the model.

## Anti-goals (would count as failure even if it technically works)
- Lines or rings that drift away from what they point at when the card is dragged or glides out of a mark's way.
- The cursor jumping about: it must move smoothly from writing → ring/link → back to writing.
- Replies getting much slower to start or much longer because the model is writing big layouts.
- Any overlay taking keyboard focus or blocking clicks (today's rules still hold: marks layer click-through; cards
  take the mouse for drag/close/scroll but never focus; all capture-excluded; timers only while something animates).

## Constraints (from the project)
- Tags are parsed by `visuals.py`; limits there (`MAX_*`) must match the limits stated in `prompts.py`; every scene
  example in the prompt must parse; prompt icon names must match `icons.ICON_NAMES` (all tested).
- Formulas only via `expressions.compile_formula`; SVG path data only via `paths.parse_path_data`.
- Qt objects on the GUI thread; `tests/test_end_to_end.py` keeps passing.
- History records only what was heard (`visuals.heard_part`); new tags must behave like existing ones there.

## Approaches considered
- **A. Extend the card and tag language (picked).** New inline tags, reuse the scene engine for placed nodes, reuse
  the pen → buddy path for the cursor, add a link stroke to the marks layer. Ships in independent steps on code that
  works today.
- **B. One free "board" per reply.** The model writes a whole layout (panels, nodes, lines, positions) up front and
  tags reveal pieces. Most flexible, but rewrites most visual code and delays the first drawing; rejected.
- **C. Render the card as HTML (QtWebEngine).** Big new dependency, focus/click-through harder; dropped early.

## Design

### New and changed tags
| Tag | Meaning | Limit per reply |
|---|---|---|
| `[STEP:text]` / `[STEP:text\|sub-line]` / `[STEP:text\|sub-line\|sketch]` | Adds the next numbered step to the current card. `sketch` is an icon name from `icons.ICON_NAMES`, or `path:<svg path data>` for the model's own small drawing. Empty sub-line allowed (`[STEP:Cut + roll\|\|triangle]`). Text ≤ 40 chars, sub-line ≤ 50. | 8 (`MAX_STEPS`) |
| `[LINK:item:x1,y1,x2,y2]` (+ optional `:screenN`) | Cursor draws a curved line from card item `item` to the screen box, then a rounded box round the target. | 4 (`MAX_LINKS`, separate from `MAX_MARKS`) |
| `[RING:item]` | Cursor traces a ring around card item `item`; the ring stays until the card goes. | 6 (`MAX_RINGS`) |
| `[CARD:title]` / `[CARD:title\|wide]` | Opens a new card beside the last one; following card tags go to it. The first `[CARD]` of a reply names the first card (same as `[TITLE]`). | 3 cards (`MAX_CARDS`) |
| `[TITLE:topic\|wide]` | Existing tag; optional `\|wide` makes the first card wide. | unchanged |
| `[HIGHLIGHT:label]` | Unchanged: the short-lived red ring that follows a moving scene object for ~3 s. `[RING]` is the new, traced, lasting ring. | 4 (unchanged) |

**Item names** (for LINK and RING), resolved on the newest card that has a match, else any earlier card:
- `step 3` → step number 3 of that card;
- a scene object's `label` (existing labels, as HIGHLIGHT uses today);
- otherwise the text of a step or note, matched case-insensitively by prefix (so `[RING:Chill overnight]` works).
An item that doesn't resolve: a ring is skipped; a link starts from the card's nearest edge instead (still useful).

**Timing: rings and links join the card's write queue.** The card writes blocks one after another and often runs
behind the speech, so a `[RING:step 3]` spoken right after `[STEP:…]` would otherwise fire before step 3 exists.
Instead, RING and LINK are queued on the card like any block: they start when the writing before them is done, and
they resolve their item at that moment (by then it is on the card). One cursor, one sequence: write → ring/link →
write, exactly as in the videos. A link's screen part is handed to the marks layer when its turn comes.

### Step rows (card)
- Circled number (small coral-red circle, number inside, like video 2), step text in the card's handwriting font,
  sub-line in the smaller soft-ink style under it.
- Sketch, when given, drawn on the right of the row in a fixed box (about 64 × 32 px), outlined in ink with a soft
  fill, written in with the same stroke-draw reveal scenes use. Icons via `icons.icon_subpaths`, paths via
  `paths.parse_path_data` (scaled to fit the box; bad data → no sketch, never an error).
- Rows write in like notes do (typed reveal); the pen, and so the buddy, moves along the text.
- Steps number per card, from 1.

### Placed nodes
No new tag. A `<scene>` whose objects don't move already draws nodes (circles with labels), arrows and text exactly
where the model puts them; the engine's build-up reveals them in order. The prompt gains one general example of a
still scene used as a node map (no topic-specific content beyond what the example needs), and says to use it when
"where things sit relative to each other" matters. On a wide card the animation panel is wider (same height ratio).

### Rings (cursor drawing in the card)
- A ring is a loose hand-drawn ellipse around the item's box (reuse `annotations.ellipse_points`), drawn over
  ~0.6 s in the card's accent green (video 1), line width ~2.6.
- While a ring draws, the card's pen position is the ring's stroke tip, so the existing `writing_point` → buddy path
  moves the cursor around it. Writing that would start meanwhile waits for the ring to finish (rings are short).
- Rings stay until the card fades/clears. A ring on a moving scene object follows it while the animation plays.

### Links (card → screen)
- Drawn on the marks layer (`annotations.py`), in global coordinates, coral red like today's circles (video 2's
  colour), width ~2.4: a gentle curve (quadratic with a small sideways bow and a little wobble) from the item's
  anchor to the nearest edge of the target box, then a rounded rectangle round the target (draw ~0.5 s + 0.4 s).
- **Anchor**: the right (or left, whichever faces the target) edge of the item, at its vertical middle. The card
  exposes `anchor_for(item) -> QPoint | None` (global) and the marks layer re-reads it every frame while the link
  exists, so the line stays attached when the card is dragged or glides.
- **How long it stays**: line and box stay for the whole reply and fade with the other screen marks (today 4 s after
  the reply ends), so nothing stale sits on the screen; `emptied → card.forget_marks` keeps working. If the card
  goes first (closed with the x, cleared), its links go with it. The anchor is re-read only while a link is drawing
  or the card is moving (`card.moved`), so no timer runs while everything is still.
- **Cursor**: while the link draws, the buddy is guided to the stroke tip (same `guide_to`), then returns to the
  card's pen.
- The target box counts as a mark the card avoids (`card.avoid`), as CIRCLE does today.
- A link across monitors: the line is drawn on each monitor's layer it crosses (each draws its clipped part).

### Wide and multiple cards
- Widths: normal 420 px (today), wide 680 px. Height rules unchanged (grows, then scrolls).
- A `CardStack` (new, `cards.py` or inside `lesson_card.py`) owns up to 3 `LessonCard`s for the reply: the first is
  today's card; `[CARD]` creates the next and places it beside the previous one (right if it fits on that screen,
  else left, else below), avoiding marks, top-aligned. All cards share the reply's fade/linger, clear together
  (Esc, tray "Clear screen", next question), and each can be dragged/closed/scrolled on its own.
- Everything that talks to "the card" today (`VisualDirector` sinks, follow-up chips anchor, `avoid`, the pen →
  buddy connection, `build_clear_controls`) goes through the stack: card text goes to the current card; chips sit
  under the last card; `avoid` applies to all; the buddy follows whichever card is writing.

### Prompt (`prompts.py`)
General lines only: steps for any process or procedure (one `[STEP]` per step, placed where it's spoken); link a
card item to the thing on screen it explains when both exist; ring a node or step the moment you talk about it;
`|wide` when the card holds a node map or long steps with sketches; a second card for a separate part (e.g. a
worked example beside the idea), at most 3. Update the existing examples so at least one uses STEP + LINK + RING
and one uses a still node scene; all must parse (tested).

### Testing
- Parser: each new tag, limits, bad bodies dropped, `heard_part` keeps reached STEP/LINK/RING/CARD tags.
- Card: step layout/numbering, sketch fallback, item resolution (`step 3`, label, text prefix), anchors move with
  the card, rings stay/clear, pen follows ring tip.
- Marks: link geometry (curve ends at the target edge, box drawn), anchor re-read on card move, links vanish with
  their card.
- Stack: placement beside/left/below, shared clear, chips under last card, limit of 3.
- Prompt/limit consistency tests extended to the new `MAX_*`.
- Live check: ask a procedure question with something relevant on screen and a "how do these relate" question;
  compare against the reference videos' frames.

## Calls I made (Yoshi didn't decide these; check them)
- Colours: rings green (card accent, video 1); links and step numbers coral red (video 2, matches today's circles).
- Wide = 680 px; at most 3 cards; at most 8 steps, 4 links, 6 rings per reply.
- `[HIGHLIGHT]` stays exactly as it is; `[RING]` is added beside it (keeps today's examples and tests valid).
- Placed nodes reuse `<scene>` rather than a new graph tag.
- A link whose card item can't be found still draws, from the card's edge.
- Rings and links wait their turn in the card's write queue (reviewer question: otherwise most would fire before
  their item exists).
- Links fade with the screen marks after the reply, not with the card.
- Sketch paths use the same coordinate convention as scene `path` objects.

## Left to the builder
Exact curve/wobble shapes, timings within the ranges above, row spacing, sketch box size, how `CardStack` is split
into files, and how cross-monitor link clipping is implemented.
