"""Network services behind the Cloudflare Worker. All methods run on the AsyncRunner's loop."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx

from clicky.claude_cli_client import (
    NOT_INSTALLED_MESSAGE,
    CliProcess,
    find_claude_executable,
    start_cli_process,
    stream_cli_chat,
)
from clicky.claude_client import ChatStreamError, ChatStreamEvent, stream_chat, with_prompt_caching
from clicky.config import Settings, is_openai_model
from clicky.kokoro_voice import KokoroSpeech
from clicky.openai_client import stream_openai_chat
from clicky.prompts import COMPANION_SYSTEM_PROMPT
from clicky.transcription import (
    ASSEMBLYAI_WEBSOCKET_BASE_URL,
    AssemblyAIStreamingSession,
    build_websocket_url,
    fetch_temporary_token,
)
from clicky.tts import TTSError, fetch_speech_audio

logger = logging.getLogger(__name__)

VOICE_WARM_UP_TEXT = "Hi."  # spoken (and thrown away) once at startup to warm the local voice up

# Words AssemblyAI should expect, improving recognition of names it would otherwise mishear.
TRANSCRIPTION_KEYTERMS = ("Clicky", "Claude", "VS Code", "GitHub", "Python", "Windows")


def default_cli_workdir() -> Path:
    """An empty folder for the `claude` CLI to run in, so no project CLAUDE.md is picked up."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "Clicky" / "cli"


def _close_when_started(start_task: asyncio.Future) -> None:
    """Done-callback for a spare whose question was cancelled mid-start: end the process once it exists."""
    if not start_task.cancelled() and start_task.exception() is None:
        asyncio.ensure_future(start_task.result().close())


class WorkerServices:
    def __init__(
        self,
        settings: Settings,
        assemblyai_websocket_base_url: str = ASSEMBLYAI_WEBSOCKET_BASE_URL,
        kokoro_speech: KokoroSpeech | None = None,
        start_cli_process: Callable[[str, str, str, Path, str], Awaitable[CliProcess]] = start_cli_process,
        find_claude: Callable[[], str | None] = find_claude_executable,
        cli_workdir: Path | None = None,
    ) -> None:
        self._settings = settings
        self.backend = settings.backend
        self._start_cli_process = start_cli_process
        self._find_claude = find_claude
        self._cli_workdir = cli_workdir or default_cli_workdir()
        # (starting task, model, effort) of the process waiting for the next question.
        self._spare: tuple[asyncio.Future[CliProcess], str, str] | None = None
        self._cli_lock: asyncio.Lock | None = None
        self._background_tasks: set[asyncio.Future] = set()
        self._closing = False
        self._kokoro_speech = kokoro_speech
        # Overridable so the end-to-end test can point at a local fake AssemblyAI.
        self._assemblyai_websocket_base_url = assemblyai_websocket_base_url
        self._client: httpx.AsyncClient | None = None

    def _http_client(self) -> httpx.AsyncClient:
        # Created lazily so it binds to the loop thread that uses it.
        if self._client is None:
            self._client = httpx.AsyncClient(headers={"user-agent": "clicky-windows/0.1"})
        return self._client

    async def start_transcription(self, on_transcript_update: Callable[[str], None]) -> AssemblyAIStreamingSession:
        token = await fetch_temporary_token(self._http_client(), self._settings.transcribe_token_url)
        session = AssemblyAIStreamingSession(
            websocket_url=build_websocket_url(token, TRANSCRIPTION_KEYTERMS, self._assemblyai_websocket_base_url),
            on_transcript_update=on_transcript_update,
        )
        await session.open()
        return session

    # ----- subscription backend: the local `claude` CLI, one spare process started ahead of time -----

    def _lock(self) -> asyncio.Lock:
        # Created lazily so it binds to the loop that uses it. Every change to the spare goes through it, so two
        # callers (tray change + "ready for the next question") can't both start a process.
        if self._cli_lock is None:
            self._cli_lock = asyncio.Lock()
        return self._cli_lock

    async def set_backend(self, backend: str) -> None:
        self.backend = backend
        if backend != "subscription":
            async with self._lock():
                await self._discard_spare()

    async def prepare_cli(self, model: str, effort: str) -> None:
        """Have a `claude -p` process started and waiting for the next question (subscription backend only), so the
        CLI's few seconds of startup happen before the question. A spare with other settings is replaced."""
        async with self._lock():
            await self._prepare_cli_locked(model, effort)

    async def _prepare_cli_locked(self, model: str, effort: str) -> None:
        if self.backend != "subscription" or self._closing:
            await self._discard_spare()
            return
        if self._spare is not None:
            spare_task, spare_model, spare_effort = self._spare
            still_usable = not spare_task.done() or (
                not spare_task.cancelled()
                and spare_task.exception() is None
                and spare_task.result().matches(model, effort)
            )
            if spare_model == model and spare_effort == effort and still_usable:
                return
            await self._discard_spare()
        executable = self._find_claude()
        if executable is None:
            return
        self._spare = (asyncio.ensure_future(self._start_cli(executable, model, effort)), model, effort)

    def _start_cli(self, executable: str, model: str, effort: str) -> Awaitable[CliProcess]:
        return self._start_cli_process(executable, model, effort, self._cli_workdir, COMPANION_SYSTEM_PROMPT)

    async def _discard_spare(self) -> None:
        if self._spare is None:
            return
        spare_task = self._spare[0]
        self._spare = None
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await (await spare_task).close()

    async def _take_cli(self, executable: str, model: str, effort: str) -> CliProcess:
        async with self._lock():
            return await self._take_cli_locked(executable, model, effort)

    async def _take_cli_locked(self, executable: str, model: str, effort: str) -> CliProcess:
        if self._spare is not None and self._spare[1:] == (model, effort):
            spare_task = self._spare[0]
            self._spare = None
            try:
                # Shielded: Esc cancelling this question must not cancel a start that already spawned a process.
                cli_process = await asyncio.shield(spare_task)
            except asyncio.CancelledError:
                spare_task.add_done_callback(_close_when_started)
                raise
            except Exception:
                logger.warning("Spare Claude Code process failed to start; starting another", exc_info=True)
            else:
                if cli_process.matches(model, effort):
                    return cli_process
                await cli_process.close()
        await self._discard_spare()
        return await self._start_cli(executable, model, effort)

    async def _stream_subscription_reply(self, request_body: dict) -> AsyncIterator[ChatStreamEvent]:
        executable = self._find_claude()
        if executable is None:
            raise ChatStreamError(NOT_INSTALLED_MESSAGE)
        model = str(request_body.get("model", ""))
        effort = str((request_body.get("output_config") or {}).get("effort", "medium"))
        try:
            cli_process = await self._take_cli(executable, model, effort)
        except OSError as start_error:
            raise ChatStreamError(f"Couldn't start Claude Code: {start_error}") from start_error
        try:
            async for stream_event in stream_cli_chat(cli_process, request_body):
                yield stream_event
        finally:
            # Ready for the next question while this answer is spoken (kept referenced, cancelled by aclose).
            if not self._closing:
                prepare_task = asyncio.ensure_future(self.prepare_cli(model, effort))
                self._background_tasks.add(prepare_task)
                prepare_task.add_done_callback(self._background_tasks.discard)

    def stream_reply(self, request_body: dict) -> AsyncIterator[ChatStreamEvent]:
        if self.backend == "subscription":
            return self._stream_subscription_reply(request_body)
        if is_openai_model(str(request_body.get("model", ""))):
            return stream_openai_chat(self._http_client(), self._settings.chat_openai_url, request_body)
        return stream_chat(self._http_client(), self._settings.chat_url, with_prompt_caching(request_body))

    def _uses_kokoro(self) -> bool:
        return self._settings.voice_engine == "kokoro"

    @property
    def speaks_in_sentences(self) -> bool:
        """Whether the controller should ask for the voice one sentence at a time: yes for Kokoro (its time grows with
        the text, so the first sentence plays while the rest is made); no for ElevenLabs (one quick round trip)."""
        return self._uses_kokoro()

    async def fetch_speech(self, text: str) -> bytes:
        """The spoken answer as audio bytes: a Kokoro WAV (made in a worker thread) or an ElevenLabs MP3."""
        if not self._uses_kokoro():
            return await fetch_speech_audio(self._http_client(), self._settings.tts_url, text)
        if self._kokoro_speech is None:
            raise TTSError("Kokoro voice isn't set up")
        return await asyncio.to_thread(self._kokoro_speech.synthesize, text)

    async def warm_up_voice(self) -> None:
        """Load the Kokoro model in the background at startup and speak one throwaway word, so the first answer isn't
        slower (the first sentence otherwise also pays for starting the phonemizer and the model: ~1 s, enough to miss
        the 14 s decision and hand the answer to the Windows voice)."""
        if not self._uses_kokoro() or self._kokoro_speech is None:
            return
        try:
            await asyncio.to_thread(self._kokoro_speech.load)
        except TTSError as load_error:
            logger.warning("Kokoro voice unavailable, Windows voice will speak instead: %s", load_error)
            return
        try:
            await asyncio.to_thread(self._kokoro_speech.synthesize, VOICE_WARM_UP_TEXT)
        except TTSError as warm_up_error:
            logger.warning("Kokoro voice warm-up failed: %s", warm_up_error)

    async def aclose(self) -> None:
        self._closing = True
        for background_task in list(self._background_tasks):
            background_task.cancel()
        await asyncio.gather(*self._background_tasks, return_exceptions=True)
        async with self._lock():
            await self._discard_spare()
        if self._client is not None:
            await self._client.aclose()
            self._client = None
