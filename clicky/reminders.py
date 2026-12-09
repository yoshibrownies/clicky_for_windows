"""Little reminders about what you're working on (pure Python, no Qt, never raises).

Two places the reminder can come from, picked in the tray: the goal you said out loud ("my goal is to finish the PR
review", caught locally before any model is asked) or a focus file (the ranked "Priorities" list of a markdown file,
`CLICKY_FOCUS_FILE`). Everything stays on this computer: the reminder text is built here and shown in the bubble,
never sent to a model. A guided task in progress adds its current step.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DEFAULT_INTERVAL_MINUTES = 10
SOURCES = {"goal": "My goal (say it out loud)", "focus_file": "My focus file", "off": "Off"}
DEFAULT_SOURCE = "goal"
MAX_GOAL_CHARS = 120
MAX_PRIORITY_CHARS = 80
MAX_PRIORITIES = 8
STALE_AFTER_DAYS = 14
MAX_FOCUS_FILE_BYTES = 64 * 1024


@dataclass(frozen=True)
class GoalCommand:
    kind: str  # "set" | "clear"
    text: str = ""


@dataclass(frozen=True)
class FocusReading:
    priorities: tuple[str, ...]
    reviewed: date | None


_LEADING_FILLER = re.compile(r"^(?:ok(?:ay)?|hey|so|right|alright|well)[,.]?\s+", re.IGNORECASE)
_SET_PATTERNS = (
    re.compile(
        r"^(?:my|the)\s+(?:goal|focus|main task|priority)"
        r"(?:\s+(?:today|right now|for now|this morning|this afternoon|this evening))?\s+(?:is|:)\s+(?:to\s+)?(.+)$",
        re.IGNORECASE,
    ),
    re.compile(r"^set\s+(?:my\s+)?(?:goal|focus)\s+(?:to|as)\s+(?:to\s+)?(.+)$", re.IGNORECASE),
    re.compile(r"^remind me\s+(?:to work on|to focus on|about)\s+(.+)$", re.IGNORECASE),
)
_CLEAR_PATTERN = re.compile(
    r"^(?:(?:clear|forget|reset|remove|stop)\s+(?:my\s+|the\s+)?(?:goal|focus|reminders?)|no more reminders)$",
    re.IGNORECASE,
)


def _cut_at_word(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")


def parse_goal_command(transcript: str) -> GoalCommand | None:
    """A whole spoken sentence that sets or clears the goal, else None (a question or anything else goes to the
    model as usual). A sentence with a question mark is never a command."""
    text = " ".join(transcript.split())
    if not text or "?" in text:
        return None
    text = _LEADING_FILLER.sub("", text).strip(" .!,;")
    if _CLEAR_PATTERN.match(text):
        return GoalCommand("clear")
    for pattern in _SET_PATTERNS:
        match = pattern.match(text)
        if match:
            goal = _cut_at_word(match.group(1).strip(" .!,;"), MAX_GOAL_CHARS)
            return GoalCommand("set", goal) if goal else None
    return None


_PRIORITY_LINE = re.compile(r"^\s*\d+[.)]\s+(.*\S)")
_REVIEWED = re.compile(r"Last reviewed:\s*(\d{4})-(\d{2})-(\d{2})")


def read_focus_file(path: Path) -> FocusReading | None:
    """The ranked list under the file's "Priorities" heading and its "Last reviewed" date, or None if the file is
    missing, unreadable or has no such list."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FOCUS_FILE_BYTES)
    except OSError:
        return None
    text = raw.decode("utf-8-sig", errors="replace")
    priorities: list[str] = []
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if in_section:
                break
            in_section = "priorit" in stripped.lower()
            continue
        if not in_section:
            continue
        match = _PRIORITY_LINE.match(line)
        if match and len(priorities) < MAX_PRIORITIES:
            item = _cut_at_word(match.group(1).replace("*", "").replace("`", "").strip(), MAX_PRIORITY_CHARS)
            if item:
                priorities.append(item)
    if not priorities:
        return None
    reviewed = None
    found = _REVIEWED.search(text[:2000])
    if found:
        try:
            reviewed = date(int(found.group(1)), int(found.group(2)), int(found.group(3)))
        except ValueError:
            reviewed = None
    return FocusReading(tuple(priorities), reviewed)


def build_reminder(
    source: str,
    goal: str,
    task: tuple[str, str] | None,
    focus: FocusReading | None,
    today: date,
) -> str | None:
    """The reminder to show now, or None if there is nothing to say. `task` is a running guided task's (goal,
    current step)."""
    if source == "goal":
        base = goal or (task[0] if task else "")
        if not base:
            return None
        return f"reminder: {base}{_now_suffix(task)}"
    if source == "focus_file":
        if focus is None or not focus.priorities:
            return None
        text = "reminder: focus on " + ", then ".join(focus.priorities[:2])
        text += _now_suffix(task)
        if focus.reviewed is not None and (today - focus.reviewed).days > STALE_AFTER_DAYS:
            text += f" (focus file is {(today - focus.reviewed).days} days old)"
        return text
    return None


def _now_suffix(task: tuple[str, str] | None) -> str:
    return f" (now: {task[1]})" if task and task[1] else ""


class ReminderStore:
    """Which source is chosen and the spoken goal, kept in a small JSON file so they survive a restart."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.source = DEFAULT_SOURCE
        self.goal = ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        source, goal = data.get("source"), data.get("goal")
        if isinstance(source, str) and source in SOURCES:
            self.source = source
        if isinstance(goal, str):
            self.goal = _cut_at_word(" ".join(goal.split()), MAX_GOAL_CHARS)

    def save(self, source: str, goal: str) -> None:
        self.source = source if source in SOURCES else DEFAULT_SOURCE
        self.goal = goal
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps({"source": self.source, "goal": self.goal}), encoding="utf-8")
        except OSError:
            pass  # a reminder setting that can't be saved is lost at restart, nothing worse


def interval_minutes(environment: Mapping[str, str]) -> int:
    """Minutes between reminders: CLICKY_REMINDER_MINUTES (1 to 240), else 10."""
    try:
        minutes = int((environment.get("CLICKY_REMINDER_MINUTES") or "").strip())
    except ValueError:
        return DEFAULT_INTERVAL_MINUTES
    return minutes if 1 <= minutes <= 240 else DEFAULT_INTERVAL_MINUTES


def focus_file_path(environment: Mapping[str, str]) -> Path:
    """CLICKY_FOCUS_FILE, else ~/Downloads/OS/context/current-focus.md."""
    chosen = (environment.get("CLICKY_FOCUS_FILE") or "").strip()
    if chosen:
        return Path(chosen).expanduser()
    return Path.home() / "Downloads" / "OS" / "context" / "current-focus.md"


def running_task_note(task: object) -> tuple[str, str] | None:
    """(goal, current step) of a guided task in progress (a tasks.TaskState), else None."""
    try:
        if task is None or task.finished:  # type: ignore[attr-defined]
            return None
        step = task.steps[task.current] if 0 <= task.current < len(task.steps) else ""  # type: ignore[attr-defined]
        return task.goal, step  # type: ignore[attr-defined]
    except (AttributeError, TypeError, IndexError):
        return None
