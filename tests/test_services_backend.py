import asyncio
import dataclasses

import pytest

from clicky.claude_cli_client import CliProcess
from clicky.claude_client import ChatStreamError, StreamFinished, TextDelta, build_chat_request_body
from clicky.config import load_settings
from clicky.services import WorkerServices
from tests.test_claude_cli_client import FakeProcess, _result, _text_event


def _body(model="claude-sonnet-5-5", effort="low"):
    return build_chat_request_body(
        model=model,
        effort=effort,
        system_prompt="be clicky",
        history_messages=[],
        screenshots=[],
        user_transcript="hi",
    )


class Starter:
    def __init__(self):
        self.started: list[tuple[str, str]] = []
        self.processes: list[FakeProcess] = []

    async def __call__(self, executable, model, effort, workdir, system_prompt):
        self.started.append((model, effort))
        fake = FakeProcess([_text_event("hello"), _result()])
        self.processes.append(fake)
        return CliProcess(fake, model, effort)


def _services(tmp_path, starter, backend="subscription", find=lambda: "claude.exe"):
    settings = dataclasses.replace(load_settings({"CLICKY_WORKER_URL": "http://localhost:8787"}), backend=backend)
    return WorkerServices(settings, start_cli_process=starter, find_claude=find, cli_workdir=tmp_path)


async def _collect(services, body):
    return [event async for event in services.stream_reply(body)]


def test_api_backend_does_not_touch_the_cli(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter, backend="api")
    asyncio.run(services.prepare_cli("claude-sonnet-5-5", "low"))
    assert starter.started == []
    assert services.backend == "api"


def test_subscription_uses_spare_and_prepares_next(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter)

    async def scenario():
        await services.prepare_cli("claude-sonnet-5-5", "low")
        events = await _collect(services, _body())
        await asyncio.sleep(0.01)  # let the next spare start
        return events

    events = asyncio.run(scenario())
    assert events == [TextDelta("hello"), StreamFinished("end_turn")]
    assert starter.started == [("claude-sonnet-5-5", "low"), ("claude-sonnet-5-5", "low")]
    assert starter.processes[0].returncode is not None  # the used process is ended, not left running
    assert starter.processes[1].returncode is None  # the new spare waits


def test_mismatched_spare_is_replaced(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter)

    async def scenario():
        await services.prepare_cli("claude-sonnet-5-5", "low")
        await services.prepare_cli("claude-opus-5-5", "high")
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert starter.started == [("claude-sonnet-5-5", "low"), ("claude-opus-5-5", "high")]
    assert starter.processes[0].killed


def test_question_with_other_settings_than_spare_starts_fresh(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter)

    async def scenario():
        await services.prepare_cli("claude-sonnet-5-5", "low")
        return await _collect(services, _body(model="claude-haiku-5-5"))

    events = asyncio.run(scenario())
    assert events[-1] == StreamFinished("end_turn")
    assert starter.started[:2] == [("claude-sonnet-5-5", "low"), ("claude-haiku-5-5", "low")]
    assert starter.processes[0].killed


def test_missing_cli_raises_clear_error(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter, find=lambda: None)
    with pytest.raises(ChatStreamError, match="isn't installed"):
        asyncio.run(_collect(services, _body()))
    assert starter.started == []


def test_set_backend_api_kills_spare(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter)

    async def scenario():
        await services.prepare_cli("claude-sonnet-5-5", "low")
        await services.set_backend("api")

    asyncio.run(scenario())
    assert services.backend == "api"
    assert starter.processes[0].killed


def test_aclose_kills_spare(tmp_path):
    starter = Starter()
    services = _services(tmp_path, starter)

    async def scenario():
        await services.prepare_cli("claude-sonnet-5-5", "low")
        await services.aclose()

    asyncio.run(scenario())
    assert starter.processes[0].killed
