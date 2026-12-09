"""Hand-drawn underlines and circles on the real screen, drawn in time with Clicky's speech.

One transparent, click-through, always-on-top window per monitor (created on demand), excluded from screen
capture so the model never sees its own marks. The frame timer runs only while something is drawing or fading.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen, QScreen
from PySide6.QtWidgets import QWidget

from clicky.animation import ease_in_out
from clicky.card_strokes import (
    LINK_BOX_SECONDS,
    LINK_DRAW_SECONDS,
    LinkRequest,
    link_points,
    partial_polyline,
    rounded_box_points,
)
from clicky.card_strokes import ring_points as ellipse_points
from clicky.overlay import exclude_window_from_capture

logger = logging.getLogger(__name__)

Point = tuple[float, float]

# See-through highlighter yellow: the model's box is often a few pixels low, so the stroke can land on the next line
# of text, which must stay readable through it.
UNDERLINE_COLOR = QColor(250, 204, 21, 120)
CIRCLE_COLOR = QColor(244, 63, 94, 235)  # coral red
UNDERLINE_WIDTH = 3.5
UNDERLINE_GAP = 1.5  # from the bottom of the text to the stroke's baseline
UNDERLINE_WOBBLE = 1.9  # most the wavy stroke strays from its baseline (1.3 + 0.6)
UNDERLINE_RISE = 1.2  # the stroke drops this much towards its end
CIRCLE_WIDTH = 2.8
UNDERLINE_DRAW_SECONDS = 0.45
CIRCLE_DRAW_SECONDS = 0.6
DEFAULT_LINGER_SECONDS = 4.0
SPOTLIGHT_OPACITY = 0.3  # a light dim, never a blackout: the screen must stay readable
SPOTLIGHT_FADE_IN_SECONDS = 0.25
DEFAULT_FADE_SECONDS = 0.6
CLEAR_FADE_SECONDS = 0.2
FRAME_INTERVAL_MS = 16
LINGER_CHECK_INTERVAL_MS = 100
LINK_WIDTH = 2.4
LINK_BOX_PADDING = 6.0  # rounded_box_points' default padding round a link's target
# Two targets closer than this would draw touching or crossing boxes.
LINK_BOX_TOUCH_GAP = 2 * LINK_BOX_PADDING

Box = tuple[float, float, float, float]


def boxes_touch(first: Box, second: Box, gap: float = LINK_BOX_TOUCH_GAP) -> bool:
    """Whether two target boxes are closer than `gap` (so their drawn boxes would overlap)."""
    return (
        first[0] - gap < second[2]
        and second[0] - gap < first[2]
        and first[1] - gap < second[3]
        and second[1] - gap < first[3]
    )


def union_box(first: Box, second: Box) -> Box:
    return (min(first[0], second[0]), min(first[1], second[1]), max(first[2], second[2]), max(first[3], second[3]))


def underline_points(left: float, right: float, text_bottom: float, seed: int, segments: int = 24) -> list[Point]:
    """A slightly wavy line from left to right just under the text, like a quick pen stroke."""
    baseline = text_bottom + UNDERLINE_GAP
    phase = (seed * 2.399) % (2 * math.pi)
    points: list[Point] = []
    for index in range(segments + 1):
        progress = index / segments
        x = left + (right - left) * progress
        wobble = 1.3 * math.sin(progress * 5.0 + phase) + 0.6 * math.sin(progress * 13.0 + phase * 1.7)
        # The stroke rises a touch at the end, as a real hand does.
        points.append((x, baseline + 1.5 + wobble + progress * UNDERLINE_RISE))
    return points


def mark_extent(kind: str, box: Box) -> Box:
    """The area a mark's stroke covers around its target box (pen width included): what the card must stay off.

    `kind` is "underline", "circle" or "link" (the link's rounded box; its line is not counted).
    """
    left, top, right, bottom = box
    if kind == "underline":
        half_pen = UNDERLINE_WIDTH / 2 + 1
        lowest = bottom + UNDERLINE_GAP + 1.5 + UNDERLINE_WOBBLE + UNDERLINE_RISE
        return (left - half_pen, top, right + half_pen, lowest + half_pen)
    if kind == "circle":
        # ring_points: radii of half the box x1.18 / x1.3 plus 8 px, drifting outward by up to ~9%.
        center_x, center_y = (left + right) / 2, (top + bottom) / 2
        reach_x = ((right - left) / 2 * 1.18 + 8) * 1.09 + CIRCLE_WIDTH / 2 + 1
        reach_y = ((bottom - top) / 2 * 1.3 + 8) * 1.09 + CIRCLE_WIDTH / 2 + 1
        return (center_x - reach_x, center_y - reach_y, center_x + reach_x, center_y + reach_y)
    margin = LINK_BOX_PADDING + LINK_WIDTH / 2 + 1
    return (left - margin, top - margin, right + margin, bottom + margin)


@dataclass
class _Mark:
    points: list[Point]  # local window coordinates
    color: QColor
    width: float
    started_at: float
    draw_seconds: float
    fade_at: float | None = None
    fade_seconds: float = DEFAULT_FADE_SECONDS
    progress: float = field(default=0.0)
    kind: str = ""  # "underline", "circle", "link_line", "link_box"
    owner: object | None = None  # the card a link belongs to
    link_id: int = 0

    def opacity(self, now: float) -> float:
        if self.fade_at is None or now < self.fade_at:
            return 1.0
        return max(0.0, 1.0 - (now - self.fade_at) / self.fade_seconds)

    def is_gone(self, now: float) -> bool:
        return self.opacity(now) <= 0.0

    def is_moving(self, now: float) -> bool:
        drawing = now - self.started_at < self.draw_seconds
        fading = self.fade_at is not None and now >= self.fade_at and not self.is_gone(now)
        return drawing or fading


class _ScreenLayerWindow(QWidget):
    def __init__(self, screen: QScreen) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setWindowTitle("Clicky marks")
        self.screen_geometry = screen.geometry()
        self.setGeometry(self.screen_geometry)
        self.marks: list[_Mark] = []
        self._capture_exclusion_applied = False

    def show_if_needed(self) -> None:
        if self.isVisible():
            return
        self.show()
        if not self._capture_exclusion_applied:
            self._capture_exclusion_applied = exclude_window_from_capture(int(self.winId()))

    def _paint_spotlight(self, painter: QPainter, mark: _Mark, now: float) -> None:
        fade_in = min(1.0, max(0.0, now - mark.started_at) / mark.draw_seconds)
        color = QColor(mark.color)
        color.setAlphaF(color.alphaF() * mark.opacity(now) * fade_in)
        (left, top), (right, bottom) = mark.points
        dim = QPainterPath()
        dim.addRect(QRectF(self.rect()))
        dim.addEllipse(QRectF(left, top, right - left, bottom - top))  # odd-even fill leaves the circle clear
        dim.setFillRule(Qt.FillRule.OddEvenFill)
        painter.fillPath(dim, color)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for mark in self.marks:  # the dim goes under every stroke
            if mark.kind == "spotlight":
                self._paint_spotlight(painter, mark, now)
        for mark in self.marks:
            if mark.kind == "spotlight":
                continue
            opacity = mark.opacity(now)
            if opacity <= 0:
                continue
            draw_progress = ease_in_out(min(1.0, max(0.0, now - mark.started_at) / mark.draw_seconds))
            stroke = partial_polyline(mark.points, draw_progress)
            if len(stroke) < 2:
                continue
            path = QPainterPath(QPointF(*stroke[0]))
            for x, y in stroke[1:]:
                path.lineTo(x, y)
            color = QColor(mark.color)
            color.setAlphaF(color.alphaF() * opacity)
            painter.setPen(
                QPen(color, mark.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.end()


class AnnotationLayer(QObject):
    emptied = Signal()  # the last mark faded away (or was cleared)

    def __init__(
        self,
        linger_seconds: float = DEFAULT_LINGER_SECONDS,
        fade_seconds: float = DEFAULT_FADE_SECONDS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._linger_seconds = linger_seconds
        self._fade_seconds = fade_seconds
        self._windows: dict[str, _ScreenLayerWindow] = {}
        self._mark_count = 0
        self._had_marks = False
        self._links: dict[int, tuple[LinkRequest, Callable[[], QPoint], dict[int, _ScreenLayerWindow]]] = {}
        # The box each link draws (global px) and its seed: links whose boxes would overlap share one box round all
        # their targets, drawn identically, so they read as one outline with several lines into it.
        self._link_boxes: dict[int, tuple[Box, int]] = {}
        self._link_count = 0
        self._finish_fade: tuple[float, float] | None = None  # (fade_at, fade_seconds) of the reply's finish()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._timer.setInterval(FRAME_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)

    @property
    def is_animating(self) -> bool:
        return self._timer.isActive()

    def visible_windows(self) -> list[QWidget]:
        return [window for window in self._windows.values() if window.isVisible()]

    def add_mark(self, event) -> None:
        """Draw an underline or circle for a controller.ScreenVisualEvent (global logical box)."""
        if event.box is None or event.kind not in ("underline", "circle", "spotlight"):
            return
        left, top, right, bottom = event.box
        screen = QGuiApplication.screenAt(QPoint(round((left + right) / 2), round((top + bottom) / 2)))
        screen = screen or QGuiApplication.primaryScreen()
        if screen is None:
            return
        window = self._window_for(screen)
        origin = window.screen_geometry.topLeft()
        local_box = (left - origin.x(), top - origin.y(), right - origin.x(), bottom - origin.y())
        if event.kind == "spotlight":
            self._add_spotlight(window, local_box)
            return
        self._mark_count += 1
        if event.kind == "underline":
            mark = _Mark(
                underline_points(local_box[0], local_box[2], local_box[3], seed=self._mark_count),
                UNDERLINE_COLOR,
                UNDERLINE_WIDTH,
                time.monotonic(),
                UNDERLINE_DRAW_SECONDS,
                kind="underline",
            )
        else:
            mark = _Mark(
                ellipse_points(local_box, seed=self._mark_count),
                CIRCLE_COLOR,
                CIRCLE_WIDTH,
                time.monotonic(),
                CIRCLE_DRAW_SECONDS,
                kind="circle",
            )
        window.marks.append(mark)
        self._had_marks = True
        window.show_if_needed()
        self._timer.start(FRAME_INTERVAL_MS)

    def _add_spotlight(self, window: _ScreenLayerWindow, local_box: Box) -> None:
        """One spotlight at a time: a new one replaces the old everywhere."""
        for other in self._windows.values():
            other.marks = [mark for mark in other.marks if mark.kind != "spotlight"]
        window.marks.append(
            _Mark(
                [(local_box[0], local_box[1]), (local_box[2], local_box[3])],
                QColor(0, 0, 0, round(255 * SPOTLIGHT_OPACITY)),
                0.0,
                time.monotonic(),
                SPOTLIGHT_FADE_IN_SECONDS,
                kind="spotlight",
            )
        )
        self._had_marks = True
        window.show_if_needed()
        self._timer.start(FRAME_INTERVAL_MS)

    def add_link(self, request: LinkRequest, anchor: Callable[[], QPoint]) -> None:
        """Draw a line from a card item (anchor) to the target box, then a box round it, on every screen involved.

        If the anchor raises or returns None, only the target box is drawn (no line); a later refresh adds the line.
        """
        target_screen = self._screen_of_box(request.box)
        if target_screen is None:
            return
        self._link_count += 1
        link_id = self._link_count
        self._share_box_with_overlapping_links(link_id, request)
        start = self._read_anchor(anchor)
        windows = self._link_windows(target_screen, start)
        for window in windows.values():
            self._add_link_marks(window, link_id, request, start)
            self._fade_with_the_reply(window, link_id)
        self._links[link_id] = (request, anchor, windows)
        self._had_marks = True
        self._timer.start(FRAME_INTERVAL_MS)

    def _share_box_with_overlapping_links(self, link_id: int, request: LinkRequest) -> None:
        """Give the new link a box; if it would overlap boxes already showing, all of them become one box round every
        target (the oldest link's seed), and the older links' boxes and lines move to it."""
        box: Box = tuple(float(value) for value in request.box)
        seed = request.seed
        merged: set[int] = set()
        grew = True
        while grew:
            grew = False
            for other_id, (other_box, other_seed) in sorted(self._link_boxes.items()):
                if other_id in merged or other_id not in self._links or not boxes_touch(box, other_box):
                    continue
                box = union_box(box, other_box)
                if not merged or other_id < min(merged):
                    seed = other_seed
                merged.add(other_id)
                grew = True
        self._link_boxes[link_id] = (box, seed)
        for other_id in merged:
            self._link_boxes[other_id] = (box, seed)
            other_request, other_anchor, other_windows = self._links[other_id]
            start = self._read_anchor(other_anchor)
            for window in other_windows.values():
                for mark in window.marks:
                    if mark.link_id != other_id:
                        continue
                    if mark.kind == "link_box":
                        mark.points = rounded_box_points(self._local_box(window, box), seed)
                    elif mark.kind == "link_line" and start is not None:
                        mark.points = self._local_link_line(window, box, other_request.seed, start)
                window.update()

    def refresh_links(self) -> None:
        """Re-read every link's anchor and move the line's start, following it across screens; no timer is started."""
        for link_id, (request, anchor, old_windows) in list(self._links.items()):
            start = self._read_anchor(anchor)
            if start is None:
                continue  # keep the last good drawing
            target_screen = self._screen_of_box(request.box)
            if target_screen is None:
                continue
            windows = self._link_windows(target_screen, start)
            template = next((m for w in old_windows.values() for m in w.marks if m.link_id == link_id), None)
            for key, window in old_windows.items():
                if key not in windows:
                    window.marks = [mark for mark in window.marks if mark.link_id != link_id]
                    window.update()
            for window in windows.values():
                lines = [m for m in window.marks if m.link_id == link_id and m.kind == "link_line"]
                if lines:
                    lines[0].points = self._local_link_line(window, self._box_of(link_id, request), request.seed, start)
                else:
                    self._add_link_marks(window, link_id, request, start, template)
                window.update()
            self._links[link_id] = (request, anchor, windows)

    @staticmethod
    def _read_anchor(anchor: Callable[[], QPoint]) -> QPoint | None:
        try:
            start = anchor()
        except Exception:
            logger.warning("link anchor raised", exc_info=True)
            return None
        if start is None:
            logger.warning("link anchor returned None")
        return start

    @staticmethod
    def _screen_of_box(box: tuple[int, int, int, int]) -> QScreen | None:
        left, top, right, bottom = box
        screen = QGuiApplication.screenAt(QPoint(round((left + right) / 2), round((top + bottom) / 2)))
        return screen or QGuiApplication.primaryScreen()

    def _link_windows(self, target_screen: QScreen, start: QPoint | None) -> dict[str, _ScreenLayerWindow]:
        """The layer windows a link crosses: the target's screen and, when different, the anchor's."""
        screens = [target_screen]
        anchor_screen = QGuiApplication.screenAt(start) if start is not None else None
        if anchor_screen is not None:
            screens.append(anchor_screen)
        windows: dict[str, _ScreenLayerWindow] = {}
        for screen in screens:
            key = self._window_key(screen)
            if key not in windows:
                windows[key] = self._window_for(screen)
        return windows

    def _box_of(self, link_id: int, request: LinkRequest) -> Box:
        return self._link_boxes.get(link_id, (request.box, request.seed))[0]

    @staticmethod
    def _local_box(window: _ScreenLayerWindow, box: Box) -> Box:
        origin = window.screen_geometry.topLeft()
        left, top, right, bottom = box
        return (left - origin.x(), top - origin.y(), right - origin.x(), bottom - origin.y())

    @classmethod
    def _local_link_line(cls, window: _ScreenLayerWindow, box: Box, seed: int, start: QPoint) -> list[Point]:
        origin = window.screen_geometry.topLeft()
        return link_points((start.x() - origin.x(), start.y() - origin.y()), cls._local_box(window, box), seed)

    def _add_link_marks(
        self,
        window: _ScreenLayerWindow,
        link_id: int,
        request: LinkRequest,
        start: QPoint | None,
        template: _Mark | None = None,
    ) -> None:
        """Add a link's line (when it has a start) and box marks to a window, in that window's local coordinates.

        `template` is an existing mark of the link whose fade timing the new marks copy.
        """
        box, box_seed = self._link_boxes.get(link_id, (request.box, request.seed))
        local_box = self._local_box(window, box)
        new_marks: list[_Mark] = []
        if start is not None:
            new_marks.append(
                _Mark(
                    self._local_link_line(window, box, request.seed, start),
                    CIRCLE_COLOR,
                    LINK_WIDTH,
                    request.started_at,
                    LINK_DRAW_SECONDS,
                    kind="link_line",
                    owner=request.card,
                    link_id=link_id,
                )
            )
        if not any(m.link_id == link_id and m.kind == "link_box" for m in window.marks):
            new_marks.append(
                _Mark(
                    rounded_box_points(local_box, box_seed),
                    CIRCLE_COLOR,
                    LINK_WIDTH,
                    request.started_at + LINK_DRAW_SECONDS,
                    LINK_BOX_SECONDS,
                    kind="link_box",
                    owner=request.card,
                    link_id=link_id,
                )
            )
        if template is not None:
            for mark in new_marks:
                mark.fade_at, mark.fade_seconds = template.fade_at, template.fade_seconds
        window.marks.extend(new_marks)
        window.show_if_needed()

    def _fade_with_the_reply(self, window: _ScreenLayerWindow, link_id: int) -> None:
        """A link that starts after finish() fades with the reply's other marks (or lingers on its own if that fade
        has already begun, so it is seen before it goes)."""
        if self._finish_fade is None:
            return
        fade_at, fade_seconds = self._finish_fade
        if fade_at <= time.monotonic():
            fade_at = time.monotonic() + self._linger_seconds
        for mark in window.marks:
            if mark.link_id == link_id and mark.fade_at is None:
                mark.fade_at, mark.fade_seconds = fade_at, fade_seconds

    def remove_links_of(self, card: object) -> None:
        """The card faded or closed: its links go at once."""
        gone = [link_id for link_id, (request, _, _) in self._links.items() if request.card is card]
        if not gone:
            return
        for window in self._windows.values():
            window.marks = [mark for mark in window.marks if mark.link_id not in gone]
            window.update()
        for link_id in gone:
            del self._links[link_id]
            self._link_boxes.pop(link_id, None)
        self._timer.start(FRAME_INTERVAL_MS)  # one tick hides empty windows and says `emptied`

    def finish(self) -> None:
        """The reply is over: keep the marks a little longer, then fade them."""
        self._finish_fade = (time.monotonic() + self._linger_seconds, self._fade_seconds)
        self._schedule_fade(*self._finish_fade)

    def clear(self) -> None:
        """A new question: fade everything out quickly."""
        self._finish_fade = None  # links of the next reply don't fade until it finishes
        self._schedule_fade(time.monotonic(), CLEAR_FADE_SECONDS)

    def close_all(self) -> None:
        self._timer.stop()
        for window in self._windows.values():
            window.close()
            window.deleteLater()
        self._windows.clear()

    def _schedule_fade(self, fade_at: float, fade_seconds: float) -> None:
        any_marks = False
        for window in self._windows.values():
            for mark in window.marks:
                if mark.fade_at is None or fade_at < mark.fade_at:
                    mark.fade_at = fade_at
                    mark.fade_seconds = fade_seconds
                any_marks = True
        if any_marks:
            self._timer.start(FRAME_INTERVAL_MS)

    @staticmethod
    def _window_key(screen: QScreen) -> str:
        return f"{screen.name()}|{screen.geometry().getRect()}"

    def _window_for(self, screen: QScreen) -> _ScreenLayerWindow:
        key = self._window_key(screen)
        window = self._windows.get(key)
        if window is None:
            window = _ScreenLayerWindow(screen)
            self._windows[key] = window
        return window

    def _tick(self) -> None:
        now = time.monotonic()
        anything_moving = False
        waiting_to_fade = False
        for window in self._windows.values():
            window.marks = [mark for mark in window.marks if not mark.is_gone(now)]
        live_links = {mark.link_id for window in self._windows.values() for mark in window.marks if mark.link_id}
        self._links = {link_id: link for link_id, link in self._links.items() if link_id in live_links}
        self._link_boxes = {link_id: box for link_id, box in self._link_boxes.items() if link_id in live_links}
        for window in self._windows.values():
            if not window.marks:
                if window.isVisible():
                    window.hide()
                continue
            if any(mark.is_moving(now) for mark in window.marks):
                anything_moving = True
                window.update()  # repaint only while a stroke is drawing or fading
            elif any(mark.fade_at is not None for mark in window.marks):
                waiting_to_fade = True
        if self._had_marks and not any(window.marks for window in self._windows.values()):
            self._had_marks = False
            self.emptied.emit()
        if anything_moving:
            self._timer.setInterval(FRAME_INTERVAL_MS)
        elif waiting_to_fade:
            self._timer.setInterval(LINGER_CHECK_INTERVAL_MS)  # nothing to draw; check back for the fade
        else:
            self._timer.stop()
            self._timer.setInterval(FRAME_INTERVAL_MS)
