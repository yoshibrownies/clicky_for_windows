"""The task panel: a small pinned window with the task checklist and the copy / open / read buttons.

It shows the goal, the steps (done ones ticked and greyed, the current one bold with "you'll see: ..." under it),
Done / Repeat / Back, and one row per action from the newest reply that had any. It is the only place a side effect
can start, and only from a click: copying, opening and asking to read happen inside the `press_*` methods, which the
mouse handlers call, and an Open target is checked again at click time.

The GUI thread never touches the disk (a slow or disconnected drive would freeze Clicky): every check that needs
only the text runs at once, and the rest (does it exist, is it a folder) runs in a background worker. Results come
back through a queued Qt signal, each tagged with a token, and land only if that token is still the row's newest
check, so a result for an older reply, or for a row that was rebuilt or hidden, is dropped.

Like the follow-up chips it takes clicks but never keyboard focus, is excluded from screen capture and docks at the
bottom-right of the screen under the cursor, growing upward. Drag it by its title bar; the x closes it. Its only
timers are one-shot: the "Copied" flash and the hide after a finished task or for loose actions.
"""

from __future__ import annotations

import collections
import itertools
import logging
import threading
import time
import weakref
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QFileDialog, QWidget

from clicky.actions import (
    CHOOSE_TARGET,
    COPY_HOW_WORDS,
    Action,
    OpenTarget,
    check_local_open_target,
    expand_user_path,
    has_short_name_component,
    looks_like_network_path,
    resolve_open_target_text,
    safe_local_path,
)
from clicky.fonts import mono_font, ui_font
from clicky.handwriting import wrap_text
from clicky.overlay import exclude_window_from_capture
from clicky.tasks import TaskState

logger = logging.getLogger(__name__)

PANEL_WIDTH = 340  # the paper; the window adds SHADOW on every side
SHADOW = 10
DOCK_MARGIN = 6  # from the screen's work-area edge to the window (the paper sits SHADOW further in)
MAX_HEIGHT_FRACTION = 0.7
TITLE_BAR_HEIGHT = 36
CLOSE_BUTTON_SIZE = 22
PADDING_X = 16
PADDING_TOP = 12
PADDING_BOTTOM = 14
STEP_LINE_HEIGHT = 22
SMALL_LINE_HEIGHT = 18
MONO_LINE_HEIGHT = 17
STEP_MARKER_DIAMETER = 20
STEP_MARKER_GAP = 10
STEP_GAP = 4
BUTTON_HEIGHT = 28
BUTTON_PADDING_X = 13
BUTTON_GAP = 8
SECTION_GAP = 12
ROW_GAP = 14
COPY_BOX_PADDING = 7
MAX_COPY_LINES_SHOWN = 8
WHEEL_PIXELS_PER_NOTCH = 40
COPIED_FLASH_SECONDS = 1.5
LEAVE_GRACE_SECONDS = 3.0  # a hide that came due while hovered happens this long after the pointer leaves
DEFAULT_LOOSE_HIDE_SECONDS = 120.0
DEFAULT_FINISHED_LINGER_SECONDS = 20.0
NO_TASK_TITLE = "clicky's buttons"
STEP_COMMANDS = ("done", "repeat", "back")
STEP_BUTTON_LABELS = {"done": "Done", "repeat": "Repeat", "back": "Back"}
CHECKING_TEXT = "checking…"
TOO_SLOW_TEXT = "took too long — try again"
SHORT_NAME_TEXT = "a short (8.3) name: Clicky won't read it"
MAX_CHECK_THREADS = 3  # one stuck on a dead drive leaves others for the rest
CHECK_THREAD_IDLE_SECONDS = 30.0  # an idle worker thread ends after this
OPEN_CLICK_FEEDBACK_SECONDS = 0.2  # an Open click still being checked after this shows "checking…"
OPEN_CLICK_TIMEOUT_SECONDS = 5.0  # an Open click's check answering later than this opens nothing
CHECK_FAILED_TARGET = OpenTarget(False, "", "", reason="couldn't check")

# run_in_background(work, done): run `work()` off the GUI thread, then `done(result)` on the GUI thread.
BackgroundRunner = Callable[[Callable[[], Any], Callable[[Any], None]], None]

PAPER_COLOR = QColor(238, 243, 238)
TITLE_BAR_COLOR = QColor(213, 224, 214)
TITLE_TEXT_COLOR = QColor(62, 76, 68)
INK_COLOR = QColor(31, 41, 51)
SOFT_INK_COLOR = QColor(84, 97, 92)
GREY_COLOR = QColor(150, 160, 155)
GREEN = QColor(47, 158, 103)
BUTTON_FILL = QColor(208, 234, 216)
BUTTON_FILL_HOVER = QColor(186, 224, 199)
BUTTON_BORDER = QColor(47, 158, 103)
BUTTON_TEXT = QColor(28, 61, 44)
DISABLED_FILL = QColor(226, 231, 228)
DISABLED_BORDER = QColor(190, 198, 194)
COPY_BOX_FILL = QColor(255, 255, 255, 190)
COPY_BOX_BORDER = QColor(200, 214, 204)
DIVIDER_COLOR = QColor(205, 215, 208)

ButtonKey = tuple[str, object]  # ("step", "done") | ("action", index) | ("choose", index)


@dataclass
class _Text:
    rect: QRectF
    text: str
    font: str  # a key of TaskPanel._fonts
    color: QColor
    scrolls: bool


@dataclass
class _Shape:
    kind: str  # "marker-done" | "marker-current" | "marker-todo" | "bar" | "box" | "divider"
    rect: QRectF
    scrolls: bool
    label: str = ""


@dataclass
class _Button:
    key: ButtonKey
    rect: QRectF  # widget coordinates before scrolling
    label: str
    enabled: bool
    scrolls: bool


def _default_copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def _default_open_url(url: QUrl) -> bool:
    return QDesktopServices.openUrl(url)


def _default_choose_file() -> str | None:
    path, _ = QFileDialog.getOpenFileName(None, "Choose a file for Clicky to read")
    return path or None


def _default_choose_folder() -> str | None:
    return QFileDialog.getExistingDirectory(None, "Choose a folder for Clicky to read") or None


def read_target_text_state(target: str) -> tuple[str, Path | None]:
    """Decided on the text alone, never touching the disk: ("choose", None) for `?`; ("network", None) for UNC,
    `\\??\\` and device paths; ("unsafe", None) for relative and drive-relative ones; ("short", None) for an 8.3
    short name (the reader refuses those too); else ("local", path) for a drive-absolute path whose existence
    `check_read_target` looks up off the GUI thread."""
    text = target.strip()
    if text == CHOOSE_TARGET:
        return "choose", None
    path = safe_local_path(text)  # before any disk access: a tag alone must never reach a network share
    if path is None:
        network = looks_like_network_path(text) or looks_like_network_path(expand_user_path(text))
        return ("network" if network else "unsafe"), None
    if has_short_name_component(path):
        return "short", None
    return "local", path


def check_read_target(path: Path) -> str:
    """ "found" or "missing". Can block on a slow or disconnected drive: background worker only."""
    try:
        return "found" if path.exists() else "missing"
    except (OSError, ValueError):
        return "missing"


def _read_check_work(path: Path) -> Callable[[], str]:
    return lambda: check_read_target(path)  # looked up when it runs, so tests can swap the checker


def _open_check_work(path: Path) -> Callable[[], OpenTarget]:
    return lambda: check_local_open_target(path)


def _guarded(work: Callable[[], Any], fallback: Any) -> Callable[[], Any]:
    """`work`, but a bug in it gives `fallback` (logged) instead of leaving its row waiting forever."""

    def run() -> Any:
        try:
            return work()
        except Exception:
            logger.exception("A task panel disk check failed")
            return fallback

    return run


# Panels by key, held weakly: only (key, token, result) cross threads, so no worker ever keeps a panel alive.
_panels: weakref.WeakValueDictionary[int, TaskPanel] = weakref.WeakValueDictionary()
_panel_keys = itertools.count(1)


class _ResultRelay(QObject):
    """Lives on the GUI thread for the whole run; a worker emits `ready`, and the queued connection hands the result
    to its panel on the GUI thread. Never deleted, so a worker that finishes late always emits to a live object."""

    ready = Signal(object, object, object)  # panel key, check token, result

    def __init__(self) -> None:
        super().__init__(None)
        self.ready.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def _deliver(self, panel_key: object, token: object, result: object) -> None:
        panel = _panels.get(panel_key)  # type: ignore[arg-type]
        if panel is None or not shiboken6.isValid(panel):
            logger.debug("Dropped a task panel check result: the panel is gone")
            return
        try:
            panel._deliver_check(token, result)  # type: ignore[arg-type]
        except Exception:
            logger.exception("Handling a task panel check failed")


def _worker_job(relay: _ResultRelay, work: Callable[[], Any], panel_key: int, token: int) -> Callable[[], None]:
    """What a worker thread runs: plain data in, a signal out. It holds no panel and no Qt object but the relay."""

    def job() -> None:
        relay.ready.emit(panel_key, token, work())

    return job


_relay: _ResultRelay | None = None


def _result_relay() -> _ResultRelay:
    """The one relay, made on first use (always from the GUI thread: a TaskPanel's constructor)."""
    global _relay
    if _relay is None:
        _relay = _ResultRelay()
    return _relay


class _DiskCheckWorker:
    """Up to MAX_CHECK_THREADS daemon threads run queued disk checks in order. Daemon threads, not a
    ThreadPoolExecutor: Python joins executor threads at exit, so a stat stuck on a dead network drive would hold up
    quitting. `cancel_pending` drops checks not yet started and never waits for a running one."""

    def __init__(self, max_threads: int = MAX_CHECK_THREADS) -> None:
        self._max_threads = max_threads
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._jobs: collections.deque[Callable[[], None]] = collections.deque()
        self._threads = 0
        self._idle = 0

    def submit(self, job: Callable[[], None]) -> None:
        with self._lock:
            self._jobs.append(job)
            if self._idle:
                self._wake.notify()
            if len(self._jobs) > self._idle and self._threads < self._max_threads:
                self._threads += 1
                threading.Thread(target=self._run, name="clicky-task-panel-check", daemon=True).start()

    def cancel_pending(self) -> None:
        with self._lock:
            self._jobs.clear()

    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._jobs:
                    self._idle += 1
                    woken = self._wake.wait(CHECK_THREAD_IDLE_SECONDS)
                    self._idle -= 1
                    if not woken and not self._jobs:
                        self._threads -= 1
                        return
                job = self._jobs.popleft()
            try:
                job()
            except Exception:
                logger.exception("A task panel disk check failed")
            job = None  # don't hold the finished job (and what it closed over) while waiting for the next one


class TaskPanel(QWidget):
    step_command = Signal(str)  # "done" | "repeat" | "back"
    read_requested = Signal(str)  # a path to read (as written, or as chosen)
    task_closed = Signal()  # the x was clicked while a task was active
    appeared = Signal()
    area_changed = Signal(object)  # QRect (global) while visible, None when hidden

    def __init__(
        self,
        *,
        copy_text: Callable[[str], None] | None = None,
        open_url: Callable[[QUrl], bool] | None = None,
        choose_file: Callable[[], str | None] | None = None,
        choose_folder: Callable[[], str | None] | None = None,
        loose_hide_seconds: float = DEFAULT_LOOSE_HIDE_SECONDS,
        finished_linger_seconds: float = DEFAULT_FINISHED_LINGER_SECONDS,
        run_in_background: BackgroundRunner | None = None,
    ) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setWindowTitle("Clicky's task panel")
        self._copy_text = copy_text or _default_copy_text
        self._open_url = open_url or _default_open_url
        self._choose_file = choose_file or _default_choose_file
        self._choose_folder = choose_folder or _default_choose_folder
        self._loose_hide_seconds = loose_hide_seconds
        self._finished_linger_seconds = finished_linger_seconds
        # An injected runner (tests), or None: the panel's own worker threads plus the relay's queued signal.
        self._run_in_background = run_in_background
        self._worker: _DiskCheckWorker | None = None
        self._panel_key = 0
        if run_in_background is None:
            self._worker = _DiskCheckWorker()
            _result_relay()  # made here, on the GUI thread, before any worker can need it
            self._panel_key = next(_panel_keys)
            _panels[self._panel_key] = self

        self._task: TaskState | None = None
        self._actions: tuple[Action, ...] = ()
        self._open_targets: dict[int, OpenTarget] = {}  # rows whose Open is decided
        self._open_checking: set[int] = set()  # Open rows showing "checking…" (Open disabled)
        self._open_notes: dict[int, str] = {}  # Open rows with a note in place of the target (TOO_SLOW_TEXT)
        self._read_states: dict[int, str] = {}  # choose | network | unsafe | short | checking | found | missing
        self._next_check_token = 0
        self._latest_check: dict[int, int] = {}  # row -> token of its newest background check
        self._open_click_checks: dict[int, tuple[int, float]] = {}  # row -> (token, monotonic click time)
        self._check_callbacks: dict[int, Callable[[Any], None]] = {}  # token -> GUI-side callback (own worker)
        self._copied_index: int | None = None

        self._title = NO_TASK_TITLE
        self._texts: list[_Text] = []
        self._shapes: list[_Shape] = []
        self._buttons: list[_Button] = []
        self._actions_top = 0.0  # where the scrolling actions area starts (widget y)
        self._scroll = 0.0
        self._max_scroll = 0.0

        self._dock_anchor: QPoint | None = None  # global bottom-right the window keeps while it grows
        self._user_anchor: QPoint | None = None  # where you dropped it (this session)
        self._drag_offset: QPoint | None = None
        self._pressed: ButtonKey | None = None
        self._hovered_button: ButtonKey | None = None
        self._close_hovered = False
        self._pointer_inside = False
        self._hide_when_left = False
        self._pending_hide_seconds = 0.0
        self._last_area: QRect | None = None
        self._capture_exclusion_applied = False

        self._fonts = {
            "title": ui_font(14, QFont.Weight.DemiBold),
            "step": ui_font(14, QFont.Weight.Normal),
            "current": ui_font(14, QFont.Weight.DemiBold),
            "small": ui_font(12, QFont.Weight.Normal),
            "header": ui_font(13, QFont.Weight.Medium),
            "button": ui_font(13, QFont.Weight.Medium),
            "marker": ui_font(11, QFont.Weight.DemiBold),
            "mono": mono_font(12, QFont.Weight.Normal),
            "done": ui_font(14, QFont.Weight.DemiBold),
        }
        self._metrics = {key: QFontMetricsF(font) for key, font in self._fonts.items()}

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_hide_due)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._end_copied_flash)
        self._click_feedback_timer = QTimer(self)  # one-shot, only while an Open click is being checked
        self._click_feedback_timer.setSingleShot(True)
        self._click_feedback_timer.timeout.connect(self._show_slow_clicks)
        self.resize(PANEL_WIDTH + 2 * SHADOW, 2 * SHADOW + TITLE_BAR_HEIGHT)

    # ----- public API (GUI thread) -----

    def set_task(self, state: TaskState | None) -> None:
        """Show this task (None: the task ended). A finished task shows all ticked, then hides on its own."""
        previous = self._task
        self._task = state
        self._pressed = None  # a press made on the old buttons must not fire one of the new ones
        if state is None:
            if not self._actions:
                self._hide_all()
                return
            self._schedule_hide(self._loose_hide_seconds)
        elif state.finished:
            if state != previous:
                self._schedule_hide(self._finished_linger_seconds)
        else:
            self._cancel_hide()
        self._refresh()

    def set_actions(self, actions: Sequence[Action]) -> None:
        """The newest reply's actions replace the old ones; a reply with none keeps them. Nothing runs here."""
        actions = tuple(actions)
        if not actions:
            return
        self._pressed = None  # a press on an old row must not fire whatever row now sits at that index
        self._actions = actions
        self._copied_index = None
        self._flash_timer.stop()
        self._forget_checks()  # the old rows' queued checks are dropped, and running ones land nowhere
        self._open_targets, self._open_checking, self._open_notes, self._read_states = {}, set(), {}, {}
        disk_checks: list[tuple[int, Callable[[], Any], Callable[[int, int, Any], None], Any]] = []
        for index, action in enumerate(actions):
            if action.kind == "open":
                decided = resolve_open_target_text(action.payload)  # text only
                if isinstance(decided, OpenTarget):
                    self._open_targets[index] = decided
                else:
                    self._open_checking.add(index)
                    work = _open_check_work(decided)
                    disk_checks.append((index, work, self._on_open_checked, CHECK_FAILED_TARGET))
            elif action.kind == "read":
                state, path = read_target_text_state(action.payload)  # text only
                self._read_states[index] = "checking" if path is not None else state
                if path is not None:
                    disk_checks.append((index, _read_check_work(path), self._on_read_checked, "missing"))
        self._scroll = 0.0
        if not self.has_task():
            self._schedule_hide(self._loose_hide_seconds)
        self._refresh()
        for index, work, on_result, fallback in disk_checks:
            self._run_check(self._new_check_token(index), index, work, on_result, fallback)

    def clear_loose(self) -> None:
        """Clear screen (Esc / tray): hide and drop the actions, unless a task is in progress (that stays)."""
        if not self.has_task():
            self._hide_all()

    def has_task(self) -> bool:
        return self._task is not None and not self._task.finished

    def actions(self) -> tuple[Action, ...]:
        return self._actions

    def press_step(self, kind: str) -> None:
        if kind in STEP_COMMANDS and self.has_task():
            self.step_command.emit(kind)

    def press_action(self, index: int) -> None:
        """The Copy / Open / Read button of action `index` was clicked: the only place these happen."""
        if not 0 <= index < len(self._actions):
            return
        action = self._actions[index]
        if action.kind == "copy":
            try:
                self._copy_text(action.payload)
            except Exception:
                logger.exception("Copying to the clipboard failed")
                return
            self._copied_index = index
            self._flash_timer.start(int(COPIED_FLASH_SECONDS * 1000))
            self._refresh_layout()
        elif action.kind == "open":
            # Checked again: it may have changed since the reply. The text part now, the disk part in the background.
            decided = resolve_open_target_text(action.payload)
            if isinstance(decided, OpenTarget):
                self._set_open_target(index, decided)
                self._open_if_ok(action, decided)
                return
            if index in self._open_click_checks:
                return  # this row's last click is still being checked
            if self._open_notes.pop(index, None) is not None:
                self._refresh_layout()
            token = self._new_check_token(index)
            # Recorded before running: a synchronous runner delivers at once.
            self._open_click_checks[index] = (token, time.monotonic())
            self._run_check(token, index, _open_check_work(decided), self._on_open_checked, CHECK_FAILED_TARGET)
            if index in self._open_click_checks and not self._click_feedback_timer.isActive():
                self._click_feedback_timer.start(int(OPEN_CLICK_FEEDBACK_SECONDS * 1000))
        elif action.kind == "read":
            # No disk access here: the reader checks everything again in its own worker thread.
            if read_target_text_state(action.payload)[0] == "local":
                self.read_requested.emit(action.payload)

    def press_choose(self, index: int) -> None:
        """Choose... of a read action whose path is missing (or `?`): a file picker when it looks like a file."""
        if not 0 <= index < len(self._actions) or self._actions[index].kind != "read":
            return
        action = self._actions[index]
        state, _ = read_target_text_state(action.payload)
        if state == "local" and self._read_states.get(index) == "found":
            return
        looks_like_file = False
        if state != "choose":
            try:
                looks_like_file = bool(expand_user_path(action.payload).suffix)
            except (OSError, ValueError):
                looks_like_file = False
        try:
            chosen = self._choose_file() if looks_like_file else self._choose_folder()
        except Exception:
            logger.exception("The file picker failed")
            return
        if chosen:
            self.read_requested.emit(str(chosen))

    def press_close(self) -> None:
        """The x: ends a task in progress (no question asked, no model call) and hides the panel."""
        had_task = self.has_task()
        self._hide_all()
        if had_task:
            self.task_closed.emit()

    # Small read-only helpers (tests, and the app if it ever needs them).

    def button_rect(self, key: ButtonKey) -> QRectF | None:
        """Where button `key` is drawn now (widget coordinates, after scrolling), None if it isn't shown."""
        button = self._button(key)
        return None if button is None else self._visible_rect(button)

    def button_enabled(self, key: ButtonKey) -> bool:
        button = self._button(key)
        return button is not None and button.enabled

    def button_label(self, key: ButtonKey) -> str | None:
        button = self._button(key)
        return None if button is None else button.label

    def close_button_rect(self) -> QRectF:
        paper = self._paper_rect()
        return QRectF(
            paper.right() - CLOSE_BUTTON_SIZE - 9,
            paper.top() + (TITLE_BAR_HEIGHT - CLOSE_BUTTON_SIZE) / 2,
            CLOSE_BUTTON_SIZE,
            CLOSE_BUTTON_SIZE,
        )

    def shown_texts(self) -> list[str]:
        """Every line of text the panel draws now (after eliding), top to bottom."""
        return [text.text for text in self._texts]

    def max_scroll(self) -> float:
        return self._max_scroll

    def timers(self) -> tuple[QTimer, ...]:
        return (self._hide_timer, self._flash_timer, self._click_feedback_timer)

    # ----- lifecycle -----

    def _schedule_hide(self, seconds: float) -> None:
        self._hide_when_left = False
        self._pending_hide_seconds = seconds
        self._hide_timer.start(max(0, int(seconds * 1000)))

    def _cancel_hide(self) -> None:
        self._hide_when_left = False
        self._hide_timer.stop()

    def _on_hide_due(self) -> None:
        if self.has_task():
            return
        if self._pointer_inside:
            self._hide_when_left = True  # never pull it away from under the pointer
            return
        self._hide_all()

    def _end_copied_flash(self) -> None:
        self._copied_index = None
        self._refresh_layout()

    def _hide_all(self) -> None:
        self._task = None
        self._actions = ()
        self._open_targets = {}
        self._open_checking = set()
        self._open_notes = {}
        self._read_states = {}
        self._forget_checks()  # a late result neither redraws nor opens anything
        self._copied_index = None
        self._scroll = 0.0
        self._pressed = None
        self._drag_offset = None
        self._hovered_button = None
        self._hide_when_left = False
        self._hide_timer.stop()
        self._flash_timer.stop()
        if self.isVisible():
            self.hide()

    # ----- background disk checks (results arrive on the GUI thread) -----

    def _new_check_token(self, index: int) -> int:
        self._next_check_token += 1
        self._latest_check[index] = self._next_check_token
        return self._next_check_token

    def _run_check(
        self,
        token: int,
        index: int,
        work: Callable[[], Any],
        on_result: Callable[[int, int, Any], None],
        fallback: Any,
    ) -> None:
        """Run `work` (a disk check) off the GUI thread; `on_result(token, index, result)` follows on the GUI thread.
        With the panel's own worker only (key, token, result) cross threads: the callback stays here, keyed by
        token, so a worker never holds the panel."""
        guarded = _guarded(work, fallback)

        def done(result: Any) -> None:
            on_result(token, index, result)

        if self._run_in_background is not None:
            self._run_in_background(guarded, done)
        elif self._worker is not None:
            self._check_callbacks[token] = done
            self._worker.submit(_worker_job(_result_relay(), guarded, self._panel_key, token))

    def _deliver_check(self, token: int, result: Any) -> None:
        """A result from the panel's own worker, on the GUI thread (via `_ResultRelay`)."""
        callback = self._check_callbacks.pop(token, None)
        if callback is not None:  # gone when the check was forgotten
            callback(result)

    def _is_current(self, token: int, index: int) -> bool:
        """A result counts only while it answers this row's newest check (new replies and hiding forget them all)."""
        if self._latest_check.get(index) != token:
            return False
        del self._latest_check[index]
        return True

    def _forget_checks(self) -> None:
        """Every check so far stops mattering: queued ones never run, running ones land nowhere."""
        if self._worker is not None:
            self._worker.cancel_pending()
        self._latest_check.clear()
        self._open_click_checks.clear()
        self._check_callbacks.clear()
        self._click_feedback_timer.stop()

    def _on_read_checked(self, token: int, index: int, state: str) -> None:
        if not self._is_current(token, index) or self._read_states.get(index) == state:
            return
        self._read_states[index] = state
        self._refresh_layout()

    def _on_open_checked(self, token: int, index: int, target: OpenTarget) -> None:
        if not self._is_current(token, index):
            return
        click = self._open_click_checks.get(index)
        clicked = click is not None and click[0] == token
        too_late = False
        if click is not None and clicked:
            del self._open_click_checks[index]
            too_late = time.monotonic() - click[1] > OPEN_CLICK_TIMEOUT_SECONDS
        if too_late and target.ok:
            self._open_notes[index] = TOO_SLOW_TEXT  # opening it now would surprise you: click again
        self._set_open_target(index, target, force_layout=too_late)
        if too_late:
            logger.info(
                "Not opening %r: the check took longer than %ss",
                self._actions[index].payload,
                OPEN_CLICK_TIMEOUT_SECONDS,
            )
        elif clicked:
            self._open_if_ok(self._actions[index], target)

    def _show_slow_clicks(self) -> None:
        """The one-shot timer: an Open click still being checked after OPEN_CLICK_FEEDBACK_SECONDS shows "checking…"
        (a fast disk answers first, so nothing flickers)."""
        now = time.monotonic()
        changed = False
        next_due: float | None = None
        for index, (_, clicked_at) in self._open_click_checks.items():
            left = OPEN_CLICK_FEEDBACK_SECONDS - (now - clicked_at)
            if left <= 0.005:
                if index not in self._open_checking:
                    self._open_checking.add(index)
                    changed = True
            else:
                next_due = left if next_due is None else min(next_due, left)
        if next_due is not None:
            self._click_feedback_timer.start(max(1, int(next_due * 1000)))
        if changed:
            self._refresh_layout()

    def _set_open_target(self, index: int, target: OpenTarget, *, force_layout: bool = False) -> None:
        if force_layout or index in self._open_checking or self._open_targets.get(index) != target:
            self._open_checking.discard(index)
            self._open_targets[index] = target
            self._refresh_layout()

    def _open_if_ok(self, action: Action, target: OpenTarget) -> None:
        if not target.ok:
            logger.info("Not opening %r: %s", action.payload, target.reason)
            return
        url = QUrl.fromLocalFile(target.url) if target.is_local else QUrl(target.url)
        try:
            if not self._open_url(url):
                logger.warning("Windows couldn't open %s", target.display)
        except Exception:
            logger.exception("Opening %s failed", target.display)

    def _refresh(self) -> None:
        if self._task is None and not self._actions:
            self._hide_all()
            return
        was_visible = self.isVisible()
        if not was_visible:
            self._choose_dock()
        self._relayout()
        self._place()
        if not was_visible:
            self.show()
            if not self._capture_exclusion_applied:
                self._capture_exclusion_applied = exclude_window_from_capture(int(self.winId()))
            self.appeared.emit()
        self._emit_area(self.isVisible())
        self.update()

    def _refresh_layout(self) -> None:
        if self.isVisible():
            self._relayout()
            self._place()
            self.update()

    # ----- placement -----

    def _screen_at(self, point: QPoint):
        return QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()

    def _choose_dock(self) -> None:
        """Coming up: where you last dropped it, else the bottom-right of the screen under the cursor."""
        if self._user_anchor is not None and QGuiApplication.screenAt(self._user_anchor) is not None:
            self._dock_anchor = QPoint(self._user_anchor)
            return
        self._user_anchor = None
        screen = self._screen_at(QCursor.pos())
        if screen is None:
            self._dock_anchor = None
            return
        available = screen.availableGeometry()
        self._dock_anchor = available.bottomRight() - QPoint(DOCK_MARGIN, DOCK_MARGIN)

    def _height_cap(self) -> int:
        anchor = self._dock_anchor or self.geometry().center()
        screen = self._screen_at(anchor)
        if screen is None:
            return 900
        return int(screen.availableGeometry().height() * MAX_HEIGHT_FRACTION)

    def _place(self) -> None:
        """Keep the bottom-right corner on the anchor, so the panel grows upward."""
        if self._dock_anchor is None or self._drag_offset is not None:
            return
        x = self._dock_anchor.x() - self.width() + 1
        y = self._dock_anchor.y() - self.height() + 1
        screen = self._screen_at(self._dock_anchor)
        if screen is not None:
            available = screen.availableGeometry()
            x = max(available.left(), min(x, available.right() - self.width() + 1))
            y = max(available.top(), min(y, available.bottom() - self.height() + 1))
        if QPoint(x, y) != self.pos():
            self.move(x, y)

    def _paper_rect(self) -> QRectF:
        return QRectF(SHADOW, SHADOW, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW)

    def _global_area(self) -> QRect:
        top_left = self.geometry().topLeft() + QPoint(SHADOW, SHADOW)
        return QRect(top_left, QSize(self.width() - 2 * SHADOW, self.height() - 2 * SHADOW))

    def _emit_area(self, visible: bool) -> None:
        area = self._global_area() if visible else None
        if area is None and self._last_area is None:
            return
        if area is not None and self._last_area is not None and area == self._last_area:
            return
        self._last_area = area
        self.area_changed.emit(area)

    # ----- layout: a list of texts, shapes and buttons in widget coordinates -----

    def _relayout(self) -> None:
        self._pressed = None  # buttons are rebuilt: a press only counts on the button it started on
        self._texts, self._shapes, self._buttons = [], [], []
        left = SHADOW + PADDING_X
        width = PANEL_WIDTH - 2 * PADDING_X
        self._title = self._task.goal if self._task is not None else NO_TASK_TITLE
        y = float(SHADOW + TITLE_BAR_HEIGHT + PADDING_TOP)
        if self._task is not None:
            y = self._layout_task(self._task, left, width, y)
            if self._actions:
                y += SECTION_GAP
                self._shapes.append(_Shape("divider", QRectF(left, y, width, 1), False))
                y += SECTION_GAP
        self._actions_top = y
        for index, action in enumerate(self._actions):
            if index:
                y += ROW_GAP
            y = self._layout_action(index, action, left, width, y)
        natural = int(y + PADDING_BOTTOM + SHADOW + 0.999)
        fixed = int(self._actions_top + PADDING_BOTTOM + SHADOW + 2 * BUTTON_HEIGHT)
        height = max(min(natural, self._height_cap()), min(natural, fixed))
        self._max_scroll = float(max(0, natural - height))
        self._scroll = max(0.0, min(self._scroll, self._max_scroll))
        if self.height() != height or self.width() != PANEL_WIDTH + 2 * SHADOW:
            self.resize(PANEL_WIDTH + 2 * SHADOW, height)

    def _wrap(self, text: str, font: str, width: float) -> list[str]:
        return wrap_text(text, self._metrics[font].horizontalAdvance, width) or [text]

    def _layout_task(self, task: TaskState, left: float, width: float, y: float) -> float:
        text_left = left + STEP_MARKER_DIAMETER + STEP_MARKER_GAP
        text_width = width - STEP_MARKER_DIAMETER - STEP_MARKER_GAP
        for index, step in enumerate(task.steps):
            if task.finished or index < task.current:
                state, font, color = "done", "step", GREY_COLOR
            elif index == task.current:
                state, font, color = "current", "current", INK_COLOR
            else:
                state, font, color = "todo", "step", INK_COLOR
            row_top = y
            marker_top = y + (STEP_LINE_HEIGHT - STEP_MARKER_DIAMETER) / 2
            marker = QRectF(left, marker_top, STEP_MARKER_DIAMETER, STEP_MARKER_DIAMETER)
            self._shapes.append(_Shape(f"marker-{state}", marker, False, str(index + 1)))
            for line in self._wrap(step, font, text_width):
                self._texts.append(_Text(QRectF(text_left, y, text_width, STEP_LINE_HEIGHT), line, font, color, False))
                y += STEP_LINE_HEIGHT
            if state == "current" and task.check:
                for line in self._wrap(f"you'll see: {task.check}", "small", text_width):
                    rect = QRectF(text_left, y, text_width, SMALL_LINE_HEIGHT)
                    self._texts.append(_Text(rect, line, "small", SOFT_INK_COLOR, False))
                    y += SMALL_LINE_HEIGHT
            if state == "current":
                self._shapes.append(_Shape("bar", QRectF(left - 9, row_top + 1, 3, y - row_top - 2), False))
            y += STEP_GAP
        if task.finished:
            text = f"done · {task.finished_text}" if task.finished_text else "done"
            for line in self._wrap(text, "done", width):
                self._texts.append(_Text(QRectF(left, y + 2, width, STEP_LINE_HEIGHT), line, "done", GREEN, False))
                y += STEP_LINE_HEIGHT
            return y + 2
        y += 6
        x = left
        for command in STEP_COMMANDS:
            label = STEP_BUTTON_LABELS[command]
            button_width = self._metrics["button"].horizontalAdvance(label) + 2 * BUTTON_PADDING_X
            rect = QRectF(x, y, button_width, BUTTON_HEIGHT)
            self._buttons.append(_Button(("step", command), rect, label, True, False))
            x += button_width + BUTTON_GAP
        return y + BUTTON_HEIGHT

    def _row_buttons(self, index: int, action: Action) -> list[tuple[ButtonKey, str, bool, tuple[str, ...]]]:
        """(key, label, enabled, labels it may show, for a steady width) for each button of a row, left to right."""
        if action.kind == "copy":
            label = "Copied" if self._copied_index == index else "Copy"
            return [(("action", index), label, True, ("Copy", "Copied"))]
        if action.kind == "open":
            target = self._open_targets.get(index)
            enabled = index not in self._open_checking and bool(target and target.ok)
            return [(("action", index), "Open", enabled, ("Open",))]
        state = self._read_states.get(index, "missing")
        buttons: list[tuple[ButtonKey, str, bool, tuple[str, ...]]] = []
        if state in ("checking", "found", "missing"):  # reading a missing file sends the not-found report
            buttons.append((("action", index), "Read", True, ("Read",)))
        if state not in ("checking", "found"):
            buttons.append((("choose", index), "Choose…", True, ("Choose…",)))
        return buttons

    def _row_header_and_notes(self, index: int, action: Action) -> tuple[str, Qt.TextElideMode, list[tuple]]:
        """The row's header text, how to elide it, and its small lines as (text, color)."""
        if action.kind == "copy":
            how = COPY_HOW_WORDS.get(action.how, COPY_HOW_WORDS["paste"])
            return f"copy · {action.label}", Qt.TextElideMode.ElideRight, [(how, SOFT_INK_COLOR)]
        if action.kind == "open":
            target = self._open_targets.get(index)
            if index in self._open_checking:
                note = (CHECKING_TEXT, GREY_COLOR)
            elif index in self._open_notes:
                note = (self._open_notes[index], GREY_COLOR)
            elif target is not None and target.ok:
                note = (target.display, SOFT_INK_COLOR)
            else:
                note = (f"can't open: {target.reason if target else 'not checked'}", GREY_COLOR)
            return f"open · {action.label}", Qt.TextElideMode.ElideRight, [note]
        state = self._read_states.get(index, "missing")
        if state == "choose":
            return "read · a folder you choose", Qt.TextElideMode.ElideRight, []
        # The header names the file or folder; the whole path, as written, goes on its own full-width line.
        name = PureWindowsPath(action.payload.strip().strip("\"'")).name or action.payload
        # Always a status line under the path (blank once found), so a row keeps its height when its check lands.
        status = {
            "checking": CHECKING_TEXT,
            "missing": "not found",
            "network": "a network path: Clicky won't read it",
            "unsafe": "not a full path (C:\\...): Clicky won't read it",
            "short": SHORT_NAME_TEXT,
        }.get(state, "")
        notes = [(action.payload, SOFT_INK_COLOR), (status, GREY_COLOR)]
        return f"read · {name}", Qt.TextElideMode.ElideMiddle, notes

    def _layout_action(self, index: int, action: Action, left: float, width: float, y: float) -> float:
        buttons = self._row_buttons(index, action)
        widths = [
            max(self._metrics["button"].horizontalAdvance(text) for text in labels) + 2 * BUTTON_PADDING_X
            for _, _, _, labels in buttons
        ]
        x = left + width - (sum(widths) + BUTTON_GAP * max(0, len(widths) - 1))
        header_width = max(40.0, x - left - BUTTON_GAP)
        for (key, label, enabled, _), button_width in zip(buttons, widths, strict=True):
            self._buttons.append(_Button(key, QRectF(x, y, button_width, BUTTON_HEIGHT), label, enabled, True))
            x += button_width + BUTTON_GAP
        header, elide, notes = self._row_header_and_notes(index, action)
        header = self._metrics["header"].elidedText(header, elide, header_width)
        disabled_open = action.kind == "open" and not buttons[0][2] and index not in self._open_checking
        header_color = GREY_COLOR if disabled_open else INK_COLOR
        self._texts.append(_Text(QRectF(left, y, header_width, BUTTON_HEIGHT), header, "header", header_color, True))
        y += BUTTON_HEIGHT + 1
        for text, color in notes:
            if text:  # a blank line still takes its height
                shown = self._metrics["small"].elidedText(text, Qt.TextElideMode.ElideMiddle, width)
                self._texts.append(_Text(QRectF(left, y, width, SMALL_LINE_HEIGHT), shown, "small", color, True))
            y += SMALL_LINE_HEIGHT
        if action.kind == "copy":
            y = self._layout_copy_box(action.payload, left, width, y + 3)
        return y

    def _layout_copy_box(self, payload: str, left: float, width: float, y: float) -> float:
        lines = payload.replace("\t", "    ").splitlines() or [""]
        shown = lines[:MAX_COPY_LINES_SHOWN]
        box_height = len(shown) * MONO_LINE_HEIGHT + 2 * COPY_BOX_PADDING
        self._shapes.append(_Shape("box", QRectF(left, y, width, box_height), True))
        inner_width = width - 2 * COPY_BOX_PADDING
        line_y = y + COPY_BOX_PADDING
        for line in shown:
            text = self._metrics["mono"].elidedText(line, Qt.TextElideMode.ElideRight, inner_width)
            rect = QRectF(left + COPY_BOX_PADDING, line_y, inner_width, MONO_LINE_HEIGHT)
            self._texts.append(_Text(rect, text, "mono", INK_COLOR, True))
            line_y += MONO_LINE_HEIGHT
        y += box_height
        hidden = len(lines) - len(shown)
        if hidden > 0:
            more = f"… {hidden} more line{'s' if hidden != 1 else ''}"
            self._texts.append(_Text(QRectF(left, y + 2, width, SMALL_LINE_HEIGHT), more, "small", GREY_COLOR, True))
            y += SMALL_LINE_HEIGHT + 2
        return y

    # ----- hit testing -----

    def _actions_clip(self) -> QRectF:
        paper = self._paper_rect()
        top = self._actions_top - 4
        return QRectF(paper.left(), top, paper.width(), paper.bottom() - PADDING_BOTTOM / 2 - top)

    def _visible_rect(self, button: _Button) -> QRectF | None:
        if not button.scrolls:
            return QRectF(button.rect)
        rect = button.rect.translated(0, -self._scroll)
        clip = self._actions_clip()
        return rect if clip.contains(rect.center()) else None

    def _button(self, key: ButtonKey) -> _Button | None:
        return next((button for button in self._buttons if button.key == key), None)

    def _button_at(self, point: QPointF) -> _Button | None:
        for button in self._buttons:
            rect = self._visible_rect(button)
            if (
                rect is not None
                and rect.contains(point)
                and (not button.scrolls or self._actions_clip().contains(point))
            ):
                return button
        return None

    def _title_bar_rect(self) -> QRectF:
        paper = self._paper_rect()
        return QRectF(paper.left(), paper.top(), paper.width(), TITLE_BAR_HEIGHT)

    def _click(self, key: ButtonKey) -> None:
        kind, value = key
        if kind == "step":
            self.press_step(str(value))
        elif kind == "action" and isinstance(value, int):
            self.press_action(value)
        elif kind == "choose" and isinstance(value, int):
            self.press_choose(value)

    # ----- mouse: buttons, drag by the title bar, x to close, wheel to scroll -----

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position()
        if self.close_button_rect().contains(position):
            self._pressed = ("close", None)
            return
        button = self._button_at(position)
        if button is not None:
            self._pressed = button.key if button.enabled else None
            return
        if self._title_bar_rect().contains(position):
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        position = event.position()
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return
        close_hovered = self.close_button_rect().contains(position)
        button = self._button_at(position)
        hovered = button.key if button is not None and button.enabled else None
        if hovered != self._hovered_button or close_hovered != self._close_hovered:
            self._hovered_button, self._close_hovered = hovered, close_hovered
            self.update()
        if hovered is not None or close_hovered:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._title_bar_rect().contains(position):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag_offset is not None:
            self._drag_offset = None
            self._user_anchor = self.geometry().bottomRight()
            self._dock_anchor = QPoint(self._user_anchor)
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        pressed, self._pressed = self._pressed, None
        if pressed is None:
            return
        position = event.position()
        if pressed[0] == "close":
            if self.close_button_rect().contains(position):
                self.press_close()
            return
        button = self._button_at(position)
        if button is not None and button.key == pressed and button.enabled:
            self._click(pressed)  # only a press and release on the same button counts

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt override)
        notches = event.angleDelta().y() / 120
        if not notches or self._max_scroll <= 0:
            return
        self._scroll = max(0.0, min(self._max_scroll, self._scroll - notches * WHEEL_PIXELS_PER_NOTCH))
        self.update()
        event.accept()

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._pointer_inside = True

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self._pointer_inside = False
        if self._hovered_button is not None or self._close_hovered:
            self._hovered_button, self._close_hovered = None, False
            self.update()
        if self._hide_when_left:
            self._hide_when_left = False
            self._hide_timer.start(int(min(LEAVE_GRACE_SECONDS, self._pending_hide_seconds) * 1000))

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        """Drop checks not yet started and forget running ones; never wait on a stat stuck on a dead drive."""
        self._forget_checks()
        super().closeEvent(event)

    # ----- area reporting -----

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        self._emit_area(True)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().hideEvent(event)
        self._pointer_inside = False
        self._emit_area(False)

    def moveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().moveEvent(event)
        if self.isVisible():
            self._emit_area(True)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        if self.isVisible():
            self._emit_area(True)

    # ----- painting -----

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            self._paint_paper(painter)
            for shape in self._shapes:
                if not shape.scrolls:
                    self._paint_shape(painter, shape)
            for text in self._texts:
                if not text.scrolls:
                    self._paint_text(painter, text)
            for button in self._buttons:
                if not button.scrolls:
                    self._paint_button(painter, button, button.rect)
            painter.save()
            painter.setClipRect(self._actions_clip())
            painter.translate(0, -self._scroll)
            for shape in self._shapes:
                if shape.scrolls:
                    self._paint_shape(painter, shape)
            for text in self._texts:
                if text.scrolls:
                    self._paint_text(painter, text)
            for button in self._buttons:
                if button.scrolls:
                    self._paint_button(painter, button, button.rect)
            painter.restore()
            self._paint_scrollbar(painter)
        except Exception:  # a painting bug must never take the panel (or the app) down
            logger.exception("Painting the task panel failed")
        finally:
            painter.end()

    def _paint_paper(self, painter: QPainter) -> None:
        paper = self._paper_rect()
        for spread in range(SHADOW, 0, -3):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, int(10 * (1 - spread / SHADOW)) + 3))
            painter.drawRoundedRect(paper.adjusted(-spread / 2, -spread / 4, spread / 2, spread), 16, 16)
        shape = QPainterPath()
        shape.addRoundedRect(paper, 14, 14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PAPER_COLOR)
        painter.drawPath(shape)
        painter.save()
        painter.setClipPath(shape)
        painter.fillRect(self._title_bar_rect(), TITLE_BAR_COLOR)
        painter.restore()
        painter.setFont(self._fonts["title"])
        painter.setPen(TITLE_TEXT_COLOR)
        title_rect = QRectF(paper.left() + PADDING_X, paper.top(), paper.width() - PADDING_X - 44, TITLE_BAR_HEIGHT)
        title = self._metrics["title"].elidedText(self._title, Qt.TextElideMode.ElideRight, title_rect.width())
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
        button = self.close_button_rect()
        if self._close_hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 22))
            painter.drawEllipse(button)
        painter.setPen(QPen(TITLE_TEXT_COLOR, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        inset = button.width() * 0.32
        cross = button.adjusted(inset, inset, -inset, -inset)
        painter.drawLine(cross.topLeft(), cross.bottomRight())
        painter.drawLine(cross.topRight(), cross.bottomLeft())

    def _paint_text(self, painter: QPainter, text: _Text) -> None:
        painter.setFont(self._fonts[text.font])
        painter.setPen(text.color)
        painter.drawText(text.rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text.text)

    def _paint_shape(self, painter: QPainter, shape: _Shape) -> None:
        rect = shape.rect
        if shape.kind == "divider":
            painter.fillRect(rect, DIVIDER_COLOR)
        elif shape.kind == "bar":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GREEN)
            painter.drawRoundedRect(rect, 1.5, 1.5)
        elif shape.kind == "box":
            painter.setPen(QPen(COPY_BOX_BORDER, 1))
            painter.setBrush(COPY_BOX_FILL)
            painter.drawRoundedRect(rect, 7, 7)
        elif shape.kind == "marker-done":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GREEN)
            painter.drawEllipse(rect)
            tick = QPainterPath(QPointF(rect.left() + rect.width() * 0.28, rect.top() + rect.height() * 0.53))
            tick.lineTo(rect.left() + rect.width() * 0.44, rect.top() + rect.height() * 0.68)
            tick.lineTo(rect.left() + rect.width() * 0.72, rect.top() + rect.height() * 0.36)
            pen = QPen(QColor(255, 255, 255), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick)
        else:
            current = shape.kind == "marker-current"
            color = GREEN if current else GREY_COLOR
            painter.setPen(QPen(color, 1.6))
            painter.setBrush(QColor(255, 255, 255) if current else Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.adjusted(0.8, 0.8, -0.8, -0.8))
            painter.setFont(self._fonts["marker"])
            painter.setPen(color)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, shape.label)

    def _paint_button(self, painter: QPainter, button: _Button, rect: QRectF) -> None:
        if button.enabled:
            fill = BUTTON_FILL_HOVER if button.key == self._hovered_button else BUTTON_FILL
            border, text_color = BUTTON_BORDER, BUTTON_TEXT
        else:
            fill, border, text_color = DISABLED_FILL, DISABLED_BORDER, GREY_COLOR
        painter.setPen(QPen(border, 1.3))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, BUTTON_HEIGHT / 2, BUTTON_HEIGHT / 2)
        painter.setFont(self._fonts["button"])
        painter.setPen(text_color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, button.label)

    def _paint_scrollbar(self, painter: QPainter) -> None:
        if self._max_scroll <= 0:
            return
        clip = self._actions_clip()
        content = clip.height() + self._max_scroll
        thumb_height = max(24.0, clip.height() * clip.height() / content)
        thumb_top = clip.top() + (clip.height() - thumb_height) * (self._scroll / self._max_scroll)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 40))
        painter.drawRoundedRect(QRectF(clip.right() - 6, thumb_top, 3, thumb_height), 1.5, 1.5)
