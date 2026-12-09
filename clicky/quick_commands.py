"""Spoken commands Clicky does itself, with no screenshot and no model (pure Python, never raises).

An exact grammar, like the reminder goal: "open <app>", "set a timer for N minutes [for X]", "stop the timer",
"remind me in N minutes to X". Anything that doesn't fit it exactly (a question, a longer sentence, a link or a path)
returns None and goes on to the model as usual. `controller` calls `parse_quick_command` before any capture.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_TIMER_SECONDS = 24 * 3600
MAX_APP_NAME_CHARS = 40
MAX_APP_NAME_WORDS = 4
MAX_LABEL_CHARS = 40


@dataclass(frozen=True)
class QuickCommand:
    kind: str  # "open" | "timer" | "stop_timer" | "remind_in"
    text: str = ""  # open: the app or site name; timer: an optional label; remind_in: what to say
    seconds: int = 0


_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60,
}  # fmt: skip
_UNITS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600}
_PART = re.compile(
    r"(?P<number>\d+(?:\.\d+)?|[a-z]+(?:-[a-z]+)?)\s*(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"
)
_APPLY_EDIT = re.compile(
    r"^(?:yes[, ]+)?apply (?:it|that|this|the (?:change|edit)|that (?:change|edit))$", re.IGNORECASE
)
_CANCEL_EDIT = re.compile(
    r"^(?:no[, ]+)?(?:cancel (?:it|that|the (?:change|edit))|don'?t apply (?:it|that|the (?:change|edit)))$",
    re.IGNORECASE,
)
_UNDO_EDIT = re.compile(r"^undo (?:that|the last|the) (?:edit|change)$", re.IGNORECASE)
_FILLER = re.compile(r"^(?:ok(?:ay)?|hey|so|right|alright|well|please)[,.]?\s+", re.IGNORECASE)


def parse_duration(text: str) -> int | None:
    """ "5 minutes", "an hour", "half an hour", "1 hour 30 minutes", "1.5 hours" -> seconds (1 s to 24 h), else None."""
    lowered = " ".join((text or "").lower().replace(",", " ").split())
    if lowered in ("half an hour", "half hour", "a half hour"):
        return 1800
    total = 0.0
    matched_any = False
    position = 0
    for match in _PART.finditer(lowered):
        between = lowered[position : match.start()].strip()
        if between and between != "and":
            return None
        raw = match.group("number")
        try:
            number = float(raw) if raw[0].isdigit() else float(_NUMBER_WORDS[raw])
        except (KeyError, ValueError):
            return None
        total += number * _UNITS[match.group("unit").rstrip("s")]
        matched_any = True
        position = match.end()
    if not matched_any or lowered[position:].strip():
        return None
    seconds = round(total)
    return seconds if 1 <= seconds <= MAX_TIMER_SECONDS else None


_OPEN = re.compile(r"^(?:open|launch)\s+(?:up\s+)?(?:the\s+|my\s+)?(.+)$", re.IGNORECASE)
_TIMER = re.compile(
    r"^(?:set|start)\s+(?:me\s+)?(?:a\s+|an\s+)?timer\s+for\s+(?P<duration>.+?)(?:\s+for\s+(?P<label>.+))?$"
    r"|^timer\s+for\s+(?P<duration2>.+?)(?:\s+for\s+(?P<label2>.+))?$",
    re.IGNORECASE,
)
_TIMER_ADJECTIVE = re.compile(
    r"^(?:set|start)\s+(?:me\s+)?(?:a|an)\s+(?P<duration>\d+(?:\.\d+)?)[\s-]+(?P<unit>minute|hour|second)\s+timer$",
    re.IGNORECASE,
)
_STOP_TIMER = re.compile(r"^(?:stop|cancel|clear|end)\s+(?:the\s+|my\s+|all\s+(?:my\s+)?)?timers?$", re.IGNORECASE)
_REMIND_IN = re.compile(r"^remind me in\s+(?P<duration>.+?)\s+to\s+(?P<what>.+)$", re.IGNORECASE)
_NOT_AN_APP = re.compile(
    r"\b(?:and|then|how|why|what|when|where|which|who|that|this|file|files|it|source)\b", re.IGNORECASE
)


def _clean_label(text: str | None) -> str:
    text = " ".join((text or "").split()).strip(" .,!;")
    return text[:MAX_LABEL_CHARS].rstrip()


def parse_quick_command(spoken: str) -> QuickCommand | None:
    """The spoken command, or None for anything else (it goes on to the model)."""
    text = " ".join((spoken or "").split()).rstrip(".!;, ")
    text = _FILLER.sub("", text)
    if not text or text.endswith("?"):
        return None
    if _STOP_TIMER.match(text):
        return QuickCommand("stop_timer")
    for pattern, kind in ((_APPLY_EDIT, "apply_edit"), (_CANCEL_EDIT, "cancel_edit"), (_UNDO_EDIT, "undo_edit")):
        if pattern.match(text):
            return QuickCommand(kind)
    if match := _TIMER_ADJECTIVE.match(text):
        seconds = parse_duration(f"{match['duration']} {match['unit']}s")
        return QuickCommand("timer", "", seconds) if seconds else None
    if match := _TIMER.match(text):
        seconds = parse_duration(match["duration"] or match["duration2"] or "")
        if seconds is None:
            return None
        return QuickCommand("timer", _clean_label(match["label"] or match["label2"]), seconds)
    if match := _REMIND_IN.match(text):
        seconds = parse_duration(match["duration"])
        what = _clean_label(match["what"])
        return QuickCommand("remind_in", what, seconds) if seconds and what else None
    if match := _OPEN.match(text):
        name = " ".join(match.group(1).split()).strip("\"' ")
        words = name.split()
        if not (1 <= len(words) <= MAX_APP_NAME_WORDS) or len(name) > MAX_APP_NAME_CHARS:
            return None
        if _NOT_AN_APP.search(name) or any(ch in name for ch in ":\\/@") or "." in name:
            return None  # a sentence, a link or a path: not an app name
        return QuickCommand("open", name)
    return None
