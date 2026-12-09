"""Parses the visual tags the model writes inline in its reply.

The model places tags where in the sentence they should appear, for example
"this word [UNDERLINE:120,340,260,362] is the variable name". Each tag becomes a VisualEvent whose `fraction`
(0..1) says how far through the spoken reply it belongs; playback progress then fires it at the right moment.
Tags never reach the voice or the speech bubble. Malformed or unknown tags are dropped, never raised.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_MARKS = 6  # underlines + circles
MAX_NOTES = 8
MAX_DIAGRAMS = 1
MAX_POINTS = 4
MAX_ANIMATIONS = 4
MAX_STEPS = 8
MAX_LINKS = 4  # their own budget: links do not use up MAX_MARKS
MAX_RINGS = 6
MAX_CARDS = 3
MAX_MOTIONS = 6  # short drawing tags; their own budget, separate from MAX_ANIMATIONS
MAX_STEP_TEXT = 40
MAX_STEP_SUBLINE = 50
MAX_SKETCH_PATH = 300
MAX_LINK_ITEM = 40
# Lesson-card text blocks: (limit per reply, maximum characters)
CARD_TEXT_TAGS = {
    "TITLE": (1, 40),
    "CARD": (MAX_CARDS, 40),
    "HEADING": (1, 60),
    "FORMULA": (3, 60),
    "FOLLOWUP": (3, 40),
    "HIGHLIGHT": (4, 40),
}
MAX_NOTE_LENGTH = 80
# Code and table rows on the lesson card ([ROW:code:…], [ROW:table:…]): shown in a monospace block.
MAX_ROWS = 3
# A light dim over the screen with a clear circle ([SPOTLIGHT:x,y,r], screenshot pixels): one per reply.
MAX_SPOTLIGHTS = 1
MIN_SPOTLIGHT_RADIUS = 20
MAX_SPOTLIGHT_RADIUS = 600
MAX_ROW_LINES = 6
MAX_ROW_LINE_CHARS = 60
MAX_ROW_COLUMNS = 4
MAX_ROW_CELL_CHARS = 16
# Short drawing tags: one line each, expanded into a scene by motions.expand_motion.
MOTION_TAG_NAMES = frozenset({"MERGE", "SPLIT", "EXCHANGE", "CHANGE", "COMPARE"})
MAX_MOTION_BODY = 600

# Any [UPPERCASE:...] tag. Known kinds become events; unknown ones are still stripped from speech.
TAG_PATTERN = re.compile(r"\[([A-Z]{2,12}):([^\[\]]*)\]")
TAG_START_PATTERN = re.compile(r"\[([A-Z]{2,12}):")
# Guided-task tags (parsed by tasks.py, which re-exports this set; defined here so visuals needs no import of tasks).
# They produce no visual events but are stripped from speech.
TASK_TAG_NAMES = frozenset({"TASK", "PLAN", "CURRENT", "CHECK", "TASKDONE"})
# Open/read tags (parsed by actions.py). No visual events; stripped from speech.
ACTION_TAG_NAMES = frozenset({"OPEN", "READ", "DO", "DELETE"})
KNOWN_TAG_NAMES = frozenset(
    {
        "POINT",
        "UNDERLINE",
        "CIRCLE",
        "NOTE",
        "DIAGRAM",
        "ANIMATE",
        "STEP",
        "LINK",
        "RING",
        "ROW",
        "SPOTLIGHT",
        *CARD_TEXT_TAGS,
        *MOTION_TAG_NAMES,
        *TASK_TAG_NAMES,
        *ACTION_TAG_NAMES,
    }
)
# Animation scenes are JSON (which needs square brackets), so they live in blocks rather than inline tags:
# <scene name="roll">{...}</scene>, referenced from the speech by [ANIMATE:roll].
SCENE_BLOCK_PATTERN = re.compile(r"<scene\b([^>]*)>(.*?)</scene\s*>", re.DOTALL | re.IGNORECASE)
SCENE_NAME_PATTERN = re.compile(r"""name\s*=\s*["']([^"'<>]{1,60})["']""", re.IGNORECASE)
UNFINISHED_SCENE_BLOCK_PATTERN = re.compile(r"<scene\b.*$", re.DOTALL | re.IGNORECASE)
# Copy blocks hold text the person pastes: <copy label="..." how="run">exact text</copy>.
COPY_BLOCK_PATTERN = re.compile(r"<copy\b([^>]*)>(.*?)</copy\s*>", re.DOTALL | re.IGNORECASE)
UNFINISHED_COPY_BLOCK_PATTERN = re.compile(r"<copy\b.*$", re.DOTALL | re.IGNORECASE)
# Edit blocks hold the complete new text of a file: <edit path="C:\full\path">text</edit> (edit_tags.py).
EDIT_BLOCK_PATTERN = re.compile(r"<edit\b([^>]*)>(.*?)</edit\s*>", re.DOTALL | re.IGNORECASE)
UNFINISHED_EDIT_BLOCK_PATTERN = re.compile(r"<edit\b.*$", re.DOTALL | re.IGNORECASE)
PARTIAL_SCENE_OPENING_AT_END_PATTERN = re.compile(
    r"<(?:s(?:c(?:e(?:n(?:e)?)?)?)?|c(?:o(?:p(?:y)?)?)?|e(?:d(?:i(?:t)?)?)?)?$", re.IGNORECASE
)
FIRST_BLOCK_PATTERN = re.compile(r"<(?:scene|copy|edit)\b", re.IGNORECASE)
# The start of a tag still being streamed at the very end: "[", "[NO", "[NOTE".
PARTIAL_TAG_START_AT_END_PATTERN = re.compile(r"\[[A-Z]*$")


@dataclass(frozen=True)
class _FoundTag:
    start: int
    end: int
    name: str
    body: str
    closed: bool


def find_tags(text: str) -> list[_FoundTag]:
    """Locate tags. Known kinds may contain brackets (a note like "list[0] is first"), matched by depth.

    A known tag with no closing bracket runs to the end of the text, so it is never spoken.
    """
    found: list[_FoundTag] = []
    search_from = 0
    while True:
        match = TAG_START_PATTERN.search(text, search_from)
        if match is None:
            return found
        name, body_start = match.group(1), match.end()
        if name in KNOWN_TAG_NAMES:
            depth = 0
            close_index = -1
            for index in range(body_start, len(text)):
                character = text[index]
                if character == "[":
                    depth += 1
                elif character == "]":
                    if depth == 0:
                        close_index = index
                        break
                    depth -= 1
            if close_index == -1:
                found.append(_FoundTag(match.start(), len(text), name, text[body_start:], closed=False))
                return found
        else:
            close_index = text.find("]", body_start)
            next_open = text.find("[", body_start)
            if close_index == -1 or (next_open != -1 and next_open < close_index):
                search_from = match.end()
                continue
        found.append(_FoundTag(match.start(), close_index + 1, name, text[body_start:close_index], closed=True))
        search_from = close_index + 1


def first_block_start(text: str) -> int:
    """Index of the first "<scene" or "<copy" (any case): the spoken part ends there. -1 if none."""
    match = FIRST_BLOCK_PATTERN.search(text)
    return -1 if match is None else match.start()


def extract_scene_blocks(text: str) -> tuple[str, dict[str, str]]:
    """Remove <scene> and <copy> blocks (and a half-streamed one); return the remaining text and name -> JSON."""
    scenes: dict[str, str] = {}

    def keep(match: re.Match) -> str:
        # Any complete block is removed from speech; it only becomes an animation if it carries a name.
        name_match = SCENE_NAME_PATTERN.search(match.group(1))
        if name_match:
            scenes.setdefault(name_match.group(1).strip(), match.group(2).strip())
        return " "

    without_blocks = SCENE_BLOCK_PATTERN.sub(keep, text)
    without_blocks = COPY_BLOCK_PATTERN.sub(" ", without_blocks)
    without_blocks = UNFINISHED_SCENE_BLOCK_PATTERN.sub(" ", without_blocks)
    without_blocks = UNFINISHED_COPY_BLOCK_PATTERN.sub(" ", without_blocks)
    without_blocks = UNFINISHED_EDIT_BLOCK_PATTERN.sub(" ", EDIT_BLOCK_PATTERN.sub(" ", without_blocks))
    return PARTIAL_SCENE_OPENING_AT_END_PATTERN.sub("", without_blocks), scenes


def visible_text(partial_text: str) -> str:
    """Text for the speech bubble while a reply streams in: no tags, not even a half-written last one."""
    partial_text, _ = extract_scene_blocks(partial_text)
    pieces: list[str] = []
    cursor = 0
    for tag in find_tags(partial_text):
        pieces.append(partial_text[cursor : tag.start])
        cursor = tag.end
    pieces.append(partial_text[cursor:])
    return clean_spoken_text(PARTIAL_TAG_START_AT_END_PATTERN.sub("", " ".join(pieces)))


SCREEN_SUFFIX_PATTERN = re.compile(r"^screen(\d+)$")
SKETCH_ICON_PATTERN = re.compile(r"^[a-z][a-z \-]{0,30}$")  # 1-3 words; icons.find_icon picks the picture
WIDE_SUFFIX_PATTERN = re.compile(r"\s*\|\s*wide\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class VisualEvent:
    kind: str  # "point" | "underline" | "circle" | "note" | "diagram" | "animate" | "title" | "heading" | "formula" |
    # "followup" | "highlight" | "step" | "ring" | "link" | "card" | "motion" | "code" | "table"
    fraction: float
    box: tuple[int, int, int, int] | None = None  # underline/circle, screenshot pixels, (left, top, right, bottom)
    point: tuple[int, int] | None = None  # point, screenshot pixels
    label: str = ""  # point label; "wide" on a title or card; a motion's tag name in lower case ("merge", ...)
    text: str = (
        ""  # note text, diagram spec, step "text|sub-line|sketch", ring/link item name, card title or motion body
    )
    screen_number: int | None = None  # 1-based screenshot index; None = the cursor's screen


@dataclass(frozen=True)
class VisualReply:
    spoken_text: str
    events: tuple[VisualEvent, ...]


def _parse_integers(parts: list[str], count: int) -> list[int] | None:
    if len(parts) < count:
        return None
    try:
        return [int(part.strip()) for part in parts[:count]]
    except ValueError:
        return None


def _split_screen_suffix(body: str) -> tuple[str, int | None, bool]:
    """Split a trailing ':screenN'. Returns (rest, screen_number, is_valid)."""
    if ":" not in body:
        return body, None, True
    rest, _, last = body.rpartition(":")
    last = last.strip()
    if last.lower().startswith("screen"):
        match = SCREEN_SUFFIX_PATTERN.match(last.lower())
        if match is None:
            return body, None, False
        return rest, int(match.group(1)), True
    return body, None, True


def _parse_box_tag(kind: str, body: str, fraction: float) -> VisualEvent | None:
    coordinates_text, screen_number, valid = _split_screen_suffix(body)
    if not valid:
        return None
    numbers = _parse_integers(coordinates_text.split(","), 4)
    if numbers is None or len(coordinates_text.split(",")) != 4:
        return None
    x1, y1, x2, y2 = numbers
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    if right - left < 2 or min(left, top) < 0:
        return None
    if kind == "circle" and bottom - top < 2:
        return None
    return VisualEvent(kind=kind, fraction=fraction, box=(left, top, right, bottom), screen_number=screen_number)


def _truncate(text: str, maximum_length: int) -> str:
    if len(text) > maximum_length:
        return text[: maximum_length - 1].rstrip() + "…"
    return text


def _parse_step_tag(body: str, fraction: float) -> VisualEvent | None:
    parts = (body.split("|", 2) + ["", ""])[:3]
    text, subline, sketch = (" ".join(part.split()) for part in parts)
    if not text:
        return None
    if sketch.startswith("path:"):
        if len(sketch) - len("path:") > MAX_SKETCH_PATH or not sketch[len("path:") :].strip():
            sketch = ""
    elif not SKETCH_ICON_PATTERN.match(sketch):
        sketch = ""
    joined = f"{_truncate(text, MAX_STEP_TEXT)}|{_truncate(subline, MAX_STEP_SUBLINE)}|{sketch}"
    return VisualEvent(kind="step", fraction=fraction, text=joined)


def _parse_spotlight_tag(body: str, fraction: float) -> VisualEvent | None:
    """[SPOTLIGHT:x,y,r] or [SPOTLIGHT:x,y,r:screen2]: a box around the lit circle, in screenshot pixels."""
    coordinates_text, screen_number, valid = _split_screen_suffix(body)
    parts = coordinates_text.split(",")
    if not valid or len(parts) != 3:
        return None
    numbers = _parse_integers(parts, 3)
    if numbers is None:
        return None
    x, y, radius = numbers
    if min(x, y) < 0 or not MIN_SPOTLIGHT_RADIUS <= radius <= MAX_SPOTLIGHT_RADIUS:
        return None
    return VisualEvent(
        kind="spotlight",
        fraction=fraction,
        box=(x - radius, y - radius, x + radius, y + radius),
        screen_number=screen_number,
    )


def _parse_row_tag(body: str, fraction: float) -> VisualEvent | None:
    """[ROW:code:line\\nline] (the two characters backslash-n end a line) or [ROW:table:a|b;c|d] (; ends a row)."""
    kind, _, content = body.partition(":")
    kind = kind.strip().lower()
    if kind == "code":
        lines = [line.rstrip() for line in content.replace("\\n", "\n").split("\n")]
        lines = [_truncate(line, MAX_ROW_LINE_CHARS) for line in lines][:MAX_ROW_LINES]
        while lines and not lines[-1].strip():
            lines.pop()
        return VisualEvent(kind="code", fraction=fraction, text="\n".join(lines)) if any(lines) else None
    if kind == "table":
        rows = []
        for raw_row in content.split(";")[:MAX_ROW_LINES]:
            cells = [_truncate(" ".join(cell.split()), MAX_ROW_CELL_CHARS) for cell in raw_row.split("|")]
            cells = cells[:MAX_ROW_COLUMNS]
            if any(cells):
                rows.append("|".join(cells))
        return VisualEvent(kind="table", fraction=fraction, text="\n".join(rows)) if rows else None
    return None


def _parse_link_tag(body: str, fraction: float) -> VisualEvent | None:
    rest, screen_number, valid = _split_screen_suffix(body)
    if not valid:
        return None
    item, _, coordinates_text = rest.rpartition(":")
    item = " ".join(item.split())
    if not item or len(item) > MAX_LINK_ITEM:
        return None
    box_event = _parse_box_tag("circle", coordinates_text, fraction)  # same rules as a circle's box
    if box_event is None:
        return None
    return VisualEvent(kind="link", fraction=fraction, box=box_event.box, text=item, screen_number=screen_number)


def _parse_point_tag(body: str, fraction: float) -> VisualEvent | None:
    if body.strip().lower() == "none":
        return None
    parts = body.split(":")
    numbers = _parse_integers(parts[0].split(","), 2)
    if numbers is None or len(parts[0].split(",")) != 2 or min(numbers) < 0:
        return None
    label = ""
    screen_number = None
    for extra in parts[1:]:
        extra = extra.strip()
        match = SCREEN_SUFFIX_PATTERN.match(extra.lower())
        if match:
            screen_number = int(match.group(1))
        elif extra and not label:
            label = extra[:40]
    return VisualEvent(
        kind="point", fraction=fraction, point=(numbers[0], numbers[1]), label=label, screen_number=screen_number
    )


def _parse_tag(name: str, body: str, fraction: float) -> VisualEvent | None:
    if name in ("UNDERLINE", "CIRCLE"):
        return _parse_box_tag(name.lower(), body, fraction)
    if name == "POINT":
        return _parse_point_tag(body, fraction)
    if name == "NOTE":
        text = " ".join(body.split())
        if not text:
            return None
        if len(text) > MAX_NOTE_LENGTH:
            text = text[: MAX_NOTE_LENGTH - 1].rstrip() + "…"
        return VisualEvent(kind="note", fraction=fraction, text=text)
    if name == "STEP":
        return _parse_step_tag(body, fraction)
    if name == "LINK":
        return _parse_link_tag(body, fraction)
    if name == "RING":
        text = " ".join(body.split())
        if not text or len(text) > MAX_LINK_ITEM:
            return None
        return VisualEvent(kind="ring", fraction=fraction, text=text)
    if name == "ROW":
        return _parse_row_tag(body, fraction)
    if name == "SPOTLIGHT":
        return _parse_spotlight_tag(body, fraction)
    if name in CARD_TEXT_TAGS:
        maximum_length = CARD_TEXT_TAGS[name][1]
        label = ""
        if name in ("TITLE", "CARD") and WIDE_SUFFIX_PATTERN.search(body):
            body = WIDE_SUFFIX_PATTERN.sub("", body)
            label = "wide"
        text = " ".join(body.split())
        if not text:
            return None
        text = _truncate(text, maximum_length)
        # Follow-up questions are offered after the answer, wherever the model wrote them.
        return VisualEvent(kind=name.lower(), fraction=1.0 if name == "FOLLOWUP" else fraction, text=text, label=label)
    if name in MOTION_TAG_NAMES:
        text = " ".join(body.split())
        if not text or len(text) > MAX_MOTION_BODY:
            return None
        return VisualEvent(kind="motion", fraction=fraction, text=text, label=name.lower())
    if name == "DIAGRAM":
        text = " ".join(body.split())
        if "->" not in text:
            return None
        return VisualEvent(kind="diagram", fraction=fraction, text=text)
    return None


def clean_spoken_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    return text.strip()


def heard_part(reply_text: str, fraction: float) -> str:
    """The reply up to where speech had reached (`fraction` of the spoken text), finishing the word being spoken.

    Tags already reached stay, so the history says what was on screen; later tags and follow-ups (shown only once
    speech ends) are dropped. Uses the same proportional mapping as the visual timeline. Scene blocks must already be
    removed. Returns "" when no spoken word was reached."""
    if fraction >= 1.0:
        return reply_text.strip()
    tags = find_tags(reply_text)
    pieces: list[tuple[str, int, int]] = []  # ("text" | "tag", start, end) in reply_text
    cursor = 0
    for tag in tags:
        pieces.append(("text", cursor, tag.start))
        if tag.closed and tag.name != "FOLLOWUP":
            pieces.append(("tag", tag.start, tag.end))
        cursor = tag.end
    pieces.append(("text", cursor, len(reply_text)))
    total_length = len("".join(reply_text[start:end] for kind, start, end in pieces if kind == "text").rstrip())
    cut = max(0.0, fraction) * total_length
    if cut <= 0:
        return ""

    heard: list[str] = []
    spoken_length = 0
    heard_any_words = False
    for kind, start, end in pieces:
        if kind == "tag":
            if spoken_length <= cut:
                heard.append(reply_text[start:end])
            continue
        segment = reply_text[start:end]
        if spoken_length + len(segment) <= cut:
            heard.append(segment)
            heard_any_words = heard_any_words or bool(segment.strip())
            spoken_length += len(segment)
            continue
        speaking_index = int(cut - spoken_length)  # the character being spoken at the cut
        heard_segment = segment[: speaking_index + 1]
        if heard_segment and not heard_segment[-1].isspace():
            heard_segment += re.match(r"\S*", segment[speaking_index + 1 :]).group(0)
        heard.append(heard_segment)
        heard_any_words = heard_any_words or bool(heard_segment.strip())
        break
    return "".join(heard).strip() if heard_any_words else ""


def parse_visual_reply(response_text: str) -> VisualReply:
    response_text, scenes = extract_scene_blocks(response_text)
    spoken_parts: list[str] = []
    spoken_length = 0
    pending: list[tuple[str, str, int]] = []
    cursor = 0
    for tag in find_tags(response_text):
        segment = response_text[cursor : tag.start]
        spoken_parts.append(segment)
        spoken_length += len(segment)
        if tag.closed:
            pending.append((tag.name, tag.body, spoken_length))
        cursor = tag.end
    spoken_parts.append(response_text[cursor:])
    raw_spoken = "".join(spoken_parts)
    total_length = len(raw_spoken.rstrip())

    limits = {
        "underline": MAX_MARKS,
        "circle": MAX_MARKS,
        "note": MAX_NOTES,
        "diagram": MAX_DIAGRAMS,
        "point": MAX_POINTS,
        "animate": MAX_ANIMATIONS,
        "step": MAX_STEPS,
        "ring": MAX_RINGS,
        "link": MAX_LINKS,
        "motion": MAX_MOTIONS,
        "code": MAX_ROWS,
        "table": MAX_ROWS,
        "spotlight": MAX_SPOTLIGHTS,
        **{name.lower(): limit for name, (limit, _) in CARD_TEXT_TAGS.items()},
    }
    counts = {
        "marks": 0,
        "note": 0,
        "diagram": 0,
        "point": 0,
        "animate": 0,
        "step": 0,
        "ring": 0,
        "link": 0,
        "motion": 0,
        "rows": 0,
        "spotlight": 0,
        **{name.lower(): 0 for name in CARD_TEXT_TAGS},
    }
    events: list[VisualEvent] = []
    for name, body, offset in pending:
        fraction = 0.0 if total_length == 0 else min(1.0, max(0.0, offset / total_length))
        if name == "ANIMATE":
            name_wanted = body.strip()
            # No scene block yet: the scene is still on its way, so the card keeps a slot for it (text="").
            event = (
                VisualEvent(kind="animate", fraction=fraction, text=scenes.get(name_wanted, ""), label=name_wanted)
                if name_wanted
                else None
            )
        else:
            event = _parse_tag(name, body, fraction)
        if event is None:
            continue
        counter_key = {"underline": "marks", "circle": "marks", "code": "rows", "table": "rows"}.get(
            event.kind, event.kind
        )
        if counts[counter_key] >= limits[event.kind]:
            continue
        counts[counter_key] += 1
        events.append(event)

    return VisualReply(spoken_text=clean_spoken_text(raw_spoken), events=tuple(events))
