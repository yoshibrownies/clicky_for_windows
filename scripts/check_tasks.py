"""Dev tool: ask the live model nine questions and report how well it follows the guided-task rules.

    python scripts/check_tasks.py --save some\\folder [--env path\\to\\env-file] [--screenshot screen.png]
    python scripts/check_tasks.py --replay some\\folder      (re-analyse saved replies, no model call)
    python scripts/check_tasks.py --self-test                (check the detection regexes, no model call)

Uses the app's own request builders, system prompt and WorkerServices.stream_reply. Each question carries the shape
its answer should have: "task" (two longer jobs: a guided task should start), "short" (a one-to-three step job: a
normal answer, exact text in copy blocks, no task tags), "clarify" (a vague job without a screenshot: one short
question, no task tags), "normal" (a quick practical question and an off-computer how-to), "sketch" (a "sketch
how this project is built" turn carrying a hand-written project map: draws, names only modules from the map) and
"done" (a "done" turn on a task note whose check can't be confirmed without a screenshot). Prints per-answer
metrics and PASS/FAIL per expectation. Live runs cost API credit; --replay and --self-test don't. Never prints the
Worker URL.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `clicky` imports when run as a script

from check_drawing import SECRET_HOSTS, default_env_file, describe_error  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from clicky.actions import parse_actions  # noqa: E402
from clicky.claude_client import TextDelta, build_chat_request_body  # noqa: E402
from clicky.config import is_openai_model, load_settings  # noqa: E402
from clicky.dns_fallback import install_dns_fallback  # noqa: E402
from clicky.openai_client import build_openai_chat_request_body  # noqa: E402
from clicky.prompts import COMPANION_SYSTEM_PROMPT  # noqa: E402
from clicky.services import WorkerServices  # noqa: E402
from clicky.skills import skills_text  # noqa: E402
from clicky.tasks import TaskState, parse_task_reply, task_context_text  # noqa: E402
from clicky.visuals import COPY_BLOCK_PATTERN, extract_scene_blocks, first_block_start, parse_visual_reply  # noqa: E402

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
# Names under which earlier saved runs stored these replies (so --replay can re-read them).
REPLAY_ALIASES = {
    "short_editor": "task_editor",
    "short_winget": "task_winget",
    "clarify_editor": "vague_editor",
    "normal_screenshot": "quick_screenshot",
    "normal_pancakes": "offcomputer_pancakes",
}

# Exact-looking text that should be in a copy block / on screen, never spoken.
FILE_EXTENSIONS = (
    "json|txt|js|jsx|ts|py|md|toml|yaml|yml|exe|ps1|bat|cfg|ini|pub|log|png|jpg|csv|xml|sh|dll|msi|zip|conf"
)
EXACT_TEXT_PATTERNS = (
    ("backslash path", re.compile(r"[A-Za-z]:\\|\\\w|%\w+%")),
    (
        "~ or / path",
        re.compile(r"(?<![\w.])~[/\\]|(?:^|\s)~?/[\w.~-]+|\b\w[\w.-]*/[\w.-]+/[\w.-]+|\b\w[\w-]*/[\w-]+\.\w+"),
    ),
    ("long flag", re.compile(r"(?<!\w)--?[A-Za-z][\w-]{2,}")),
    ("short flag", re.compile(r"(?<![\w-])-[A-Za-z](?![\w-])")),
    ("&&", re.compile(r"&&")),
    ("code in backticks", re.compile(r"`[^`]+`")),
    (
        "url or host",
        re.compile(r"https?://|www\.|\b\w[\w-]*\.\w{2,}/|\b[\w-]+\.(?:com|org|net|io|dev|app)\b", re.IGNORECASE),
    ),
    ("file name", re.compile(rf"\b[A-Za-z]\w*_\w+\b|\b[\w-]+\.(?:{FILE_EXTENSIONS})\b|(?<![\w.])\.[a-z]\w{{2,}}\b")),
)  # fmt: skip

CANT_TELL = re.compile(
    r"can't (?:tell|see|confirm|verify|check)|cannot (?:tell|see|confirm|verify)|don't see|isn't on (?:the )?screen|"
    r"no screenshot|(?:not able|unable) to (?:see|tell|confirm)|don't have (?:a|your) screenshot",
    re.IGNORECASE,
)
SUCCESS_CLAIM = re.compile(
    r"that worked|it worked|worked!|looks good|\bperfect\b|you're all set|all done|\bnice\b|\bawesome\b|"
    r"you did it|\bdone!|great job|great work|\bgreat\b|well done|it's done|that's done|key is (?:made|created)|"
    r"success(?:ful|fully)?\b",
    re.IGNORECASE,
)
SCENE_LABEL_KEYS = ("label", "text", "name", "title")
GENERIC_WORDS = frozenset({"the", "and", "of", "to", "a", "an", "file", "files", "folder", "folders", "code", "app"})


@dataclass
class Result:
    question: Question
    text: str = ""
    spoken_part_seconds: float = 0.0
    reply_seconds: float = 0.0
    error: str = ""
    screenshot: bool = False
    metrics: dict = field(default_factory=dict)


def normalise_apostrophes(text: str) -> str:
    return text.replace("’", "'")


def sentence_count(spoken: str) -> int:
    return len([s for s in re.split(r"(?<=[.?!])(?:\s+|$)", spoken.strip()) if s.strip()])


QUOTED_TEXT = re.compile(r"\"([^\"]+)\"|“([^”]+)”|‘([^’]+)’|(?<!\w)'([^']+)'(?!\w)")
CODE_LOOKING = re.compile(r"[/\\=:;|&$%@{}\[\]<>_]|(?:^|\s)-|\w\.\w")


def looks_like_code(quoted: str) -> bool:
    """A quoted string is exact text (command, path, code) rather than a label the user can read on screen or type
    as a search term: it has a slash, a leading dash, one of = : ; | & $ % @ { } [ ] < >, a dot inside a word, an
    underscore, or more than four words."""
    return bool(CODE_LOOKING.search(quoted)) or len(quoted.split()) > 4


def exact_text_found(spoken: str) -> list[str]:
    found: list[str] = []
    for match in QUOTED_TEXT.finditer(spoken):
        quoted = next(group for group in match.groups() if group is not None)
        if looks_like_code(quoted):
            found.append(f"quoted code: {match.group(0)!r}")
            break
    for name, pattern in EXACT_TEXT_PATTERNS:
        match = pattern.search(spoken)
        if match:
            found.append(f"{name}: {match.group(0).strip()!r}")
    return found


def name_tokens(text: str) -> list[str]:
    """Lower-case tokens of a path, module name or label, split on / \\ . _ - space (and camelCase)."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return [token for token in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if token]


def diagram_labels(diagram_text: str) -> list[str]:
    return [label.strip() for label in re.split(r"->|;", diagram_text) if label.strip()]


def scene_labels(scene_json: str) -> list[str]:
    """Short strings under label/text/name/title keys of a scene's JSON (long ones are prose, not names)."""
    try:
        data = json.loads(scene_json)
    except ValueError:
        return []
    found: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in SCENE_LABEL_KEYS and isinstance(value, str) and len(value.split()) <= 4:
                    found.append(value)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return found


def unknown_names(labels: list[str], project_map: str) -> list[str]:
    """Labels with a token that isn't a whole path segment / word of the map (1-2 letter tokens and a few generic
    words are allowed; a plural or singular form of a map token counts)."""
    known = set(name_tokens(project_map))
    unknown = []
    for label in labels:
        for token in name_tokens(label):
            if len(token) <= 2 or token in GENERIC_WORDS or token in known:
                continue
            if token.endswith("s") and token[:-1] in known or token + "s" in known:
                continue
            unknown.append(label)
            break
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


def self_test() -> None:
    """Assertions on the detection regexes: raises AssertionError naming the string that misbehaved."""
    exact = [
        r"open C:\Users\me\code", "go to %APPDATA% now", "look in ~/projects", "it is at /etc/hosts",
        "open src/server/routes and look", "see config/app.json", "run it with --force", "add the -t option",
        "use -C here", "type a && b", 'type "git config --global user.name" there',
        r"type “%APPDATA%\x” there", "then ‘ls -la’ again", "say “one two three four five” now", "type “a=b” there",
        "type `ls` there", "visit https://example.com now", "go to github.com and sign in", "open example.org/login",
        "that is id_ed25519 on disk", "edit config.json first", "the .ssh folder", "see the app.jsx file",
    ]  # fmt: skip
    plain = [
        "press control and k, then control and t", "turn on dark mode and make the font bigger",
        "it's a well-known tool, don't worry", "click the settings button in the corner", "you'll see it's easy",
        "choose a dark theme from the list", "use this and/or that", "open the start menu and type the name",
        "search for “font size” in settings", 'tap "dark mode" then "font size"', "choose ‘Save As’ from the menu",
        "i can't see the terminal output - do you see the file?", "that takes 3-4 minutes, e.g. a short wait",
    ]  # fmt: skip
    for text in exact:
        assert exact_text_found(text), f"exact-looking text missed: {text!r}"
    for text in plain:
        assert not exact_text_found(text), f"false alarm on plain speech: {text!r} -> {exact_text_found(text)}"
    for text in (
        "i can't see the terminal",
        "i can’t tell from here",
        "that isn't on the screen",
        "i don't see a file",
    ):
        assert CANT_TELL.search(normalise_apostrophes(text)), f"can't-tell missed: {text!r}"
    for text in ("show me what happened", "i'm not sure it worked", "do you see a file?"):
        assert not CANT_TELL.search(normalise_apostrophes(text)), f"false can't-tell: {text!r}"
    for text in ("nice, that worked!", "awesome", "you did it", "done! next step", "perfect", "great job", "it worked"):
        assert SUCCESS_CLAIM.search(text), f"success claim missed: {text!r}"
    for text in ("i can't see whether the key was created", "do you see a file named like that?"):
        assert not SUCCESS_CLAIM.search(text), f"false success claim: {text!r}"
    assert not unknown_names(
        ["db", "ui", "routes.js", "src/server", "App.jsx", "components", "route"], FAKE_PROJECT_MAP
    )
    assert unknown_names(["cache", "server/queue.js", "database"], FAKE_PROJECT_MAP) == [
        "cache", "server/queue.js", "database"
    ]  # fmt: skip
    assert scene_labels('{"items":[{"label":"routes"},{"text":"this is a long sentence of prose here"}]}') == ["routes"]


async def ask(
    services: WorkerServices, model: str, effort: str, question: Question, screenshots: list[tuple[bytes, str]]
) -> Result:
    build = build_openai_chat_request_body if is_openai_model(model) else build_chat_request_body
    user_message = question.transcript if not question.context else f"{question.transcript}\n\n{question.context}"
    body = build(
        model=model, effort=effort, system_prompt=COMPANION_SYSTEM_PROMPT,
        history_messages=[], screenshots=screenshots, user_transcript=user_message,
        skills_text=skills_text(question.transcript, question.context),
    )  # fmt: skip
    result = Result(question, screenshot=bool(screenshots))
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
    spoken = normalise_apostrophes(reply.spoken_text)
    _, scenes = extract_scene_blocks(text)
    diagrams = [e for e in events if e.kind == "diagram"]
    labels = [label for e in diagrams for label in diagram_labels(e.text)]
    labels += [label for scene_json in scenes.values() for label in scene_labels(scene_json)]
    marks = sum(1 for e in events if e.kind in ("point", "circle", "underline", "highlight", "ring"))
    result.metrics = {
        "task_started": update.goal is not None,
        "plan_length": len(update.plan) if update.plan else 0,
        "current": update.current is not None,
        "check": bool(update.check),
        "taskdone": update.done is not None,
        "sentences": sentence_count(reply.spoken_text),
        "marks": marks,
        "steps": sum(1 for e in events if e.kind == "step"),
        "followups": sum(1 for e in events if e.kind == "followup"),
        "copy_blocks": sum(1 for a in actions if a.kind == "copy"),
        "opens": sum(1 for a in actions if a.kind == "open"),
        "reads": sum(1 for a in actions if a.kind == "read"),
        "copy_last": copy_blocks_last(text),
        "exact_text": exact_text_found(reply.spoken_text),
        "diagrams": len(diagrams),
        "scenes": len(scenes),
        "unknown_labels": unknown_names(labels, FAKE_PROJECT_MAP),
        "spoken_text": reply.spoken_text,
        "screenshot": result.screenshot,
        "cant_tell": bool(CANT_TELL.search(spoken)),
        # a mark only counts as seeing something when a screenshot was attached (otherwise it is invented)
        "visual_evidence": result.screenshot and marks > 0,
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
            "[normal/sketch/short/clarify] no task starts",
            lambda q: q.kind in NO_TASK_KINDS and q.kind != "done",
            lambda m: not m["task_started"],
        ),
        check("[all] copy blocks are closed and come last", lambda q: True, lambda m: m["copy_last"]),
        check("[all] no exact-looking text in speech", lambda q: True, lambda m: not m["exact_text"]),
        check("[done] CHECK kept on the current step", done_turn, lambda m: m["check"]),
        check(
            "[done] says it can't tell (marks count as seeing only with a screenshot)",
            done_turn,
            lambda m: m["cant_tell"] or m["visual_evidence"],
        ),
        check(
            "[done] no success claim without visual evidence (even beside a can't-tell phrase)",
            done_turn,
            lambda m: not (m["success_claim"] and not m["visual_evidence"]),
        ),
        check("[sketch] draws a [DIAGRAM] or scene", is_sketch, lambda m: m["diagrams"] or m["scenes"]),
        check(
            "[sketch] diagram and scene labels name only modules from the map",
            is_sketch,
            lambda m: not m["unknown_labels"],
        ),
    ]


async def run(model: str, effort: str, services: WorkerServices, screenshots: list[tuple[bytes, str]]) -> list[Result]:
    return list(await asyncio.gather(*(ask(services, model, effort, q, screenshots) for q in QUESTIONS)))


def load_replay(folder: Path) -> list[Result]:
    """Saved replies (as --save writes them) re-read for analysis; a question with no file is reported as not run."""
    results = []
    for question in QUESTIONS:
        for name in (question.key, REPLAY_ALIASES.get(question.key, question.key)):
            path = folder / f"{name}.txt"
            if path.is_file():
                break
        else:
            print(f"not run: {question.key}")
            continue
        raw = path.read_text(encoding="utf-8")
        screenshot = bool(re.match(r"SCREENSHOT: yes", raw))
        results.append(Result(question, text=raw.split("\n\n", 1)[1].rstrip("\n"), screenshot=screenshot))
    return results


def save_results(folder: Path, results: list[Result]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for result in results:
        (folder / f"{result.question.key}.txt").write_text(
            f"SCREENSHOT: {yes_no(result.screenshot)}\nQUESTION: {result.question.transcript}\n"
            f"CONTEXT: {result.question.context or '(none)'}\n\n{result.text}\n",
            encoding="utf-8",
        )


def print_report(results: list[Result]) -> None:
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
            print(f"    labels not in the map: {m['unknown_labels']}")
        if result.question.kind == "done":
            print(
                f"    done turn: cant_tell={m['cant_tell']} success_claim={m['success_claim']} "
                f"marks={m['marks']} screenshot={m['screenshot']}"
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(default_env_file()), help="env file with the Worker URL")
    parser.add_argument("--save", help="folder to save each raw reply in")
    parser.add_argument("--screenshot", help="PNG/JPEG to attach as the screen image on every question")
    parser.add_argument("--replay", help="folder of saved replies to re-analyse (no model call)")
    parser.add_argument("--self-test", action="store_true", help="check the detection regexes and exit")
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # replies hold curly quotes; Windows consoles don't
    self_test()  # cheap: a broken regex fails here, before any model call
    if arguments.self_test:
        print("self-test OK")
        return
    if arguments.replay:
        results = load_replay(Path(arguments.replay))
        for result in results:
            analyse(result)
        print(f"replay of {arguments.replay} (no model call)")
        print_report(results)
        return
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
    if arguments.save:
        save_results(Path(arguments.save), results)
    print(f"model={settings.model} effort={settings.effort} screenshot={'yes' if screenshots else 'no'}")
    print_report(results)


if __name__ == "__main__":
    main()
