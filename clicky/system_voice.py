"""Windows' built-in voice as a fallback when ElevenLabs can't speak (GUI thread).

`SystemVoice` wraps Qt's QTextToSpeech (bundled with PySide6; engines "winrt"/"sapi", "mock" in tests) and reports
word-by-word progress like `SpeechPlayer`. `VoiceOutput` owns both and re-emits their signals, so the controller and
the visual director keep a single player.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtTextToSpeech import QTextToSpeech

from clicky.playback import SpeechPlayer

logger = logging.getLogger(__name__)

# winrt starts speaking in about 0.3 s; if nothing has started by then, the engine is stuck and the answer goes to text.
START_TIMEOUT_MS = 4000


class SystemVoice(QObject):
    """speak(text) / stop(). Emits `finished` once per speak, whether it ended, failed or was stopped."""

    started = Signal()
    progress = Signal(float)
    finished = Signal()
    failed = Signal(str)

    def __init__(
        self, engine: str = "winrt", parent: QObject | None = None, start_timeout_ms: int = START_TIMEOUT_MS
    ) -> None:
        super().__init__(parent)
        self._start_timer = QTimer(self)
        self._start_timer.setSingleShot(True)
        self._start_timer.setInterval(start_timeout_ms)
        self._start_timer.timeout.connect(self._on_start_timeout)
        available = QTextToSpeech.availableEngines()
        chosen = engine if engine in available else (available[0] if available else "")
        self._speech = QTextToSpeech(chosen, self) if chosen else None
        self._text = ""
        self._is_playing = False
        if self._speech is not None:
            self._speech.stateChanged.connect(self._on_state_changed)
            self._speech.sayingWord.connect(self._on_saying_word)

    @property
    def available(self) -> bool:
        return self._speech is not None

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    def speak(self, text: str) -> None:
        self.stop()
        if self._speech is None or not text.strip():
            self.failed.emit("no windows voice is available")
            return
        if self._speech.state() == QTextToSpeech.State.Error:
            # Already in Error: a failing say() changes nothing, so no state signal would ever report it.
            self._is_playing = True
            self._fail(self._speech.errorString() or "windows voice is in an error state")
            return
        self._text = text
        self._is_playing = True
        self._start_timer.start()
        self._speech.say(text)

    def stop(self) -> None:
        if not self._is_playing:
            return
        self._is_playing = False  # before stop(): the Ready state it reports must not finish a second time
        self._start_timer.stop()
        if self._speech is not None:
            self._speech.stop()
        self.finished.emit()

    def _on_saying_word(self, word: str, utterance_id: int, start: int, length: int) -> None:
        if self._is_playing and self._text:
            self.progress.emit(max(0.0, min(1.0, (start + length) / len(self._text))))

    def _on_state_changed(self, state: QTextToSpeech.State) -> None:
        if not self._is_playing:
            return
        if state == QTextToSpeech.State.Speaking:
            self._start_timer.stop()
            self.started.emit()
        elif state == QTextToSpeech.State.Ready:
            self._start_timer.stop()
            self._is_playing = False
            self.progress.emit(1.0)
            self.finished.emit()
        elif state == QTextToSpeech.State.Error:
            self._fail(self._speech.errorString() if self._speech is not None else "windows voice failed")

    def _on_start_timeout(self) -> None:
        if self._is_playing:
            # Fail first: winrt reports Ready synchronously on stop(), which must not count as a finished answer.
            self._fail("windows voice didn't start")
            if self._speech is not None:
                self._speech.stop()

    def _fail(self, message: str) -> None:
        """Report a failure (the answer is then shown as text), then finish once."""
        if not self._is_playing:
            return
        logger.warning("Windows voice failed: %s", message)
        self._is_playing = False
        self._start_timer.stop()
        self.failed.emit(message)
        self.finished.emit()


@dataclass
class _ClipSession:
    """One answer spoken as several clips (sentence by sentence). Touched only on the GUI thread."""

    clip_text_lengths: list[int]
    index: int = 0  # the clip playing now, or waited for
    spoken_length: int = 0  # text length of the clips already finished
    queued: deque = field(default_factory=deque)  # bytes (a clip) or str (the rest, for the Windows voice)
    current: str | None = None  # "audio" | "text" | "starting" | None (waiting for the next clip)
    has_rest_text: bool = False
    started: bool = False
    last_progress: float = 0.0

    @property
    def total_length(self) -> int:
        return max(1, sum(self.clip_text_lengths))


class VoiceOutput(QObject):
    """One player for the controller: Kokoro WAVs / ElevenLabs MP3s through `play` (or `play_clips` + `append_clip`
    for an answer made sentence by sentence), the Windows voice through `speak_text`.

    Clips of one answer report one `started`, one `finished` and one `progress` 0..1 over the whole answer: each clip
    counts for its share of the answer's text (the voice director and `heard_part` read progress as a fraction of the
    text), and within a clip by its playback position. Progress never goes back and reaches 1.0 once."""

    started = Signal()
    progress = Signal(float)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, player: SpeechPlayer, voice: SystemVoice, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._player = player
        self._voice = voice
        self._clips: _ClipSession | None = None
        self._ignore_sources = False  # while stop() silences the sources, it reports the one "finished" itself
        player.started.connect(self._on_source_started)
        voice.started.connect(self._on_source_started)
        player.progress.connect(lambda fraction: self._on_source_progress("audio", fraction))
        voice.progress.connect(lambda fraction: self._on_source_progress("text", fraction))
        player.finished.connect(lambda: self._on_source_finished("audio"))
        voice.finished.connect(lambda: self._on_source_finished("text"))
        voice.failed.connect(self.failed)

    @property
    def is_playing(self) -> bool:
        return self._clips is not None or self._player.is_playing or self._voice.is_playing

    def play(self, audio: bytes) -> None:
        self._end_clips()
        self._voice.stop()
        self._player.play(audio)

    def play_clips(self, first: bytes, clip_text_lengths: list[int]) -> None:
        """Start an answer made of len(clip_text_lengths) clips: `first` plays now, the others come by append_clip."""
        self.stop()
        self._clips = _ClipSession(list(clip_text_lengths))
        self._start(self._clips, first)

    def append_clip(self, audio: bytes) -> None:
        """The next clip of the answer: played as soon as the ones before it have finished."""
        session = self._clips
        if session is None or session.has_rest_text:
            return
        session.queued.append(audio)
        self._advance(session)

    def append_text(self, text: str) -> None:
        """The rest of the answer couldn't be made as clips: the Windows voice says it after the clips before it."""
        session = self._clips
        if session is None or session.has_rest_text:
            return
        session.has_rest_text = True
        session.queued.append(text)
        self._advance(session)

    def speak_text(self, text: str) -> None:
        self._end_clips()
        self._player.stop()
        self._voice.speak(text)

    def stop(self) -> None:
        session, self._clips = self._clips, None
        if session is None:
            self._player.stop()
            self._voice.stop()
            return
        self._ignore_sources = True
        try:
            self._player.stop()
            self._voice.stop()
        finally:
            self._ignore_sources = False
        self.finished.emit()

    def _end_clips(self) -> None:
        if self._clips is not None:
            self.stop()

    # ----- clips -----

    def _start(self, session: _ClipSession, item: bytes | str) -> None:
        if isinstance(item, str):
            session.current = "text"
            self._voice.speak(item)
            if self._clips is session and session.current == "text" and not self._voice.is_playing:
                # No Windows voice: speak() reported only `failed` (forwarded), no "finished". End the answer.
                self._on_source_finished("text")
        else:
            session.current = "audio"
            self._player.play(item)

    def _advance(self, session: _ClipSession) -> None:
        """Between clips: start the next one if it's here, end the answer after the last, else wait."""
        if self._clips is not session or session.current is not None:
            return
        if session.index >= len(session.clip_text_lengths):
            self._clips = None
            self._emit_progress(session, 1.0)
            self.finished.emit()
            return
        if not session.queued:
            return  # the next clip is still being made: no "finished", progress holds
        item = session.queued.popleft()
        # Started from the event loop, not from inside the player's own end-of-clip signal.
        session.current = "starting"
        QTimer.singleShot(0, self, lambda: self._start_queued(session, item))

    def _start_queued(self, session: _ClipSession, item: bytes | str) -> None:
        if self._clips is session and session.current == "starting":
            self._start(session, item)

    def _emit_progress(self, session: _ClipSession, value: float) -> None:
        value = min(1.0, value)
        if value > session.last_progress:
            session.last_progress = value
            self.progress.emit(value)

    # ----- signals from the player and the Windows voice -----

    def _on_source_started(self) -> None:
        session = self._clips
        if session is None:
            self.started.emit()
        elif not session.started:  # later clips starting are not a new answer
            session.started = True
            self.started.emit()

    def _on_source_progress(self, kind: str, fraction: float) -> None:
        session = self._clips
        if session is None:
            self.progress.emit(fraction)
            return
        if session.current != kind:
            return
        if kind == "text":  # the Windows voice says everything that is left
            share = session.total_length - session.spoken_length
        else:
            share = session.clip_text_lengths[session.index]
        self._emit_progress(session, (session.spoken_length + fraction * share) / session.total_length)

    def _on_source_finished(self, kind: str) -> None:
        if self._ignore_sources:
            return
        session = self._clips
        if session is None:
            self.finished.emit()
            return
        if session.current != kind:
            return
        if kind == "text":
            session.spoken_length = session.total_length
            session.index = len(session.clip_text_lengths)
        else:
            session.spoken_length += session.clip_text_lengths[session.index]
            session.index += 1
            self._emit_progress(session, session.spoken_length / session.total_length)
        session.current = None
        self._advance(session)
