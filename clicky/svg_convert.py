"""Convert a simple stroke-only SVG icon into path data using only M L C Z (pure Python, no Qt, never raises).

Handles the elements path, line, polyline, polygon, rect (with rx/ry), circle and ellipse. Path commands M L H V C S Q T
A Z, absolute and relative. Arcs, circles, ellipses and rounded corners become cubic curves of at most 90 degrees each.
The output is in the icon's own coordinates (y down), and parses with `paths.parse_path_data`.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ElementTree

DEFAULT_DECIMALS = 2

Point = tuple[float, float]

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_ARGUMENT_COUNTS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


class _Writer:
    """Collects absolute M/L/C/Z segments."""

    def __init__(self, decimals: int) -> None:
        self.decimals = decimals
        self.parts: list[str] = []
        self.has_drawing = False

    def _number(self, value: float) -> str:
        text = f"{value:.{self.decimals}f}"
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("", "-0") else text

    def _pair(self, point: Point) -> str:
        return f"{self._number(point[0])} {self._number(point[1])}"

    def move(self, point: Point) -> None:
        self.parts.append("M" + self._pair(point))

    def line(self, point: Point) -> None:
        self.parts.append("L" + self._pair(point))
        self.has_drawing = True

    def cubic(self, control_1: Point, control_2: Point, end: Point) -> None:
        self.parts.append("C" + " ".join(self._pair(point) for point in (control_1, control_2, end)))
        self.has_drawing = True

    def close(self) -> None:
        self.parts.append("Z")

    def text(self) -> str:
        return "".join(self.parts)


def _arc(
    writer: _Writer, start: Point, rx: float, ry: float, rotation: float, large: bool, sweep: bool, end: Point
) -> None:
    """SVG endpoint arc -> cubic segments of at most 90 degrees (the SVG implementation notes, F.6.5)."""
    if start == end:
        return
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        writer.line(end)
        return
    phi = math.radians(rotation % 360)
    cos_phi, sin_phi = math.cos(phi), math.sin(phi)
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x1 = cos_phi * dx + sin_phi * dy
    y1 = -sin_phi * dx + cos_phi * dy
    scale = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    numerator = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    denominator = rx * rx * y1 * y1 + ry * ry * x1 * x1
    factor = math.sqrt(max(0.0, numerator / denominator)) if denominator else 0.0
    if large == sweep:
        factor = -factor
    cx1 = factor * rx * y1 / ry
    cy1 = -factor * ry * x1 / rx
    centre_x = cos_phi * cx1 - sin_phi * cy1 + (start[0] + end[0]) / 2
    centre_y = sin_phi * cx1 + cos_phi * cy1 + (start[1] + end[1]) / 2
    start_angle = math.atan2((y1 - cy1) / ry, (x1 - cx1) / rx)
    end_angle = math.atan2((-y1 - cy1) / ry, (-x1 - cx1) / rx)
    delta = end_angle - start_angle
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    segments = max(1, math.ceil(abs(delta) / (math.pi / 2) - 1e-9))
    step = delta / segments
    handle = 4 / 3 * math.tan(step / 4)

    def point_at(angle: float) -> Point:
        return (
            centre_x + rx * math.cos(angle) * cos_phi - ry * math.sin(angle) * sin_phi,
            centre_y + rx * math.cos(angle) * sin_phi + ry * math.sin(angle) * cos_phi,
        )

    def derivative_at(angle: float) -> Point:
        return (
            -rx * math.sin(angle) * cos_phi - ry * math.cos(angle) * sin_phi,
            -rx * math.sin(angle) * sin_phi + ry * math.cos(angle) * cos_phi,
        )

    for index in range(segments):
        angle_1 = start_angle + index * step
        angle_2 = angle_1 + step
        p1, p2 = point_at(angle_1), point_at(angle_2)
        d1, d2 = derivative_at(angle_1), derivative_at(angle_2)
        target = end if index == segments - 1 else p2
        writer.cubic(
            (p1[0] + handle * d1[0], p1[1] + handle * d1[1]),
            (p2[0] - handle * d2[0], p2[1] - handle * d2[1]),
            target,
        )


def _path(writer: _Writer, data: str) -> bool:
    """Walk SVG path data. False if it is malformed."""
    position: Point = (0.0, 0.0)
    subpath_start: Point = (0.0, 0.0)
    last_cubic_control: Point | None = None
    last_quad_control: Point | None = None
    index = 0
    length = len(data)
    command = ""
    started = False

    def skip_separators() -> None:
        nonlocal index
        while index < length and data[index] in " \t\r\n,":
            index += 1

    def read_number() -> float | None:
        nonlocal index
        skip_separators()
        match = _NUMBER.match(data, index)
        if not match:
            return None
        index = match.end()
        return float(match.group(0))

    def read_flag() -> float | None:
        nonlocal index
        skip_separators()
        if index < length and data[index] in "01":
            index += 1
            return float(data[index - 1])
        return None

    while True:
        skip_separators()
        if index >= length:
            break
        char = data[index]
        if char.isalpha():
            if char.upper() not in _ARGUMENT_COUNTS:
                return False
            command = char
            index += 1
            if command in "Zz":
                if not started:
                    return False
                writer.close()
                position = subpath_start
                last_cubic_control = last_quad_control = None
                continue
        elif command == "" or command in "Zz":
            return False
        if not started and command not in "Mm":
            return False
        upper = command.upper()
        relative = command.islower()
        numbers: list[float] = []
        for argument_index in range(_ARGUMENT_COUNTS[upper]):
            value = read_flag() if upper == "A" and argument_index in (3, 4) else read_number()
            if value is None:
                return False
            numbers.append(value)
        ox, oy = position if relative else (0.0, 0.0)

        if upper == "M":
            position = (ox + numbers[0], oy + numbers[1])
            subpath_start = position
            writer.move(position)
            started = True
            command = "l" if relative else "L"  # extra pairs after a move are line-tos
            last_cubic_control = last_quad_control = None
        elif upper == "L":
            position = (ox + numbers[0], oy + numbers[1])
            writer.line(position)
            last_cubic_control = last_quad_control = None
        elif upper == "H":
            position = (position[0] + numbers[0] if relative else numbers[0], position[1])
            writer.line(position)
            last_cubic_control = last_quad_control = None
        elif upper == "V":
            position = (position[0], position[1] + numbers[0] if relative else numbers[0])
            writer.line(position)
            last_cubic_control = last_quad_control = None
        elif upper in ("C", "S"):
            if upper == "C":
                control_1 = (ox + numbers[0], oy + numbers[1])
                rest = numbers[2:]
            else:
                control_1 = (
                    (2 * position[0] - last_cubic_control[0], 2 * position[1] - last_cubic_control[1])
                    if last_cubic_control
                    else position
                )
                rest = numbers
            control_2 = (ox + rest[0], oy + rest[1])
            end = (ox + rest[2], oy + rest[3])
            writer.cubic(control_1, control_2, end)
            position, last_cubic_control, last_quad_control = end, control_2, None
        elif upper in ("Q", "T"):
            if upper == "Q":
                control = (ox + numbers[0], oy + numbers[1])
                end = (ox + numbers[2], oy + numbers[3])
            else:
                control = (
                    (2 * position[0] - last_quad_control[0], 2 * position[1] - last_quad_control[1])
                    if last_quad_control
                    else position
                )
                end = (ox + numbers[0], oy + numbers[1])
            writer.cubic(
                (position[0] + 2 / 3 * (control[0] - position[0]), position[1] + 2 / 3 * (control[1] - position[1])),
                (end[0] + 2 / 3 * (control[0] - end[0]), end[1] + 2 / 3 * (control[1] - end[1])),
                end,
            )
            position, last_quad_control, last_cubic_control = end, control, None
        elif upper == "A":
            end = (ox + numbers[5], oy + numbers[6])
            _arc(writer, position, numbers[0], numbers[1], numbers[2], bool(numbers[3]), bool(numbers[4]), end)
            position = end
            last_cubic_control = last_quad_control = None
    return started


def _ellipse(writer: _Writer, cx: float, cy: float, rx: float, ry: float) -> None:
    writer.move((cx + rx, cy))
    _arc(writer, (cx + rx, cy), rx, ry, 0, False, True, (cx, cy + ry))
    _arc(writer, (cx, cy + ry), rx, ry, 0, False, True, (cx - rx, cy))
    _arc(writer, (cx - rx, cy), rx, ry, 0, False, True, (cx, cy - ry))
    _arc(writer, (cx, cy - ry), rx, ry, 0, False, True, (cx + rx, cy))
    writer.close()


def _rect(writer: _Writer, x: float, y: float, width: float, height: float, rx: float, ry: float) -> None:
    rx = min(rx, width / 2) if rx else 0.0
    ry = min(ry, height / 2) if ry else 0.0
    if not rx and not ry:
        writer.move((x, y))
        for corner in ((x + width, y), (x + width, y + height), (x, y + height)):
            writer.line(corner)
        writer.close()
        return
    rx = rx or ry
    ry = ry or rx
    writer.move((x + rx, y))
    writer.line((x + width - rx, y))
    _arc(writer, (x + width - rx, y), rx, ry, 0, False, True, (x + width, y + ry))
    writer.line((x + width, y + height - ry))
    _arc(writer, (x + width, y + height - ry), rx, ry, 0, False, True, (x + width - rx, y + height))
    writer.line((x + rx, y + height))
    _arc(writer, (x + rx, y + height), rx, ry, 0, False, True, (x, y + height - ry))
    writer.line((x, y + ry))
    _arc(writer, (x, y + ry), rx, ry, 0, False, True, (x + rx, y))
    writer.close()


def _number_attribute(element: ElementTree.Element, name: str, default: float = 0.0) -> float:
    value = element.get(name)
    return float(value) if value not in (None, "") else default


def _points(text: str) -> list[Point] | None:
    numbers = [float(match) for match in _NUMBER.findall(text)]
    if len(numbers) < 4 or len(numbers) % 2:
        return None
    return list(zip(numbers[0::2], numbers[1::2], strict=True))


def _element(writer: _Writer, element: ElementTree.Element) -> bool:
    tag = element.tag.rsplit("}", 1)[-1]
    if element.get("stroke") == "none":
        return True  # an invisible helper shape, not part of the drawing
    if tag == "path":
        return _path(writer, element.get("d", ""))
    if tag == "line":
        writer.move((_number_attribute(element, "x1"), _number_attribute(element, "y1")))
        writer.line((_number_attribute(element, "x2"), _number_attribute(element, "y2")))
    elif tag in ("polyline", "polygon"):
        points = _points(element.get("points", ""))
        if not points:
            return False
        writer.move(points[0])
        for point in points[1:]:
            writer.line(point)
        if tag == "polygon":
            writer.close()
    elif tag == "rect":
        width, height = _number_attribute(element, "width"), _number_attribute(element, "height")
        if width <= 0 or height <= 0:
            return False
        _rect(
            writer,
            _number_attribute(element, "x"),
            _number_attribute(element, "y"),
            width,
            height,
            _number_attribute(element, "rx"),
            _number_attribute(element, "ry"),
        )
    elif tag == "circle":
        radius = _number_attribute(element, "r")
        if radius <= 0:
            return False
        _ellipse(writer, _number_attribute(element, "cx"), _number_attribute(element, "cy"), radius, radius)
    elif tag == "ellipse":
        rx, ry = _number_attribute(element, "rx"), _number_attribute(element, "ry")
        if rx <= 0 or ry <= 0:
            return False
        _ellipse(writer, _number_attribute(element, "cx"), _number_attribute(element, "cy"), rx, ry)
    return True  # other elements (title, g, ...) are skipped; every element is visited by the caller


def svg_to_path_data(svg_text: str, decimals: int = DEFAULT_DECIMALS) -> str | None:
    """One SVG icon -> path data of M L C Z only, or None if it is empty, malformed or unsupported."""
    try:
        root = ElementTree.fromstring(svg_text)
        writer = _Writer(decimals)
        for element in root.iter():
            if element is root:
                continue
            if not _element(writer, element):
                return None
    except (ElementTree.ParseError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    return writer.text() if writer.has_drawing else None
