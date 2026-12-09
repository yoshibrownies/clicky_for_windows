"""[DO:...] tags: things the model may ask Clicky to do on its own (pure Python, never raises).

Parsing only, and a closed set: [DO:app:Notepad], [DO:site:youtube], [DO:search:text], [DO:timer:5 minutes:label],
[DO:remind:10 minutes:what]. Anything else (a path, a link, a command, another verb) is dropped here. Running them
is `quick_actions.QuickActions.run_model_actions`, which asks the executor again (shells are refused for the model).
Anything riskier is still an [OPEN:] button that waits for a click.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from clicky.quick_commands import parse_duration
from clicky.visuals import (
    COPY_BLOCK_PATTERN,
    EDIT_BLOCK_PATTERN,
    UNFINISHED_COPY_BLOCK_PATTERN,
    UNFINISHED_EDIT_BLOCK_PATTERN,
    find_tags,
)

MAX_DO = 3
MAX_DO_TEXT = 100
MAX_SEARCH_TEXT = 100
MAX_LABEL = 40


@dataclass(frozen=True)
class DoAction:
    kind: str  # "app" | "site" | "search" | "timer" | "remind"
    text: str  # app or site name, search words, timer label, reminder text
    seconds: int = 0


def _clean(text: str, limit: int) -> str | None:
    text = " ".join(text.split()).strip("\"' ")
    if not text or len(text) > limit or any(ord(character) < 32 for character in text):
        return None
    return text


def _do_action(body: str) -> DoAction | None:
    kind, _, rest = body.partition(":")
    kind = kind.strip().lower()
    if kind in ("app", "site"):
        name = _clean(rest, MAX_DO_TEXT)
        if name is None or any(ch in name for ch in ":\\/@") or "." in name:
            return None  # paths, links and file names are not app or site names
        return DoAction(kind, name)
    if kind == "search":
        words = _clean(rest, MAX_SEARCH_TEXT)
        return DoAction("search", words) if words else None
    if kind in ("timer", "remind"):
        duration_text, _, label = rest.partition(":")
        seconds = parse_duration(duration_text)
        if seconds is None:
            return None
        text = _clean(label, MAX_LABEL) or ""
        if kind == "remind" and not text:
            return None
        return DoAction(kind, text, seconds)
    return None


def parse_do_actions(full_text: str) -> tuple[DoAction, ...]:
    """The [DO:...] tags of a finished reply, in order, at most MAX_DO. A tag inside a copy block is text to copy."""

    def blank(match: re.Match) -> str:
        return " " * len(match.group(0))

    tag_text = UNFINISHED_COPY_BLOCK_PATTERN.sub(blank, COPY_BLOCK_PATTERN.sub(blank, full_text))
    tag_text = UNFINISHED_EDIT_BLOCK_PATTERN.sub(blank, EDIT_BLOCK_PATTERN.sub(blank, tag_text))
    found: list[DoAction] = []
    for tag in find_tags(tag_text):
        if tag.name == "DO" and tag.closed:
            action = _do_action(tag.body)
            if action is not None:
                found.append(action)
        if len(found) >= MAX_DO:
            break
    return tuple(found)
