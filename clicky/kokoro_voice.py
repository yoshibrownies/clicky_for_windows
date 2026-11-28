"""Kokoro-82M: a free neural voice that runs on this PC, turning text into WAV bytes.

`KokoroSpeech.synthesize` blocks while the model works (a second or more for a long answer), so callers run it in a
worker thread (`asyncio.to_thread`), never on the GUI thread or directly on the asyncio loop. The model files come from
`scripts/download_kokoro.py`; nothing is downloaded at run time. `kokoro_onnx` is imported only when the model loads,
so the tests and app start don't need it. Design: docs/superpowers/specs/2026-11-08-kokoro-local-voice-design.md
"""

from __future__ import annotations

import io
import logging
import os
import threading
import wave
from array import array
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from clicky.tts import TTSError

logger = logging.getLogger(__name__)

MODEL_FILE_NAME = "kokoro-v1.0.int8.onnx"
VOICES_FILE_NAME = "voices-v1.0.bin"
SPEED = 1.0
LANGUAGE = "en-us"


def _local_app_data() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home()))


def default_model_dir() -> Path:
    """%LOCALAPPDATA%/Clicky/models, next to Clicky's log file."""
    return _local_app_data() / "Clicky" / "models"


def private_model_dirs() -> list[Path]:
    """Copies of the model folder that Windows keeps for packaged (MSIX) apps such as the Claude desktop app.

    Files a program started from inside such an app (its terminal, say) creates under AppData go to that app's private
    %LOCALAPPDATA%/Packages/<app>/LocalCache/Local/..., and only programs started from that app see them there. So
    models downloaded from a Claude Code session in the Claude app are invisible to a Clicky started by a double-click.
    """
    return sorted((_local_app_data() / "Packages").glob("*/LocalCache/Local/Clicky/models"))


def _has_model_files(model_dir: Path) -> bool:
    return (model_dir / MODEL_FILE_NAME).is_file() and (model_dir / VOICES_FILE_NAME).is_file()


def encode_wav(samples: Sequence[float], sample_rate: int) -> bytes:
    """Mono 16-bit PCM WAV from float samples in -1..1 (anything outside is clipped)."""
    if hasattr(samples, "clip"):  # a numpy array, as Kokoro returns: convert in one go rather than per sample
        pcm = (samples.clip(-1.0, 1.0) * 32767).astype("<i2").tobytes()
    else:
        pcm = array("h", (int(max(-1.0, min(1.0, sample)) * 32767) for sample in samples)).tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(pcm)
    return buffer.getvalue()


def _create_kokoro(model_path: str, voices_path: str) -> Any:
    from kokoro_onnx import Kokoro

    return Kokoro(model_path, voices_path)


class KokoroSpeech:
    """load() once (thread-safe), then synthesize(text) -> WAV bytes. Every failure is a TTSError."""

    def __init__(
        self,
        model_dir: Path,
        voice: str,
        kokoro_factory: Callable[[str, str], Any] | None = None,
        fallback_model_dirs: Callable[[], Iterable[Path]] = lambda: (),
    ) -> None:
        """`fallback_model_dirs` lists other folders to try, in order, when `model_dir` lacks the files (the app passes
        `private_model_dirs`)."""
        self._model_dir = model_dir
        self._voice = voice
        self._kokoro_factory = kokoro_factory or _create_kokoro
        self._fallback_model_dirs = fallback_model_dirs
        self._kokoro: Any = None
        self._lock = threading.Lock()

    def _find_model_dir(self) -> Path | None:
        if _has_model_files(self._model_dir):
            return self._model_dir
        for fallback_dir in self._fallback_model_dirs():
            if _has_model_files(fallback_dir):
                logger.info("Kokoro voice model not in %s; using the copy in %s", self._model_dir, fallback_dir)
                return fallback_dir
        return None

    def load(self) -> None:
        with self._lock:
            if self._kokoro is not None:
                return
            model_dir = self._find_model_dir()
            if model_dir is None:
                raise TTSError(
                    f"Kokoro voice model not found in {self._model_dir}. Run, in a normal terminal (one started inside "
                    "the Claude app saves it where only that app can see it): python scripts/download_kokoro.py"
                )
            model_path = model_dir / MODEL_FILE_NAME
            voices_path = model_dir / VOICES_FILE_NAME
            try:
                self._kokoro = self._kokoro_factory(str(model_path), str(voices_path))
            except Exception as load_error:
                raise TTSError(f"Kokoro voice couldn't load: {load_error}") from load_error

    def synthesize(self, text: str) -> bytes:
        if not text.strip():
            raise TTSError("Nothing to speak.")
        self.load()
        try:
            samples, sample_rate = self._kokoro.create(text, voice=self._voice, speed=SPEED, lang=LANGUAGE)
        except Exception as synthesis_error:
            raise TTSError(f"Kokoro voice failed: {synthesis_error}") from synthesis_error
        return encode_wav(samples, sample_rate)
