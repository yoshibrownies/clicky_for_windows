"""The companion's state machine: hotkey → listen → look → think → speak → point.

Threading rules:
- Public methods (handle_push_to_talk_*, handle_playback_finished, set_model) run on the Qt GUI thread.
- One interaction is one coroutine on the AsyncRunner loop. It reports back only through Qt signals,
  which Qt queues onto the GUI thread because this QObject lives there.
- Every interaction has a generation number; results from an interaction that has since been cancelled or
  replaced are dropped.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import dataclasses
import logging
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from PySide6.QtCore import QObject, Signal, Slot

from clicky.actions import parse_actions
from clicky.async_runner import AsyncRunner
from clicky.audio_capture import compute_audio_level
from clicky.claude_client import ChatStreamEvent, StreamFinished, TextDelta, build_chat_request_body
from clicky.config import is_openai_model
from clicky.conversation import ConversationHistory
from clicky.do_tags import parse_do_actions
from clicky.edit_tags import parse_edit_request
from clicky.file_reader import read_for_model
from clicky.openai_client import build_openai_chat_request_body
from clicky.personal import parse_personal_command
from clicky.pointer_snap import PointerSnapper, snap_logical_point
from clicky.pointing import parse_point_tag
from clicky.prompts import COMPANION_SYSTEM_PROMPT, CUT_OFF_MARKER, REFUSAL_SPOKEN_REPLY
from clicky.quick_commands import QuickCommand, parse_quick_command
from clicky.reminders import parse_goal_command
from clicky.screens import ScreenCapture, ScreenGeometry, map_image_point_to_screen
from clicky.skills import skills_text
from clicky.tasks import TaskState, apply_task_update, parse_task_reply, step_back, task_context_text
from clicky.visuals import extract_scene_blocks, first_block_start, heard_part, parse_visual_reply, visible_text

logger = logging.getLogger(__name__)


class CompanionState(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    RESPONDING = "responding"


class TranscriptionSession(Protocol):
    async def send_audio(self, pcm16_audio: bytes) -> None: ...
    async def finish(self) -> str: ...
    async def cancel(self) -> None: ...


class CompanionServices(Protocol):
    async def start_transcription(self, on_transcript_update: Callable[[str], None]) -> TranscriptionSession: ...
    def stream_reply(self, request_body: dict) -> AsyncIterator[ChatStreamEvent]: ...
    async def fetch_speech(self, text: str) -> bytes: ...


class Microphone(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...


class SpeechPlayer(Protocol):
    def play(self, audio: bytes) -> None: ...
    def stop(self) -> None: ...


@dataclass(frozen=True)
class PointTarget:
    global_x: int
    global_y: int
    label: str


@dataclass(frozen=True)
class ScreenVisualEvent:
    """A visual tag mapped onto the desktop (Qt global logical coordinates), ready to draw."""

    kind: str  # "point" | "underline" | "circle" | "link" | "note" | "diagram" | "step" | "ring" | "card" | ...
    fraction: float
    box: tuple[int, int, int, int] | None = None
    point: tuple[int, int] | None = None
    label: str = ""
    text: str = ""


@dataclass(frozen=True)
class VisualPlan:
    spoken_text: str
    events: tuple[ScreenVisualEvent, ...]
    has_audio: bool


DAILY_LIMIT_CODE = "daily_limit"  # the Worker's own daily cap on /tts (worker/src/dailyCap.ts)
QUOTA_EXCEEDED_CODE = "quota_exceeded"  # ElevenLabs' error code when the monthly credits are used up
ELEVENLABS_QUOTA_USED_UP = "elevenlabs credits are used up"

# Yoshi's hard limit: never more than this from the end of the question to the first sound (or the answer shown).
ANSWER_DEADLINE_SECONDS = 15.0
# Every deadline decision is made this early: the hop to the GUI thread and the Windows voice starting (~0.3 s) still
# fit before ANSWER_DEADLINE_SECONDS.
ACT_BY_SECONDS = ANSWER_DEADLINE_SECONDS - 1.0
# Said in the Windows voice at the deadline when not even one full sentence of the answer has arrived.
HOLDING_LINE = "still thinking, one moment."
# After the holding line: the first full sentence is spoken as soon as it exists; with none this long after the
# holding line, TOO_SLOW_LINE is said instead and the answer is dropped.
HOLDING_ANSWER_SECONDS = 10.0
TOO_SLOW_LINE = "sorry, that's taking too long — try again."
# After the holding line, the voice for the (complete) answer gets this long before the Windows voice says it.
HOLDING_VOICE_SECONDS = 3.0
# How often a wait re-reads the clock for the deadline (the wait itself ends the moment its result is ready).
DEADLINE_CHECK_SECONDS = 0.1


# Abbreviations whose full stop never ends a sentence; "etc." ends one only last in the text or before a capital.
ABBREVIATIONS = frozenset({"e.g.", "i.e.", "mr.", "mrs.", "ms.", "dr.", "vs.", "cf."})
LIST_NUMBER_MAX_DIGITS = 2


def _is_abbreviation_or_list_number(text: str, index: int) -> bool:
    """Whether the full stop at `index` belongs to an abbreviation ("e.g.", "Mr.", "etc." mid-sentence) or a list
    number ("1." at the start, after a colon or after another sentence) rather than ending a sentence."""
    start = index
    while start > 0 and (text[start - 1].isalnum() or text[start - 1] == "."):
        start -= 1
    word = text[start : index + 1].lower()
    if word in ABBREVIATIONS:
        return True
    if word == "etc.":
        following = text[index + 1 :].lstrip()
        return bool(following) and not following[0].isupper()
    if word[:-1].isdigit() and len(word) - 1 <= LIST_NUMBER_MAX_DIGITS:
        before = text[:start].rstrip()
        return not before or before[-1] in ":.!?" or text[len(before) : start].count("\n") > 0
    return False


def sentence_ends(text: str) -> list[int]:
    """Where each complete sentence ends: just after a `.`, `!` or `?` followed by whitespace or the end of the text,
    not inside a [TAG] (so not inside 1.5 or a tag's own text either), and not after an abbreviation ("e.g.", "Mr.")
    or a list number ("1. ")."""
    ends: list[int] = []
    tag_depth = 0
    for index, character in enumerate(text):
        if character == "[":
            tag_depth += 1
        elif character == "]":
            tag_depth = max(0, tag_depth - 1)
        elif character in ".!?" and tag_depth == 0 and (index + 1 == len(text) or text[index + 1].isspace()):
            if character == "." and _is_abbreviation_or_list_number(text, index):
                continue
            ends.append(index + 1)
    return ends


def last_sentence_end(text: str) -> int:
    """Where the last complete sentence ends (see `sentence_ends`). 0 if there is no complete sentence yet."""
    ends = sentence_ends(text)
    return ends[-1] if ends else 0


def cut_point(text: str) -> int:
    """Where a deadline cuts `text`: after its last complete sentence (see `sentence_ends`), plus the complete visual
    tags right after it (the prompt puts each sentence's visuals after it), up to the next spoken word. 0 if there is
    no complete sentence."""
    cut = last_sentence_end(text)
    if cut == 0:
        return 0
    position = cut
    while True:
        while position < len(text) and text[position].isspace():
            position += 1
        if position >= len(text) or text[position] != "[":
            return cut
        tag_end = text.find("]", position)
        if tag_end < 0:
            return cut  # an unfinished tag is left out
        position = cut = tag_end + 1


# A first sentence shorter than this takes the next one into clip 1 (up to MAX_FIRST_CLIP_CHARS); from clip 3 on, a
# sentence shorter than this joins the next one, so the voice doesn't sound choppy.
MIN_CLIP_CHARS = 40
MAX_FIRST_CLIP_CHARS = 160


def speech_clips(text: str) -> list[str]:
    """Split the spoken text into the clips a local voice makes one at a time. Joined, they are exactly `text`.

    Clip 1 is the first sentence, so the first sound comes soon; if that sentence is shorter than MIN_CLIP_CHARS, it
    takes the next sentence too when the two fit in MAX_FIRST_CLIP_CHARS (a very short clip 1 would end before clip 2
    is made). Clip 2 is the next single sentence, never merged, so it is ready before clip 1 ends. From clip 3 on, a
    sentence shorter than MIN_CLIP_CHARS joins the next one, and a short last sentence joins clip 3 or later (never
    clip 2: it then stays a clip of its own)."""
    pieces: list[str] = []
    start = 0
    for end in sentence_ends(text):
        pieces.append(text[start:end])
        start = end
    if text[start:].strip() or not pieces:
        pieces.append(text[start:])
    elif pieces:
        pieces[-1] += text[start:]  # trailing whitespace stays with the last sentence
    first, rest = pieces[0], pieces[1:]
    if rest and len(first.strip()) < MIN_CLIP_CHARS and len((first + rest[0]).strip()) <= MAX_FIRST_CLIP_CHARS:
        first, rest = first + rest[0], rest[1:]
    clips = [first]
    if rest:
        clips.append(rest[0])
        rest = rest[1:]
    pending = ""
    for piece in rest:
        pending += piece
        if len(pending.strip()) >= MIN_CLIP_CHARS:
            clips.append(pending)
            pending = ""
    if pending:
        if len(clips) > 2:
            clips[-1] += pending
        else:
            clips.append(pending)
    return clips


@dataclass(frozen=True)
class CompanionReply:
    generation: int
    spoken_text: str
    point_target: PointTarget | None
    speech_audio: bytes | None
    speech_error: str | None
    visual_events: tuple[ScreenVisualEvent, ...] = ()
    transcript: str = ""
    remembered_text: str = ""  # the reply for the history: tags kept, scene JSON left out
    remember: bool = False
    spoken_part_at: float | None = None  # monotonic time the spoken part was complete (for the timing log)
    audio_at: float | None = None  # monotonic time the voice was ready (or failed)
    # The deadline came before the voice was ready: the Windows voice says it (or, with none, it is shown).
    windows_voice: bool = False
    # Spoken sentence by sentence: `speech_audio` is the first clip, and these are every clip's share of
    # `spoken_text` (the later clips follow through `_clip_ready`). Empty for an answer in one clip.
    clip_text_lengths: tuple[int, ...] = ()


@dataclass
class _AnswerTiming:
    """One answer's moments on the monotonic clock (GUI thread), logged together once the last of them is known."""

    generation: int
    spoken_part_at: float | None
    audio_at: float | None
    requested_at: float  # playback asked for (or, with no voice, the answer shown)
    first_sound_at: float | None = None  # the player really started (with no voice: requested_at)
    completed_at: float | None = None  # the reply stream ended


@dataclass
class _StreamingReply:
    """A model reply as it streams in. Touched only on the asyncio thread."""

    text: str = ""
    stop_reason: str | None = None
    scene_start: int | None = None  # where the first <scene begins: the spoken part ends there
    delivered_scenes: set[str] | None = None  # scene names already sent; None until the reply has been emitted

    @property
    def spoken_part(self) -> str:
        return self.text if self.scene_start is None else self.text[: self.scene_start]

    def complete_scenes(self) -> dict[str, str]:
        """name -> JSON of every complete scene block after the spoken part."""
        if self.scene_start is None:
            return {}
        return extract_scene_blocks(self.text[self.scene_start :])[1]


@dataclass(frozen=True)
class _ReleaseMarker:
    """Put on the audio queue when the key is released; carries the screenshots taken at that moment."""

    screen_captures: tuple[ScreenCapture, ...]
    question_ended_at: float  # monotonic time of the release: the answer deadline counts from here
    context: str = ""  # the task note for this turn, built on the GUI thread at the release


NOTHING_HEARD_MESSAGE = "didn't catch that — hold the keys while you talk."

# What the task panel's step buttons ask, as if the user had typed it. Back also moves the task one step back first.
STEP_COMMAND_TEXTS = {"done": "done", "repeat": "say that step again", "back": "go back a step"}


def resolve_point_target(reply_text: str, screen_captures: Sequence[ScreenCapture]) -> tuple[str, PointTarget | None]:
    """Strip the POINT tag from a reply and map its coordinate onto the right monitor."""
    pointing = parse_point_tag(reply_text)
    if pointing.coordinate is None or not screen_captures:
        return pointing.spoken_text, None
    capture_index = 0
    if pointing.screen_number is not None and 1 <= pointing.screen_number <= len(screen_captures):
        capture_index = pointing.screen_number - 1
    capture = screen_captures[capture_index]
    global_x, global_y = map_image_point_to_screen(
        pointing.coordinate, (capture.image_width, capture.image_height), capture.geometry
    )
    return pointing.spoken_text, PointTarget(global_x, global_y, pointing.label or "")


def _inside_image(event, capture: ScreenCapture) -> bool:
    width, height = capture.image_width, capture.image_height
    if event.point is not None:
        x, y = event.point
        return x <= width * 1.02 and y <= height * 1.02
    if event.box is not None:
        left, top, right, bottom = event.box
        return left < width and top < height and right <= width * 1.05 and bottom <= height * 1.05
    return True


# A POINT this close to the end is the classic "point while answering" tag: fly there straight away.
LEGACY_POINT_FRACTION = 0.9


def build_visual_plan(
    reply_text: str,
    screen_captures: Sequence[ScreenCapture],
    snap: Callable[[ScreenGeometry, int, int], tuple[int, int]] | None = None,
) -> tuple[str, PointTarget | None, tuple[ScreenVisualEvent, ...]]:
    """Split a reply into spoken text, an immediate (end-of-reply) point, and timed screen events."""
    visual_reply = parse_visual_reply(reply_text)
    legacy_point: PointTarget | None = None
    screen_events: list[ScreenVisualEvent] = []

    def capture_for(screen_number: int | None) -> ScreenCapture | None:
        if not screen_captures:
            return None
        if screen_number is not None and 1 <= screen_number <= len(screen_captures):
            return screen_captures[screen_number - 1]
        return screen_captures[0]

    def to_screen(capture: ScreenCapture, image_point: tuple[int, int]) -> tuple[int, int]:
        return map_image_point_to_screen(image_point, (capture.image_width, capture.image_height), capture.geometry)

    for event in visual_reply.events:
        if event.kind in (
            "note",
            "diagram",
            "animate",
            "title",
            "heading",
            "formula",
            "followup",
            "highlight",
            "step",
            "ring",
            "card",
            "motion",
            "code",
            "table",
        ):
            screen_events.append(
                ScreenVisualEvent(kind=event.kind, fraction=event.fraction, text=event.text, label=event.label)
            )
            continue
        capture = capture_for(event.screen_number)
        if capture is None:
            continue  # nothing to map onto (screen capture failed)
        if not _inside_image(event, capture):
            continue  # the model pointed outside the screenshot; drawing it would land in a screen corner
        if event.kind == "point" and event.point is not None:
            global_x, global_y = to_screen(capture, event.point)
            if snap is not None:  # onto the small control under it (pointer_snap.py); never boxes
                global_x, global_y = snap(capture.geometry, global_x, global_y)
            if event.fraction >= LEGACY_POINT_FRACTION and legacy_point is None:
                legacy_point = PointTarget(global_x, global_y, event.label)
            else:
                screen_events.append(
                    ScreenVisualEvent(
                        kind="point", fraction=event.fraction, point=(global_x, global_y), label=event.label
                    )
                )
        elif event.box is not None:
            left, top = to_screen(capture, (event.box[0], event.box[1]))
            right, bottom = to_screen(capture, (event.box[2], event.box[3]))
            screen_events.append(
                ScreenVisualEvent(
                    kind=event.kind,
                    fraction=event.fraction,
                    box=(left, top, right, bottom),
                    text=event.text if event.kind == "link" else "",
                )
            )
    return visual_reply.spoken_text, legacy_point, tuple(screen_events)


def visible_reply_text(partial_reply: str) -> str:
    """What the speech bubble shows while streaming: the text without tags, including a half-written last one."""
    return visible_text(partial_reply)


class CompanionController(QObject):
    state_changed = Signal(str)
    audio_level_changed = Signal(float)
    transcript_changed = Signal(str)
    reply_text_changed = Signal(str)
    point_requested = Signal(object)  # PointTarget
    visuals_ready = Signal(object)  # VisualPlan: timed underlines, circles, notes, diagrams, points
    interrupted = Signal()  # the current reply was cut short: drop its pending visuals without showing them
    notice = Signal(str)  # short message shown in the bubble (errors, "didn't catch that")
    scene_arrived = Signal(str, str)  # (name, scene JSON): a scene block that finished streaming after the reply
    task_changed = Signal(object)  # TaskState | None: the guided task moved, started or ended
    edit_requested = Signal(object)  # EditRequest: a finished reply asked to change or delete a file
    do_requested = Signal(object)  # tuple[DoAction, ...]: a finished reply's [DO:...] tags (the safe closed set)
    actions_ready = Signal(object)  # tuple[Action, ...]: a finished reply's copy/open/read buttons (never empty)
    personal_command = Signal(
        object
    )  # personal.PersonalCommand: call me / be short / remember … (handled here, no model)
    goal_command = Signal(object)  # reminders.GoalCommand: you said "my goal is …" (handled here, no model asked)

    # Internal: emitted from the asyncio thread, delivered on the GUI thread.
    _reply_ready = Signal(object)
    _scene_streamed = Signal(int, str, str)  # generation, name, scene JSON
    _reply_text_complete = Signal(int, str)  # generation, the whole streamed reply (for its action buttons)
    _reply_complete = Signal(int, float)  # generation, monotonic time the stream ended
    _holding_line = Signal(int)  # generation: the deadline came with no full sentence yet
    _too_slow = Signal(int)  # generation: still no full sentence HOLDING_ANSWER_SECONDS after the holding line
    _clip_ready = Signal(int, object)  # generation, audio of the next sentence clip
    _clips_failed = Signal(int, str)  # generation, the rest of the answer (a clip couldn't be made)
    _interaction_failed = Signal(int, str)
    _nothing_heard = Signal(int)
    _processing_started = Signal(int)
    _goal_heard = Signal(int, object)  # generation, GoalCommand
    _personal_heard = Signal(int, object)  # generation, PersonalCommand
    _quick_heard = Signal(int)  # generation: a quick command was done locally
    _partial_transcript = Signal(int, str)

    def __init__(
        self,
        *,
        runner: AsyncRunner,
        services: CompanionServices,
        microphone_factory: Callable[[Callable[[bytes], None]], Microphone],
        capture_screens: Callable[[], list[ScreenCapture]],
        player: SpeechPlayer,
        model: str,
        effort: str,
        history: ConversationHistory | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__()
        self._runner = runner
        self._services = services
        self._microphone_factory = microphone_factory
        self._capture_screens = capture_screens
        self._player = player
        self.model = model
        self.effort = effort
        self.history = history or ConversationHistory()
        self._monotonic = monotonic

        self.state = CompanionState.IDLE
        self._generation = 0
        self._microphone: Microphone | None = None
        self._audio_queue: asyncio.Queue | None = None
        self._interaction_future: concurrent.futures.Future | None = None
        # The reply being spoken, remembered only once heard: in full, or up to where you cut it off.
        self._speaking_reply: tuple[str, str] | None = None  # (transcript, remembered_text)
        self._heard_fraction = 0.0
        # After ElevenLabs says the credits are used up, don't ask again until Clicky restarts (the Windows voice
        # speaks instead); other voice errors retry on the next answer.
        self._skip_elevenlabs = False
        self._fallback_text = ""  # what the Windows voice is saying, shown as text if it fails too
        # When the question ended (push-to-talk released / typed question sent), on the monotonic clock.
        self._question_ended_at: float | None = None
        # The answer's timing, logged as one line once both its first sound and "reply complete" are known.
        self._answer_timing: _AnswerTiming | None = None
        # The generation whose holding line may still be playing (stopped before its answer plays).
        self._holding_generation: int | None = None
        # The guided task in progress. GUI thread only: each turn gets a text copy (task_context_text) instead.
        self.task: TaskState | None = None
        self.quick_handler: Callable[[QuickCommand], bool] | None = None  # set by the app (quick_actions.py)
        self.pointer_snapper: PointerSnapper | None = None  # set by the app; None = point at the raw coordinates
        self.about_text = (
            ""  # personal.about_text: name, style and notes, set by the app; goes in the extra prompt sections
        )

        self._reply_ready.connect(self._on_reply_ready)
        self._reply_text_complete.connect(self._on_reply_text_complete)
        self._holding_line.connect(self._on_holding_line)
        self._too_slow.connect(self._on_too_slow)
        self._clip_ready.connect(self._on_clip_ready)
        self._clips_failed.connect(self._on_clips_failed)
        self._scene_streamed.connect(self._on_scene_streamed)
        self._reply_complete.connect(self._on_reply_complete)
        self._interaction_failed.connect(self._on_interaction_failed)
        self._nothing_heard.connect(self._on_nothing_heard)
        self._goal_heard.connect(self._on_goal_heard)
        self._personal_heard.connect(self._on_personal_heard)
        self._quick_heard.connect(self._on_quick_heard)
        self._processing_started.connect(self._on_processing_started)
        self._partial_transcript.connect(self._on_partial_transcript)

    # ----- GUI-thread entry points -----

    @Slot()
    def handle_push_to_talk_pressed(self) -> None:
        if self.state is CompanionState.LISTENING:
            return
        # Talking over Clicky interrupts it, like interrupting a person.
        self._abort_current_interaction()
        self._generation += 1
        generation = self._generation
        self._set_state(CompanionState.LISTENING)
        self.transcript_changed.emit("")
        self.reply_text_changed.emit("")

        audio_queue: asyncio.Queue = asyncio.Queue()
        self._audio_queue = audio_queue

        def on_microphone_audio(pcm16_audio: bytes) -> None:
            # Audio thread. Queue it on the loop; it is buffered until the websocket is open.
            self._runner.call_soon(audio_queue.put_nowait, pcm16_audio)
            self.audio_level_changed.emit(compute_audio_level(pcm16_audio))

        try:
            self._microphone = self._microphone_factory(on_microphone_audio)
            self._microphone.start()
        except Exception as microphone_error:
            logger.exception("Microphone failed to start")
            self._microphone = None
            self._audio_queue = None
            self._set_state(CompanionState.IDLE)
            self.notice.emit(str(microphone_error))
            return

        self._interaction_future = self._runner.submit(self._run_interaction(generation, audio_queue))

    @Slot()
    def handle_push_to_talk_released(self) -> None:
        if self.state is not CompanionState.LISTENING or self._audio_queue is None:
            return
        self._stop_microphone()
        question_ended_at = self._question_ended_at = self._monotonic()
        # Screenshots are taken on the GUI thread at the moment the user stops talking.
        try:
            screen_captures = tuple(self._capture_screens())
        except Exception:
            logger.exception("Screen capture failed; continuing without screenshots")
            screen_captures = ()
        release_marker = _ReleaseMarker(screen_captures, question_ended_at, task_context_text(self.task))
        self._runner.call_soon(self._audio_queue.put_nowait, release_marker)
        self._audio_queue = None
        self._set_state(CompanionState.PROCESSING)

    @Slot(str)
    def ask_typed(self, text: str) -> None:
        """Answer a question given as text (a follow-up chip, a step button): same pipeline, no microphone or
        transcription."""
        text = " ".join(text.split())
        if not text:
            return
        generation, screen_captures, question_ended_at = self._start_typed_turn(text)
        self._interaction_future = self._runner.submit(
            self._run_typed_interaction(
                generation, text, screen_captures, question_ended_at, context=task_context_text(self.task)
            )
        )

    @Slot(str)
    def read_and_ask(self, path_text: str) -> None:
        """The task panel's Read (or a file/folder chosen there): read it for the model, then answer with the report.

        Works like `ask_typed`; the file is read on the runner loop in a worker thread, and the history keeps only a
        one-line summary of what was read, never the contents."""
        path_text = path_text.strip()
        if not path_text:
            return
        generation, screen_captures, question_ended_at = self._start_typed_turn(f"reading {path_text}…")
        self._interaction_future = self._runner.submit(
            self._run_read_interaction(
                generation, path_text, screen_captures, question_ended_at, task_context_text(self.task)
            )
        )

    @Slot(str)
    def handle_step_command(self, kind: str) -> None:
        """A step button on the task panel ("done" | "repeat" | "back"). Ignored without a task in progress.

        Back moves the task one step back here first, so the turn's task note already names that step; Done and
        Repeat change nothing locally (the model decides whether the step is done)."""
        text = STEP_COMMAND_TEXTS.get(kind)
        if text is None or self.task is None or self.task.finished:
            return
        if kind == "back":
            self._set_task(step_back(self.task))
        self.ask_typed(text)

    def end_task(self) -> None:
        """Close the guided task (the panel's x, tray Forget)."""
        self._set_task(None)

    def _start_typed_turn(self, shown_transcript: str) -> tuple[int, tuple[ScreenCapture, ...], float]:
        """Start a turn without the microphone: interrupt anything in progress, show `shown_transcript`, and capture
        the screens. Returns the turn's generation, screenshots and question-ended time."""
        self._abort_current_interaction()
        question_ended_at = self._question_ended_at = self._monotonic()
        self._generation += 1
        generation = self._generation
        self._set_state(CompanionState.PROCESSING)
        self.transcript_changed.emit(shown_transcript)
        self.reply_text_changed.emit("")
        try:
            screen_captures = tuple(self._capture_screens())
        except Exception:
            logger.exception("Screen capture failed; continuing without screenshots")
            screen_captures = ()
        return generation, screen_captures, question_ended_at

    @Slot()
    def handle_push_to_talk_cancelled(self) -> None:
        if self.state is CompanionState.LISTENING:
            self._abort_current_interaction()
            self._set_state(CompanionState.IDLE)

    def stop_speaking(self) -> bool:
        """Esc: cut off the voice, or drop an answer that is still being prepared. Returns whether anything stopped.

        Leaves listening alone, so Esc never cancels a question you are still asking."""
        if self.state not in (CompanionState.PROCESSING, CompanionState.RESPONDING):
            return False
        self._abort_current_interaction()
        self._set_state(CompanionState.IDLE)
        return True

    def forget(self) -> None:
        """Tray "Forget": clear the history, including the answer being spoken right now (saved only once heard), and
        end the guided task."""
        self._speaking_reply = None
        self.history.clear()
        self.end_task()

    @Slot(str)
    def handle_voice_failed(self, message: str) -> None:
        """The Windows voice couldn't speak either: show the answer as text, as when there was no voice at all
        (the holding line too, while the answer is still on its way)."""
        if self.state is CompanionState.PROCESSING and self._holding_generation == self._generation:
            logger.warning("Windows voice failed on the holding line: %s", message)
            self._holding_generation = None
            self.notice.emit(HOLDING_LINE)
            return
        if self.state is not CompanionState.RESPONDING:
            return
        logger.warning("Windows voice failed: %s", message)
        self._note_first_sound()  # shown now
        self._remember_heard(1.0)  # shown in full
        self._set_state(CompanionState.IDLE)
        if self._fallback_text:
            self.notice.emit(self._fallback_text)

    @Slot()
    def handle_playback_started(self) -> None:
        """The player really started (VoiceOutput's `started`): the answer's first sound, for the timing log. The
        holding line starting (still PROCESSING) is not the answer's first sound."""
        if self.state is CompanionState.RESPONDING:
            self._note_first_sound()

    @Slot(float)
    def handle_playback_progress(self, fraction: float) -> None:
        self._heard_fraction = max(self._heard_fraction, fraction)

    @Slot()
    def handle_playback_finished(self) -> None:
        if self.state is CompanionState.RESPONDING:
            self._remember_heard(1.0)
            self._set_state(CompanionState.IDLE)

    def set_model(self, model: str) -> None:
        self.model = model

    def set_effort(self, effort: str) -> None:
        self.effort = effort

    def shutdown(self) -> None:
        self._abort_current_interaction()

    # ----- the interaction coroutine (asyncio thread) -----

    async def _run_interaction(self, generation: int, audio_queue: asyncio.Queue) -> None:
        session: TranscriptionSession | None = None
        try:
            session = await self._services.start_transcription(
                lambda transcript: self._partial_transcript.emit(generation, transcript)
            )
            while True:
                queued_item = await audio_queue.get()
                if isinstance(queued_item, _ReleaseMarker):
                    screen_captures = queued_item.screen_captures
                    question_ended_at = queued_item.question_ended_at
                    context = queued_item.context
                    break
                await session.send_audio(queued_item)

            self._processing_started.emit(generation)
            transcript = (await session.finish()).strip()
            session = None
            if not transcript:
                self._nothing_heard.emit(generation)
                return
            self._partial_transcript.emit(generation, transcript)

            goal_command = parse_goal_command(transcript)
            if goal_command is not None:  # "my goal is …" sets the reminder goal; no model, no screenshots
                self._goal_heard.emit(generation, goal_command)
                return
            personal_command = parse_personal_command(transcript)
            if personal_command is not None:  # "call me …", "be short", "remember …": kept locally, no model
                self._personal_heard.emit(generation, personal_command)
                return
            quick_command = parse_quick_command(transcript)
            # "open X", timers: done here with no screenshot and no model (the handler says False for "not mine")
            if (
                quick_command is not None
                and self.quick_handler is not None
                and await self._run_quick_command(quick_command)
            ):
                self._quick_heard.emit(generation)
                return

            await self._respond(generation, transcript, screen_captures, question_ended_at, context=context)
        except asyncio.CancelledError:
            raise
        except Exception as interaction_error:
            logger.exception("Interaction failed")
            self._interaction_failed.emit(generation, str(interaction_error))
        finally:
            if session is not None:
                await asyncio.shield(_cancel_quietly(session))

    async def _respond(
        self,
        generation: int,
        transcript: str,
        screen_captures: Sequence[ScreenCapture],
        question_ended_at: float,
        context: str = "",
        remembered_transcript: str | None = None,
    ) -> None:
        """Ask the model, speak and show the answer. Shared by spoken and typed (follow-up chip) questions.

        `context` (the task note, a file report) goes after the transcript in this turn's user message only, so the
        system prompt stays fixed and the history keeps just the transcript, or `remembered_transcript` instead.

        Speech comes before the <scene> blocks, so the spoken part is complete at the first "<scene" (or at the end
        of the stream). The voice is fetched then and the reply played as soon as it is ready, while the scene
        blocks keep streaming in; each one that completes after that goes out through `scene_arrived`.

        Never more than ANSWER_DEADLINE_SECONDS after the question (decided at ACT_BY_SECONDS, so the sound starts
        in time): if the spoken part isn't complete by then, the answer is cut after its last full sentence (keeping
        the visual tags right after it, see `cut_point`) and the Windows voice says it; if only the voice is late,
        the Windows voice says the answer. With no full sentence yet, the holding line is said; then the first full
        sentence is spoken as soon as it exists (cut the same way), or the whole spoken part if it completes first
        (its voice gets HOLDING_VOICE_SECONDS); with neither HOLDING_ANSWER_SECONDS after the holding line,
        TOO_SLOW_LINE is said and the answer dropped."""
        build_request_body = build_openai_chat_request_body if is_openai_model(self.model) else build_chat_request_body
        request_body = build_request_body(
            model=self.model,
            effort=self.effort,
            system_prompt=COMPANION_SYSTEM_PROMPT,
            history_messages=self.history.as_messages(),
            screenshots=[(capture.jpeg_bytes, capture.label) for capture in screen_captures],
            user_transcript=transcript if not context else f"{transcript}\n\n{context}",
            skills_text="\n\n".join(part for part in (self.about_text, skills_text(transcript, context)) if part),
        )
        history_transcript = remembered_transcript or transcript
        streaming = _StreamingReply()
        spoken_part_complete = asyncio.Event()

        def send_new_scenes() -> None:
            for name, scene_json in streaming.complete_scenes().items():
                if name not in streaming.delivered_scenes:
                    streaming.delivered_scenes.add(name)
                    self._scene_streamed.emit(generation, name, scene_json)

        async def read_stream() -> None:
            try:
                async for stream_event in self._services.stream_reply(request_body):
                    if isinstance(stream_event, TextDelta):
                        streaming.text += stream_event.text
                        if streaming.scene_start is None:
                            scene_start = first_block_start(streaming.text)
                            if scene_start >= 0:
                                streaming.scene_start = scene_start
                                spoken_part_complete.set()
                        if streaming.delivered_scenes is not None:
                            send_new_scenes()
                    elif isinstance(stream_event, StreamFinished):
                        streaming.stop_reason = stream_event.stop_reason
            finally:
                spoken_part_complete.set()

        def plan_reply(spoken_part: str) -> tuple[str, PointTarget | None, tuple[ScreenVisualEvent, ...]]:
            visual_events: tuple[ScreenVisualEvent, ...] = ()
            if streaming.stop_reason == "refusal":
                spoken_text, point_target = REFUSAL_SPOKEN_REPLY, None
            else:
                spoken_text, point_target, visual_events = build_visual_plan(
                    spoken_part, screen_captures, snap=self._snap_point
                )
            if not spoken_text:
                spoken_text = "here you go." if visual_events else "hmm, i don't have anything to say to that."
            return spoken_text, point_target, visual_events

        def emit_reply(
            spoken_part: str,
            plan: tuple[str, PointTarget | None, tuple[ScreenVisualEvent, ...]],
            speech_audio: bytes | None,
            speech_error: str | None,
            spoken_part_at: float,
            windows_voice: bool = False,
            clip_text_lengths: tuple[int, ...] = (),
        ) -> None:
            spoken_text, point_target, visual_events = plan
            # Scenes that finished streaming while the voice was being made go straight into the plan.
            arrived_scenes = streaming.complete_scenes()
            visual_events = tuple(
                dataclasses.replace(event, text=arrived_scenes[event.label])
                if event.kind == "animate" and not event.text and event.label in arrived_scenes
                else event
                for event in visual_events
            )
            streaming.delivered_scenes = set(arrived_scenes)
            # Remembered on the GUI thread once heard (see _remember_heard). The scene JSON is left out (it's big,
            # and the [ANIMATE:name] tag already says an animation was shown).
            self._reply_ready.emit(
                CompanionReply(
                    generation,
                    spoken_text,
                    point_target,
                    speech_audio,
                    speech_error,
                    visual_events,
                    transcript=history_transcript,
                    remembered_text=extract_scene_blocks(spoken_part)[0],
                    remember=streaming.stop_reason != "refusal",
                    spoken_part_at=spoken_part_at,
                    audio_at=self._monotonic(),
                    windows_voice=windows_voice,
                    clip_text_lengths=clip_text_lengths,
                )
            )

        def speak_cut(when: str) -> int:
            """Speak the answer so far, up to its last full sentence, in the Windows voice; returns the cut point.
            The spoken part has no <scene yet, so all of the text so far is speech."""
            cut = cut_point(streaming.text)
            cut_part = streaming.text[:cut]
            logger.info(
                "answer cut off %s: speaking the first %d chars (up to the last full sentence) with the Windows voice",
                when,
                len(cut_part),
            )
            emit_reply(cut_part, plan_reply(cut_part), None, None, self._monotonic(), windows_voice=True)
            return cut

        reader = asyncio.ensure_future(read_stream())
        spoken_part_waiter = asyncio.ensure_future(spoken_part_complete.wait())
        speech_task: asyncio.Future | None = None
        later_clips_task: asyncio.Future | None = None
        cut_at: int | None = None  # where the deadline cut the spoken part
        after_holding_line = False
        try:
            if not await self._wait_until_deadline(spoken_part_waiter, question_ended_at + ACT_BY_SECONDS):
                if cut_point(streaming.text) > 0:
                    cut_at = speak_cut(f"at {ACT_BY_SECONDS:.0f} s")
                else:
                    holding_at = self._monotonic()
                    logger.info(
                        "no full sentence by %.0f s: saying the holding line, then the first full sentence",
                        ACT_BY_SECONDS,
                    )
                    self._holding_line.emit(generation)
                    after_holding_line = True
                    give_up_at = holding_at + HOLDING_ANSWER_SECONDS
                    if not await self._wait_for_a_sentence(spoken_part_waiter, streaming, give_up_at):
                        logger.info(
                            "still no full sentence %.0f s after the holding line: giving up on this answer",
                            HOLDING_ANSWER_SECONDS,
                        )
                        self._too_slow.emit(generation)
                        return  # the stream is cancelled below; nothing is spoken or remembered
                    if not spoken_part_waiter.done():
                        cut_at = speak_cut("after the holding line")

            if cut_at is None:
                if streaming.scene_start is None:
                    await reader  # the spoken part ended with the stream; this re-raises a stream error
                spoken_part_at = self._monotonic()
                spoken_part = streaming.spoken_part
                plan = plan_reply(spoken_part)

                # The voice is made with exactly these words (text after the first scene is never spoken), while the
                # scene blocks go on streaming in the reader task. A local voice (Kokoro) makes it sentence by
                # sentence: the answer starts once the first clip is ready, and the deadline waits only for that one.
                speech_audio: bytes | None = None
                speech_error: str | None = None
                windows_voice = False
                clips = self._speech_clips(plan[0])
                if self._skip_elevenlabs:
                    speech_error = ELEVENLABS_QUOTA_USED_UP
                else:
                    first_words = clips[0].strip() if len(clips) > 1 else plan[0]
                    speech_task = asyncio.ensure_future(self._services.fetch_speech(first_words))
                    # After the holding line, the voice gets only a short while; otherwise up to the deadline.
                    voice_deadline = (
                        self._monotonic() + HOLDING_VOICE_SECONDS
                        if after_holding_line
                        else question_ended_at + ACT_BY_SECONDS
                    )
                    if await self._wait_until_deadline(speech_task, voice_deadline):
                        try:
                            speech_audio = speech_task.result()
                        except asyncio.CancelledError:
                            raise
                        except Exception as tts_error:
                            logger.warning("Text-to-speech failed: %s", tts_error)
                            speech_error = str(tts_error)
                            if QUOTA_EXCEEDED_CODE in speech_error or DAILY_LIMIT_CODE in speech_error:
                                self._skip_elevenlabs = True
                    else:
                        speech_task.cancel()
                        windows_voice = True
                        logger.info(
                            "answer cut off %s: the voice wasn't ready, the Windows voice says the answer",
                            f"{HOLDING_VOICE_SECONDS:.0f} s after the holding line"
                            if after_holding_line
                            else f"at {ACT_BY_SECONDS:.0f} s",
                        )
                clip_text_lengths: tuple[int, ...] = ()
                if speech_audio is not None and len(clips) > 1:
                    clip_text_lengths = tuple(len(clip) for clip in clips)
                emit_reply(
                    spoken_part, plan, speech_audio, speech_error, spoken_part_at, windows_voice, clip_text_lengths
                )
                if clip_text_lengths:
                    later_clips_task = asyncio.ensure_future(self._make_later_clips(generation, clips[1:]))

            try:
                await reader  # the remaining scene blocks, each sent on as it completes
            except asyncio.CancelledError:
                raise
            except Exception as stream_error:
                logger.warning("The reply stream failed after the spoken part: %s", stream_error)
            if cut_at is not None:
                cut_text = extract_scene_blocks(streaming.spoken_part[cut_at:])[0].strip()
                logger.info("Not spoken (after the cut-off): %r", cut_text[:200])
            if streaming.scene_start is not None:
                ignored_text = extract_scene_blocks(streaming.text[streaming.scene_start :])[0].strip()
                if ignored_text:
                    logger.debug("Ignoring text after the first scene block: %r", ignored_text[:200])
            # The copy blocks and OPEN/READ tags come from the whole reply (copy blocks follow the speech).
            self._reply_text_complete.emit(generation, "" if streaming.stop_reason == "refusal" else streaming.text)
            self._reply_complete.emit(generation, self._monotonic())
            if later_clips_task is not None:
                await later_clips_task  # the rest of the voice, one sentence clip at a time
        finally:
            for task in (reader, spoken_part_waiter, speech_task, later_clips_task):
                if task is not None and not task.done():
                    task.cancel()

    def _speech_clips(self, spoken_text: str) -> list[str]:
        """The clips to make the voice in: sentence by sentence for a local voice (Kokoro, whose speed is per
        character, so a whole answer takes too long before the first word) when the player can queue clips; one clip
        otherwise (ElevenLabs is quick for a whole answer, and a round trip per sentence would cost more)."""
        if getattr(self._services, "speaks_in_sentences", False) and hasattr(self._player, "play_clips"):
            return speech_clips(spoken_text)
        return [spoken_text]

    async def _make_later_clips(self, generation: int, clips: Sequence[str]) -> None:
        """Make each clip after the first, in order, while the earlier ones play. Cancelled (between clips) when the
        answer is interrupted. If one fails, the Windows voice says the rest rather than going silent."""
        for index, clip in enumerate(clips):
            try:
                audio = await self._services.fetch_speech(clip.strip())
            except asyncio.CancelledError:
                raise
            except Exception as tts_error:
                logger.warning("Text-to-speech failed mid-answer, the Windows voice says the rest: %s", tts_error)
                self._clips_failed.emit(generation, " ".join(rest.strip() for rest in clips[index:]))
                return
            self._clip_ready.emit(generation, audio)

    async def _wait_until_deadline(self, future: asyncio.Future, deadline: float | None) -> bool:
        """Wait for `future` until `deadline` (monotonic; None waits as long as it takes). Returns whether it's done.

        The clock is re-read every DEADLINE_CHECK_SECONDS, so an injected clock (tests) moves the deadline; the wait
        still ends the moment `future` does, and `future` is left running when the deadline passes."""
        if deadline is None:
            await asyncio.wait({future})
            return True
        while not future.done():
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                return False
            await asyncio.wait({future}, timeout=min(remaining, DEADLINE_CHECK_SECONDS))
        return True

    async def _wait_for_a_sentence(
        self, spoken_part_waiter: asyncio.Future, streaming: _StreamingReply, give_up_at: float
    ) -> bool:
        """After the holding line: wait until the spoken part is complete or holds one full sentence (True), or
        until `give_up_at` (monotonic) with neither (False). The clock is re-read every DEADLINE_CHECK_SECONDS."""
        while not spoken_part_waiter.done():
            if cut_point(streaming.text) > 0:
                return True
            if self._monotonic() >= give_up_at:
                return False
            await asyncio.wait({spoken_part_waiter}, timeout=DEADLINE_CHECK_SECONDS)
        return True

    async def _run_typed_interaction(
        self,
        generation: int,
        text: str,
        screen_captures: tuple[ScreenCapture, ...],
        question_ended_at: float,
        context: str = "",
    ) -> None:
        try:
            await self._respond(generation, text, screen_captures, question_ended_at, context=context)
        except asyncio.CancelledError:
            raise
        except Exception as interaction_error:
            logger.exception("Typed interaction failed")
            self._interaction_failed.emit(generation, str(interaction_error))

    async def _run_read_interaction(
        self,
        generation: int,
        path_text: str,
        screen_captures: tuple[ScreenCapture, ...],
        question_ended_at: float,
        task_context: str,
    ) -> None:
        """Read the file in a worker thread (blocking I/O stays off the loop), then answer with its report."""
        try:
            report = await asyncio.to_thread(read_for_model, path_text)
            context = report.text if not task_context else f"{report.text}\n\n{task_context}"
            await self._respond(
                generation,
                f"(you asked to read {path_text})",
                screen_captures,
                question_ended_at,
                context=context,
                remembered_transcript=f"(read {path_text}: {report.summary})",
            )
        except asyncio.CancelledError:
            raise
        except Exception as interaction_error:
            logger.exception("Read interaction failed")
            self._interaction_failed.emit(generation, str(interaction_error))

    # ----- results back on the GUI thread -----

    def _is_current(self, generation: int) -> bool:
        return generation == self._generation

    @Slot(int)
    def _on_processing_started(self, generation: int) -> None:
        if self._is_current(generation) and self.state is CompanionState.LISTENING:
            self._set_state(CompanionState.PROCESSING)

    @Slot(int, str)
    def _on_partial_transcript(self, generation: int, transcript: str) -> None:
        if self._is_current(generation):
            self.transcript_changed.emit(transcript)

    @Slot(int)
    def _on_nothing_heard(self, generation: int) -> None:
        if self._is_current(generation):
            self._set_state(CompanionState.IDLE)
            self.notice.emit(NOTHING_HEARD_MESSAGE)

    @Slot(int, object)
    def _on_goal_heard(self, generation: int, command: object) -> None:
        if self._is_current(generation):
            self._set_state(CompanionState.IDLE)
            self.goal_command.emit(command)

    async def _run_quick_command(self, command: QuickCommand) -> bool:
        """True when `quick_handler` dealt with it. It runs in a worker thread (it may touch the disk); False or an
        error means the model answers as usual."""
        try:
            return bool(await asyncio.to_thread(self.quick_handler, command))
        except Exception:
            logger.exception("Quick command failed; asking the model instead")
            return False

    @Slot(int)
    def _on_quick_heard(self, generation: int) -> None:
        if self._is_current(generation):
            self._set_state(CompanionState.IDLE)

    def _snap_point(self, geometry: ScreenGeometry, x: int, y: int) -> tuple[int, int]:
        return snap_logical_point(self.pointer_snapper, geometry, x, y)

    @Slot(int, object)
    def _on_personal_heard(self, generation: int, command: object) -> None:
        if self._is_current(generation):
            self._set_state(CompanionState.IDLE)
            self.personal_command.emit(command)

    @Slot(int, str)
    def _on_interaction_failed(self, generation: int, message: str) -> None:
        if self._is_current(generation):
            # The failure can happen while the key is still held (e.g. the Worker is unreachable).
            self._stop_microphone()
            self._audio_queue = None
            self._set_state(CompanionState.IDLE)
            self.notice.emit(message)

    @Slot(int, str, str)
    def _on_scene_streamed(self, generation: int, name: str, scene_json: str) -> None:
        if self._is_current(generation):
            self.scene_arrived.emit(name, scene_json)

    @Slot(int, str)
    def _on_reply_text_complete(self, generation: int, reply_text: str) -> None:
        """The reply finished streaming: offer its copy/open/read buttons. An interrupted reply's never appear."""
        if not self._is_current(generation):
            return
        actions = parse_actions(reply_text)
        if actions:
            self.actions_ready.emit(actions)
        edit_request = parse_edit_request(reply_text)
        if edit_request is not None:
            self.edit_requested.emit(edit_request)
        do_actions = parse_do_actions(reply_text)
        if do_actions:
            self.do_requested.emit(do_actions)

    @Slot(int, float)
    def _on_reply_complete(self, generation: int, completed_at: float) -> None:
        timing = self._answer_timing
        if self._is_current(generation) and timing is not None and timing.generation == generation:
            timing.completed_at = completed_at
            self._log_timing_when_known()

    def _note_first_sound(self) -> None:
        timing = self._answer_timing
        if timing is not None and timing.generation == self._generation and timing.first_sound_at is None:
            timing.first_sound_at = self._monotonic()
            self._log_timing_when_known()

    def _log_timing_when_known(self) -> None:
        """Log the answer's timing as one line once its first sound and "reply complete" are both known."""
        timing, question_ended_at = self._answer_timing, self._question_ended_at
        if timing is None or timing.first_sound_at is None or timing.completed_at is None:
            return
        self._answer_timing = None
        if question_ended_at is None:
            return
        requested_at = timing.requested_at
        logger.info(
            "answer timing: spoken part %.1f s, audio %.1f s, playback requested %.1f s, first sound %.1f s, "
            "reply complete %.1f s",
            (timing.spoken_part_at if timing.spoken_part_at is not None else requested_at) - question_ended_at,
            (timing.audio_at if timing.audio_at is not None else requested_at) - question_ended_at,
            requested_at - question_ended_at,
            timing.first_sound_at - question_ended_at,
            timing.completed_at - question_ended_at,
        )

    @Slot(int)
    def _on_too_slow(self, generation: int) -> None:
        """Still no full sentence long after the holding line: say TOO_SLOW_LINE in the Windows voice (or show it)
        and end the answer. Nothing goes into the history."""
        if not self._is_current(generation) or self.state is not CompanionState.PROCESSING:
            return
        if self._holding_generation == generation:
            # Stop the holding line while still PROCESSING, so its "finished" doesn't end the notice below.
            self._holding_generation = None
            self._player.stop()
        self._speaking_reply = None
        speak_text = getattr(self._player, "speak_text", None)
        if speak_text is None:
            self._set_state(CompanionState.IDLE)
            self.notice.emit(TOO_SLOW_LINE)
            return
        self._fallback_text = TOO_SLOW_LINE  # shown if the Windows voice fails
        self._heard_fraction = 0.0
        self._set_state(CompanionState.RESPONDING)  # Esc stops it; "finished" ends it (with nothing to remember)
        speak_text(TOO_SLOW_LINE)

    @Slot(int)
    def _on_holding_line(self, generation: int) -> None:
        """The deadline came with no full sentence yet: say the holding line in the Windows voice (or show it).

        Clicky stays PROCESSING, so the line ending changes nothing and Esc still drops the coming answer; the line is
        not part of the answer and never goes into the history."""
        if not self._is_current(generation) or self.state is not CompanionState.PROCESSING:
            return
        speak_text = getattr(self._player, "speak_text", None)
        if speak_text is None:
            self.notice.emit(HOLDING_LINE)
            return
        self._holding_generation = generation
        speak_text(HOLDING_LINE)

    @Slot(object)
    def _on_reply_ready(self, reply: CompanionReply) -> None:
        if not self._is_current(reply.generation):
            return
        if reply.remember:
            # From the spoken part only, so task tags after a deadline cut are lost with the cut, like other tags.
            update = parse_task_reply(reply.remembered_text)
            if not update.is_empty():
                self._set_task(apply_task_update(self.task, update))
        if self._holding_generation == reply.generation:
            # The holding line may still be playing. Stop it now, while still PROCESSING: the "finished" a player
            # reports for it must not end (and save) the answer that starts below.
            self._holding_generation = None
            self._player.stop()
        # Playback (or, with no voice, the answer shown as text) is asked for in this call; the player's `started`
        # (handle_playback_started) is the real first sound.
        self._answer_timing = _AnswerTiming(reply.generation, reply.spoken_part_at, reply.audio_at, self._monotonic())
        self.reply_text_changed.emit(reply.spoken_text)
        speak_text = getattr(self._player, "speak_text", None)
        # No Kokoro/ElevenLabs audio because of a voice error, or because the deadline came first: the Windows voice
        # says it instead (if the player has one).
        use_windows_voice = (
            reply.speech_audio is None and (bool(reply.speech_error) or reply.windows_voice) and speak_text is not None
        )
        has_voice = reply.speech_audio is not None or use_windows_voice
        self.visuals_ready.emit(VisualPlan(reply.spoken_text, reply.visual_events, has_voice))
        if reply.point_target is not None:
            self.point_requested.emit(reply.point_target)
        if not has_voice:
            self._answer_timing.first_sound_at = self._answer_timing.requested_at  # shown now
            if reply.remember:  # shown as text in full, so it counts as heard
                self.history.add(reply.transcript, reply.remembered_text)
            self._set_state(CompanionState.IDLE)
            # No voice, so show the answer itself (the cursor shows no reply text while Clicky talks).
            if reply.speech_error:
                self.notice.emit(
                    f"couldn't play the voice: {reply.speech_error}. here's my answer: {reply.spoken_text}"
                )
            elif reply.spoken_text:
                self.notice.emit(reply.spoken_text)
            return
        self._speaking_reply = (reply.transcript, reply.remembered_text) if reply.remember else None
        self._heard_fraction = 0.0
        self._set_state(CompanionState.RESPONDING)
        if use_windows_voice:
            self._fallback_text = reply.spoken_text
            speak_text(reply.spoken_text)
        elif reply.clip_text_lengths:
            self._fallback_text = reply.spoken_text  # shown if a later clip fails and the Windows voice fails too
            self._player.play_clips(reply.speech_audio, list(reply.clip_text_lengths))
        else:
            self._player.play(reply.speech_audio)

    @Slot(int, object)
    def _on_clip_ready(self, generation: int, audio: bytes) -> None:
        if self._is_current(generation) and self.state is CompanionState.RESPONDING:
            self._player.append_clip(audio)

    @Slot(int, str)
    def _on_clips_failed(self, generation: int, rest_text: str) -> None:
        if self._is_current(generation) and self.state is CompanionState.RESPONDING:
            self._player.append_text(rest_text)

    # ----- helpers -----

    def _set_state(self, new_state: CompanionState) -> None:
        if new_state is not self.state:
            self.state = new_state
            self.state_changed.emit(new_state.value)

    def _set_task(self, new_task: TaskState | None) -> None:
        if new_task != self.task:
            self.task = new_task
            self.task_changed.emit(new_task)

    def _stop_microphone(self) -> None:
        microphone, self._microphone = self._microphone, None
        if microphone is not None:
            try:
                microphone.stop()
            except Exception:
                logger.exception("Microphone failed to stop")

    def _remember_heard(self, fraction: float) -> None:
        """Save the reply being spoken, up to `fraction` of it; a cut-off reply ends with CUT_OFF_MARKER."""
        speaking_reply, self._speaking_reply = self._speaking_reply, None
        if speaking_reply is None:
            return
        transcript, remembered_text = speaking_reply
        heard = heard_part(remembered_text, fraction)
        if heard and fraction < 1.0:
            heard = f"{heard} {CUT_OFF_MARKER}"
        self.history.add(transcript, heard)

    def _abort_current_interaction(self) -> None:
        # Before player.stop(): stopping reports "finished", which would otherwise save the whole reply as heard.
        self._remember_heard(self._heard_fraction)
        # Before player.stop(): stopping reports "finished", which would otherwise flush every pending mark.
        self.interrupted.emit()
        self._stop_microphone()
        self._audio_queue = None
        future, self._interaction_future = self._interaction_future, None
        if future is not None and not future.done():
            future.cancel()
        self._player.stop()
        # Bump the generation so anything still in flight is ignored.
        self._generation += 1


async def _cancel_quietly(session: TranscriptionSession) -> None:
    try:
        await session.cancel()
    except Exception:
        logger.debug("Ignoring error while cancelling transcription", exc_info=True)
