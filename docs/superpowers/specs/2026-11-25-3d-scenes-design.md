# 3D scenes

Date: 2026-11-25 · Status: Yoshi asked for "a 3d graphics system" and then said "just dive in", so every choice
below is Claude's *(call)*. Yoshi reviews them in the final report.

## Intent
Some ideas live in space: shapes and solids, things arranged in depth, vectors and forces that don't lie in a plane,
surfaces like z = f(x, y), paths that wind round (helices, orbits seen at an angle). A flat 2D scene can only hint at
them. Clicky should be able to draw these in 3D, in the same animations it already writes, on the same lesson card.

## Goals
1. The model can write a **3D scene**: the same `<scene>` JSON with a `space` box instead of a 2D `world`, and 3D
   object kinds. Everything else is unchanged: numbers can be constants, formulas in t or keyframes; colours, labels,
   start/end, opacity, captions, `[HIGHLIGHT:label]` and `[RING:label]` all work.
2. It reads as 3D on a small card (about 380 x 200 px): shaded solids, mild perspective, a faint floor grid, and a
   view the model can slowly turn so depth is obvious.
3. **General**, not topic-specific: a small set of building blocks (sphere, box, rod, cone, point, line, arrow,
   text, curve, surface, polygon) that combine into anything. No stock models.
4. Same safety and cost rules as 2D scenes: no model code is executed (formulas go through `expressions`), bad
   input is skipped, never raises, and per-frame work stays capped so 60 fps on the GUI thread holds.

## Non-goals
Realistic lighting, shadows, textures, imported 3D models, the user rotating the view with the mouse, a GPU renderer.

## Anti-goals
- A new dependency or a separate GPU window (it would break the painted, capture-excluded, click-through card).
- 3D everywhere: the prompt must keep 2D as the default and use 3D only when depth matters.
- Longer or slower answers because of 3D.

## Approaches considered
A. **Pure-Python projection painted with QPainter** (chosen *(call)*, the route offered to Yoshi before "dive in"):
   3D objects are flattened to 2D shapes (faces, lines, discs) in a pure module, depth-sorted back to front
   (painter's algorithm) and painted like the rest of the card. No new package, keeps the card's look, testable
   offscreen. Limits: no true occlusion between intersecting faces, simple lighting.
B. Qt Quick 3D / Qt3D (already installed with PySide6): real GPU rendering and lighting, but it renders in its own
   surface, which fights the painted card, capture exclusion and offscreen tests.
C. Pre-rendered or browser (WebGL) panel: executes generated code or adds a browser engine; ruled out for 2D already.

## Design

### Scene JSON *(call)*
A scene is 3D when it has `space`:

```json
{"title": "...", "duration": 8,
 "space": {"x": [-3, 3], "y": [-3, 3], "z": [0, 4]},
 "view": {"turn": "-30 + 8*t", "tilt": 20},
 "axes": {"x": "...", "y": "...", "z": "..."},
 "floor": true,
 "objects": [...], "captions": [...]}
```

- Coordinates: x to the right, y away from you, **z up** (so a surface is z = f(x, y), as in maths books).
- `view.turn`: degrees the scene is turned about its vertical axis (default -30). `view.tilt`: degrees the camera
  looks down from (default 20, clamped to -80..85). Both are number values, so they can turn slowly with a formula.
- `axes` (optional): three axis lines along the space box's edges from (x min, y min, z min), with tick numbers and
  labels. `floor` (default true): a faint grid on z = z min.
- Without axes, one scale for all three axes, so spheres stay round and boxes square. **With axes the scene is a 3D
  graph and its box is stretched to a cube** (like a 3D plot), so a surface such as z = x² + y² over a 4 x 4 floor
  with z up to 8 isn't a tall sliver on a wide card. Normals use the inverse stretch so lighting matches the shape
  you see. (Added after the first live probe.)
- The space box is fitted to the card once, over every view the scene passes through (24 moments through its
  duration, big turns between them filled in every 10°), and cached on the Space: a turning view never zooms, and a
  still or slowly turning view fills the card.
- In a 3D scene, 2D-only kinds (circle, rect, plot, path, icon) are skipped.

### Object kinds *(call)*
| kind | numbers | notes |
|---|---|---|
| sphere | x, y, z, r | r in space units; shaded ball; `trail` |
| box | x, y, z, w, d, h, turn | centre and sizes along x, y, z; turn = degrees about vertical |
| rod | x1, y1, z1, x2, y2, z2, r | a cylinder between two points (bonds, pipes, pillars) |
| cone | x1, y1, z1, x2, y2, z2, r | base centre to tip |
| point | x, y, z, r | r in pixels (default 5); `trail` |
| line | x1, y1, z1, x2, y2, z2 | `dashed` |
| arrow | x, y, z, dx, dy, dz | head drawn on screen; `dashed` |
| text | x, y, z, text, size | always faces you; size in pixels |
| curve | x, y, z (formulas in s and t), from, to | s runs from..to; `dashed` |
| surface | fn (formula in x, y and t), x: [min, max], y: [min, max] | height z = fn; ranges default to the space |
| polygon | points: [[x, y, z], ...] | 3 to 12 fixed points, a flat face (planes, slabs) |

Limits: curves count as plots (at most 6), at most 2 surfaces (a 12 x 12 grid each), 6 trails, 40 objects.
Per-frame cost measured offscreen at card size: a typical scene (box, orbiting ball with trail, arrow, rod, curve)
~2 ms; an extreme one (two animated surfaces, 20 rods, axes) ~14 ms, inside the 16 ms of a 60 fps frame.
`expressions.compile_formula` gains a `variables` argument so curves can use `s` and surfaces `x` and `y`; every other
formula keeps exactly `t` and `x`.

### Rendering *(call)*
- `clicky/space.py` (pure, no Qt): camera (turn, tilt, mild perspective at 4.5 x the space's radius), meshes (box
  faces, rod and cone facets, surface quads), lighting (a fixed lamp up-left of the camera, so a turning view looks like
  the object turning under a lamp), back-face culling for closed solids, and a depth-sorted list of flat marks in
  pixels, plus each object's bounds, label anchor and centre. Long lines and curves are split into pieces so they
  sort with faces.
- `scene_painter.py` paints those marks: pastel faces with thin edges (box) or seam-free fills (rods, cones), surface
  grid lines, radial-gradient balls, lines and screen-space arrowheads; text and labels last, with the existing
  nudge-apart rule. Labels, highlight rings and the buddy's focus point use the same per-object bounds as 2D.
- Entrances: fade and grow about each object's centre; lines, arrows and curves draw along their length.

### Prompt *(call)*
One compact bullet in the animation section: use a 3D scene only when depth or shape in space is the point, keep it
small, turn the view slowly, and the format above with one generic example. The examples must parse (tested).

## Left to the builder
Exact colours and alpha values, segment counts, label offsets, tick density on 3D axes.

## Verification
Unit tests for parsing, projection, culling, sorting and painting offscreen; prompt example parses; a live probe with
the real model (questions where 3D helps and ones where it doesn't) that counts 3D scenes and renders them to images.

Live probe, 2026-11-25, gpt-6.1-terra at low effort, two rounds (the second after the axes-stretch prompt note), four
questions where depth matters and two where it doesn't:
- Depth questions: every animation the model drew was 3D (2 of 2 in round 2; 2 of 3 in round 1, the third a 2D
  tilt diagram). All parsed with no objects dropped (a surface graph with a traced circle; a double helix of two
  curves and rods). The other depth questions got notes or steps without an animation, which is the model's existing
  habit, not a 3D failure.
- Flat questions: no 3D. Spoken part ready in 5-8 s (inside the 15 s rule).
