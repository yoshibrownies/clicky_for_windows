"""3D scenes flattened to 2D: a camera, simple meshes, a lamp and a far-to-near list of flat marks (pure, no Qt).

A 3D scene (`scene.Space` plus draw items with z) becomes faces, lines, balls, dots and arrowheads in pixels, sorted
from far to near so painting them in order hides what's behind (the painter's algorithm), plus where each object sits
on screen for its label, highlight ring and the buddy's gaze. Coordinates: x right, y away from you, z up.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from clicky.scene import DrawItem, Space

Point3 = tuple[float, float, float]
Pixel = tuple[float, float]

PIXEL_LIMIT = 10_000.0
CAMERA_DISTANCE = 4.5  # times the space box's radius: a mild perspective
NEAREST = 0.15  # fraction of the camera distance: anything nearer than this (or behind you) isn't drawn
# The box is fitted once over every view the scene passes through (sampled through its duration, with turns between
# samples filled in), so a turning or tilting view never zooms in and out, and a still view fills the card.
FIT_SAMPLES = 24
FIT_STEP_DEGREES = 10.0
AMBIENT = 0.58
DIFFUSE = 0.47
ROUND_SIDES = 14  # facets around a rod or cone
LINE_PIECES = 8  # a straight line is cut into this many pieces so it sorts among faces
GROW_FROM = 0.7  # solids grow from this fraction of their size as they appear
TRAIL_ALPHA = 0.35
PLANE_ALPHA = 0.6  # polygons are see-through, like a pane
LINE_WIDTH = 2.6
AXIS_WIDTH = 1.6
TRAIL_WIDTH = 2.0
TICK_OFFSET = 14.0
AXIS_NAME_OFFSET = 28.0
TICK_COUNT = 4


def _normalize(vector: Point3) -> Point3:
    length = math.sqrt(vector[0] ** 2 + vector[1] ** 2 + vector[2] ** 2)
    if length < 1e-12 or not math.isfinite(length):
        return (0.0, 0.0, 1.0)
    return (vector[0] / length, vector[1] / length, vector[2] / length)


# Toward the lamp, in view coordinates (right, up, depth away from you): up and to the left, on your side. Fixed to the
# camera, so a turning view looks like the object turning under a lamp.
LIGHT = _normalize((-0.45, 0.75, -0.5))


def _add(a: Point3, b: Point3) -> Point3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a: Point3, b: Point3) -> Point3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _scaled(a: Point3, factor: float) -> Point3:
    return (a[0] * factor, a[1] * factor, a[2] * factor)


def _dot(a: Point3, b: Point3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Point3, b: Point3) -> Point3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _clamp_pixel(value: float) -> float:
    if not math.isfinite(value):
        return PIXEL_LIMIT if value > 0 else -PIXEL_LIMIT
    return max(-PIXEL_LIMIT, min(PIXEL_LIMIT, value))


def nice_ticks(low: float, high: float, target_count: int = 6) -> list[float]:
    """Round-numbered tick positions (1, 2 or 5 times a power of ten) spanning low..high."""
    span = high - low
    if span <= 0 or not math.isfinite(span):
        return [low]
    raw_step = span / (target_count - 1)
    magnitude = 10 ** math.floor(math.log10(raw_step))
    normalized = raw_step / magnitude
    step = min((1, 2, 5, 10), key=lambda candidate: abs(candidate - normalized)) * magnitude
    first = math.ceil(low / step - 1e-9) * step
    ticks: list[float] = []
    value = first
    while value <= high + step * 1e-6 and len(ticks) < 25:
        ticks.append(round(value, 10) + 0.0)
        value += step
    return ticks


@dataclass
class Camera:
    """Stretches the space (a graph's axes to a cube), turns it about its vertical axis, tilts it to look down, and
    projects with mild perspective into pixels (y down). View coordinates are (right, up, depth), depth growing away
    from you; the eye is at depth -distance."""

    centre: Point3
    turn: float  # radians
    tilt: float  # radians
    distance: float
    scale: float = 1.0
    origin_x: float = 0.0
    origin_y: float = 0.0
    stretch: Point3 = (1.0, 1.0, 1.0)  # display units per space unit along x, y, z

    def __post_init__(self) -> None:
        self._cos_turn, self._sin_turn = math.cos(self.turn), math.sin(self.turn)
        self._cos_tilt, self._sin_tilt = math.cos(self.tilt), math.sin(self.tilt)
        self.size_stretch = (self.stretch[0] * self.stretch[1] * self.stretch[2]) ** (1 / 3)  # for a ball's radius

    def rotate(self, vector: Point3) -> Point3:
        x, y, z = vector
        right = x * self._cos_turn - y * self._sin_turn
        ahead = x * self._sin_turn + y * self._cos_turn
        return (right, z * self._cos_tilt + ahead * self._sin_tilt, ahead * self._cos_tilt - z * self._sin_tilt)

    def to_view(self, point: Point3) -> Point3:
        offset = _sub(point, self.centre)
        return self.rotate((offset[0] * self.stretch[0], offset[1] * self.stretch[1], offset[2] * self.stretch[2]))

    def normal_to_view(self, normal: Point3) -> Point3:
        """A surface's normal after the stretch (scaled by its inverse, so it stays square to the stretched surface)."""
        return self.rotate(
            _normalize((normal[0] / self.stretch[0], normal[1] / self.stretch[1], normal[2] / self.stretch[2]))
        )

    def perspective(self, depth: float) -> float:
        return self.distance / max(self.distance + depth, self.distance * NEAREST)

    def in_front(self, depth: float) -> bool:
        return depth > -self.distance * (1.0 - NEAREST)

    def view_to_pixel(self, view: Point3) -> Pixel:
        factor = self.perspective(view[2]) * self.scale
        return (_clamp_pixel(self.origin_x + view[0] * factor), _clamp_pixel(self.origin_y - view[1] * factor))

    def project(self, point: Point3) -> tuple[float, float, float]:
        """(pixel x, pixel y, depth) of a point in space."""
        view = self.to_view(point)
        pixel_x, pixel_y = self.view_to_pixel(view)
        return pixel_x, pixel_y, view[2]


def _views_to_fit(space: Space) -> list[tuple[float, float]]:
    """(turn, tilt) at FIT_SAMPLES moments through the scene, with big turns between them filled in."""
    samples = [space.view_at(space.duration * index / (FIT_SAMPLES - 1)) for index in range(FIT_SAMPLES)]
    views = [samples[0]]
    for (turn_a, tilt_a), (turn_b, tilt_b) in zip(samples, samples[1:], strict=False):
        change = max(abs(turn_b - turn_a), abs(tilt_b - tilt_a))
        steps = min(360 / FIT_STEP_DEGREES, max(1, math.ceil(change / FIT_STEP_DEGREES)))
        for step in range(1, int(steps) + 1):
            fraction = step / steps
            views.append((turn_a + (turn_b - turn_a) * fraction, tilt_a + (tilt_b - tilt_a) * fraction))
    return views


def _stretch(space: Space) -> Point3:
    """A graph (a scene with axes) shows its box as a cube, whatever its ranges, like a 3D plot; a plain scene keeps
    true proportions so balls stay round and boxes square."""
    if space.axes is None:
        return (1.0, 1.0, 1.0)
    lengths = [high - low for low, high in (space.x, space.y, space.z)]
    longest = max(lengths)
    return (longest / lengths[0], longest / lengths[1], longest / lengths[2])


def _fitted_extents(space: Space, centre: Point3, distance: float, stretch: Point3) -> tuple[float, float, float]:
    """How far the box reaches right (either side), up and down, in view units, over all the scene's views."""
    cached = space.fit_cache.get("extents")
    if cached is not None:
        return cached
    corners = [(x, y, z) for x in space.x for y in space.y for z in space.z]
    widest = top_most = 1e-12
    bottom_most = -1e-12
    for turn, tilt in _views_to_fit(space):
        probe = Camera(centre, math.radians(turn), math.radians(tilt), distance, stretch=stretch)
        for corner in corners:
            right, up, depth = probe.to_view(corner)
            factor = probe.perspective(depth)
            widest = max(widest, abs(right * factor))
            top_most = max(top_most, up * factor)
            bottom_most = min(bottom_most, up * factor)
    space.fit_cache["extents"] = (widest, top_most, bottom_most)
    return widest, top_most, bottom_most


def make_camera(space: Space, t: float, rect: tuple[float, float, float, float]) -> Camera:
    """The camera for the view at time t, with the space box fitted into rect (left, top, width, height) for every
    view the scene passes through, so the zoom never changes during it."""
    turn, tilt = space.view_at(t)
    left, top, width, height = rect
    ranges = (space.x, space.y, space.z)
    stretch = _stretch(space)
    centre = tuple((low + high) / 2 for low, high in ranges)
    shown = [(high - low) * factor for (low, high), factor in zip(ranges, stretch, strict=True)]
    radius = max(1e-9, 0.5 * math.sqrt(sum(length**2 for length in shown)))
    distance = CAMERA_DISTANCE * radius
    widest, top_most, bottom_most = _fitted_extents(space, centre, distance, stretch)  # type: ignore[arg-type]
    # Between two fitted views a corner can reach a little further: cos(half a step) covers it.
    margin = math.cos(math.radians(FIT_STEP_DEGREES / 2))
    scale = min(width / (2 * widest), height / (top_most - bottom_most)) * margin
    return Camera(
        centre,  # type: ignore[arg-type]
        math.radians(turn),
        math.radians(tilt),
        distance,
        scale=scale,
        origin_x=left + width / 2,
        origin_y=top + height / 2 + (top_most + bottom_most) / 2 * scale,
        stretch=stretch,
    )


@dataclass
class Mark:
    """One flat thing to paint, in pixels. Faces carry a shade (1 = fully lit) for the painter to apply."""

    kind: str  # "face", "line", "ball", "dot", "head" or "guide" (the floor grid)
    depth: float
    points: list[Pixel]
    color: str = "black"
    alpha: float = 1.0
    shade: float = 1.0
    edge: str = ""  # faces: "outline" (boxes, polygons), "seam" (rods, cones), "grid" (surfaces)
    width: float = LINE_WIDTH
    dashed: bool = False
    radius: float = 0.0
    owner: int = -1  # index into SpaceFrame.placed; -1 for the floor and axes


@dataclass
class Placed:
    """Where an object ended up on screen: bounds (left, top, right, bottom), its label's spot and its middle."""

    item: DrawItem
    bounds: tuple[float, float, float, float] | None
    anchor: Pixel | None = None
    centre: Pixel | None = None
    centred_label: bool = False  # the label is centred on the anchor (above an arrow or line)


@dataclass
class SpaceText:
    text: str
    position: Pixel
    role: str  # "tick" or "axis"


@dataclass
class SpaceFrame:
    guides: list[Mark] = field(default_factory=list)  # the floor grid, painted first
    marks: list[Mark] = field(default_factory=list)  # far to near
    placed: list[Placed] = field(default_factory=list)  # one per object, in scene order
    texts: list[SpaceText] = field(default_factory=list)  # axis ticks and names


def build_frame(items: list[DrawItem], space: Space, t: float, rect: tuple[float, float, float, float]) -> SpaceFrame:
    camera = make_camera(space, t, rect)
    frame = SpaceFrame()
    marks: list[Mark] = []
    if space.floor:
        frame.guides = _floor(camera, space)
    if space.axes is not None:
        marks += _axes(camera, space, frame.texts)
    for item in items:
        owner = len(frame.placed)
        builder = _BUILDERS.get(item.kind)
        if builder is None:
            continue
        own_marks, placed = builder(camera, item, owner)
        marks += own_marks
        frame.placed.append(placed)
    frame.marks = sorted(marks, key=lambda mark: -mark.depth)
    return frame


# --- helpers shared by the builders ---


def _grow(item: DrawItem) -> float:
    return GROW_FROM + (1.0 - GROW_FROM) * item.entrance


def _bounds(marks: list[Mark]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for mark in marks:
        for x, y in mark.points:
            xs += (x - mark.radius, x + mark.radius)
            ys += (y - mark.radius, y + mark.radius)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _beside(bounds: tuple[float, float, float, float] | None, drop: float = 12.0) -> Pixel | None:
    return None if bounds is None else (bounds[2] + 4, bounds[1] + drop)


def _middle(bounds: tuple[float, float, float, float] | None) -> Pixel | None:
    return None if bounds is None else ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)


def _face(
    camera: Camera, corners: list[Point3], normal: Point3, item: DrawItem, owner: int, edge: str, two_sided: bool
) -> Mark | None:
    """A flat polygon, lit by the lamp; None if it faces away (closed solids) or sits behind you."""
    views = [camera.to_view(corner) for corner in corners]
    if not all(camera.in_front(view[2]) for view in views):
        return None
    count = len(views)
    middle = (sum(v[0] for v in views) / count, sum(v[1] for v in views) / count, sum(v[2] for v in views) / count)
    view_normal = camera.normal_to_view(normal)
    toward_eye = (middle[0], middle[1], middle[2] + camera.distance)  # from the eye to the face
    if _dot(view_normal, toward_eye) >= 0:
        if not two_sided:
            return None
        view_normal = _scaled(view_normal, -1.0)
    shade = AMBIENT + DIFFUSE * max(0.0, _dot(_normalize(view_normal), LIGHT))
    alpha = item.alpha * (PLANE_ALPHA if item.kind == "polygon" else 1.0)
    return Mark(
        "face",
        middle[2],
        [camera.view_to_pixel(view) for view in views],
        item.color,
        alpha,
        shade=shade,
        edge=edge,
        owner=owner,
    )


def _segment(
    camera: Camera, start: Point3, end: Point3, item: DrawItem, owner: int, alpha: float, width: float
) -> Mark | None:
    start_view, end_view = camera.to_view(start), camera.to_view(end)
    if not (camera.in_front(start_view[2]) and camera.in_front(end_view[2])):
        return None
    return Mark(
        "line",
        (start_view[2] + end_view[2]) / 2,
        [camera.view_to_pixel(start_view), camera.view_to_pixel(end_view)],
        item.color,
        alpha,
        width=width,
        dashed=item.dashed,
        owner=owner,
    )


def _pieces(camera: Camera, start: Point3, end: Point3, item: DrawItem, owner: int) -> list[Mark]:
    marks = []
    for index in range(LINE_PIECES):
        piece_start = _add(start, _scaled(_sub(end, start), index / LINE_PIECES))
        piece_end = _add(start, _scaled(_sub(end, start), (index + 1) / LINE_PIECES))
        mark = _segment(camera, piece_start, piece_end, item, owner, item.alpha, LINE_WIDTH)
        if mark is not None:
            marks.append(mark)
    return marks


def _polyline(camera: Camera, points: list[Point3 | None], item: DrawItem, owner: int, alpha: float, width: float):
    marks = []
    for start, end in zip(points, points[1:], strict=False):
        if start is not None and end is not None:
            mark = _segment(camera, start, end, item, owner, alpha, width)
            if mark is not None:
                marks.append(mark)
    return marks


def _trail(camera: Camera, item: DrawItem, owner: int) -> list[Mark]:
    return _polyline(camera, list(item.trail3d), item, owner, item.alpha * TRAIL_ALPHA, TRAIL_WIDTH)


# --- one builder per kind: (camera, item, owner) -> (marks, placed) ---


def _sphere(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    marks = _trail(camera, item, owner)
    pixel_x, pixel_y, depth = camera.project((values["x"], values["y"], values["z"]))
    ball: list[Mark] = []
    if camera.in_front(depth):
        radius = abs(values["r"]) * _grow(item) * camera.size_stretch * camera.scale * camera.perspective(depth)
        radius = min(PIXEL_LIMIT, radius)
        ball = [Mark("ball", depth, [(pixel_x, pixel_y)], item.color, item.alpha, radius=radius, owner=owner)]
    bounds = _bounds(ball)
    anchor = None if bounds is None else (bounds[2] + 4, bounds[1])
    return marks + ball, Placed(item, bounds, anchor, _middle(bounds))


def _point(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    marks = _trail(camera, item, owner)
    pixel_x, pixel_y, depth = camera.project((values["x"], values["y"], values["z"]))
    dot: list[Mark] = []
    if camera.in_front(depth):
        radius = max(1.0, min(40.0, values.get("r", 5.0))) * _grow(item)
        dot = [Mark("dot", depth, [(pixel_x, pixel_y)], item.color, item.alpha, radius=radius, owner=owner)]
    bounds = _bounds(dot)
    anchor = None if bounds is None else (bounds[2] + 4, bounds[1])
    return marks + dot, Placed(item, bounds, anchor, _middle(bounds))


def _box(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    grow = _grow(item)
    centre = (values["x"], values["y"], values["z"])
    half = tuple(abs(values[name]) * grow / 2 for name in ("w", "d", "h"))  # a negative size isn't inside out
    angle = math.radians(values.get("turn", 0.0))
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def turned(vector: Point3) -> Point3:
        return (vector[0] * cos_a - vector[1] * sin_a, vector[0] * sin_a + vector[1] * cos_a, vector[2])

    marks = []
    for axis in range(3):
        others = [other for other in range(3) if other != axis]
        for sign in (-1.0, 1.0):
            corners = []
            for first, second in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                local = [0.0, 0.0, 0.0]
                local[axis] = sign * half[axis]
                local[others[0]] = first * half[others[0]]
                local[others[1]] = second * half[others[1]]
                corners.append(_add(centre, turned((local[0], local[1], local[2]))))
            normal = [0.0, 0.0, 0.0]
            normal[axis] = sign
            face = _face(camera, corners, turned((normal[0], normal[1], normal[2])), item, owner, "outline", False)
            if face is not None:
                marks.append(face)
    bounds = _bounds(marks)
    return marks, Placed(item, bounds, _beside(bounds), _middle(bounds))


def _round(camera: Camera, item: DrawItem, owner: int):
    """A rod (cylinder between two points) or a cone (base centre to tip), built from ROUND_SIDES facets."""
    values = item.values
    base = (values["x1"], values["y1"], values["z1"])
    end = (values["x2"], values["y2"], values["z2"])
    axis = _sub(end, base)
    length = math.sqrt(_dot(axis, axis))
    if length < 1e-9 or not math.isfinite(length):
        return [], Placed(item, None)
    axis_unit = _scaled(axis, 1.0 / length)
    helper = (1.0, 0.0, 0.0) if abs(axis_unit[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _normalize(_cross(axis_unit, helper))
    v = _cross(axis_unit, u)
    radius = abs(values["r"]) * _grow(item)
    cone = item.kind == "cone"

    def radial(angle: float) -> Point3:
        return _add(_scaled(u, math.cos(angle)), _scaled(v, math.sin(angle)))

    angles = [2 * math.pi * index / ROUND_SIDES for index in range(ROUND_SIDES)]
    base_ring = [_add(base, _scaled(radial(angle), radius)) for angle in angles]
    end_ring = [_add(end, _scaled(radial(angle), radius)) for angle in angles]
    marks = []
    for index in range(ROUND_SIDES):
        following = (index + 1) % ROUND_SIDES
        mid_radial = radial(2 * math.pi * (index + 0.5) / ROUND_SIDES)
        if cone:
            corners = [base_ring[index], base_ring[following], end]
            normal = _normalize(_add(_scaled(mid_radial, length), _scaled(axis_unit, radius)))
        else:
            corners = [base_ring[index], base_ring[following], end_ring[following], end_ring[index]]
            normal = mid_radial
        face = _face(camera, corners, normal, item, owner, "seam", False)
        if face is not None:
            marks.append(face)
    caps = [(base_ring, _scaled(axis_unit, -1.0))] + ([] if cone else [(end_ring, axis_unit)])
    for ring, normal in caps:
        face = _face(camera, ring, normal, item, owner, "seam", False)
        if face is not None:
            marks.append(face)
    bounds = _bounds(marks)
    return marks, Placed(item, bounds, _beside(bounds), _middle(bounds))


def _line(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    start = (values["x1"], values["y1"], values["z1"])
    end = _add(start, _scaled(_sub((values["x2"], values["y2"], values["z2"]), start), item.entrance))
    marks = _pieces(camera, start, end, item, owner)
    bounds = _bounds(marks)
    anchor = None if bounds is None else ((bounds[0] + bounds[2]) / 2, bounds[1] - 8)
    return marks, Placed(item, bounds, anchor, _middle(bounds), centred_label=True)


def _arrow(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    tail = (values["x"], values["y"], values["z"])
    tip = _add(tail, _scaled((values["dx"], values["dy"], values["dz"]), item.entrance))  # grows from its tail
    marks = _pieces(camera, tail, tip, item, owner)
    tail_x, tail_y, tail_depth = camera.project(tail)
    tip_x, tip_y, tip_depth = camera.project(tip)
    length = math.hypot(tip_x - tail_x, tip_y - tail_y)
    if length > 4 and camera.in_front(tip_depth) and camera.in_front(tail_depth):
        angle = math.atan2(tip_y - tail_y, tip_x - tail_x)
        size = min(12.0, length * 0.4)
        left = (tip_x - size * math.cos(angle - 0.45), tip_y - size * math.sin(angle - 0.45))
        right = (tip_x - size * math.cos(angle + 0.45), tip_y - size * math.sin(angle + 0.45))
        marks.append(Mark("head", tip_depth - 1e-6, [(tip_x, tip_y), left, right], item.color, item.alpha, owner=owner))
    bounds = _bounds(marks)
    anchor = None if bounds is None else ((tail_x + tip_x) / 2, min(tail_y, tip_y) - 8)
    return marks, Placed(item, bounds, anchor, _middle(bounds), centred_label=True)


def _text(camera: Camera, item: DrawItem, owner: int):
    values = item.values
    pixel_x, pixel_y, depth = camera.project((values["x"], values["y"], values["z"]))
    spot = (pixel_x, pixel_y) if camera.in_front(depth) else None
    return [], Placed(item, None, spot, spot)


def _curve(camera: Camera, item: DrawItem, owner: int):
    points = item.points3d
    if item.entrance < 1.0:  # draws along its length as it appears
        points = points[: max(2, math.ceil(len(points) * item.entrance))]
    marks = _polyline(camera, points, item, owner, item.alpha, LINE_WIDTH)
    head = next((point for point in reversed(points) if point is not None), None)
    anchor = None
    if head is not None:
        head_x, head_y, depth = camera.project(head)
        anchor = (head_x + 6, head_y - 6) if camera.in_front(depth) else None
    bounds = _bounds(marks)
    return marks, Placed(item, bounds, anchor, anchor)


def _surface(camera: Camera, item: DrawItem, owner: int):
    grid = item.surface
    marks = []
    for row in range(len(grid) - 1):
        for column in range(len(grid[row]) - 1):
            corners = [grid[row][column], grid[row][column + 1], grid[row + 1][column + 1], grid[row + 1][column]]
            if any(corner[2] is None for corner in corners):
                continue
            a, b, c, d = corners  # type: ignore[misc]
            normal = _normalize(_cross(_sub(c, a), _sub(d, b)))  # type: ignore[arg-type]
            face = _face(camera, corners, normal, item, owner, "grid", True)  # type: ignore[arg-type]
            if face is not None:
                marks.append(face)
    bounds = _bounds(marks)
    return marks, Placed(item, bounds, _beside(bounds), _middle(bounds))


def _polygon(camera: Camera, item: DrawItem, owner: int):
    corners = [point for point in item.points3d if point is not None]
    normal = (0.0, 0.0, 0.0)
    for current, following in zip(corners, corners[1:] + corners[:1], strict=False):  # Newell's method
        normal = _add(normal, _cross(current, following))
    face = _face(camera, corners, _normalize(normal), item, owner, "outline", True)
    marks = [] if face is None else [face]
    bounds = _bounds(marks)
    return marks, Placed(item, bounds, _beside(bounds), _middle(bounds))


_BUILDERS = {
    "sphere": _sphere,
    "point": _point,
    "box": _box,
    "rod": _round,
    "cone": _round,
    "line": _line,
    "arrow": _arrow,
    "text": _text,
    "curve": _curve,
    "surface": _surface,
    "polygon": _polygon,
}


# --- floor and axes ---


def _with_edges(low: float, high: float) -> list[float]:
    values = [tick for tick in nice_ticks(low, high, TICK_COUNT + 2) if low <= tick <= high]
    return sorted({low, high, *values})


def _floor(camera: Camera, space: Space) -> list[Mark]:
    """A faint grid on the bottom of the space box, so things read as standing in a room."""
    floor_z = space.z[0]
    lines = [((x, space.y[0], floor_z), (x, space.y[1], floor_z)) for x in _with_edges(*space.x)]
    lines += [((space.x[0], y, floor_z), (space.x[1], y, floor_z)) for y in _with_edges(*space.y)]
    guides = []
    for start, end in lines:
        start_x, start_y, start_depth = camera.project(start)
        end_x, end_y, end_depth = camera.project(end)
        if camera.in_front(start_depth) and camera.in_front(end_depth):
            guides.append(Mark("guide", (start_depth + end_depth) / 2, [(start_x, start_y), (end_x, end_y)], width=1.0))
    return guides


def _axes(camera: Camera, space: Space, texts: list[SpaceText]) -> list[Mark]:
    """Three axis lines along the box's edges from its lowest corner, with tick numbers and names pushed outward."""
    corner = (space.x[0], space.y[0], space.z[0])
    centre_x, centre_y, _ = camera.project(tuple((low + high) / 2 for low, high in (space.x, space.y, space.z)))
    marks: list[Mark] = []
    for axis, (low, high) in enumerate((space.x, space.y, space.z)):

        def along(value: float, axis: int = axis) -> Point3:
            point = list(corner)
            point[axis] = value
            return (point[0], point[1], point[2])

        for index in range(LINE_PIECES):
            start = along(low + (high - low) * index / LINE_PIECES)
            end = along(low + (high - low) * (index + 1) / LINE_PIECES)
            start_view, end_view = camera.to_view(start), camera.to_view(end)
            if camera.in_front(start_view[2]) and camera.in_front(end_view[2]):
                pixels = [camera.view_to_pixel(start_view), camera.view_to_pixel(end_view)]
                depth = (start_view[2] + end_view[2]) / 2
                marks.append(Mark("line", depth, pixels, "gray", 0.9, width=AXIS_WIDTH))
        for tick in nice_ticks(low, high, TICK_COUNT):
            if axis > 0 and abs(tick - low) < 1e-9:
                continue  # the shared corner is numbered once, on the x axis
            _push_text(camera, along(tick), f"{tick:g}", "tick", TICK_OFFSET, (centre_x, centre_y), texts)
        name = space.axes[axis] if space.axes else ""
        if name:
            _push_text(camera, along(high), name, "axis", AXIS_NAME_OFFSET, (centre_x, centre_y), texts)
    return marks


def _push_text(
    camera: Camera, point: Point3, text: str, role: str, offset: float, centre: Pixel, texts: list[SpaceText]
) -> None:
    pixel_x, pixel_y, depth = camera.project(point)
    if not camera.in_front(depth):
        return
    away_x, away_y = pixel_x - centre[0], pixel_y - centre[1]
    length = math.hypot(away_x, away_y) or 1.0
    texts.append(SpaceText(text, (pixel_x + away_x / length * offset, pixel_y + away_y / length * offset), role))
