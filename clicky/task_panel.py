"""The task panel: a small pinned window with the task checklist and the copy / open / read buttons.

It shows the goal, the steps (done ones ticked and greyed, the current one bold with "you'll see: ..." under it),
Done / Repeat / Back, and one row per action from the newest reply that had any. It is the only place a side effect
can start, and only from a click: copying, opening and asking to read happen inside the `press_*` methods, which the
mouse handlers call, and an Open target is checked again at click time.

Like the follow-up chips it takes clicks but never keyboard focus, is excluded from screen capture and docks at the
bottom-right of the screen under the cursor, growing upward. Drag it by its title bar; the x closes it. Its only
timers are one-shot: the "Copied" flash and the hide after a finished task or for loose actions.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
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
    expand_user_path,
    looks_like_network_path,
    resolve_open_target,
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


def read_target_state(target: str) -> str:
    """ "choose" for `?`; "network" (UNC, `\\??\\`, device paths) or "unsafe" (relative, drive-relative) decided on
    the text and never touched; else "found" or "missing" for a drive-absolute path."""
    text = target.strip()
    if text == CHOOSE_TARGET:
        return "choose"
    path = safe_local_path(text)  # before any disk access: a tag alone must never reach a network share
    if path is None:
        network = looks_like_network_path(text) or looks_like_network_path(expand_user_path(text))
        return "network" if network else "unsafe"
    try:
        return "found" if path.exists() else "missing"
    except (OSError, ValueError):
        return "missing"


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

        self._task: TaskState | None = None
        self._actions: tuple[Action, ...] = ()
        self._open_targets: dict[int, OpenTarget] = {}
        self._read_states: dict[int, str] = {}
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
        self._open_targets = {
            index: resolve_open_target(action.payload) for index, action in enumerate(actions) if action.kind == "open"
        }
        self._read_states = {
            index: read_target_state(action.payload) for index, action in enumerate(actions) if action.kind == "read"
        }
        self._scroll = 0.0
        if not self.has_task():
            self._schedule_hide(self._loose_hide_seconds)
        self._refresh()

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
            target = resolve_open_target(action.payload)  # again: it may have changed since the reply
            if target != self._open_targets.get(index):
                self._open_targets[index] = target
                self._refresh_layout()
            if not target.ok:
                logger.info("Not opening %r: %s", action.payload, target.reason)
                return
            url = QUrl.fromLocalFile(target.url) if target.is_local else QUrl(target.url)
            try:
                if not self._open_url(url):
                    logger.warning("Windows couldn't open %s", target.display)
            except Exception:
                logger.exception("Opening %s failed", target.display)
        elif action.kind == "read":
            state = self._fresh_read_state(index)
            if state in ("found", "missing"):
                self.read_requested.emit(action.payload)

    def press_choose(self, index: int) -> None:
        """Choose... of a read action whose path is missing (or `?`): a file picker when it looks like a file."""
        if not 0 <= index < len(self._actions) or self._actions[index].kind != "read":
            return
        action = self._actions[index]
        state = self._fresh_read_state(index)
        if state == "found":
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

    def max_scroll(self) -> float:
        return self._max_scroll

    def timers(self) -> tuple[QTimer, ...]:
        return (self._hide_timer, self._flash_timer)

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
        self._read_states = {}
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

    def _fresh_read_state(self, index: int) -> str:
        state = read_target_state(self._actions[index].payload)
        if state != self._read_states.get(index):
            self._read_states[index] = state
            self._refresh_layout()
        return state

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
            return [(("action", index), "Open", bool(target and target.ok), ("Open",))]
        state = self._read_states.get(index, "missing")
        buttons: list[tuple[ButtonKey, str, bool, tuple[str, ...]]] = []
        if state in ("found", "missing"):
            buttons.append((("action", index), "Read", True, ("Read",)))
        if state != "found":
            buttons.append((("choose", index), "Choose…", True, ("Choose…",)))
        return buttons

    def _row_header_and_notes(self, index: int, action: Action) -> tuple[str, Qt.TextElideMode, list[tuple]]:
        """The row's header text, how to elide it, and its small lines as (text, color)."""
        if action.kind == "copy":
            how = COPY_HOW_WORDS.get(action.how, COPY_HOW_WORDS["paste"])
            return f"copy · {action.label}", Qt.TextElideMode.ElideRight, [(how, SOFT_INK_COLOR)]
        if action.kind == "open":
            target = self._open_targets.get(index)
            if target is not None and target.ok:
                note = (target.display, SOFT_INK_COLOR)
            else:
                note = (f"can't open: {target.reason if target else 'not checked'}", GREY_COLOR)
            return f"open · {action.label}", Qt.TextElideMode.ElideRight, [note]
        state = self._read_states.get(index, "missing")
        if state == "choose":
            return "read · a folder you choose", Qt.TextElideMode.ElideRight, []
        # The header names the file or folder; the whole path, as written, goes on its own full-width line.
        name = PureWindowsPath(action.payload.strip().strip("\"'")).name or action.payload
        notes = [(action.payload, SOFT_INK_COLOR)]
        notes += {
            "missing": [("not found", GREY_COLOR)],
            "network": [("a network path: Clicky won't read it", GREY_COLOR)],
            "unsafe": [("not a full path (C:\\...): Clicky won't read it", GREY_COLOR)],
        }.get(state, [])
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
        disabled_open = action.kind == "open" and not buttons[0][2]
        header_color = GREY_COLOR if disabled_open else INK_COLOR
        self._texts.append(_Text(QRectF(left, y, header_width, BUTTON_HEIGHT), header, "header", header_color, True))
        y += BUTTON_HEIGHT + 1
        for text, color in notes:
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
