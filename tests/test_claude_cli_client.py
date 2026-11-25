import asyncio
import json
from pathlib import Path

import pytest

from clicky import claude_cli_client
from clicky.claude_cli_client import (
    CliProcess,
    build_cli_command,
    build_cli_input,
    find_claude_executable,
    friendly_cli_error,
    parse_cli_event,
    stream_cli_chat,
)
from clicky.claude_client import ChatStreamError, StreamFinished, TextDelta, build_chat_request_body


def _body(history=()):
    return build_chat_request_body(
        model="claude-sonnet-5-5",
        effort="low",
        system_prompt="be clicky",
        history_messages=list(history),
        screenshots=[(b"jpegbytes", "screen 1 of 1")],
        user_transcript="what is this?",
    )


def _line(payload: dict) -> bytes:
    return (json.dumps(payload) + "\n").encode()


def _text_event(text: str) -> bytes:
    return _line(
        {
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
        }
    )


def _result(**fields) -> bytes:
    return _line({"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn", **fields})


def test_command_has_no_tools_and_no_persistence():
    command = build_cli_command("claude.exe", model="claude-haiku-5-5", effort="low", system_prompt_file=Path("p.txt"))
    assert command[0] == "claude.exe"
    assert command[command.index("--tools") + 1] == ""
    assert command[command.index("--setting-sources") + 1] == ""
    assert "--no-session-persistence" in command
    assert "--strict-mcp-config" in command
    assert command[command.index("--model") + 1] == "claude-haiku-5-5"
    assert command[command.index("--effort") + 1] == "low"
    assert command[command.index("--system-prompt-file") + 1] == "p.txt"
    assert command[command.index("--input-format") + 1] == "stream-json"


def test_input_flattens_history_and_keeps_images():
    body = _body([{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
    message = json.loads(build_cli_input(body))
    assert message["type"] == "user"
    content = message["message"]["content"]
    assert content[0]["type"] == "text"
    assert "User: hi" in content[0]["text"] and "You: hello" in content[0]["text"]
    assert content[1:] == body["messages"][-1]["content"]


def test_input_without_history_has_no_earlier_block():
    body = _body()
    content = json.loads(build_cli_input(body))["message"]["content"]
    assert content == body["messages"][-1]["content"]


def test_parse_text_delta():
    assert parse_cli_event(_text_event("hey")) == TextDelta("hey")


def test_parse_result_success():
    assert parse_cli_event(_result()) == StreamFinished("end_turn")


def test_parse_login_error_message():
    event = parse_cli_event(_result(is_error=True, result="Failed to authenticate: this login reached its time limit"))
    assert isinstance(event, ChatStreamError)
    assert "claude auth login" in str(event)


def test_parse_limit_error_message():
    event = parse_cli_event(_result(is_error=True, result="Claude usage limit reached. Resets 5pm"))
    assert isinstance(event, ChatStreamError)
    assert "limit" in str(event)


def test_parse_ignores_junk():
    assert parse_cli_event(b"not json\n") is None
    assert parse_cli_event(_line({"type": "system", "subtype": "init"})) is None
    assert parse_cli_event(b"\n") is None


def test_friendly_error_falls_back_to_text():
    assert friendly_cli_error("boom") == "Claude Code failed: boom"


class FakeStdin:
    def __init__(self):
        self.written = b""
        self.closed = False

    def write(self, data):
        self.written += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True


class FakeStdout:
    def __init__(self, lines, hang=False):
        self._lines = list(lines)
        self._hang = hang

    async def readline(self):
        if self._lines:
            return self._lines.pop(0)
        if self._hang:
            await asyncio.sleep(3600)
        return b""


class FakeProcess:
    def __init__(self, lines, hang=False):
        self.stdin = FakeStdin()
        self.stdout = FakeStdout(lines, hang)
        self.returncode = None
        self.killed = False

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def wait(self):
        return self.returncode


def test_stream_finishes_at_message_stop_without_waiting_for_result():
    # The CLI writes a summary for ~2 s after the message ends; the answer is done at message_stop.
    message_delta = _line(
        {"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}}}
    )
    message_stop = _line({"type": "stream_event", "event": {"type": "message_stop"}})
    fake = FakeProcess([_text_event("a"), message_delta, message_stop], hang=True)
    events = asyncio.run(asyncio.wait_for(_collect(CliProcess(fake, "m", "low"), _body()), 2))
    assert events == [TextDelta("a"), StreamFinished("max_tokens")]
    assert fake.killed


async def _collect(process, body):
    return [event async for event in stream_cli_chat(process, body)]


def test_stream_yields_text_then_one_finished():
    fake = FakeProcess([_line({"type": "system", "subtype": "init"}), _text_event("a"), _text_event("b"), _result()])
    events = asyncio.run(_collect(CliProcess(fake, "claude-sonnet-5-5", "low"), _body()))
    assert events == [TextDelta("a"), TextDelta("b"), StreamFinished("end_turn")]
    assert fake.stdin.closed
    assert json.loads(fake.stdin.written)["type"] == "user"


def test_stream_without_result_raises():
    fake = FakeProcess([_text_event("a")])
    with pytest.raises(ChatStreamError):
        asyncio.run(_collect(CliProcess(fake, "m", "low"), _body()))


def test_stream_error_result_raises_friendly_message():
    fake = FakeProcess([_result(is_error=True, result="Failed to authenticate")])
    with pytest.raises(ChatStreamError, match="claude auth login"):
        asyncio.run(_collect(CliProcess(fake, "m", "low"), _body()))


def test_stream_kills_process_on_cancel():
    fake = FakeProcess([_text_event("a")], hang=True)

    async def run_and_cancel():
        task = asyncio.create_task(_collect(CliProcess(fake, "m", "low"), _body()))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_and_cancel())
    assert fake.killed


def test_find_executable_returns_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_cli_client.shutil, "which", lambda name: None)
    monkeypatch.setattr(claude_cli_client.Path, "home", lambda: tmp_path)
    assert find_claude_executable() is None


def test_find_executable_ignores_npm_cmd_shim(monkeypatch, tmp_path):
    monkeypatch.setattr(
        claude_cli_client.shutil, "which", lambda name: None if name == "claude.exe" else "C:/npm/claude.cmd"
    )
    monkeypatch.setattr(claude_cli_client.Path, "home", lambda: tmp_path)
    assert find_claude_executable() is None


def test_cli_environment_drops_api_billing_variables():
    environment = claude_cli_client.cli_environment(
        {"PATH": "x", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_BASE_URL": "u"}
    )
    assert environment == {"PATH": "x"}


def test_find_executable_uses_local_bin(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_cli_client.shutil, "which", lambda name: None)
    monkeypatch.setattr(claude_cli_client.Path, "home", lambda: tmp_path)
    executable = tmp_path / ".local" / "bin" / "claude.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")
    assert find_claude_executable() == str(executable)
