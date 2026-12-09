"""Guided-task tags and task state: pure data, no Qt.

The model starts a task with [TASK:goal] and [PLAN:a; b; c], moves along it with [CURRENT:n] and [CHECK:what the
screen shows], and ends it with [TASKDONE:text]. `parse_task_reply` reads those tags from one reply into a
`TaskUpdate`; `apply_task_update` folds it into the running `TaskState`. Bad tags are dropped, never raised.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from clicky.visuals import TASK_TAG_NAMES, _truncate, find_tags

MAX_TASK_GOAL = 60
MIN_PLAN_STEPS = 2
MAX_PLAN_STEPS = 8
MAX_PLAN_STEP_TEXT = 40
MAX_CHECK_TEXT = 90
MAX_TASKDONE_TEXT = 60

__all__ = [
    "MAX_CHECK_TEXT",
    "MAX_PLAN_STEPS",
    "MAX_PLAN_STEP_TEXT",
    "MAX_TASKDONE_TEXT",
    "MAX_TASK_GOAL",
    "MIN_PLAN_STEPS",
    "TASK_TAG_NAMES",
    "TaskState",
    "TaskUpdate",
    "apply_task_update",
    "parse_task_reply",
    "step_back",
    "task_context_text",
]


@dataclass(frozen=True)
class TaskUpdate:
    goal: str | None = None
    plan: tuple[str, ...] | None = None
    current: int | None = None  # 1-based, as written
    check: str | None = None
    done: str | None = None  # TASKDONE text ("" allowed)

    def is_empty(self) -> bool:
        return (
            self.goal is None
            and self.plan is None
            and self.current is None
            and self.check is None
            and self.done is None
        )


@dataclass(frozen=True)
class TaskState:
    goal: str
    steps: tuple[str, ...]
    current: int  # 0-based index of the step to do now; == len(steps) when finished
    check: str = ""
    finished: bool = False
    finished_text: str = ""


def _clean(text: str, maximum_length: int) -> str:
    return _truncate(" ".join(text.split()), maximum_length)


def parse_task_reply(text: str) -> TaskUpdate:
    """Read the task tags of one reply. The first closed tag of each kind wins."""
    first: dict[str, str] = {}
    for tag in find_tags(text):
        if tag.closed and tag.name in TASK_TAG_NAMES and tag.name not in first:
            first[tag.name] = tag.body

    goal = _clean(first["TASK"], MAX_TASK_GOAL) if "TASK" in first else None
    plan: tuple[str, ...] | None = None
    if "PLAN" in first:
        steps = [_clean(part, MAX_PLAN_STEP_TEXT) for part in first["PLAN"].split(";")]
        steps = [step for step in steps if step][:MAX_PLAN_STEPS]
        if len(steps) >= MIN_PLAN_STEPS:
            plan = tuple(steps)
    current: int | None = None
    if "CURRENT" in first:
        try:
            current = int(first["CURRENT"].strip())
        except ValueError:
            current = None
    check = (_clean(first["CHECK"], MAX_CHECK_TEXT) or None) if "CHECK" in first else None
    done = _clean(first["TASKDONE"], MAX_TASKDONE_TEXT) if "TASKDONE" in first else None
    return TaskUpdate(goal or None, plan, current, check, done)


def apply_task_update(state: TaskState | None, update: TaskUpdate) -> TaskState | None:
    """Fold one reply's task tags into the running task. Tags with no task to belong to are ignored, and so are tags
    after [TASKDONE]: only a new task ([TASK] with a [PLAN]) replaces a finished one."""
    if update.goal and update.plan:
        index = 0 if update.current is None else update.current - 1
        index = max(0, min(index, len(update.plan) - 1))
        new = TaskState(update.goal, update.plan, index, update.check or "")
    elif state is None:
        return None
    elif state.finished:
        return state  # unchanged, so a stray [CURRENT]/[CHECK]/[PLAN] doesn't bring the "done" panel back
    else:
        steps = update.plan or state.steps
        index = state.current
        if update.current is not None:
            index = max(0, min(update.current - 1, len(steps) - 1))
        elif update.plan is not None:
            index = min(index, len(steps) - 1)
        kept_check = state.check if index == state.current else ""
        check = kept_check if update.check is None else update.check
        new = replace(state, steps=steps, current=index, check=check)
    if update.done is not None:
        new = replace(new, current=len(new.steps), finished=True, finished_text=update.done)
    return new


def step_back(state: TaskState) -> TaskState:
    """Go back one step (the user pressed Back), stopping at the first."""
    return replace(state, current=max(0, state.current - 1), check="", finished=False, finished_text="")


def task_context_text(state: TaskState | None) -> str:
    """A note for the next user message so the model knows where the task stands. Empty when no task is active."""
    if state is None or state.finished:
        return ""
    lines = [f"(clicky's note, not said by the user) task in progress: {state.goal}"]
    for number, step in enumerate(state.steps, start=1):
        position = number - 1
        if position < state.current:
            lines.append(f"{number}. {step} (done)")
        elif position == state.current:
            if state.check:
                lines.append(f"{number}. {step} (current; when it's done the screen shows: {state.check})")
            else:
                lines.append(f"{number}. {step} (current)")
        else:
            lines.append(f"{number}. {step}")
    return "\n".join(lines)
