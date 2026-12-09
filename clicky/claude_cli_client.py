"""Answers through the local `claude` CLI (Claude Code), signed in with the user's Claude subscription.

Why the CLI and not the API: a subscription covers Claude Code but not API calls, and Anthropic doesn't allow other
apps to use the Claude Code login directly. So Clicky never touches the login: it runs the official `claude`
executable headless (`claude -p`, stream-json in and out) and reads the streamed text. Each question gets a fresh
process (history stays Clicky's own, see conversation.py); services.py keeps one started ahead of time, because the
CLI takes a few seconds to start.

Produces the same TextDelta / StreamFinished events as claude_client, so the controller doesn't care.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from clicky.claude_client import ChatStreamError, ChatStreamEvent, StreamFinished, TextDelta
from clicky.prompts import COMPANION_SYSTEM_PROMPT
from clicky.skills import skills_note

SYSTEM_PROMPT_FILE_NAME = "clicky_system_prompt.txt"
# stream-json lines carry whole messages (screenshots echoed back included), far past asyncio's 64 KB line default.
STREAM_LINE_LIMIT = 32 * 1024 * 1024
NOT_INSTALLED_MESSAGE = (
    "Claude Code isn't installed, so the subscription can't answer. Install it or switch to API key."
)


@dataclass
class CliProcess:
    """A started `claude -p` process waiting for its one question, and the settings it was started with."""

    process: Any  # asyncio.subprocess.Process (or a test fake with stdin/stdout/kill/wait)
    model: str
    effort: str

    def matches(self, model: str, effort: str) -> bool:
        return self.model == model and self.effort == effort and self.process.returncode is None

    async def close(self) -> None:
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
        with contextlib.suppress(Exception):
            await self.process.wait()


def find_claude_executable() -> str | None:
    """The native `claude.exe` (on PATH, else ~/.local/bin). An npm `claude.cmd` shim is not used: it runs through
    cmd.exe, which mangles the empty arguments, and killing it would leave the real CLI running."""
    on_path = shutil.which("claude.exe")
    if on_path:
        return on_path
    local_install = Path.home() / ".local" / "bin" / "claude.exe"
    return str(local_install) if local_install.is_file() else None


# Any of these would make `claude -p` bill an API key or cloud account instead of the subscription.
API_BILLING_VARIABLES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


def cli_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """The CLI's environment: ours without the variables that would switch it to paid API billing."""
    return {name: value for name, value in environment.items() if name.upper() not in API_BILLING_VARIABLES}


def build_cli_command(executable: str, *, model: str, effort: str, system_prompt_file: Path) -> list[str]:
    """Headless Claude Code with only Clicky's prompt: no tools, no MCP, no user/project settings, nothing saved."""
    return [
        executable,
        "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--include-partial-messages",
        "--verbose",  # stream-json output requires it in -p mode
        "--tools", "",
        "--strict-mcp-config",
        "--setting-sources", "",
        "--no-session-persistence",
        "--system-prompt-file", str(system_prompt_file),
        "--model", model,
        "--effort", effort,
    ]  # fmt: skip


def _history_text(history_messages: list[dict]) -> str:
    lines = ["Earlier conversation:"]
    for message in history_messages:
        speaker = "User" if message.get("role") == "user" else "You"
        content = message.get("content")
        if isinstance(content, list):
            content = " ".join(block.get("text", "") for block in content if isinstance(block, dict))
        lines.append(f"{speaker}: {content}")
    return "\n".join(lines)


def _skills_beyond_the_fixed_prompt(system: object) -> str:
    """What a request body's system text adds after the fixed prompt the CLI was started with ('' for nothing)."""
    if isinstance(system, str) and system.startswith(COMPANION_SYSTEM_PROMPT):
        return system[len(COMPANION_SYSTEM_PROMPT) :].strip()
    return ""


def build_cli_input(request_body: dict) -> bytes:
    """One stream-json user message: earlier turns as labelled text, then this turn's screenshots and question.

    The CLI takes one new turn per process, so the history Clicky keeps (plain text) goes in as text."""
    *history, current_turn = request_body["messages"]
    content: list[dict] = []
    if history:
        content.append({"type": "text", "text": _history_text(history)})
    content.extend(current_turn["content"])
    extra = _skills_beyond_the_fixed_prompt(request_body.get("system"))
    if extra:  # the CLI's prompt was fixed when it started, so this question's extra sections ride along in the turn
        content.append({"type": "text", "text": skills_note(extra)})
    message = {"type": "user", "message": {"role": "user", "content": content}}
    return (json.dumps(message) + "\n").encode("utf-8")


def friendly_cli_error(text: str) -> str:
    """A message Clicky can say out loud for a failed CLI answer."""
    lowered = text.lower()
    if "authenticate" in lowered or "login" in lowered or "log in" in lowered:
        return "Claude sign-in expired: run claude auth login in a terminal."
    if "limit" in lowered:
        return "Your Claude subscription limit is reached for now."
    return "Claude Code failed: " + text.strip()[:200]


@dataclass(frozen=True)
class StopReason:
    """Why the model stopped (from message_delta); carried into the StreamFinished at message_stop."""

    value: str


def parse_cli_event(line: bytes) -> ChatStreamEvent | StopReason | ChatStreamError | None:
    """One stream-json output line → a text chunk, the finish, an error, or None for everything else."""
    try:
        payload = json.loads(line)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    kind = payload.get("type")
    if kind == "stream_event":
        event = payload.get("event") or {}
        delta = event.get("delta") or {}
        if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
            return TextDelta(delta["text"])
        if event.get("type") == "message_delta" and delta.get("stop_reason"):
            return StopReason(delta["stop_reason"])
        if event.get("type") == "message_stop":
            # The answer is complete here; the CLI's final result line comes ~2 s later, after its own summary.
            return StreamFinished(None)
        return None
    if kind == "result":
        if payload.get("is_error") or payload.get("subtype") != "success":
            details = payload.get("result") or " ".join(map(str, payload.get("errors") or [])) or "no details"
            return ChatStreamError(friendly_cli_error(str(details)))
        return StreamFinished(payload.get("stop_reason") or "end_turn")
    return None


async def start_cli_process(executable: str, model: str, effort: str, workdir: Path, system_prompt: str) -> CliProcess:
    """Start `claude -p` in an empty folder (so no project CLAUDE.md loads); it waits on stdin for the question."""
    workdir.mkdir(parents=True, exist_ok=True)
    prompt_file = workdir / SYSTEM_PROMPT_FILE_NAME
    prompt_file.write_text(system_prompt, encoding="utf-8")
    creation_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    process = await asyncio.create_subprocess_exec(
        *build_cli_command(executable, model=model, effort=effort, system_prompt_file=prompt_file),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=str(workdir),
        limit=STREAM_LINE_LIMIT,
        creationflags=creation_flags,
        env=cli_environment(os.environ),
    )
    return CliProcess(process, model, effort)


async def stream_cli_chat(cli_process: CliProcess, request_body: dict) -> AsyncIterator[ChatStreamEvent]:
    """Send the question and yield TextDelta chunks, ending with exactly one StreamFinished. The process is always
    ended afterwards (also when cancelled, e.g. by Esc)."""
    process = cli_process.process
    stop_reason: str | None = None
    try:
        try:
            process.stdin.write(build_cli_input(request_body))
            await process.stdin.drain()
            process.stdin.close()
        except (BrokenPipeError, ConnectionResetError) as pipe_error:
            raise ChatStreamError("Claude Code stopped before it got the question.") from pipe_error
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            event = parse_cli_event(line)
            if isinstance(event, ChatStreamError):
                raise event
            if isinstance(event, StopReason):
                stop_reason = event.value
            elif isinstance(event, StreamFinished):
                yield StreamFinished(event.stop_reason or stop_reason or "end_turn")
                return
            elif event is not None:
                yield event
        raise ChatStreamError("Claude Code ended before the reply was finished.")
    finally:
        await cli_process.close()
