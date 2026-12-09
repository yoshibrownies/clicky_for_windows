# Drawings: cards, steps, scenes, marks

## Sub-features
- Lesson card (`[CARD]`, `[STEP:title|sub|sketch]`, headings, notes, formulas, `|wide`), follow-up chips
- Scenes (`[ANIMATE:name]` + `<scene>` JSON): 2D and 3D (`"space"`), icons, `path` sketches; short motion tags (`MERGE`, `SPLIT`, ...)
- Screen marks (`[POINT]`, underline, circle, `[RING]`, `[LINK]`, `[HIGHLIGHT]`)
- Limits (`MAX_*` in `visuals.py`) must match the prompt text

## How to get to it (user POV)
Ask an explanation question ("explain how a for loop works"); a card with steps and sketches appears beside the buddy.

## Driving it with render_reply.py
Write a reply containing the tags, run `scripts/render_reply.py`, open `card.png` and `scene-<name>.png`.
Proof: steps show numbered rows **with sketches drawn** (not blank), the scene shows its objects, `report.txt` has no
`FAILED to parse`. For model behaviour (does it draw after every sentence) use `scripts/check_drawing.py` (costs credit).

## Gotchas
- Card reveal and sketches are timed; the helper waits 3 s. An immediate grab shows only the first row.
- Overlays are capture-excluded: a real-screen screenshot will not show them; only offscreen grabs do.
- Drawing skills are in the prompt only when the question needs them (`clicky/skills.py`); a quick question gets none.
