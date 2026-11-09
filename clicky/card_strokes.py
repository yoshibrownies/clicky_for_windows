"""Pure stroke geometry and item matching for card links, boxes, rings and sketches (no Qt)."""

from __future__ import annotations

import math
from dataclasses import dataclass

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # left, top, right, bottom

LINK_GAP = 4.0
LINK_BOW_FRACTION = 0.08
LINK_WOBBLE = 1.2
MIN_PREFIX_LENGTH = 3
LINK_DRAW_SECONDS = 0.5  # the line from the card to the screen
LINK_BOX_SECONDS = 0.4  # then the rounded box around the target


@dataclass(frozen=True)
class LinkRequest:
    """A card's link block came up: draw a line from `item` on `card` to `box` (global logical px)."""

    card: object
    item: str
    box: tuple[int, int, int, int]
    seed: int
    started_at: float


def link_points(start: Point, target: Box, seed: int, segments: int = 32) -> list[Point]:
    """A gentle curve from start to just outside the target box's edge nearest start."""
    left, top, right, bottom = target
    start_x, start_y = start
    edge_x = min(max(start_x, left), right)
    edge_y = min(max(start_y, top), bottom)
    away_x, away_y = start_x - edge_x, start_y - edge_y
    away_length = math.hypot(away_x, away_y)
    if away_length > 0:
        end = (edge_x + away_x / away_length * LINK_GAP, edge_y + away_y / away_length * LINK_GAP)
    else:  # start is inside the box: leave through the nearest side
        exits = [
            (start_x - left, (left - LINK_GAP, start_y)),
            (right - start_x, (right + LINK_GAP, start_y)),
            (start_y - top, (start_x, top - LINK_GAP)),
            (bottom - start_y, (start_x, bottom + LINK_GAP)),
        ]
        end = min(exits, key=lambda option: option[0])[1]
    delta_x, delta_y = end[0] - start_x, end[1] - start_y
    length = math.hypot(delta_x, delta_y)
    if length == 0:
        return [start, end]
    normal_x, normal_y = -delta_y / length, delta_x / length
    side = 1.0 if seed % 2 else -1.0
    bow = length * LINK_BOW_FRACTION * side
    # A quadratic curve's midpoint sits halfway to its control point, so double the offset.
    control = ((start_x + end[0]) / 2 + normal_x * bow * 2, (start_y + end[1]) / 2 + normal_y * bow * 2)
    phase = (seed * 2.399) % (2 * math.pi)
    points: list[Point] = []
    for index in range(segments + 1):
        t = index / segments
        x = (1 - t) ** 2 * start_x + 2 * (1 - t) * t * control[0] + t**2 * end[0]
        y = (1 - t) ** 2 * start_y + 2 * (1 - t) * t * control[1] + t**2 * end[1]
        wobble = LINK_WOBBLE * math.sin(t * math.pi) * math.sin(t * 9.0 + phase)
        points.append((x + normal_x * wobble, y + normal_y * wobble))
    points[0], points[-1] = start, end
    return points


def rounded_box_points(target: Box, seed: int, padding: float = 6.0, radius: float = 10.0) -> list[Point]:
    """A closed rounded rectangle around the box, clockwise from the top edge, overshooting its start by ~6%."""
    left, top, right, bottom = target
    left, top, right, bottom = left - padding, top - padding, right + padding, bottom + padding
    radius = max(0.0, min(radius, (right - left) / 2, (bottom - top) / 2))
    steps = 6
    outline: list[Point] = [(left + radius, top)]

    def corner(center_x: float, center_y: float, first_angle: float) -> None:
        for step in range(steps + 1):
            angle = first_angle + (math.pi / 2) * step / steps
            outline.append((center_x + radius * math.cos(angle), center_y + radius * math.sin(angle)))

    corner(right - radius, top + radius, -math.pi / 2)
    corner(right - radius, bottom - radius, 0.0)
    corner(left + radius, bottom - radius, math.pi / 2)
    corner(left + radius, top + radius, math.pi)
    outline.append(outline[0])
    total = sum(math.dist(outline[i], outline[i + 1]) for i in range(len(outline) - 1))
    overshoot = total * (0.06 + (seed % 3) * 0.005)
    points = list(outline)
    travelled = 0.0
    for index in range(len(outline) - 1):
        segment = math.dist(outline[index], outline[index + 1])
        if travelled + segment >= overshoot:
            ratio = (overshoot - travelled) / segment if segment else 0.0
            (x1, y1), (x2, y2) = outline[index], outline[index + 1]
            points.append((x1 + (x2 - x1) * ratio, y1 + (y2 - y1) * ratio))
            break
        travelled += segment
        points.append(outline[index + 1])
    return points


def ring_points(box: Box, seed: int, segments: int = 56) -> list[Point]:
    """A loose ellipse around the box that goes a bit past where it started, like a circled answer."""
    left, top, right, bottom = box
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    radius_x = (right - left) / 2 * 1.18 + 8
    radius_y = (bottom - top) / 2 * 1.3 + 8
    start_angle = -math.pi * 0.75 + (seed % 7) * 0.05
    sweep = 2 * math.pi * 1.08
    points: list[Point] = []
    for index in range(segments + 1):
        progress = index / segments
        angle = start_angle + sweep * progress
        drift = 1.0 + 0.06 * progress + 0.025 * math.sin(progress * 9 + seed)
        points.append((center_x + radius_x * drift * math.cos(angle), center_y + radius_y * drift * math.sin(angle)))
    return points


def partial_polyline(points: list[Point], progress: float) -> list[Point]:
    """The part of the stroke drawn so far, by length, with the last point interpolated."""
    if progress <= 0 or len(points) < 2:
        return points[:1]
    if progress >= 1:
        return list(points)
    lengths = [math.dist(points[index], points[index + 1]) for index in range(len(points) - 1)]
    target = sum(lengths) * progress
    drawn: list[Point] = [points[0]]
    for index, segment_length in enumerate(lengths):
        if target <= segment_length:
            ratio = 0.0 if segment_length == 0 else target / segment_length
            (x1, y1), (x2, y2) = points[index], points[index + 1]
            drawn.append((x1 + (x2 - x1) * ratio, y1 + (y2 - y1) * ratio))
            return drawn
        target -= segment_length
        drawn.append(points[index + 1])
    return drawn


def fit_subpaths(subpaths: list[list[Point]], box: Box, y_up: bool = True) -> list[list[Point]]:
    """Scale subpaths to fit the box (aspect kept, centred); y_up draws larger y higher, like scene paths."""
    all_points = [point for subpath in subpaths for point in subpath]
    if not all_points:
        return []
    min_x, max_x = min(p[0] for p in all_points), max(p[0] for p in all_points)
    min_y, max_y = min(p[1] for p in all_points), max(p[1] for p in all_points)
    left, top, right, bottom = box
    width, height = max_x - min_x, max_y - min_y
    scale_x = (right - left) / width if width > 0 else math.inf
    scale_y = (bottom - top) / height if height > 0 else math.inf
    scale = min(scale_x, scale_y)
    if not math.isfinite(scale):
        scale = 1.0
    offset_x = left + ((right - left) - width * scale) / 2
    offset_y = top + ((bottom - top) - height * scale) / 2
    fitted: list[list[Point]] = []
    for subpath in subpaths:
        fitted.append(
            [
                (offset_x + (x - min_x) * scale, offset_y + ((max_y - y) if y_up else (y - min_y)) * scale)
                for x, y in subpath
            ]
        )
    return fitted


def match_item(name: str, items: list[tuple[str, str]]) -> int | None:
    """Find the card item a link or ring names: "step N", else exact text, else prefix; newest match wins."""
    wanted = name.strip().casefold()
    if not wanted:
        return None
    parts = wanted.split()
    if len(parts) == 2 and parts[0] == "step" and parts[1].isascii() and parts[1].isdecimal() and len(parts[1]) <= 3:
        step_indexes = [index for index, (kind, _) in enumerate(items) if kind == "step"]
        number = int(parts[1])
        return step_indexes[number - 1] if 1 <= number <= len(step_indexes) else None
    exact = [index for index, (_, text) in enumerate(items) if text.strip().casefold() == wanted]
    if exact:
        return exact[-1]
    if len(wanted) >= MIN_PREFIX_LENGTH:
        prefix = [index for index, (_, text) in enumerate(items) if text.strip().casefold().startswith(wanted)]
        if prefix:
            return prefix[-1]
    return None


def nearest_edge_anchor(card: Box, target: Box) -> Point:
    """The middle of the card side that faces the target's centre."""
    left, top, right, bottom = card
    card_x, card_y = (left + right) / 2, (top + bottom) / 2
    target_x, target_y = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
    delta_x, delta_y = target_x - card_x, target_y - card_y
    half_width, half_height = max((right - left) / 2, 1e-9), max((bottom - top) / 2, 1e-9)
    if abs(delta_x) / half_width >= abs(delta_y) / half_height:
        return (right, card_y) if delta_x >= 0 else (left, card_y)
    return (card_x, bottom) if delta_y >= 0 else (card_x, top)
