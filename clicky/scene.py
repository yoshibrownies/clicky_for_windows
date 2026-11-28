"""Clicky's animation language: a JSON scene the model writes, evaluated frame by frame (pure, no Qt).

A scene has a world coordinate system (y points up), optional axes, objects and captions. Every number on an object
can be a constant, a formula in t (see expressions.py) or keyframes [[time, value], ...]; text and colour can be
stepped keyframes. Anything invalid is skipped; a scene with nothing drawable is rejected (None). Nothing here can
raise for bad model output.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from clicky.expressions import compile_formula
from clicky.icons import icon_subpaths
from clicky.paths import Subpaths, parse_path_data, partial_subpaths

MAX_SCENE_TEXT_LENGTH = 20_000
MAX_OBJECTS = 40
MAX_CAPTIONS = 8
MAX_KEYFRAMES = 50
MIN_DURATION = 1.0
MAX_DURATION = 30.0
DEFAULT_DURATION = 8.0
DEFAULT_WORLD = (0.0, 10.0, 0.0, 10.0)
FADE_SECONDS = 0.25
# Every object eases in when it appears (fade + grow; lines draw along their length).
ENTRANCE_SECONDS = 0.45
# A scene that stages nothing builds up anyway: objects appear in listed order, this far apart, within the window.
STAGGER_SECONDS = 0.18
STAGGER_WINDOW_SECONDS = 1.2
CAPTION_FADE_SECONDS = 0.3
TRAIL_SAMPLES = 30
PLOT_SAMPLES = 60
# Per-frame cost cap: plots and trails evaluate formulas dozens of times per frame, at 60 fps on the GUI thread.
MAX_PLOTS = 6
MAX_TRAILS = 6
MAX_TITLE_LENGTH = 60
MAX_TEXT_LENGTH = 80
MAX_LABEL_LENGTH = 30

PALETTE = ("blue", "red", "green", "orange", "purple", "teal", "gray", "black", "yellow")
DEFAULT_COLORS = {
    "circle": "blue",
    "point": "blue",
    "rect": "blue",
    "line": "gray",
    "arrow": "red",
    "text": "black",
    "plot": "green",
    "path": "black",
    "icon": "black",
}
FILL_CHOICES = (*PALETTE, "none")
PIVOTS = ("bottom-left", "bottom-right", "center")
FILLABLE_KINDS = ("rect", "circle", "path", "icon")
REQUIRED_NUMBERS = {
    "circle": ("x", "y"),
    "point": ("x", "y"),
    "rect": ("x", "y", "w", "h"),
    "line": ("x1", "y1", "x2", "y2"),
    "arrow": ("x", "y", "dx", "dy"),
    "text": ("x", "y"),
    "plot": ("from", "to"),
    "path": ("x", "y"),
    "icon": ("x", "y"),
}
# Paths and icons keep their shape: their sizes are in the y axis's units, and the painter scales them uniformly.
OPTIONAL_NUMBERS = {
    "circle": {"r": 10.0},
    "point": {"r": 4.0},
    "text": {"size": 15.0},
    "rect": {"rotate": 0.0},
    "path": {"scale": 1.0, "rotate": 0.0, "draw": 1.0},
    "icon": {"size": 1.0, "rotate": 0.0, "draw": 1.0},
}

# 3D scenes (a "space" box instead of a 2D world): x right, y away from you, z up. Sizes are in space units except a
# point's r and a text's size (pixels, like 2D). The 3D kinds below replace the 2D ones in such a scene.
DEFAULT_SPACE = ((-5.0, 5.0), (-5.0, 5.0), (-5.0, 5.0))
DEFAULT_TURN = -30.0
DEFAULT_TILT = 20.0
MIN_TILT = -80.0
MAX_TILT = 85.0
MAX_SURFACES = 2
SURFACE_GRID = 12  # cells per side: a surface costs (grid + 1)^2 formula evaluations and grid^2 faces per frame
MAX_POLYGON_POINTS = 12
REQUIRED_NUMBERS_3D = {
    "sphere": ("x", "y", "z", "r"),
    "box": ("x", "y", "z", "w", "d", "h"),
    "rod": ("x1", "y1", "z1", "x2", "y2", "z2", "r"),
    "cone": ("x1", "y1", "z1", "x2", "y2", "z2", "r"),
    "point": ("x", "y", "z"),
    "line": ("x1", "y1", "z1", "x2", "y2", "z2"),
    "arrow": ("x", "y", "z", "dx", "dy", "dz"),
    "text": ("x", "y", "z"),
    "curve": ("from", "to"),
    "surface": (),
    "polygon": (),
}
OPTIONAL_NUMBERS_3D = {"box": {"turn": 0.0}, "point": {"r": 5.0}, "text": {"size": 15.0}}
DEFAULT_COLORS_3D = {
    "sphere": "blue",
    "box": "blue",
    "rod": "gray",
    "cone": "orange",
    "point": "blue",
    "line": "gray",
    "arrow": "red",
    "text": "black",
    "curve": "green",
    "surface": "teal",
    "polygon": "purple",
}
PLOT_KINDS = ("plot", "curve")  # share MAX_PLOTS: both sample a formula dozens of times per frame

NumberValue = Callable[[float, float], "float | None"]
SurfaceValue = Callable[[float, float, float], "float | None"]
Point3 = tuple[float, float, float]


def _is_number(value) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and abs(value) <= 1e9
    except OverflowError:  # a 400-digit JSON integer
        return False


def _ease(progress: float) -> float:
    """Smoothstep: starts and ends gently, so moves and entrances don't jerk."""
    progress = max(0.0, min(1.0, progress))
    return progress * progress * (3.0 - 2.0 * progress)


def _direction(change: float) -> int:
    return (change > 0) - (change < 0)


def _ease_segment(progress: float, ease_in: bool, ease_out: bool) -> float:
    progress = max(0.0, min(1.0, progress))
    if ease_in and ease_out:
        return _ease(progress)
    if ease_in:
        return progress * progress
    if ease_out:
        return progress * (2.0 - progress)
    return progress


def _number_property(raw) -> NumberValue | None:
    """Constant, formula string or [[time, value], ...] keyframes, as a function of (t, x)."""
    if _is_number(raw):
        constant = float(raw)
        return lambda t, x: constant
    if isinstance(raw, str):
        formula = compile_formula(raw)
        return None if formula is None else formula.evaluate
    if isinstance(raw, list) and 0 < len(raw) <= MAX_KEYFRAMES:
        keyframes: list[tuple[float, float]] = []
        for entry in raw:
            if not (isinstance(entry, list) and len(entry) == 2 and _is_number(entry[0]) and _is_number(entry[1])):
                return None
            keyframes.append((float(entry[0]), float(entry[1])))
        keyframes.sort(key=lambda pair: pair[0])
        # Ease only where motion starts, stops or turns back: a straight run through several keyframes keeps going.
        directions = [_direction(b[1] - a[1]) for a, b in zip(keyframes, keyframes[1:], strict=False)]

        def interpolate(t: float, x: float = 0.0) -> float:
            if t <= keyframes[0][0]:
                return keyframes[0][1]
            for index, ((time_a, value_a), (time_b, value_b)) in enumerate(zip(keyframes, keyframes[1:], strict=False)):
                if t <= time_b:
                    span = time_b - time_a
                    if span <= 0:
                        return value_b
                    ease_in = index == 0 or directions[index - 1] != directions[index]
                    ease_out = index == len(directions) - 1 or directions[index + 1] != directions[index]
                    return value_a + (value_b - value_a) * _ease_segment((t - time_a) / span, ease_in, ease_out)
            return keyframes[-1][1]

        return interpolate
    return None


def _stepped_text_property(raw, max_length: int, allowed: tuple[str, ...] | None = None):
    """String or [[time, string], ...] (stepped). Returns a function of t, or None if invalid."""

    def clean(value: str) -> str | None:
        value = " ".join(value.split())[:max_length]
        if allowed is not None:
            value = value.lower()
            return value if value in allowed else None
        return value

    if isinstance(raw, str):
        cleaned = clean(raw)
        return None if cleaned is None else (lambda t: cleaned)
    if isinstance(raw, list) and 0 < len(raw) <= MAX_KEYFRAMES:
        steps: list[tuple[float, str]] = []
        for entry in raw:
            if not (isinstance(entry, list) and len(entry) == 2 and _is_number(entry[0]) and isinstance(entry[1], str)):
                return None
            cleaned = clean(entry[1])
            if cleaned is None:
                return None
            steps.append((float(entry[0]), cleaned))
        steps.sort(key=lambda pair: pair[0])

        def current(t: float) -> str:
            value = steps[0][1]
            for time, text in steps:
                if t >= time:
                    value = text
            return value

        return current
    return None


@dataclass
class SceneObject:
    kind: str
    numbers: dict[str, NumberValue]
    color: Callable[[float], str]
    text: Callable[[float], str] | None = None
    label: str = ""
    trail: bool = False
    dashed: bool = False
    start: float = 0.0
    end: float | None = None
    plot_function: NumberValue | None = None
    subpaths: Subpaths | None = None  # path and icon outlines, untransformed
    fill: Callable[[float], str] | None = None
    pivot: str = "bottom-left"
    opacity: NumberValue | None = None
    turn_centre_y: float = 0.0  # icons spin about their middle (half their height), not their base
    moves: bool = False  # any number is a formula or keyframes (its motion is timed from t = 0)
    curve: tuple[NumberValue, NumberValue, NumberValue] | None = None  # a curve's x, y, z as functions of (t, s)
    surface: SurfaceValue | None = None  # a surface's height as a function of (t, x, y)
    surface_range: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)  # x min, x max, y min, y max
    polygon: list[Point3] | None = None


@dataclass
class Space:
    """A 3D scene's box (ranges along x, y, z) and its view: turned about the vertical, tilted to look down."""

    x: tuple[float, float]
    y: tuple[float, float]
    z: tuple[float, float]
    turn: NumberValue
    tilt: NumberValue
    floor: bool = True
    axes: tuple[str, str, str] | None = None
    duration: float = DEFAULT_DURATION  # the scene's: the view is fitted over every moment of it
    fit_cache: dict = field(default_factory=dict, repr=False, compare=False)  # space.py keeps the fitted extents here

    def view_at(self, t: float) -> tuple[float, float]:
        """(turn, tilt) in degrees at time t; a failed formula gives the default, and tilt stays in a sane range."""
        turn = self.turn(t, 0.0)
        tilt = self.tilt(t, 0.0)
        turn = DEFAULT_TURN if turn is None else turn
        tilt = DEFAULT_TILT if tilt is None else max(MIN_TILT, min(MAX_TILT, tilt))
        return turn, tilt


@dataclass
class DrawItem:
    kind: str
    alpha: float
    values: dict[str, float]
    color: str
    text: str = ""
    label: str = ""
    dashed: bool = False
    trail: list[tuple[float, float]] = field(default_factory=list)
    segments: list[list[tuple[float, float]]] = field(default_factory=list)
    fill: str = ""  # a palette colour, "none", or "" for the kind's usual look
    pivot: str = "bottom-left"
    entrance: float = 1.0  # 0..1 while easing in
    turn_centre_y: float = 0.0
    points3d: list[Point3 | None] = field(default_factory=list)  # a polygon's corners, or a curve (None = a break)
    surface: list[list[tuple[float, float, float | None]]] = field(default_factory=list)  # rows along y of (x, y, z)
    trail3d: list[Point3] = field(default_factory=list)


@dataclass
class Scene:
    title: str
    duration: float
    world: tuple[float, float, float, float]
    axes: tuple[str, str] | None
    objects: list[SceneObject]
    captions: list[tuple[float, str]]
    space: Space | None = None  # set for a 3D scene (then world and axes are unused)

    def caption_at(self, t: float) -> tuple[str, float] | None:
        current = None
        for start, text in self.captions:
            if t >= start:
                current = (text, min(1.0, (t - start) / CAPTION_FADE_SECONDS))
        return current

    def has_label(self, label: str) -> bool:
        """Whether an object is called `label` (its label, or a text object's text at the start or end)."""
        wanted = label.casefold().strip()
        for scene_object in self.objects:
            texts = [scene_object.label]
            if scene_object.text is not None:
                texts += [scene_object.text(0.0), scene_object.text(self.duration)]
            if wanted in (text.casefold().strip() for text in texts):
                return True
        return False

    def frame(self, t: float) -> list[DrawItem]:
        items: list[DrawItem] = []
        for scene_object in self.objects:
            drawn = _draw_object(scene_object, t)
            if drawn is not None:
                items.append(drawn)
        return items


def _entrance(scene_object: SceneObject, t: float) -> float:
    return _ease((t - scene_object.start) / ENTRANCE_SECONDS)


def _visibility(scene_object: SceneObject, t: float) -> float:
    if t < scene_object.start or (scene_object.end is not None and t > scene_object.end):
        return 0.0
    alpha = _entrance(scene_object, t)
    if scene_object.end is not None:
        alpha = min(alpha, (scene_object.end - t) / FADE_SECONDS)
    return max(0.0, min(1.0, alpha))


def _draw_object(scene_object: SceneObject, t: float) -> DrawItem | None:
    alpha = _visibility(scene_object, t)
    if scene_object.opacity is not None:
        opacity = scene_object.opacity(t, 0.0)
        alpha *= 0.0 if opacity is None else max(0.0, min(1.0, opacity))
    if alpha <= 0:
        return None
    values: dict[str, float] = {}
    for name, value_function in scene_object.numbers.items():
        value = value_function(t, 0.0)
        if value is None:
            return None  # a formula failed this frame: hide rather than draw garbage
        values[name] = value
    item = DrawItem(
        kind=scene_object.kind,
        alpha=alpha,
        values=values,
        color=scene_object.color(t),
        text=scene_object.text(t) if scene_object.text else "",
        label=scene_object.label,
        dashed=scene_object.dashed,
        fill=scene_object.fill(t) if scene_object.fill else "",
        pivot=scene_object.pivot,
        entrance=_entrance(scene_object, t),
        turn_centre_y=scene_object.turn_centre_y,
    )
    if scene_object.subpaths is not None:
        item.segments = partial_subpaths(scene_object.subpaths, max(0.0, min(1.0, values.get("draw", 1.0))))
    if scene_object.trail and "z" in scene_object.numbers:
        item.trail3d = _trail_3d(scene_object, t)
    elif scene_object.trail and "x" in scene_object.numbers and "y" in scene_object.numbers:
        trail_start = max(0.0, scene_object.start)
        for index in range(TRAIL_SAMPLES + 1):
            sample_time = trail_start + (t - trail_start) * index / TRAIL_SAMPLES
            x_value = scene_object.numbers["x"](sample_time, 0.0)
            y_value = scene_object.numbers["y"](sample_time, 0.0)
            if x_value is not None and y_value is not None:
                item.trail.append((x_value, y_value))
    if scene_object.kind == "plot" and scene_object.plot_function is not None:
        low, high = values["from"], values["to"]
        if high > low:
            segment: list[tuple[float, float]] = []
            for index in range(PLOT_SAMPLES + 1):
                x_value = low + (high - low) * index / PLOT_SAMPLES
                y_value = scene_object.plot_function(t, x_value)
                if y_value is None:
                    if len(segment) > 1:
                        item.segments.append(segment)
                    segment = []
                else:
                    segment.append((x_value, y_value))
            if len(segment) > 1:
                item.segments.append(segment)
    if scene_object.curve is not None:
        item.points3d = _sample_curve(scene_object.curve, t, values["from"], values["to"])
    if scene_object.surface is not None:
        item.surface = _sample_surface(scene_object.surface, scene_object.surface_range, t)
    if scene_object.polygon is not None:
        item.points3d = list(scene_object.polygon)
    return item


def _trail_3d(scene_object: SceneObject, t: float) -> list[Point3]:
    trail: list[Point3] = []
    trail_start = max(0.0, scene_object.start)
    x_of, y_of, z_of = (scene_object.numbers[name] for name in ("x", "y", "z"))
    for index in range(TRAIL_SAMPLES + 1):
        sample_time = trail_start + (t - trail_start) * index / TRAIL_SAMPLES
        point = (x_of(sample_time, 0.0), y_of(sample_time, 0.0), z_of(sample_time, 0.0))
        if None not in point:
            trail.append(point)  # type: ignore[arg-type]
    return trail


def _sample_curve(
    curve: tuple[NumberValue, NumberValue, NumberValue], t: float, low: float, high: float
) -> list[Point3 | None]:
    """The curve at PLOT_SAMPLES + 1 values of s from low to high; None where its formulas fail (a break)."""
    points: list[Point3 | None] = []
    if high <= low:
        return points
    for index in range(PLOT_SAMPLES + 1):
        s = low + (high - low) * index / PLOT_SAMPLES
        point = (curve[0](t, s), curve[1](t, s), curve[2](t, s))
        if None in point:
            if points and points[-1] is not None:
                points.append(None)
        else:
            points.append(point)  # type: ignore[arg-type]
    return points


def _sample_surface(
    height: SurfaceValue, surface_range: tuple[float, float, float, float], t: float
) -> list[list[tuple[float, float, float | None]]]:
    x_low, x_high, y_low, y_high = surface_range
    rows = []
    for row in range(SURFACE_GRID + 1):
        y = y_low + (y_high - y_low) * row / SURFACE_GRID
        rows.append(
            [
                (x, y, height(t, x, y))
                for x in (x_low + (x_high - x_low) * column / SURFACE_GRID for column in range(SURFACE_GRID + 1))
            ]
        )
    return rows


def _parse_point_3d(raw) -> Point3 | None:
    if isinstance(raw, list) and len(raw) == 3 and all(_is_number(value) for value in raw):
        return float(raw[0]), float(raw[1]), float(raw[2])
    return None


def _parse_polygon(raw) -> list[Point3] | None:
    if not isinstance(raw, list) or not 3 <= len(raw) <= MAX_POLYGON_POINTS:
        return None
    points = [_parse_point_3d(entry) for entry in raw]
    return None if None in points else points  # type: ignore[return-value]


def _parse_curve(raw: dict) -> tuple[NumberValue, NumberValue, NumberValue] | None:
    formulas = []
    for name in ("x", "y", "z"):
        value = raw.get(name)
        if _is_number(value):
            formulas.append(lambda t, s, constant=float(value): constant)
            continue
        formula = compile_formula(value, variables=("t", "s")) if isinstance(value, str) else None
        if formula is None:
            return None
        formulas.append(formula.evaluate)
    return formulas[0], formulas[1], formulas[2]


def _parse_object(raw, space: Space | None = None) -> SceneObject | None:
    if not isinstance(raw, dict):
        return None
    required, optional, colors = (
        (REQUIRED_NUMBERS_3D, OPTIONAL_NUMBERS_3D, DEFAULT_COLORS_3D)
        if space is not None
        else (REQUIRED_NUMBERS, OPTIONAL_NUMBERS, DEFAULT_COLORS)
    )
    kind = raw.get("type")
    if not isinstance(kind, str) or kind not in required:
        return None
    numbers: dict[str, NumberValue] = {}
    for name in required[kind]:
        value_function = _number_property(raw.get(name))
        if value_function is None:
            return None
        numbers[name] = value_function
    for name, default in optional.get(kind, {}).items():
        value_function = _number_property(raw[name]) if name in raw else None
        numbers[name] = value_function or (lambda t, x, default=default: default)

    curve = surface = polygon = None
    surface_range = (0.0, 0.0, 0.0, 0.0)
    if space is not None and kind == "curve":
        curve = _parse_curve(raw)
        if curve is None:
            return None
    elif space is not None and kind == "surface":
        formula = compile_formula(raw.get("fn"), variables=("t", "x", "y")) if isinstance(raw.get("fn"), str) else None
        if formula is None:
            return None
        surface = formula.evaluate
        surface_range = (*(_parse_range(raw.get("x")) or space.x), *(_parse_range(raw.get("y")) or space.y))
    elif space is not None and kind == "polygon":
        polygon = _parse_polygon(raw.get("points"))
        if polygon is None:
            return None

    default_color = colors[kind]
    color = _stepped_text_property(raw.get("color", default_color), 12, PALETTE) or (lambda t: default_color)
    text = None
    if kind == "text":
        text = _stepped_text_property(raw.get("text"), MAX_TEXT_LENGTH)
        if text is None:
            return None
    subpaths = None
    if kind == "path":
        subpaths = parse_path_data(raw.get("d"))
        if subpaths is None:
            return None
    elif kind == "icon":
        subpaths = icon_subpaths(raw.get("name"))
        if subpaths is None:
            return None
    fill = _stepped_text_property(raw["fill"], 12, FILL_CHOICES) if kind in FILLABLE_KINDS and "fill" in raw else None
    pivot = raw.get("pivot") if raw.get("pivot") in PIVOTS else "bottom-left"
    opacity = _number_property(raw["opacity"]) if "opacity" in raw else None
    number_names = (*required[kind], *optional.get(kind, {}), "opacity")
    moves = kind in ("plot", "curve", "surface") or any(isinstance(raw.get(name), (str, list)) for name in number_names)
    plot_function = None
    if kind == "plot" and space is None:
        formula = compile_formula(raw.get("fn")) if isinstance(raw.get("fn"), str) else None
        if formula is None:
            return None
        plot_function = lambda t, x, formula=formula: formula.evaluate(t, x)  # noqa: E731
    start = float(raw["start"]) if _is_number(raw.get("start")) else 0.0
    end = float(raw["end"]) if _is_number(raw.get("end")) else None
    if end is not None and end <= start:
        end = None
    label = " ".join(str(raw["label"]).split())[:MAX_LABEL_LENGTH] if isinstance(raw.get("label"), str) else ""
    return SceneObject(
        kind=kind,
        numbers=numbers,
        color=color,
        text=text,
        label=label,
        trail=raw.get("trail") is True,
        dashed=raw.get("dashed") is True,
        start=max(0.0, start),
        end=end,
        plot_function=plot_function,
        subpaths=subpaths,
        turn_centre_y=(max(y for points in subpaths for _, y in points) / 2) if kind == "icon" else 0.0,
        fill=fill,
        pivot=pivot,
        opacity=opacity,
        moves=moves,
        curve=curve,
        surface=surface,
        surface_range=surface_range,
        polygon=polygon,
    )


def _parse_range(raw) -> tuple[float, float] | None:
    if isinstance(raw, list) and len(raw) == 2 and all(_is_number(value) for value in raw) and raw[0] < raw[1]:
        return float(raw[0]), float(raw[1])
    return None


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        text = text[first_newline + 1 :] if first_newline != -1 else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


def parse_scene(text: str) -> Scene | None:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_SCENE_TEXT_LENGTH:
        return None
    try:
        data = json.loads(_strip_code_fence(text))
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("objects"), list):
        return None

    space = _parse_space(data) if "space" in data else None
    raw_objects = data["objects"][: MAX_OBJECTS * 3]
    objects = [parsed for parsed in (_parse_object(raw, space) for raw in raw_objects) if parsed]
    objects = objects[:MAX_OBJECTS]
    plots_kept = 0
    surfaces_kept = 0
    trails_kept = 0
    capped_objects: list[SceneObject] = []
    for scene_object in objects:
        if scene_object.kind in PLOT_KINDS:
            if plots_kept >= MAX_PLOTS:
                continue
            plots_kept += 1
        if scene_object.kind == "surface":
            if surfaces_kept >= MAX_SURFACES:
                continue
            surfaces_kept += 1
        if scene_object.trail:
            if trails_kept >= MAX_TRAILS:
                scene_object.trail = False
            else:
                trails_kept += 1
        capped_objects.append(scene_object)
    objects = capped_objects
    if not objects:
        return None

    duration = float(data["duration"]) if _is_number(data.get("duration")) else DEFAULT_DURATION
    duration = max(MIN_DURATION, min(MAX_DURATION, duration))
    if space is not None:
        space.duration = duration
    # Nothing staged: build the still parts up in the order written, finishing early enough to be fully in by the
    # end. Moving objects keep t = 0 (their motion is timed from it) and so do ones with an end (or they might vanish).
    still_parts = [scene_object for scene_object in objects if not scene_object.moves and scene_object.end is None]
    if len(still_parts) >= 3 and all(scene_object.start == 0.0 for scene_object in objects):
        window = min(STAGGER_WINDOW_SECONDS, max(0.0, duration - ENTRANCE_SECONDS - 0.05))
        step = min(STAGGER_SECONDS, window / (len(still_parts) - 1))
        for index, scene_object in enumerate(still_parts):
            scene_object.start = index * step
    latest_start = max(0.0, duration - ENTRANCE_SECONDS)  # fully in by the last frame (the card's still picture)
    for scene_object in objects:
        scene_object.start = min(scene_object.start, latest_start)

    world = DEFAULT_WORLD
    raw_world = data.get("world")
    if isinstance(raw_world, dict):
        x_range, y_range = _parse_range(raw_world.get("x")), _parse_range(raw_world.get("y"))
        if x_range and y_range:
            world = (*x_range, *y_range)

    axes = None
    raw_axes = data.get("axes")
    if isinstance(raw_axes, dict) and space is None:
        x_label = raw_axes.get("x") if isinstance(raw_axes.get("x"), str) else ""
        y_label = raw_axes.get("y") if isinstance(raw_axes.get("y"), str) else ""
        axes = (x_label[:MAX_LABEL_LENGTH], y_label[:MAX_LABEL_LENGTH])

    captions: list[tuple[float, str]] = []
    if isinstance(data.get("captions"), list):
        for raw in data["captions"]:
            if isinstance(raw, dict) and _is_number(raw.get("at")) and isinstance(raw.get("text"), str):
                captions.append((max(0.0, float(raw["at"])), " ".join(raw["text"].split())[:MAX_TEXT_LENGTH]))
            if len(captions) >= MAX_CAPTIONS:
                break
    captions.sort(key=lambda pair: pair[0])

    title = " ".join(data["title"].split())[:MAX_TITLE_LENGTH] if isinstance(data.get("title"), str) else ""
    return Scene(
        title=title, duration=duration, world=world, axes=axes, objects=objects, captions=captions, space=space
    )


def _axis_label(raw: dict, name: str) -> str:
    value = raw.get(name)
    return " ".join(value.split())[:MAX_LABEL_LENGTH] if isinstance(value, str) else ""


def _parse_space(data: dict) -> Space:
    """A 3D scene's box, view, floor and axes. Anything invalid falls back to a default, so a scene that asked for
    space always gets one."""
    raw_space = data.get("space") if isinstance(data.get("space"), dict) else {}
    ranges = tuple(_parse_range(raw_space.get(name)) for name in ("x", "y", "z"))
    x_range, y_range, z_range = ranges if None not in ranges else DEFAULT_SPACE
    raw_view = data.get("view") if isinstance(data.get("view"), dict) else {}
    turn = _number_property(raw_view.get("turn")) or (lambda t, x: DEFAULT_TURN)
    tilt = _number_property(raw_view.get("tilt")) or (lambda t, x: DEFAULT_TILT)
    raw_axes = data.get("axes")
    axes = tuple(_axis_label(raw_axes, name) for name in ("x", "y", "z")) if isinstance(raw_axes, dict) else None
    return Space(
        x=x_range,
        y=y_range,
        z=z_range,
        turn=turn,
        tilt=tilt,
        floor=data.get("floor") is not False,
        axes=axes,  # type: ignore[arg-type]
    )
