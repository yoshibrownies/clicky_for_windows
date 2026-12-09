"""Dev tool: ask the live model five questions (no screenshot) and report how much it draws and how fast it speaks.

    python scripts/check_drawing.py --save some\\folder [--env path\\to\\env-file]

Uses the app's own request builders, system prompt and WorkerServices.stream_reply. Prints visuals per sentence,
steps with / without a sketch that resolves, motions, cards, spoken characters, seconds to the spoken part being
complete (first "<scene" or stream end, as the controller does) and to the whole reply, and the local Kokoro synthesis
time of the spoken text (skipped if the Kokoro model isn't installed). Never prints the Worker URL.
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

from clicky.claude_client import StreamFinished, TextDelta, build_chat_request_body
from clicky.config import is_openai_model, load_settings
from clicky.dns_fallback import install_dns_fallback
from clicky.icons import icon_subpaths
from clicky.kokoro_voice import KokoroSpeech, default_model_dir
from clicky.openai_client import build_openai_chat_request_body
from clicky.paths import parse_path_data
from clicky.prompts import COMPANION_SYSTEM_PROMPT
from clicky.services import WorkerServices
from clicky.skills import skills_text
from clicky.visuals import parse_visual_reply

PROJECT_ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = (
    "how do I make a cup of pour-over coffee, step by step?",
    "explain what python's str.join does, like ', '.join(names)",
    "how does a web app's code talk to a database?",
    "explain compound interest, then show me a worked example with real numbers",
    "how does a for loop add up a list?",
)
VISUAL_KINDS = {
    "note", "step", "motion", "animate", "diagram", "formula", "ring", "link", "underline", "circle", "highlight",
}  # fmt: skip


@dataclass
class Result:
    question: str
    text: str = ""
    spoken_part_seconds: float = 0.0
    reply_seconds: float = 0.0
    kokoro_seconds: float | None = None
    error: str = ""
    metrics: dict = field(default_factory=dict)


async def ask(services: WorkerServices, model: str, effort: str, question: str) -> Result:
    build = build_openai_chat_request_body if is_openai_model(model) else build_chat_request_body
    body = build(
        model=model, effort=effort, system_prompt=COMPANION_SYSTEM_PROMPT,
        history_messages=[], screenshots=[], user_transcript=question, skills_text=skills_text(question, None),
    )  # fmt: skip
    result = Result(question)
    started = time.monotonic()
    spoken_done = False
    try:
        async for event in services.stream_reply(body):
            if isinstance(event, TextDelta):
                result.text += event.text
                if not spoken_done and "<scene" in result.text.lower():
                    spoken_done = True
                    result.spoken_part_seconds = time.monotonic() - started
            elif isinstance(event, StreamFinished):
                pass
    except Exception as error:  # a dev tool: report and carry on with the other questions
        result.error = describe_error(error)
    result.reply_seconds = time.monotonic() - started
    if not spoken_done:
        result.spoken_part_seconds = result.reply_seconds
    return result


def sketch_resolves(sketch: str) -> bool:
    if sketch.startswith("path:"):
        return parse_path_data(sketch[len("path:") :].strip()) is not None
    return bool(sketch) and icon_subpaths(sketch) is not None


def analyse(result: Result) -> None:
    reply = parse_visual_reply(result.text)
    sentences = [s for s in re.split(r"(?<=[.?!])(?:\s+|$)", reply.spoken_text.strip()) if s.strip()]
    events = reply.events
    steps = [e for e in events if e.kind == "step"]
    sketched = sum(1 for e in steps if sketch_resolves(e.text.split("|")[2]))
    visuals = sum(1 for e in events if e.kind in VISUAL_KINDS)
    result.metrics = {
        "sentences": len(sentences),
        "visuals": visuals,
        "visuals_per_sentence": visuals / max(1, len(sentences)),
        "steps_sketched": sketched,
        "steps_unsketched": len(steps) - sketched,
        "motions": sum(1 for e in events if e.kind == "motion"),
        "animations": sum(1 for e in events if e.kind == "animate"),
        "cards": 1 + sum(1 for e in events if e.kind == "card"),
        "spoken_chars": len(reply.spoken_text),
        "spoken_text": reply.spoken_text,
    }


def time_kokoro(results: list[Result]) -> bool:
    kokoro = KokoroSpeech(default_model_dir(), load_settings(os.environ).kokoro_voice)
    try:
        kokoro.load()
    except Exception as error:
        print(f"Kokoro not available, skipping synthesis timing: {describe_error(error)}")
        return False
    for result in results:
        spoken = result.metrics.get("spoken_text", "")
        if spoken.strip():
            started = time.monotonic()
            kokoro.synthesize(spoken)
            result.kokoro_seconds = time.monotonic() - started
    return True


async def run(model: str, effort: str, services: WorkerServices) -> list[Result]:
    return list(await asyncio.gather(*(ask(services, model, effort, q) for q in QUESTIONS)))


SECRET_HOSTS: set[str] = set()  # the Worker's own hostname, filled in by main() once the settings are loaded
URL_PATTERN = re.compile(r"(?:https?|wss?)://\S+", re.IGNORECASE)
WORKERS_DEV_HOST_PATTERN = re.compile(r"[\w.-]*\.workers\.dev(?::\d+)?", re.IGNORECASE)


def mask_host(host: str) -> str:
    return f"{host.split('.', 1)[0][:4]}...(hidden)"


def describe_error(error: Exception) -> str:
    """Exception type plus its message with the Worker's URL / host masked, wherever and however it appears
    (full http/https/ws/wss URL, bare host, host:port, any *.workers.dev host)."""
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=str(default_env_file()), help="env file with the Worker URL")
    parser.add_argument("--save", help="folder to save each raw reply in")
    arguments = parser.parse_args()
    load_dotenv(arguments.env)
    settings = load_settings(os.environ)
    worker_host = urlparse(settings.worker_base_url).hostname or ""
    if worker_host not in ("localhost", "127.0.0.1", "::1"):
        SECRET_HOSTS.add(worker_host)
    install_dns_fallback([worker_host])  # as the app does at startup
    services = WorkerServices(settings)
    results = asyncio.run(run(settings.model, settings.effort, services))
    for result in results:
        analyse(result)
    have_kokoro = time_kokoro(results)
    print(f"model={settings.model} effort={settings.effort}")
    print("vis/sent  steps(sk/no)  motions  anims  cards  chars  spoken_s  reply_s  kokoro_s  spoken+kokoro_s")
    for number, result in enumerate(results, 1):
        m = result.metrics
        kokoro = f"{result.kokoro_seconds:.1f}" if result.kokoro_seconds is not None else "-"
        total = (
            f"{result.spoken_part_seconds + result.kokoro_seconds:.1f}" if result.kokoro_seconds is not None else "-"
        )
        print(
            f"Q{number}: {m['visuals_per_sentence']:.2f} ({m['visuals']}/{m['sentences']})  "
            f"{m['steps_sketched']}/{m['steps_unsketched']}  {m['motions']}  {m['animations']}  {m['cards']}  "
            f"{m['spoken_chars']}  {result.spoken_part_seconds:.1f}  {result.reply_seconds:.1f}  {kokoro}  {total}"
            + (f"  ERROR {result.error}" if result.error else "")
        )
    if arguments.save:
        folder = Path(arguments.save)
        folder.mkdir(parents=True, exist_ok=True)
        for number, result in enumerate(results, 1):
            (folder / f"q{number}.txt").write_text(f"QUESTION: {result.question}\n\n{result.text}\n", encoding="utf-8")
    answered = [r for r in results if not r.error]  # errored questions don't count towards the numbers below
    if not answered:
        print("every question failed")
        return
    average = sum(r.metrics["visuals_per_sentence"] for r in answered) / len(answered)
    print(f"average visuals/sentence: {average:.2f} over {len(answered)} answered")
    if have_kokoro:
        worst = max(r.spoken_part_seconds + (r.kokoro_seconds or 0) for r in answered)
        verdict = "REQUIRED" if worst >= 12 else "not needed"
        print(f"worst spoken-part + Kokoro: {worst:.1f}s -> sentence-by-sentence speech {verdict} (threshold 12s)")


if __name__ == "__main__":
    main()
