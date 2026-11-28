"""Short drawing tags: one-line motions the model asks for, expanded here into ordinary scenes (pure, no Qt).

    [MERGE:a|b|c => result | with: ", "]       parts slide together, the glue drops in between, the result appears
    [SPLIT:whole => a|b|c | at: ","]           the whole opens at the marks and its parts slide apart
    [EXCHANGE:app -> db: query | db -> app: rows]   boxes; each message rides its arrow as a small packet, in order
    [CHANGE:total = 1000 | total = 1050]       one box whose value swaps step by step, with a history line beneath
    [COMPARE:a = 3, b = 7, c = 5]              bars grow to scale, with their values and names

Separators (`=>`, `|`, `->`, `:`, `,`, `=`, `with:`, `at:`) only count outside double quotes, so code literals such as
`", "` or `"a:b"` stay text. Every scene goes through `scene.parse_scene`, so all of its validation applies. Bad input
gives None, never an exception.
"""

from __future__ import annotations

import json
import math

from clicky.icons import find_icon
from clicky.scene import Scene, parse_scene

MAX_PARTS = 6  # parts, pieces, hops, values and bars per tag
MAX_BOXES = 4  # distinct boxes in an exchange
MAX_LABEL = 24  # every part, box, message, name and value
MAX_WHOLE = 40  # a merge's result or a split's whole (a joined string runs longer than its parts)
MIN_DURATION = 3.0
MAX_DURATION = 6.0

# The world is 0..100 both ways. Text is placed by its left baseline, so widths are estimated from the font size and
# the plot width of a normal lesson card's animation panel (wide cards only add room). Heights are the same on both.
PLOT_WIDTH_PX = 322.0
PLOT_HEIGHT_PX = 218.0
WORLD = {"x": [0, 100], "y": [0, 100]}
PART_COLORS = ("blue", "purple", "teal", "red", "green", "yellow")
GLUE_COLOR = "orange"
# Advance widths (per pixel of font size) of the card font, Inter Medium, for printable ASCII from space to "~";
# other characters count as DEFAULT_ADVANCE (measured once with QFontMetricsF; motions.py stays Qt-free).
ASCII_ADVANCES = (
    0.27,
    0.3,
    0.49,
    0.64,
    0.65,
    0.99,
    0.65,
    0.31,
    0.37,
    0.37,
    0.52,
    0.67,
    0.3,
    0.46,
    0.3,
    0.37,
    0.65,
    0.41,
    0.62,
    0.63,
    0.66,
    0.6,
    0.63,
    0.57,
    0.63,
    0.63,
    0.3,
    0.32,
    0.67,
    0.67,
    0.67,
    0.53,
    0.98,
    0.71,
    0.66,
    0.73,
    0.72,
    0.6,
    0.59,
    0.75,
    0.74,
    0.27,
    0.58,
    0.69,
    0.57,
    0.91,
    0.76,
    0.77,
    0.64,
    0.77,
    0.65,
    0.65,
    0.65,
    0.74,
    0.71,
    1.0,
    0.7,
    0.7,
    0.64,
    0.37,
    0.37,
    0.37,
    0.48,
    0.46,
    0.34,
    0.57,
    0.62,
    0.58,
    0.62,
    0.59,
    0.38,
    0.62,
    0.6,
    0.25,
    0.25,
    0.56,
    0.25,
    0.89,
    0.6,
    0.6,
    0.62,
    0.62,
    0.39,
    0.54,
    0.34,
    0.6,
    0.57,
    0.83,
    0.56,
    0.58,
    0.56,
    0.44,
    0.35,
    0.44,
    0.67,
)
DEFAULT_ADVANCE = 0.65
ARROW_ADVANCE = 0.95  # "→"


def _duration(parts: int) -> float:
    return round(max(MIN_DURATION, min(MAX_DURATION, 1.2 + 0.8 * parts)), 3)


def _clean(text: str) -> str:
    return " ".join(text.split())


def _find_outside_quotes(text: str, separator: str, start: int = 0) -> int:
    in_quotes = False
    index = start
    while index < len(text):
        character = text[index]
        if character == '"':
            in_quotes = not in_quotes
        elif not in_quotes and text.startswith(separator, index):
            return index
        index += 1
    return -1


def _split_outside_quotes(text: str, separator: str) -> list[str]:
    pieces: list[str] = []
    cursor = 0
    while True:
        index = _find_outside_quotes(text, separator, cursor)
        if index == -1:
            pieces.append(text[cursor:])
            return pieces
        pieces.append(text[cursor:index])
        cursor = index + len(separator)


def _partition_outside_quotes(text: str, separator: str) -> tuple[str, str] | None:
    index = _find_outside_quotes(text, separator)
    if index == -1:
        return None
    return _clean(text[:index]), _clean(text[index + len(separator) :])


def _valid_label(text: str, maximum: int = MAX_LABEL) -> bool:
    return 0 < len(text) <= maximum


# ----- text measuring (the painter still nudges any text that collides) -----


def _text_px(text: str, size: float) -> float:
    total = 0.0
    for character in text:
        code = ord(character)
        if 32 <= code <= 126:
            total += ASCII_ADVANCES[code - 32]
        else:
            total += ARROW_ADVANCE if character == "→" else DEFAULT_ADVANCE
    return total * size


def _text_width(text: str, size: float) -> float:
    """Estimated width of `text` at font `size`, in world units."""
    return _text_px(text, size) / PLOT_WIDTH_PX * 100.0


def _fit_size(texts_per_row: list[list[str]], gap: float, room: float, largest: int, smallest: int = 10) -> int:
    """The largest font size (largest..smallest) at which each row of texts, `gap` apart, fits in `room` units."""
    for size in range(largest, smallest - 1, -1):
        if all(sum(_text_width(t, size) for t in row) + gap * (len(row) - 1) <= room for row in texts_per_row):
            return size
    return smallest


def _row_lefts(texts: list[str], size: float, gap: float, centre: float = 50.0) -> list[float]:
    """Left edges of texts laid side by side, `gap` apart, centred on `centre`."""
    widths = [_text_width(text, size) for text in texts]
    left = centre - (sum(widths) + gap * (len(texts) - 1)) / 2
    lefts = []
    for width in widths:
        lefts.append(left)
        left += width + gap
    return lefts


def _spread_lefts(texts: list[str], size: float) -> list[float]:
    """Left edges of texts spread evenly across the panel (each centred in its own slot), kept on the panel."""
    slot = 100.0 / len(texts)
    lefts = []
    for index, text in enumerate(texts):
        width = _text_width(text, size)
        lefts.append(max(1.0, min(99.0 - width, slot * (index + 0.5) - width / 2)))
    # Neighbours squeezed against an edge must not overlap: push right, then pull back left.
    for index in range(1, len(lefts)):
        lefts[index] = max(lefts[index], lefts[index - 1] + _text_width(texts[index - 1], size) + 1.5)
    for index in range(len(lefts) - 1, -1, -1):
        limit = 99.0 - _text_width(texts[index], size)
        if index + 1 < len(lefts):
            limit = min(limit, lefts[index + 1] - 1.5 - _text_width(texts[index], size))
        lefts[index] = min(lefts[index], limit)
    return lefts


def _text(text: str, x, y, size: float, color: str, start: float = 0.0, **extra) -> dict:
    return {"type": "text", "text": text, "x": x, "y": y, "size": size, "color": color, "start": start, **extra}


def _move(t0: float, t1: float, a: float, b: float) -> list[list[float]]:
    return [[round(t0, 3), round(a, 3)], [round(t1, 3), round(b, 3)]]


def _finish(objects: list[dict], duration: float) -> Scene | None:
    return parse_scene(json.dumps({"duration": duration, "world": WORLD, "objects": objects}))


# ----- MERGE / SPLIT -----

ROW_TOP_Y = 78.0
ROW_MIDDLE_Y = 52.0
RESULT_Y = 13.0
JOIN_GAP = 2.0


def _joined_row(parts: list[str], glue: str) -> list[tuple[str, bool]]:
    """Parts with the glue (or marker) between them: [(text, is_glue), ...]."""
    row: list[tuple[str, bool]] = []
    for index, part in enumerate(parts):
        if index and glue:
            row.append((glue, True))
        row.append((part, False))
    return row


def _parse_merge(body: str) -> tuple[list[str], str, str] | None:
    halves = _partition_outside_quotes(body, "=>")
    if halves is None:
        return None
    parts = [_clean(part) for part in _split_outside_quotes(halves[0], "|")]
    options = [_clean(piece) for piece in _split_outside_quotes(halves[1], "|")]
    result, glue = options[0], ""
    for option in options[1:]:
        if not option.startswith("with:") or glue:
            return None
        glue = _clean(option[len("with:") :])
    if not 2 <= len(parts) <= MAX_PARTS or not all(_valid_label(part) for part in parts):
        return None
    if not _valid_label(result, MAX_WHOLE) or len(glue) > MAX_LABEL:
        return None
    return parts, result, glue


def _parse_split(body: str) -> tuple[str, list[str], str] | None:
    halves = _partition_outside_quotes(body, "=>")
    if halves is None:
        return None
    whole = halves[0]
    pieces = [_clean(piece) for piece in _split_outside_quotes(halves[1], "|")]
    mark = ""
    if pieces and pieces[-1].startswith("at:"):
        mark = _clean(pieces.pop()[len("at:") :])
    if not 2 <= len(pieces) <= MAX_PARTS or not all(_valid_label(piece) for piece in pieces):
        return None
    if not _valid_label(whole, MAX_WHOLE) or len(mark) > MAX_LABEL:
        return None
    return whole, pieces, mark


def _merge_scene(body: str) -> Scene | None:
    parsed = _parse_merge(body)
    if parsed is None:
        return None
    parts, result, glue = parsed
    duration = _duration(len(parts))
    row = _joined_row(parts, glue)
    size = _fit_size([parts, [text for text, _ in row]], 4.0, 96.0, 18, 9)
    result_size = _fit_size([[result]], 0.0, 96.0, 18)
    spread = _spread_lefts(parts, size)
    joined = _row_lefts([text for text, _ in row], size, JOIN_GAP)
    slide_from, slide_to = 0.3 * duration, 0.55 * duration

    objects: list[dict] = []
    part_index = 0
    for (text, is_glue), joined_left in zip(row, joined, strict=True):
        if is_glue:  # drops into the gap as the parts arrive
            drop = slide_to - 0.1
            objects.append(
                _text(
                    text, joined_left, _move(drop, drop + 0.35, ROW_MIDDLE_Y + 8, ROW_MIDDLE_Y), size, GLUE_COLOR, drop
                )
            )
            continue
        objects.append(
            _text(
                text,
                _move(slide_from, slide_to, spread[part_index], joined_left),
                _move(slide_from, slide_to, ROW_TOP_Y, ROW_MIDDLE_Y),
                size,
                PART_COLORS[part_index % len(PART_COLORS)],
                0.12 * part_index,
                label=text,
            )
        )
        part_index += 1
    objects.append({"type": "arrow", "x": 50, "y": 44, "dx": 0, "dy": -14, "color": "gray", "start": slide_to + 0.2})
    result_left = 50 - _text_width(result, result_size) / 2
    objects.append(_text(result, result_left, RESULT_Y, result_size, "black", slide_to + 0.45, label="result"))
    return _finish(objects, duration)


def _split_scene(body: str) -> Scene | None:
    parsed = _parse_split(body)
    if parsed is None:
        return None
    whole, pieces, mark = parsed
    duration = _duration(len(pieces))
    row = _joined_row(pieces, mark)
    size = _fit_size([pieces, [text for text, _ in row]], 4.0, 96.0, 18, 9)
    whole_size = _fit_size([[whole]], 0.0, 96.0, 18)
    joined = _row_lefts([text for text, _ in row], size, JOIN_GAP)
    spread = _spread_lefts(pieces, size)
    open_at, slide_from, slide_to = 0.22 * duration, 0.45 * duration, 0.72 * duration

    objects: list[dict] = [
        _text(whole, 50 - _text_width(whole, whole_size) / 2, 80, whole_size, "black", label="whole")
    ]
    piece_index = 0
    for (text, is_mark), joined_left in zip(row, joined, strict=True):
        if is_mark:  # the cut: drops out of the gap and fades as the pieces leave
            objects.append(
                _text(
                    text,
                    joined_left,
                    _move(slide_from, slide_to, ROW_MIDDLE_Y, ROW_MIDDLE_Y - 8),
                    size,
                    GLUE_COLOR,
                    open_at,
                    end=round(slide_to, 3),
                )
            )
            continue
        objects.append(
            _text(
                text,
                _move(slide_from, slide_to, joined_left, spread[piece_index]),
                _move(slide_from, slide_to, ROW_MIDDLE_Y, 22),
                size,
                PART_COLORS[piece_index % len(PART_COLORS)],
                open_at + 0.08 * piece_index,
                label=text,
            )
        )
        piece_index += 1
    objects.append({"type": "arrow", "x": 50, "y": 72, "dx": 0, "dy": -34, "color": "gray", "start": slide_to + 0.05})
    return _finish(objects, duration)


# ----- EXCHANGE -----

BOX_TOP_Y = 98.0
BOX_BOTTOM_Y = 67.0
FIRST_HOP_Y = 55.0
LAST_HOP_Y = 7.0


def _parse_exchange(body: str) -> tuple[list[str], list[tuple[int, int, str]]] | None:
    boxes: list[str] = []
    hops: list[tuple[int, int, str]] = []

    def box_index(name: str) -> int:
        for index, existing in enumerate(boxes):
            if existing.casefold() == name.casefold():
                return index
        boxes.append(name)
        return len(boxes) - 1

    for segment in _split_outside_quotes(body, "|"):
        arrow = _partition_outside_quotes(segment, "->")
        if arrow is None:
            return None
        sender = arrow[0]
        rest = _partition_outside_quotes(arrow[1], ":")
        if rest is None:
            return None
        receiver, message = rest
        if not all(_valid_label(text) for text in (sender, receiver, message)):
            return None
        if sender.casefold() == receiver.casefold():
            return None
        hops.append((box_index(sender), box_index(receiver), message))
    if not 1 <= len(hops) <= MAX_PARTS or len(boxes) > MAX_BOXES:
        return None
    return boxes, hops


def _exchange_scene(body: str) -> Scene | None:
    parsed = _parse_exchange(body)
    if parsed is None:
        return None
    boxes, hops = parsed
    duration = _duration(len(hops))
    slot = 100.0 / len(boxes)
    box_width = min(30.0, slot - 4.0)
    centres = [slot * (index + 0.5) for index in range(len(boxes))]
    name_size = min(_fit_size([[name]], 0.0, box_width - 2.0, 14, 9) for name in boxes)

    objects: list[dict] = []
    for index, name in enumerate(boxes):
        appear = 0.12 * index
        color = PART_COLORS[index % len(PART_COLORS)]
        centre = centres[index]
        objects.append(
            {
                "type": "rect",
                "x": round(centre - box_width / 2, 3),
                "y": BOX_BOTTOM_Y,
                "w": round(box_width, 3),
                "h": BOX_TOP_Y - BOX_BOTTOM_Y,
                "color": color,
                "fill": "none",
                "start": appear,
            }
        )
        icon = find_icon(name)
        name_y = 70.0 if icon else 80.0
        if icon:
            objects.append(
                {"type": "icon", "name": icon, "x": centre, "y": 79.5, "size": 15, "color": color, "start": appear}
            )
        objects.append(
            _text(name, centre - _text_width(name, name_size) / 2, name_y, name_size, "black", appear, label=name)
        )
        objects.append(
            {
                "type": "line",
                "x1": centre,
                "y1": BOX_BOTTOM_Y - 1,
                "x2": centre,
                "y2": 2,
                "color": "gray",
                "dashed": True,
                "opacity": 0.45,
                "start": appear + 0.2,
            }
        )

    first_hop, last_hop_start = 0.75, duration - 0.95
    hop_gap = (last_hop_start - first_hop) / max(1, len(hops) - 1)
    hop_spacing = (FIRST_HOP_Y - LAST_HOP_Y) / max(1, len(hops) - 1) if len(hops) > 1 else 0.0
    hop_spacing = min(hop_spacing, 14.0)
    for number, (sender, receiver, message) in enumerate(hops):
        begin = first_hop + hop_gap * number if len(hops) > 1 else first_hop
        arrive = begin + 0.5
        y = FIRST_HOP_Y - hop_spacing * number
        direction = 1 if centres[receiver] > centres[sender] else -1
        x_from = centres[sender] + 1.5 * direction
        x_to = centres[receiver] - 1.5 * direction
        color = PART_COLORS[sender % len(PART_COLORS)]
        objects.append(
            {
                "type": "arrow",
                "x": round(x_from, 3),
                "y": y,
                "dx": round(x_to - x_from, 3),
                "dy": 0,
                "color": color,
                "start": round(begin, 3),
            }
        )
        packet = 4.0
        objects.append(
            {
                "type": "rect",
                "x": _move(begin + 0.1, arrive, x_from - packet / 2, x_to - packet / 2),
                "y": round(y - packet / 2 * PLOT_WIDTH_PX / PLOT_HEIGHT_PX, 3),
                "w": packet,
                "h": round(packet * PLOT_WIDTH_PX / PLOT_HEIGHT_PX, 3),
                "color": color,
                "fill": color,  # no label: [RING:message] targets the resting text below, not the moving packet
                "start": round(begin + 0.1, 3),
                "end": round(arrive + 0.2, 3),
            }
        )
        middle = (x_from + x_to) / 2
        message_size = _fit_size([[message]], 0.0, max(abs(x_to - x_from) - 2.0, 10.0), 12, 9)
        objects.append(
            _text(
                message,
                middle - _text_width(message, message_size) / 2,
                y + 2.2,
                message_size,
                "black",
                round(arrive, 3),
                label=message,
            )
        )
    return _finish(objects, duration)


# ----- CHANGE -----


def _parse_change(body: str) -> tuple[str, list[str]] | None:
    name = ""
    values: list[str] = []
    for segment in _split_outside_quotes(body, "|"):
        pair = _partition_outside_quotes(segment, "=")
        if pair is None or not _valid_label(pair[0]) or not _valid_label(pair[1]):
            return None
        if name and pair[0].casefold() != name.casefold():
            return None
        name = name or pair[0]
        values.append(pair[1])
    if not 2 <= len(values) <= MAX_PARTS:
        return None
    return name, values


def _change_scene(body: str) -> Scene | None:
    parsed = _parse_change(body)
    if parsed is None:
        return None
    name, values = parsed
    duration = _duration(len(values))
    value_size = _fit_size([[value] for value in values], 0.0, 46.0, 22, 12)
    name_size = _fit_size([[name]], 0.0, 40.0, 18, 11)
    box_width = max(22.0, max(_text_width(value, value_size) for value in values) + 8.0)
    name_width = _text_width(name, name_size)
    group_left = 50 - (name_width + 3.0 + box_width) / 2
    box_left = group_left + name_width + 3.0
    box_centre = box_left + box_width / 2
    history = []
    for index, value in enumerate(values):
        if index:
            history.append("→")
        history.append(value)
    history_size = _fit_size([history], 1.5, 96.0, 13, 9)
    history_lefts = _row_lefts(history, history_size, 1.5)

    objects: list[dict] = [
        {
            "type": "rect",
            "x": round(box_left, 3),
            "y": 42,
            "w": round(box_width, 3),
            "h": 30,
            "color": "blue",
            "fill": "none",
        },
        _text(name, group_left, 52, name_size, "black", label=name),
    ]
    changes = [0.3 + index * (duration - 0.9) / (len(values) - 1) for index in range(len(values))]
    for index, value in enumerate(values):
        appear = changes[index]
        last = index == len(values) - 1
        extra = {}
        y: object = _move(appear, appear + 0.3, 47, 51)
        if not last:
            leave = changes[index + 1]
            extra["end"] = round(leave + 0.1, 3)
            y = [
                [round(appear, 3), 47],
                [round(appear + 0.3, 3), 51],
                [round(leave - 0.15, 3), 51],
                [round(leave + 0.1, 3), 55],
            ]
        objects.append(
            _text(
                value,
                box_centre - _text_width(value, value_size) / 2,
                y,
                value_size,
                "green" if last else "blue",
                appear,
                **extra,
            )
        )
    for position, (text, left) in enumerate(zip(history, history_lefts, strict=True)):
        step = (position + 1) // 2
        objects.append(_text(text, left, 26, history_size, "gray", round(changes[step], 3)))
    return _finish(objects, duration)


# ----- COMPARE -----

BAR_LOW_Y = 18.0
BAR_HIGH_Y = 84.0
NAME_Y = 5.0


def _parse_compare(body: str) -> list[tuple[str, float, str]] | None:
    entries: list[tuple[str, float, str]] = []
    for segment in _split_outside_quotes(body, ","):
        pair = _partition_outside_quotes(segment, "=")
        if pair is None or not _valid_label(pair[0]) or not _valid_label(pair[1]):
            return None
        try:
            value = float(pair[1])
        except ValueError:
            return None
        if not math.isfinite(value) or abs(value) > 1e12:
            return None
        entries.append((pair[0], value, pair[1]))
    if not 2 <= len(entries) <= MAX_PARTS or all(value == 0 for _, value, _ in entries):
        return None
    return entries


def _compare_scene(body: str) -> Scene | None:
    entries = _parse_compare(body)
    if entries is None:
        return None
    duration = _duration(len(entries))
    low = min(0.0, *(value for _, value, _ in entries))
    high = max(0.0, *(value for _, value, _ in entries))
    scale = (BAR_HIGH_Y - BAR_LOW_Y) / (high - low)
    baseline = BAR_LOW_Y + (0.0 - low) * scale
    slot = 100.0 / len(entries)
    bar_width = min(16.0, slot * 0.5)
    name_size = min(_fit_size([[name]], 0.0, slot - 2.0, 14, 9) for name, _, _ in entries)
    value_size = min(_fit_size([[raw]], 0.0, slot - 2.0, 14, 9) for _, _, raw in entries)

    objects: list[dict] = [
        {"type": "line", "x1": 2, "y1": round(baseline, 3), "x2": 98, "y2": round(baseline, 3), "color": "gray"}
    ]
    grow_time = min(0.8, (duration - 1.2) / 2)
    for index, (name, value, raw) in enumerate(entries):
        centre = slot * (index + 0.5)
        appear = 0.25 + index * (duration - 1.0 - grow_time) / len(entries)
        height = value * scale
        color = PART_COLORS[index % len(PART_COLORS)]
        objects.append(
            {
                "type": "rect",
                "x": round(centre - bar_width / 2, 3),
                "y": round(baseline, 3),
                "w": round(bar_width, 3),
                "h": _move(appear, appear + grow_time, 0.0, height),
                "color": color,
                "start": round(appear, 3),
            }
        )
        top = baseline + height
        value_y = top + 2.5 if value >= 0 else baseline + 2.5  # a negative bar's value sits above the line
        objects.append(
            _text(
                raw,
                centre - _text_width(raw, value_size) / 2,
                round(value_y, 3),
                value_size,
                color,
                round(appear + grow_time - 0.1, 3),
            )
        )
        objects.append(
            _text(
                name,
                centre - _text_width(name, name_size) / 2,
                NAME_Y,
                name_size,
                "black",
                round(appear, 3),
                label=name,
            )
        )
    return _finish(objects, duration)


BUILDERS = {
    "merge": _merge_scene,
    "split": _split_scene,
    "exchange": _exchange_scene,
    "change": _change_scene,
    "compare": _compare_scene,
}


def expand_motion(kind: str, body: str) -> Scene | None:
    """The scene for a short drawing tag (`kind` is the tag name in lower case), or None if the body doesn't parse."""
    if not isinstance(kind, str) or not isinstance(body, str) or len(body) > 1000:
        return None
    builder = BUILDERS.get(kind)
    if builder is None:
        return None
    try:
        return builder(_clean(body))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
