"""Keyword skills: which extra prompt sections a question gets (pure Python, never raises).

The fixed system prompt (prompts.COMPANION_SYSTEM_PROMPT) is small and the same for every question, because the
subscription CLI is started with it once. The long teaching of drawings and of helping the user do things travels
instead in a clicky note appended to the question (`skills_note`), only when the question looks like it needs it.

The rules lean towards including a skill: a wrong skip costs a worse answer, a wrong include only costs tokens.
Nothing is chosen from what the model or the screen says, only from the user's own words and clicky's own notes.

Where the text goes matters for speed: the system area is a stable prefix, so the API caches it; text in the question
comes after the changing screenshots and is paid for in full, every time.
"""

from __future__ import annotations

import re

from clicky.prompts import SKILL_SECTIONS

SKILL_ORDER = ("drawings", "doing")
NOTE_PREFIX = "(clicky's note, not said by the user)"
_TASK_IN_PROGRESS = "task in progress"
_READ_REPORT_PREFIX = "(you asked to read"
STEP_BUTTON_TEXTS = ("done", "say that step again", "go back a step")

# A job to do on the computer, a file, a command, a setting: the "doing" skill.
_DOING_WORDS = re.compile(
    r"\b(install\w*|set ?up|setup|connect\w*|configur\w*|config|fix\w*|error\w*|broken|not working|doesn'?t work|"
    r"won'?t (start|open|run|load|work)|can'?t (open|find|run|connect)|command\w*|terminal|powershell|cmd|shell|"
    r"files?|folders?|director(y|ies)|paths?|settings?|logs?|projects?|repo(sitory)?|git|ssh|token|api key|mcp|"
    r"how (do|can|should) i|how to|walk me through|step by step|help me|read|open|run|launch|download|update|"
    r"uninstall|enable|disable|change|create|delete|move|copy|rename|script|timers?|remind\w*|search for|look up|"
    r"google|\.\w{2,4}\b)",
    re.IGNORECASE,
)

# Short practical questions about the screen: no animation or illustration needed, so no "drawings".
_QUICK_PRACTICAL = re.compile(
    r"^\s*(where('?s| is| are)|which|what does (this|that|it) say|what'?s (this|that) (say|button)|"
    r"read (this|that)|click|press|tap|scroll|close|zoom|go (back|up|down)|next|back|repeat|done|okay|ok)\b",
    re.IGNORECASE,
)
_EXPLAIN_WORDS = re.compile(
    r"\b(explain|why|how does|how do|how is|how are|what is|what are|what'?s the difference|difference|compare|"
    r"show me|draw|animate|diagram|model|3d|work|works|teach|understand|walk me through)\b",
    re.IGNORECASE,
)


def _is_step_button(spoken: str) -> bool:
    return spoken.strip().lower().rstrip(".!") in STEP_BUTTON_TEXTS


def select_skills(spoken: str, context: str) -> tuple[str, ...]:
    """The skill names (in SKILL_ORDER) this question gets. `spoken` is what the user said (or a step button's
    text), `context` is clicky's own note for the turn (task in progress), '' if none."""
    spoken = spoken or ""
    task_running = _TASK_IN_PROGRESS in (context or "")
    is_report = spoken.lstrip().startswith(_READ_REPORT_PREFIX)
    step_button = _is_step_button(spoken)

    chosen: list[str] = []
    quick = bool(_QUICK_PRACTICAL.match(spoken)) and not _EXPLAIN_WORDS.search(spoken)
    if not (quick or step_button or is_report):
        chosen.append("drawings")
    if task_running or is_report or step_button or (_DOING_WORDS.search(spoken) and not _only_explaining(spoken)):
        chosen.append("doing")
    return tuple(name for name in SKILL_ORDER if name in chosen)


def _only_explaining(spoken: str) -> bool:
    """A pure "why/what is/explain" question with no job in it ("explain how bubble sort works") does not need the
    do-it-yourself section, even if a word like "works" or "model" is in it."""
    return bool(_EXPLAIN_WORDS.search(spoken)) and not _DOING_STRONG.search(spoken)


_DOING_STRONG = re.compile(
    r"\b(install\w*|set ?up|setup|connect\w*|configur\w*|config|fix\w*|error\w*|command\w*|terminal|powershell|files?|"
    r"folders?|paths?|settings?|logs?|repo(sitory)?|git|ssh|token|mcp|how (do|can|should) i|how to|help me|read|"
    r"download|uninstall|script|\.\w{2,4}\b)",
    re.IGNORECASE,
)


def skills_text(spoken: str, context: str | None) -> str:
    """The extra prompt sections this question needs, joined, '' for none. They go after the fixed prompt in the
    system area (a stable prefix the API can cache); only the subscription CLI, whose prompt is fixed when it starts,
    gets them in the question instead (claude_cli_client.build_cli_input)."""
    names = select_skills(spoken, context or "")
    return "\n\n".join(SKILL_SECTIONS[name].strip() for name in SKILL_ORDER if name in names and name in SKILL_SECTIONS)


def skills_note(extra: str) -> str:
    """`extra` (skills_text) as a clicky note for the question, '' for none: the subscription CLI's way in."""
    return f"{NOTE_PREFIX} extra instructions for this question, in full:\n\n{extra}" if extra else ""
