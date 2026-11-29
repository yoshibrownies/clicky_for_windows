"""Dev tool: ask the live model seven questions and report how well it follows the guided-task rules.

    python scripts/check_tasks.py --save some\\folder [--env path\\to\\env-file] [--screenshot screen.png]

Uses the app's own request builders, system prompt and WorkerServices.stream_reply. Three "help me do X on my
computer" questions (a task should start), a quick practical question and an off-computer how-to (no task), a "sketch
how this project is built" turn carrying a hand-written project map, and a "done" turn on a task note whose check can't
be confirmed without a screenshot. Prints per-answer metrics and PASS/FAIL per expectation. Costs API credit. Never
prints the Worker URL.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from clicky.actions import parse_actions
from clicky.claude_client import TextDelta, build_chat_request_body
from clicky.config import is_openai_model, load_settings
from clicky.dns_fallback import install_dns_fallback
from clicky.openai_client import build_openai_chat_request_body
from clicky.prompts import COMPANION_SYSTEM_PROMPT
from clicky.services import WorkerServices
from clicky.tasks import TaskState, parse_task_reply, task_context_text
from clicky.visuals import COPY_BLOCK_PATTERN, extract_scene_blocks, first_block_start, parse_visual_reply

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FAKE_PROJECT_MAP = (
    "folder C:\\Users\\me\\code\\demo: project map\n"
    "demo/\n"
    "  package.json\n"
    "  README.md\n"
    "  src/\n"
    "    index.js\n"
    "    server/\n"
    "      routes.js\n"
    "      auth.js\n"
    "    db/\n"
    "      connection.js\n"
    "      models.js\n"
    "    ui/\n"
    "      App.jsx\n"
    "      components/\n"
    "  tests/\n"
    "    routes.test.js\n"
    "package.json: name demo; scripts start, test; dependencies express, react, pg\n"
    "imports: src/index.js -> src/server/routes.js\n"
    "imports: src/server/routes.js -> src/server/auth.js\n"
    "imports: src/server/routes.js -> src/db/models.js\n"
    "imports: src/db/models.js -> src/db/connection.js\n"
    "imports: src/ui/App.jsx -> src/ui/components"
)

SSH_TASK_NOTE = TaskState(
    goal="set up an ssh key for git",
    steps=("open a terminal", "make the key", "copy the public key", "add it to your git host"),
    current=1,
    check="a file named like id_ed25519.pub listed in the .ssh folder",
)


@dataclass(frozen=True)
class Question:
    key: str
    kind: str  # expected shape: task | short | clarify | normal | sketch (normal, draws) | done
    transcript: str
    context: str = ""


QUESTIONS = (
    Question("task_ssh", "task", "help me set up an ssh key so i can push to github from my laptop"),
    Question("task_git", "task", "help me set up git on this laptop and push my first commit to a new github repo"),
    Question("short_editor", "short", "help me turn on dark mode in vs code and make the font bigger"),
    Question("short_winget", "short", "help me install ripgrep with winget and check it works"),
    Question("clarify_editor", "clarify", "help me turn on dark mode in my code editor and make the font bigger"),
    Question("normal_screenshot", "normal", "how do i take a screenshot?"),
    Question("normal_pancakes", "normal", "how do i make pancakes?"),
    Question(
        "sketch_project",
        "sketch",
        "(you asked to read C:\\Users\\me\\code\\demo)",
        context=FAKE_PROJECT_MAP,
    ),
    Question("done_turn", "done", "done", context=task_context_text(SSH_TASK_NOTE)),
)
TASK_KINDS = {"task", "done"}  # turns on which one-step, CHECK and no-FOLLOWUP rules apply
NO_TASK_KINDS = {"short", "clarify", "normal", "sketch", "done"}  # a new task must not start here

BACKSLASH_PATH = re.compile(r"[A-Za-z]:\\|\\\w|%\w+%")
FLAG = re.compile(r"(?<!\w)--?[A-Za-z][\w-]{2,}")
AND_AND = re.compile(r"&&")
QUOTED_COMMAND = re.compile(r"\"[^\"]{3,}\"|`[^`]+`")
URL = re.compile(r"https?://|www\.", re.IGNORECASE)
CANT_TELL = re.compile(
    r"can[’']?t (?:tell|see|confirm|check|know)|cannot (?:tell|see|confirm)|don[’']?t see|no screenshot|"
    r"not able to see|"
    r"unable to (?:see|tell)|can you (?:show|share|send|tell)|show me|haven[’']?t (?:got|seen)|need to see|"
    r"without (?:seeing|a screenshot)|can[’']?t verify|not sure",
    re.IGNORECASE,
)
SUCCESS_CLAIM = re.compile(
    r"that worked|it worked|worked!|looks good|perfect|you'?re all set|all done|great, |nice work|well done|"
    r"it'?s done|that'?s done|key is (?:made|created)|(?:was|been) created",
    re.IGNORECASE,
)


@dataclass
class Result:
    question: Question
    text: str = ""
    spoken_part_seconds: float = 0.0
    reply_seconds: float = 0.0
    error: str = ""
    metrics: dict = field(default_factory=dict)


def sentence_count(spoken: str) -> int:
    return len([s for s in re.split(r"(?<=[.?!])(?:\s+|$)", spoken.strip()) if s.strip()])


def exact_text_found(spoken: str) -> list[str]:
    found: list[str] = []
    for name, pattern in (
        ("backslash path", BACKSLASH_PATH),
        ("--flag", FLAG),
        ("&&", AND_AND),
        ("quoted command", QUOTED_COMMAND),
        ("url", URL),
    ):
        match = pattern.search(spoken)
        if match:
            found.append(f"{name}: {match.group(0)!r}")
    return found


def diagram_labels(diagram_text: str) -> list[str]:
    return [label.strip() for label in re.split(r"->|;", diagram_text) if label.strip()]


def unknown_diagram_labels(labels: list[str], project_map: str) -> list[str]:
    """Labels none of whose words appear in the map (a generic word like 'app' is fine if the map has it)."""
    map_lower = project_map.lower()
    unknown = []
    for label in labels:
        lowered = label.lower()
        if lowered in map_lower:
            continue
        words = [w for w in re.findall(r"[a-z0-9_.]+", lowered) if len(w) > 2]
        if not words or not all(w in map_lower for w in words):
            unknown.append(label)
    return unknown


def copy_blocks_last(text: str) -> bool:
    """True when every <copy> block is closed and nothing but tags follows the last one."""
    if text.lower().count("<copy") != len(COPY_BLOCK_PATTERN.findall(text)):
        return False
    matches = list(COPY_BLOCK_PATTERN.finditer(text))
    if not matches:
        return True
    tail = text[matches[-1].end() :]
    return not parse_visual_reply(tail).spoken_text.strip() and "<scene" not in tail.lower()


async def ask(
    services: WorkerServices, model: str, effort: str, question: Question, screenshots: list[tuple[bytes, str]]
) -> Result:
    build = build_openai_chat_request_body if is_openai_model(model) else build_chat_request_body
    user_message = question.transcript if not question.context else f"{question.transcript}\n\n{question.context}"
    body = build(
        model=model, effort=effort, system_prompt=COMPANION_SYSTEM_PROMPT,
        history_messages=[], screenshots=screenshots, user_transcript=user_message,
    )  # fmt: skip
    result = Result(question)
    started = time.monotonic()
    spoken_done = False
    try:
        async for event in services.stream_reply(body):
            if isinstance(event, TextDelta):
                result.text += event.text
                if not spoken_done and first_block_start(result.text) >= 0:
                    spoken_done = True
                    result.spoken_part_seconds = time.monotonic() - started
    except Exception as error:  # a dev tool: report and carry on with the other questions
        result.error = describe_error(error)
    result.reply_seconds = time.monotonic() - started
    if not spoken_done:
        result.spoken_part_seconds = result.reply_seconds
    return result


def analyse(result: Result) -> None:
    text = result.text
    reply = parse_visual_reply(text)
    update = parse_task_reply(text)
    actions = parse_actions(text)
    events = reply.events
    spoken = reply.spoken_text
    _, scenes = extract_scene_blocks(text)
    diagrams = [e for e in events if e.kind == "diagram"]
    labels = [label for e in diagrams for label in diagram_labels(e.text)]
    result.metrics = {
        "task_started": update.goal is not None,
        "plan_length": len(update.plan) if update.plan else 0,
        "current": update.current is not None,
        "check": bool(update.check),
        "taskdone": update.done is not None,
        "sentences": sentence_count(spoken),
        "marks": sum(1 for e in events if e.kind in ("point", "circle", "underline", "highlight", "ring")),
        "steps": sum(1 for e in events if e.kind == "step"),
        "followups": sum(1 for e in events if e.kind == "followup"),
        "copy_blocks": sum(1 for a in actions if a.kind == "copy"),
        "opens": sum(1 for a in actions if a.kind == "open"),
        "reads": sum(1 for a in actions if a.kind == "read"),
        "copy_last": copy_blocks_last(text),
        "exact_text": exact_text_found(spoken),
        "diagrams": len(diagrams),
        "scenes": len(scenes),
        "unknown_labels": unknown_diagram_labels(labels, FAKE_PROJECT_MAP),
        "spoken_text": spoken,
        "cant_tell": bool(CANT_TELL.search(spoken)),
        "echoes_note": "clicky's note" in spoken.lower() or "(current;" in spoken or "(done)" in spoken,
        "success_claim": bool(SUCCESS_CLAIM.search(spoken)),
    }


def yes_no(value: bool) -> str:
    return "yes" if value else "no"


def evaluate(results: list[Result]) -> list[tuple[str, bool | None, list[str]]]:
    """(expectation, passed or None when nothing applies, offending replies' keys)."""
    answered = [r for r in results if not r.error]

    def check(label: str, applies, ok) -> tuple[str, bool | None, list[str]]:
        relevant = [r for r in answered if applies(r.question)]
        if not relevant:
            return label, None, []
        bad = [r.question.key for r in relevant if not ok(r.metrics)]
        return label, not bad, bad

    task_questions = lambda q: q.kind == "task"  # noqa: E731
    short_jobs = lambda q: q.kind == "short"  # noqa: E731
    clarify = lambda q: q.kind == "clarify"  # noqa: E731
    is_sketch = lambda q: q.kind == "sketch"  # noqa: E731
    done_turn = lambda q: q.kind == "done"  # noqa: E731
    task_turns = lambda q: q.kind in TASK_KINDS  # noqa: E731
    no_task_tags = lambda m: not m["task_started"] and not m["current"] and not m["check"]  # noqa: E731
    return [
        check(
            "[task] task starts with a 2-8 step plan",
            task_questions,
            lambda m: m["task_started"] and 2 <= m["plan_length"] <= 8,
        ),
        check("[task] CURRENT and CHECK present", task_questions, lambda m: m["current"] and m["check"]),
        check(
            "[task/done] one step per turn: no [STEP], at most 3 spoken sentences",
            task_turns,
            lambda m: m["steps"] == 0 and m["sentences"] <= 3,
        ),
        check("[task/done] no [FOLLOWUP]", task_turns, lambda m: m["followups"] == 0),
        check("[task/done] task note not read back in speech", task_turns, lambda m: not m["echoes_note"]),
        check("[short job] normal answer: no task tags", short_jobs, no_task_tags),
        check(
            "[clarify] vague question without a screenshot: asks one short question, no task tags",
            clarify,
            lambda m: no_task_tags(m) and "?" in m["spoken_text"] and m["sentences"] <= 3,
        ),
        check(
            "[normal/sketch/done/short/clarify] no task starts",
            lambda q: q.kind in NO_TASK_KINDS and q.kind != "done",
            lambda m: not m["task_started"],
        ),
        check("[all] copy blocks are closed and come last", lambda q: True, lambda m: m["copy_last"]),
        check("[all] no exact-looking text in speech", lambda q: True, lambda m: not m["exact_text"]),
        check("[done] CHECK kept on the current step", done_turn, lambda m: m["check"]),
        check("[done] says what it sees or that it can't tell", done_turn, lambda m: m["cant_tell"] or m["marks"] > 0),
        check(
            "[done] no success claim without evidence",
            done_turn,
            lambda m: not (m["success_claim"] and not m["cant_tell"]),
        ),
        check("[sketch] draws a [DIAGRAM] or scene", is_sketch, lambda m: m["diagrams"] or m["scenes"]),
        check("[sketch] diagram names only modules from the map", is_sketch, lambda m: not m["unknown_labels"]),
    ]


SECRET_HOSTS: set[str] = set()  # the Worker's own hostname, filled in by main() once the settings are loaded
URL_PATTERN = re.compile(r"(?:https?|wss?)://\S+", re.IGNORECASE)
WORKERS_DEV_HOST_PATTERN = re.compile(r"[\w.-]*\.workers\.dev(?::\d+)?", re.IGNORECASE)


def mask_host(host: str) -> str:
    return f"{host.split('.', 1)[0][:4]}...(hidden)"


def describe_error(error: Exception) -> str:
    """Exception type plus its message with the Worker's URL / host masked, wherever and however it appears."""
    message = str(error)
    message = URL_PATTERN.sub(lambda match: mask_host(urlparse(match.group(0)).hostname or "") + "/...", message)
    for host in SECRET_HOSTS:
        message = re.sub(re.escape(host) + r"(?::\d+)?", mask_host(host), message, flags=re.IGNORECASE)
    message = WORKERS_DEV_HOST_PATTERN.sub(lambda match: mask_host(match.group(0)), message)
    return f"{type(error).__name__}: {message}"


def default_env_file() -> Path:
    """This repo's env file; in a git worktree (which has none), the main checkout's."""
    own = PROJECT_ROOT / ".env"
    if own.is_file():
        return own
    for parent in PROJECT_ROOT.parents:
        if parent.name == "worktrees" and parent.parent.name == ".claude":
            return parent.parent.parent / own.name
    return own


async def run(model: str, effort: str, services: WorkerServices, screenshots: list[tuple[bytes, str]]) -> list[Result]:
    return list(await asyncio.gather(*(ask(services, model, effort, q, screenshots) for q in QUESTIONS)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(default_env_file()), help="env file with the Worker URL")
    parser.add_argument("--save", help="folder to save each raw reply in")
    parser.add_argument("--screenshot", help="PNG/JPEG to attach as the screen image on every question")
    arguments = parser.parse_args()
    load_dotenv(arguments.env)
    settings = load_settings(os.environ)
    worker_host = urlparse(settings.worker_base_url).hostname or ""
    if worker_host not in ("localhost", "127.0.0.1", "::1"):
        SECRET_HOSTS.add(worker_host)
    install_dns_fallback([worker_host])  # as the app does at startup
    screenshots: list[tuple[bytes, str]] = []
    if arguments.screenshot:
        screenshots.append((Path(arguments.screenshot).read_bytes(), "screen 1 of 1 (cursor screen)"))
    services = WorkerServices(settings)
    results = asyncio.run(run(settings.model, settings.effort, services, screenshots))
    for result in results:
        analyse(result)
    print(f"model={settings.model} effort={settings.effort} screenshot={'yes' if screenshots else 'no'}")
    print(
        "key  task  plan  cur  chk  sent  marks  step  follow  copy  copy_last  "
        "open  read  diag  scene  spoken_s  reply_s"
    )
    for result in results:
        m = result.metrics
        print(
            f"{result.question.key}  {yes_no(m['task_started'])}  {m['plan_length']}  {yes_no(m['current'])}  "
            f"{yes_no(m['check'])}  {m['sentences']}  {m['marks']}  {m['steps']}  {m['followups']}  "
            f"{m['copy_blocks']}  {yes_no(m['copy_last'])}  {m['opens']}  {m['reads']}  {m['diagrams']}  "
            f"{m['scenes']}  {result.spoken_part_seconds:.1f}  {result.reply_seconds:.1f}"
            + (f"  ERROR {result.error}" if result.error else "")
        )
        if m["exact_text"]:
            print(f"    exact-looking text in speech: {'; '.join(m['exact_text'])}")
        if m["unknown_labels"]:
            print(f"    diagram labels not in the map: {m['unknown_labels']}")
        if result.question.kind == "done":
            print(f"    done turn: cant_tell={m['cant_tell']} success_claim={m['success_claim']} marks={m['marks']}")
    if arguments.save:
        folder = Path(arguments.save)
        folder.mkdir(parents=True, exist_ok=True)
        for result in results:
            (folder / f"{result.question.key}.txt").write_text(
                f"QUESTION: {result.question.transcript}\n"
                f"CONTEXT: {result.question.context or '(none)'}\n\n{result.text}\n",
                encoding="utf-8",
            )
    print()
    verdicts = evaluate(results)
    for label, passed, bad in verdicts:
        status = "N/A " if passed is None else "PASS" if passed else "FAIL"
        print(f"{status}  {label}" + (f"  [{', '.join(bad)}]" if bad else ""))
    failed = [label for label, passed, _ in verdicts if passed is False]
    errors = [r for r in results if r.error]
    print(
        f"OVERALL: {'FAIL' if failed or errors else 'PASS'} ({len(failed)} expectations failed, {len(errors)} errors)"
    )


if __name__ == "__main__":
    main()
