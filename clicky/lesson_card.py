"""The lesson card: one soft-green card where Clicky writes its explanation while it talks.

A title bar, then blocks in the order the model wrote them: a big heading, notes, formulas, a
boxes-and-arrows diagram and an inline animation. Text types out, diagrams pop in box by box, animations play.
`writing_point` reports where the "pen" is so the buddy cursor can follow it. Always on top, excluded from screen
capture; it lingers after the reply, then fades. The timer runs only while something moves.
You can drag it by its title bar, close it with the x, and scroll it with the mouse wheel; it never takes keyboard
focus, so the app you're working in keeps it.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from clicky.animation import ease_in_out
from clicky.annotations import CIRCLE_COLOR
from clicky.card_strokes import (
    LINK_BOX_SECONDS,
    LINK_DRAW_SECONDS,
    LinkRequest,
    Point,
    fit_subpaths,
    link_points,
    match_item,
    nearest_edge_anchor,
    partial_polyline,
    ring_points,
    rounded_box_points,
)
from clicky.diagram import LABEL_LINE_HEIGHT, Diagram, DiagramLayout, layout_diagram, parse_diagram
from clicky.followup_chips import chips_reserve
from clicky.fonts import mono_font, ui_font
from clicky.handwriting import typed_characters, wrap_text
from clicky.icons import icon_subpaths
from clicky.overlay import exclude_window_from_capture
from clicky.paths import parse_path_data, partial_subpaths
from clicky.scene import Scene
from clicky.scene_painter import HIGHLIGHT_SECONDS, ScenePainter

logger = logging.getLogger(__name__)

DEFAULT_TITLE = "clicky's notes"
DOCK_TOP_MARGIN = 56
CARD_WIDTH = 420
WIDE_CARD_WIDTH = 680
STEP_NUMBER_DIAMETER = 20
STEP_NUMBER_GAP = 10
SKETCH_BOX = (64, 32)
SKETCH_GAP = 12
SKETCH_DRAW_SECONDS = 0.4
RING_DRAW_SECONDS = 0.6
RING_WIDTH = 2.6
ANCHOR_INSET = 4  # a link leaves from just inside the card's edge
SHADOW = 12
TITLE_BAR_HEIGHT = 40
PADDING_X = 26
PADDING_TOP = 18
PADDING_BOTTOM = 22
BLOCK_GAP = 10
NOTE_INDENT = 18
EMPTY_CONTENT_HEIGHT = 60
DIAGRAM_BLOCK_HEIGHT = 190
MAX_DIAGRAM_BLOCK_HEIGHT = 340  # a diagram with wrapped labels grows up to this
ANIMATION_BLOCK_HEIGHT = 250
BLOCK_FADE_SECONDS = 0.25
ANIMATION_REVEAL_SECONDS = 0.6
NODE_APPEAR_SECONDS = 0.22
EDGE_DRAW_SECONDS = 0.3
DEFAULT_CHARACTERS_PER_SECOND = 45.0
DEFAULT_LINGER_SECONDS = 20.0
DEFAULT_FADE_SECONDS = 0.6
CLEAR_FADE_SECONDS = 0.2
FRAME_INTERVAL_MS = 16
IDLE_CHECK_INTERVAL_MS = 200
WRITING_POINT_INTERVAL_SECONDS = 1 / 30
CLOSE_BUTTON_SIZE = 24
WHEEL_PIXELS_PER_NOTCH = 40
GLIDE_MS = 260
DOCK_MARGIN = 16

PAPER_COLOR = QColor(238, 243, 238)
TITLE_BAR_COLOR = QColor(213, 224, 214)
TITLE_TEXT_COLOR = QColor(98, 112, 104)
INK_COLOR = QColor(31, 41, 51)
SOFT_INK_COLOR = QColor(84, 97, 92)
GREEN = QColor(47, 158, 103)
NODE_FILL = QColor(222, 239, 228)
ARROW_COLOR = QColor(84, 97, 92)
ANIMATION_PANEL = QColor(255, 255, 255, 130)

# kind -> (font pixel size, weight, line height, typing speed factor). Inter for words, Geist Mono for formulas.
TEXT_STYLES = {
    "heading": (24, QFont.Weight.DemiBold, 34, 0.8),
    "note": (16, QFont.Weight.Normal, 26, 1.0),
    "formula": (19, QFont.Weight.Medium, 32, 0.7),
    "code": (14, QFont.Weight.Normal, 22, 1.6),
    "table": (14, QFont.Weight.Normal, 22, 1.6),
    "step": (16, QFont.Weight.Normal, 26, 1.0),
    "subline": (13, QFont.Weight.Normal, 20, 1.0),
}
STEP_SKETCH_PREFIX = "path:"
MONO_BLOCK_INSET = 8  # code and table blocks sit on a tinted rounded rectangle, this far inside
MONO_BLOCK_FILL = QColor(34, 52, 44, 22)


def _generic_step_marker() -> list[list[Point]]:
    """Three small dots along a curve: what a step with no usable sketch draws, fitted to SKETCH_BOX."""
    dots = []
    for centre_x, centre_y in [(0.2, 0.3), (0.5, 0.62), (0.8, 0.3)]:
        ring = [
            (centre_x + 0.07 * math.cos(2 * math.pi * k / 10), centre_y + 0.07 * math.sin(2 * math.pi * k / 10))
            for k in range(11)
        ]
        dots.append(ring)
    return fit_subpaths(dots, (0.0, 0.0, *map(float, SKETCH_BOX)))


GENERIC_STEP_MARKER_SUBPATHS: list[list[Point]] = _generic_step_marker()


def parse_step_spec(spec: str) -> tuple[str, str, list[list[Point]]]:
    """ "text|sub-line|sketch" -> (text, sub-line, sketch in SKETCH_BOX or the generic marker). Never raises."""
    parts = (spec.split("|") + ["", ""])[:3]
    text, sub, sketch_spec = (" ".join(part.split()) for part in parts)
    if sketch_spec.startswith(STEP_SKETCH_PREFIX):
        raw = parse_path_data(sketch_spec[len(STEP_SKETCH_PREFIX) :])
    else:
        raw = icon_subpaths(sketch_spec.lower()) if sketch_spec else None
    sketch = fit_subpaths(raw, (0.0, 0.0, *map(float, SKETCH_BOX))) if raw else None
    return text, sub, sketch or GENERIC_STEP_MARKER_SUBPATHS


def step_text_width(card_width: int, has_sketch: bool) -> int:
    """Room for a step's text: the card less padding, the number column and (if any) the sketch box."""
    sketch_room = SKETCH_BOX[0] + SKETCH_GAP if has_sketch else 0
    return card_width - 2 * PADDING_X - STEP_NUMBER_DIAMETER - STEP_NUMBER_GAP - sketch_room


@dataclass
class _Block:
    kind: str
    text: str
    starts_at: float
    reveal_seconds: float
    height: float
    lines: list[str]
    diagram: Diagram | None = None
    diagram_layout: DiagramLayout | None = None  # worked out once, with labels wrapped to fit
    still: QPixmap | None = None  # a finished animation, drawn once and reused instead of repainting
    still_key: tuple[float, float, float] | None = None  # (width, height, pixel ratio) the still was drawn for
    scene: Scene | None = None
    step_number: int = 0
    sub_text: str = ""
    sub_lines: list[str] | None = None
    sketch: list[list[Point]] | None = None  # fitted to SKETCH_BOX at its origin
    typing_seconds: float = 0.0  # a step types its text and sub-line first, then draws its sketch
    seed: int = 0  # rings and links: keeps each hand-drawn stroke's wobble the same from frame to frame
    box: tuple[int, int, int, int] | None = None  # a link's target on screen (global logical px)
    target: tuple[_Block, str] | None = None  # rings and links: (block, scene label or "") named, fixed at their turn
    target_resolved: bool = False
    link_emitted: bool = False
    failure_logged: bool = False  # a ring or link that fails is logged once, not every frame
    label_rects: dict[str, QRectF] | None = None  # animation: object bounds relative to the block's top
    waiting: bool = False  # a ring whose object may be in a scene still on its way: draws once it arrives

    def progress(self, now: float) -> float:
        if self.reveal_seconds <= 0:
            return 1.0 if now >= self.starts_at else 0.0
        return max(0.0, min(1.0, (now - self.starts_at) / self.reveal_seconds))

    def is_moving(self, now: float) -> bool:
        if now < self.starts_at:
            return True  # queued: still to be written
        if self.progress(now) < 1.0:
            return True
        return self.scene is not None and now < self.starts_at + self.scene.duration


class LessonCard(QWidget):
    writing_point = Signal(object)  # QPoint, global: where the pen is right now
    faded = Signal()  # the card went away (faded out or cleared)
    appeared = Signal()  # a new card just came up (the buddy is raised above it)
    moved = Signal()  # the card's window moved (dragged, or glided out of a mark's way)
    closed = Signal()  # closed with the x: stays away for the rest of this reply
    link_started = Signal(object)  # LinkRequest: a link block's turn came; the marks layer draws it
    scrolled = Signal()  # the content scrolled (wheel, or following new writing): links re-read their anchors

    def __init__(
        self,
        linger_seconds: float = DEFAULT_LINGER_SECONDS,
        fade_seconds: float = DEFAULT_FADE_SECONDS,
        characters_per_second: float = DEFAULT_CHARACTERS_PER_SECOND,
        max_height: int | None = None,
        wide: bool = False,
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
        self._user_position: QPoint | None = None  # where Yoshi last dropped the card (this session only)
        self._placed_spot: QPoint | None = None  # a one-shot spot for the next docking (set by place_at)
        self._drag_offset: QPoint | None = None
        self._user_scroll = 0.0  # pixels scrolled back up with the wheel; 0 = follow the newest line
        self._close_hovered = False
        self._marks: list[tuple[QRect, float]] = []  # screen marks to keep clear of: (global rect, expires at)
        self._keep_out: QRect | None = None  # a fixed area to keep clear of (the task panel); survives forget_marks
        self._glide = QPropertyAnimation(self, b"pos", self)
        self._glide.setDuration(GLIDE_MS)
        self._glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setWindowTitle("Clicky's lesson card")
        self._linger_seconds = linger_seconds
        self._fade_seconds = fade_seconds
        self._characters_per_second = characters_per_second
        self._max_height_override = max_height
        self._enabled = True
        self._dismissed = False  # closed with the x during this reply
        self._title = DEFAULT_TITLE
        self._blocks: list[_Block] = []
        self._fade_at: float | None = None
        self._active_fade_seconds = fade_seconds
        self._capture_exclusion_applied = False
        self._last_writing_emit = 0.0
        self._last_writing_point: tuple[int, int] | None = None
        self._last_scroll_offset = 0.0
        self._fonts = {kind: self._make_font(kind, size, weight) for kind, (size, weight, _, _) in TEXT_STYLES.items()}
        self._metrics = {kind: QFontMetricsF(font) for kind, font in self._fonts.items()}
        self._title_font = ui_font(14, QFont.Weight.DemiBold)
        self._label_font = ui_font(13, QFont.Weight.Medium)
        self._scene_painter = ScenePainter()
        # (label, start time, animation block): a ring around a named object in that animation, following it.
        self._highlight: tuple[str, float, _Block] | None = None
        self._waiting_highlight: str | None = None  # a highlight waiting for a scene still on its way
        self._measure_painter: ScenePainter | None = None  # finds scene objects in blocks not painted yet
        self._stroke_seed = 0
        self._hold_until = 0.0  # no block starts before this (another card's writing comes first)
        self._wide = wide
        self.resize(self.card_width + 2 * SHADOW, self._content_height())
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._timer.setInterval(FRAME_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)

    @staticmethod
    def _make_font(kind: str, pixel_size: int, weight: QFont.Weight) -> QFont:
        return mono_font(pixel_size, weight) if kind in ("formula", "code", "table") else ui_font(pixel_size, weight)

    # ----- public API (GUI thread) -----

    @property
    def title(self) -> str:
        return self._title

    @property
    def card_width(self) -> int:
        return WIDE_CARD_WIDTH if self._wide else CARD_WIDTH

    def set_wide(self, wide: bool) -> None:
        """Wide (680) or normal (420) card; only before the first block, ignored afterwards."""
        self._reset_if_fading()
        if self._blocks or wide == self._wide:
            return
        self._wide = wide
        self.resize(self.card_width + 2 * SHADOW, self._content_height())

    @property
    def is_animating(self) -> bool:
        return self._timer.isActive() and self._timer.interval() == FRAME_INTERVAL_MS

    def content_blocks(self) -> list[tuple[str, str]]:
        return [(block.kind, block.text) for block in self._blocks]

    def revealed_fraction(self) -> float:
        if not self._blocks:
            return 1.0
        now = time.monotonic()
        return sum(block.progress(now) for block in self._blocks) / len(self._blocks)

    @property
    def _accepting(self) -> bool:
        return self._enabled and not self._dismissed

    def start_reply(self) -> None:
        """A new question: a card closed with the x during the last answer may come back."""
        self._dismissed = False

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled:
            self.clear()

    def _reset_if_fading(self) -> None:
        """A clear's fade is already under way: the old card goes now, so a new title or width isn't lost with it."""
        if self._fade_at is not None and self._fade_at <= time.monotonic():
            self._reset()

    def set_title(self, text: str) -> None:
        if self._accepting and text.strip():
            self._reset_if_fading()
            self._title = " ".join(text.split())
            self.update()

    def add_heading(self, text: str) -> None:
        self._add_text_block("heading", text)

    def add_note(self, text: str) -> None:
        self._add_text_block("note", text)

    def add_formula(self, text: str) -> None:
        self._add_text_block("formula", text)

    def add_code(self, text: str) -> None:
        """A few lines of code in a monospace block (lines kept as written, indentation too, long ones cut)."""
        self._add_mono_block("code", text.split("\n"))

    def add_table(self, text: str) -> None:
        """A small table: rows on lines, cells split by '|', padded into columns, a rule under the header row."""
        rows = [row.split("|") for row in text.split("\n") if row.strip()]
        columns = max((len(row) for row in rows), default=0)
        widths = [max((len(row[i]) for row in rows if i < len(row)), default=0) for i in range(columns)]
        lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]
        if len(lines) > 1:
            lines.insert(1, "  ".join("-" * width for width in widths))
        self._add_mono_block("table", lines)

    def _add_mono_block(self, kind: str, lines: list[str]) -> None:
        if not self._accepting or not any(line.strip() for line in lines):
            return
        _, _, line_height, speed = TEXT_STYLES[kind]
        width = self.card_width - 2 * PADDING_X - 2 * MONO_BLOCK_INSET
        advance = self._metrics[kind].horizontalAdvance
        cut = []
        for line in lines:
            while advance(line) > width and len(line) > 1:
                line = line[:-2].rstrip() + "…" if not line.endswith("…") else line[:-2] + "…"
            cut.append(line)
        text = " ".join(cut)
        reveal = len(text) / (self._characters_per_second * speed)
        height = len(cut) * line_height + 2 * MONO_BLOCK_INSET
        self._append(_Block(kind, text, self._next_start(), reveal, height, cut))

    def add_step(self, spec: str) -> None:
        text, sub, sketch = parse_step_spec(spec)
        if not self._accepting or not text:
            return
        number = 1 + sum(1 for block in self._blocks if block.kind == "step")
        width = step_text_width(self.card_width, sketch is not None)
        lines = wrap_text(text, self._metrics["step"].horizontalAdvance, width) or [text]
        sub_lines = (wrap_text(sub, self._metrics["subline"].horizontalAdvance, width) or [sub]) if sub else []
        typing = (len(text) + len(sub)) / (self._characters_per_second * TEXT_STYLES["step"][3])
        text_height = len(lines) * TEXT_STYLES["step"][2] + len(sub_lines) * TEXT_STYLES["subline"][2]
        height = max(text_height, SKETCH_BOX[1] if sketch else 0) + 4
        reveal = typing + (SKETCH_DRAW_SECONDS if sketch else 0.0)
        block = _Block("step", text, self._next_start(), reveal, height, lines)
        block.step_number, block.sub_text, block.sub_lines = number, sub, sub_lines
        block.sketch, block.typing_seconds = sketch, typing
        self._append(block)

    def items(self) -> list[tuple[str, str]]:
        """(kind, text) of every step, note and animation object label, in card order, for matching links and rings."""
        return [(kind, text) for kind, text, _, _ in self._item_entries()]

    def _item_entries(self) -> list[tuple[str, str, _Block, str]]:
        """items() plus where each lives: (kind, text, block, scene label or "")."""
        found: list[tuple[str, str, _Block, str]] = []
        for block in self._blocks:
            if block.kind in ("step", "note"):
                found.append((block.kind, block.text, block, ""))
            elif block.scene is not None:
                found.extend(("label", obj.label, block, obj.label) for obj in block.scene.objects if obj.label)
        return found

    def _resolve(self, item: str) -> tuple[_Block, str] | None:
        entries = self._item_entries()
        index = match_item(item, [(kind, text) for kind, text, _, _ in entries])
        return None if index is None else (entries[index][2], entries[index][3])

    def ring(self, item: str) -> None:
        """Circle a step, note or scene object in green once everything before it is written."""
        item = " ".join(item.split())
        if not (self._accepting and item):
            return
        if self._resolve(item) is None and self._has_pending():
            # Maybe it is an object of a scene still on its way: wait for it, drawing nothing and holding nothing.
            block = _Block("ring", item, self._next_start(), 0.0, 0.0, [], seed=self._stroke_seed, waiting=True)
            self._stroke_seed += 1
            self._append(block)
            return
        self._append_stroke("ring", item, RING_DRAW_SECONDS, None)

    def link(self, item: str, box: tuple[int, int, int, int]) -> None:
        """When its turn comes, ask for a line from `item` to `box` (global logical px) via `link_started`."""
        item = " ".join(item.split())
        if self._accepting and item:
            self._append_stroke("link", item, LINK_DRAW_SECONDS + LINK_BOX_SECONDS, tuple(box))

    def _append_stroke(self, kind: str, item: str, seconds: float, box: tuple[int, int, int, int] | None) -> None:
        self._stroke_seed += 1
        self._append(_Block(kind, item, self._next_start(), seconds, 0.0, [], seed=self._stroke_seed, box=box))

    def item_rect(self, item: str) -> QRectF | None:
        """Local rect of the step row, note or scene object `item` names (None if nothing matches)."""
        target = self._resolve(item)
        return None if target is None else self._target_rect(*target, time.monotonic())

    def _target_rect(self, block: _Block, label: str, now: float) -> QRectF | None:
        index = next((i for i, other in enumerate(self._blocks) if other is block), None)  # by identity
        if index is None:
            return None
        top = self._block_tops(now)[index]
        if label:
            if block.label_rects is None:
                self._measure_labels(block, now)
            rect = (block.label_rects or {}).get(label.casefold().strip())
            return None if rect is None else rect.translated(0, top)
        left = self._text_left(block)
        widths = [self._metrics[block.kind].horizontalAdvance(line) for line in block.lines]
        widths += [self._metrics["subline"].horizontalAdvance(line) for line in block.sub_lines or []]
        start = left - (STEP_NUMBER_DIAMETER + STEP_NUMBER_GAP if block.kind == "step" else NOTE_INDENT - 4)
        return QRectF(start, top, left + max(widths, default=0.0) - start, block.height)

    def _measure_labels(self, block: _Block, now: float) -> None:
        """Paint an animation off screen to learn where its objects are (it hasn't been painted yet)."""
        assert block.scene is not None
        block.label_rects = {}  # if measuring fails, it isn't tried again every frame
        self._measure_painter = self._measure_painter or ScenePainter()
        area = self._animation_area(0.0)
        image = QImage(max(1, math.ceil(area.right())), max(1, math.ceil(area.bottom())), QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        try:
            scene_time = max(0.0, min(block.scene.duration, now - block.starts_at))
            self._measure_painter.paint(painter, area, block.scene, scene_time)
            block.label_rects = dict(self._measure_painter.label_rects)
        except Exception:  # a bad scene must never take the card down
            logger.exception("Measuring an animation's objects failed")
        finally:
            painter.end()

    def anchor_for(self, item: str, toward: tuple[int, int, int, int]) -> QPoint:
        """Global point a link leaves from: the item's row edge facing `toward`, at the item's middle; the card's
        nearest edge when the item doesn't resolve or is scrolled out of view."""
        now = time.monotonic()
        wanted = " ".join(item.split())
        started = [b for b in self._blocks if b.kind == "link" and b.text == wanted and b.starts_at <= now]
        # A link that has had its turn keeps the item it meant then, even if a newer note matches the name better.
        target = self._stroke_target(started[-1]) if started else self._resolve(item)
        return self._anchor_at(target, toward, now)

    def _anchor_at(self, target: tuple[_Block, str] | None, toward: tuple[int, int, int, int], now: float) -> QPoint:
        local_paper = self._paper_rect()
        origin = self.mapToGlobal(QPoint(0, 0))
        paper = local_paper.translated(origin.x(), origin.y())
        rect = None if target is None else self._target_rect(*target, now)
        if rect is None or not local_paper.top() + TITLE_BAR_HEIGHT <= rect.center().y() <= local_paper.bottom():
            x, y = nearest_edge_anchor((paper.left(), paper.top(), paper.right(), paper.bottom()), toward)
            return QPoint(round(x), round(y))
        faces_right = (toward[0] + toward[2]) / 2 >= paper.center().x()
        x = paper.right() - ANCHOR_INSET if faces_right else paper.left() + ANCHOR_INSET
        return QPoint(round(x), round(origin.y() + rect.center().y()))

    def resolved_rings(self, now: float) -> list[QRectF]:
        """Rects of the rings that have started and found their item (what painting draws)."""
        return [rect for _, rect in self._ring_rects(now)]

    def _ring_rects(self, now: float) -> list[tuple[_Block, QRectF]]:
        found = []
        for block in self._blocks:
            if block.kind != "ring" or now < block.starts_at:
                continue
            target = self._stroke_target(block)
            rect = None if target is None else self._target_rect(*target, now)
            if rect is not None:
                found.append((block, rect))
        return found

    def _stroke_target(self, block: _Block) -> tuple[_Block, str] | None:
        """What a ring or link names, resolved once when its turn comes (None: names nothing)."""
        if block.waiting:
            return None
        if not block.target_resolved:
            block.target, block.target_resolved = self._resolve(block.text), True
        return block.target

    @staticmethod
    def _ring_stroke(block: _Block, rect: QRectF, now: float) -> list[Point]:
        box = (rect.left(), rect.top(), rect.right(), rect.bottom())
        return partial_polyline(ring_points(box, block.seed), ease_in_out(block.progress(now)))

    def _stroke_pen(self, block: _Block, now: float) -> QPointF | None:
        try:
            if block.kind == "link":
                return self._link_tip(block, now)
            rect = next((rect for ring, rect in self._ring_rects(now) if ring is block), None)
            return None if rect is None else QPointF(*self._ring_stroke(block, rect, now)[-1])
        except Exception:  # never let a stroke stop the card's clock
            self._log_stroke_failure(block, "Following")
            return None

    @staticmethod
    def _log_stroke_failure(block: _Block, doing: str) -> None:
        if not block.failure_logged:
            block.failure_logged = True
            logger.exception("%s a %s failed", doing, block.kind)

    def _link_tip(self, block: _Block, now: float) -> QPointF | None:
        """The pen during a link: along the line off the card, then around the target box (local coordinates)."""
        assert block.box is not None
        box = (float(block.box[0]), float(block.box[1]), float(block.box[2]), float(block.box[3]))
        elapsed = now - block.starts_at
        if elapsed < LINK_DRAW_SECONDS:
            anchor = self._anchor_at(self._stroke_target(block), block.box, now)
            points = link_points((anchor.x(), anchor.y()), box, block.seed)
            drawn = partial_polyline(points, ease_in_out(elapsed / LINK_DRAW_SECONDS))
        else:
            progress = (elapsed - LINK_DRAW_SECONDS) / LINK_BOX_SECONDS
            drawn = partial_polyline(rounded_box_points(box, block.seed), ease_in_out(min(1.0, progress)))
        if not drawn:
            return None
        return QPointF(self.mapFromGlobal(QPoint(round(drawn[-1][0]), round(drawn[-1][1]))))

    def set_diagram(self, spec: str) -> None:
        if not self._accepting:
            return
        diagram = parse_diagram(spec)
        if not diagram.nodes:
            return
        reveal = len(diagram.nodes) * NODE_APPEAR_SECONDS + len(diagram.edges) * EDGE_DRAW_SECONDS
        # Labels wrap (and only then shrink) to stay whole; the block grows to hold the taller boxes.
        layout = layout_diagram(
            diagram,
            self._diagram_area(0.0).width(),
            DIAGRAM_BLOCK_HEIGHT - 16,
            measure=QFontMetricsF(self._label_font).horizontalAdvance,
            max_height=MAX_DIAGRAM_BLOCK_HEIGHT - 16,
        )
        height = max(DIAGRAM_BLOCK_HEIGHT, min(MAX_DIAGRAM_BLOCK_HEIGHT, layout.needed_height + 16))
        block = _Block("diagram", spec, self._next_start(), reveal, height, [], diagram=diagram, diagram_layout=layout)
        self._append(block)

    def reserve_animation(self, name: str) -> None:
        """Keep a slot for a scene still on its way: it takes room, but never delays what is written after it."""
        if not self._accepting:
            return
        self._append(_Block("pending", name, self._next_start(), 0.0, ANIMATION_BLOCK_HEIGHT, []))

    def has_pending(self, name: str | None = None) -> bool:
        """A slot is kept for a scene still on its way (for `name`, or for any scene)."""
        return any(block.kind == "pending" and name in (None, block.text) for block in self._blocks)

    def _has_pending(self) -> bool:
        return self.has_pending()

    def has_animation_label(self, label: str) -> bool:
        return any(block.scene is not None and block.scene.has_label(label) for block in self._blocks)

    def _settle_waiting(self, now: float) -> bool:
        """After a slot was filled or dropped: waiting rings and a waiting highlight draw if their object arrived,
        keep waiting while slots remain, and are dropped silently once none is left. Returns whether any of them
        started drawing (the caller then runs the frame timer)."""
        pending = self._has_pending()
        became_live = False
        for block in list(self._blocks):
            if block.kind != "ring" or not block.waiting:
                continue
            target = self._resolve(block.text)
            if target is not None:
                block.waiting, block.target, block.target_resolved = False, target, True
                block.starts_at, block.reveal_seconds = now, RING_DRAW_SECONDS
                became_live = True
            elif not pending:
                self._blocks.remove(block)
        label = self._waiting_highlight
        if label is not None:
            animation = next(
                (b for b in reversed(self._blocks) if b.kind == "animation" and b.scene and b.scene.has_label(label)),
                None,
            )
            if animation is not None:
                self._waiting_highlight = None
                self._highlight = (label, max(now, animation.starts_at), animation)
                became_live = True
            elif not pending:
                self._waiting_highlight = None
        return became_live

    def fill_animation(self, name: str, scene: Scene | None) -> bool:
        """The scene arrived: the newest slot kept for `name` becomes an animation that starts now."""
        if scene is None:
            return False
        for block in reversed(self._blocks):
            if block.kind == "pending" and block.text == name:
                now = time.monotonic()
                block.kind, block.text, block.scene = "animation", scene.title, scene
                block.starts_at, block.reveal_seconds = now, ANIMATION_REVEAL_SECONDS
                if self._fade_at is not None and now < self._fade_at:
                    play_end = now + max(ANIMATION_REVEAL_SECONDS, scene.duration)
                    self._fade_at = max(self._fade_at, play_end + self._linger_seconds)
                self._settle_waiting(now)
                self._timer.start(FRAME_INTERVAL_MS)
                self.update()
                return True
        return False

    def drop_pending(self, after: float) -> None:
        """Remove every slot still unfilled (started or not; `after` is when it was decided, monotonic); the card's
        content closes up, and rings or a highlight that were waiting for those scenes go with them."""
        kept = [block for block in self._blocks if block.kind != "pending"]
        if len(kept) != len(self._blocks):
            self._blocks = kept
            if self._settle_waiting(after):
                self._timer.start(FRAME_INTERVAL_MS)  # a ring or highlight that was waiting draws now
            height = self._content_height()
            if height < self.height():
                self.resize(self.width(), height)
            self._note_scroll(time.monotonic())
            self.update()

    def play_animation(self, scene: Scene | None) -> None:
        if not self._accepting or scene is None:
            return
        self._append(
            _Block(
                "animation",
                scene.title,
                self._next_start(),
                ANIMATION_REVEAL_SECONDS,
                ANIMATION_BLOCK_HEIGHT,
                [],
                scene=scene,
            )
        )

    def avoid(self, rect: QRect, seconds: float | None = None) -> None:
        """A mark was drawn on screen at `rect` (global). Keep the card off it so you can see what Clicky means.

        Kept until `forget_marks()` (the marks were cleared or faded), or for `seconds` if given.
        """
        expires = math.inf if seconds is None else time.monotonic() + seconds
        self._marks.append((QRect(rect), expires))
        self._dodge_marks()

    def forget_marks(self) -> None:
        self._marks = []

    def set_keep_out(self, rect: QRect | None) -> None:
        """Keep clear of a fixed area (global rect), or of nothing with None. Unlike marks, clearing marks keeps it."""
        self._keep_out = None if rect is None else QRect(rect)
        self._dodge_marks()

    def _hold_fade(self) -> None:
        """You're using the card (scrolling, dragging, pointing at it): don't fade it away under you."""
        if self._fade_at is None or self._active_fade_seconds == CLEAR_FADE_SECONDS:
            return
        self._fade_at = max(self._fade_at, time.monotonic() + self._linger_seconds)

    def _live_marks(self) -> list[QRect]:
        now = time.monotonic()
        self._marks = [(rect, expires) for rect, expires in self._marks if expires > now]
        rects = [rect for rect, _ in self._marks]
        if self._keep_out is not None:
            rects.append(self._keep_out)
        return rects

    def _overlap_with_marks(self, top_left: QPoint, marks: list[QRect]) -> int:
        spot = QRect(top_left, self.size())
        total = 0
        for mark in marks:
            shared = spot.intersected(mark)
            if not shared.isEmpty():
                total += max(1, shared.width() * shared.height())
        return total

    def _dock_spots(self, screen) -> list[QPoint]:
        """Where a card can dock on this screen: top right (usual), then top left."""
        available = screen.availableGeometry()
        top = available.top() + DOCK_TOP_MARGIN
        return [
            QPoint(available.right() - self.width() - DOCK_MARGIN, top),
            QPoint(available.left() + DOCK_MARGIN, top),
        ]

    def _clear_spot(self, preferred: QPoint, screen) -> QPoint:
        """`preferred` if no live mark is under it, else the dock spot with the least mark under it."""
        marks = self._live_marks()
        if not marks or self._overlap_with_marks(preferred, marks) == 0:
            return preferred
        spots = self._dock_spots(screen)
        return min(spots, key=lambda spot: (self._overlap_with_marks(spot, marks), spot != preferred))

    def _dodge_marks(self) -> None:
        """If the visible card covers a live mark, glide to a spot that doesn't."""
        if not self.isVisible() or not self._blocks or self._drag_offset is not None:
            return  # never yank the card out from under your mouse
        marks = self._live_marks()
        here = self._glide.endValue() if self._glide.state() == QPropertyAnimation.State.Running else self.pos()
        if not marks or self._overlap_with_marks(here, marks) == 0:
            return
        screen = QGuiApplication.screenAt(QRect(here, self.size()).center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        target = self._clear_spot(here, screen)
        if target == here:
            return
        self._glide.stop()
        self._glide.setStartValue(self.pos())
        self._glide.setEndValue(target)
        self._glide.start()

    @property
    def highlighted_label(self) -> str | None:
        return self._highlight[0] if self._highlight is not None else None

    def highlight(self, label: str) -> None:
        """Ring the object called `label`, following it as it moves, for a few seconds. With several animations it
        goes to the newest one that has that object (Clicky may point back at an earlier step), else the newest."""
        label = " ".join(label.split())
        animations = [block for block in reversed(self._blocks) if block.kind == "animation"]
        animation = next((block for block in animations if block.scene and block.scene.has_label(label)), None)
        animation = animation or (animations[0] if animations else None)
        if not self._accepting or not label:
            return
        if self._has_pending() and not (animation and animation.scene and animation.scene.has_label(label)):
            self._waiting_highlight = label  # its object may be in a scene still on its way
            return
        if animation is None:
            return
        self._highlight = (label, max(time.monotonic(), animation.starts_at), animation)
        self._timer.start(FRAME_INTERVAL_MS)

    def _highlight_active(self, now: float) -> bool:
        return self._highlight is not None and now < self._highlight[1] + HIGHLIGHT_SECONDS

    def finish(self) -> None:
        """The reply ended: keep the card up a while (after anything still playing), then fade."""
        if not self._blocks:
            return
        last_motion = max(
            block.starts_at + max(block.reveal_seconds, block.scene.duration if block.scene else 0.0)
            for block in self._blocks
        )
        self._fade_at = max(time.monotonic(), last_motion) + self._linger_seconds
        self._active_fade_seconds = self._fade_seconds
        self._timer.start(FRAME_INTERVAL_MS)

    def discard(self) -> None:
        """Drop the card at once, with no fade (it is about to be reused)."""
        self._reset()

    def clear(self) -> None:
        if self._blocks and self.isVisible():
            self._fade_at = time.monotonic()
            self._active_fade_seconds = CLEAR_FADE_SECONDS
            self._timer.start(FRAME_INTERVAL_MS)
        else:
            self._reset()

    def scroll_offset(self, now: float | None = None) -> float:
        """How far the content is scrolled up. Only blocks that have started count, so the newest written line
        stays at the bottom of the card and queued (unwritten) blocks never push it off the top."""
        now = time.monotonic() if now is None else now
        started = [block for block in self._blocks if block.starts_at <= now]
        if not started:
            return 0.0
        written = self._stack_height(started)
        inner_visible = self.height() - 2 * SHADOW - TITLE_BAR_HEIGHT - PADDING_TOP - PADDING_BOTTOM
        bottom = max(0.0, written - inner_visible)
        return max(0.0, bottom - self._user_scroll)

    def close_button_rect(self) -> QRectF:
        paper = self._paper_rect()
        return QRectF(
            paper.right() - CLOSE_BUTTON_SIZE - 10,
            paper.top() + (TITLE_BAR_HEIGHT - CLOSE_BUTTON_SIZE) / 2,
            CLOSE_BUTTON_SIZE,
            CLOSE_BUTTON_SIZE,
        )

    def _title_bar_rect(self) -> QRectF:
        paper = self._paper_rect()
        return QRectF(paper.left(), paper.top(), paper.width(), TITLE_BAR_HEIGHT)

    # ----- building -----

    def _add_text_block(self, kind: str, text: str) -> None:
        text = " ".join(text.split())
        if not self._accepting or not text:
            return
        _, _, line_height, speed = TEXT_STYLES[kind]
        indent = NOTE_INDENT if kind == "note" else 0
        width = self.card_width - 2 * PADDING_X - indent
        lines = wrap_text(text, self._metrics[kind].horizontalAdvance, width) or [text]
        reveal = len(text) / (self._characters_per_second * speed)
        self._append(_Block(kind, text, self._next_start(), reveal, len(lines) * line_height + 4, lines))

    def _next_start(self) -> float:
        return max(time.monotonic(), self.queue_end())

    def hold_until(self, moment: float) -> None:
        """The next block starts no earlier than `moment` (monotonic): the stack joins its cards' write queues."""
        self._hold_until = moment

    def queue_end(self) -> float:
        """When everything queued on this card has been written (monotonic); 0 while it is fading out."""
        if self._fade_at is not None and self._fade_at <= time.monotonic():
            return 0.0
        end = self._hold_until
        if self._blocks:
            last = self._blocks[-1]
            end = max(end, last.starts_at + last.reveal_seconds)
        return end

    def is_writing(self, now: float) -> bool:
        """A block is being written right now (not just an animation playing on after its reveal)."""
        return any(block.starts_at <= now < block.starts_at + block.reveal_seconds for block in self._blocks)

    def _append(self, block: _Block) -> None:
        if self._fade_at is not None and self._fade_at <= time.monotonic():
            hold = self._hold_until
            self._reset()  # a fade was already running: start a fresh card rather than resurrect the old one
            self._hold_until = hold
            block.starts_at = max(time.monotonic(), hold)
        self._blocks.append(block)
        self._fade_at = None
        self._user_scroll = 0.0
        was_visible = self.isVisible()
        if not was_visible:
            self._dock()
        height = self._content_height()
        if height > self.height():
            self.resize(self.width(), height)
            self._keep_bottom_on_screen()
            self._dodge_marks()  # a taller card may now cover a mark
        if not was_visible:
            self.show()
            if not self._capture_exclusion_applied:
                self._capture_exclusion_applied = exclude_window_from_capture(int(self.winId()))
            self.appeared.emit()
        self._timer.start(FRAME_INTERVAL_MS)
        self.update()

    def place_at(self, spot: QPoint | None) -> None:
        """Show the card at `spot` (global) the next time it comes up, instead of docking; None = dock as usual."""
        self._placed_spot = None if spot is None else QPoint(spot)

    def _dock(self) -> None:
        self._glide.stop()
        if self._placed_spot is not None:
            spot, self._placed_spot = self._placed_spot, None
            self.move(spot)
            return
        if self._user_position is not None:
            spot = QRect(self._user_position, self.size())
            screen = QGuiApplication.screenAt(spot.center())
            if screen is not None:
                available = screen.availableGeometry()
                x = max(available.left(), min(spot.left(), available.right() - self.width()))
                y = max(available.top(), min(spot.top(), available.bottom() - 120))
                self.move(self._clear_spot(QPoint(x, y), screen))
                return
            self._user_position = None  # that screen is gone: dock normally
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self.move(self._clear_spot(self._dock_spots(screen)[0], screen))

    def _keep_bottom_on_screen(self) -> None:
        """A card dragged low slides up as it grows, so the newest line (written at the bottom) stays visible."""
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        lowest_top = available.bottom() - chips_reserve() - self.height()
        if self.y() > lowest_top:
            self._glide.stop()
            self.move(self.x(), max(available.top(), lowest_top))

    def _blocks_height(self) -> float:
        if not self._blocks:
            return EMPTY_CONTENT_HEIGHT
        return self._stack_height(self._blocks)

    @staticmethod
    def _stack_height(blocks: list[_Block]) -> float:
        """Blocks one under another; rings and links take no room (no height, no gap)."""
        tall = [block.height for block in blocks if block.height > 0]
        return sum(tall) + BLOCK_GAP * max(0, len(tall) - 1)

    def _height_cap(self) -> int:
        if self._max_height_override is not None:
            return self._max_height_override
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return 900
        available_height = screen.availableGeometry().height()
        # Leave room under the card for the follow-up chips, so they never cover the newest notes.
        return int(min(available_height * 0.88, available_height - DOCK_TOP_MARGIN - chips_reserve()))

    def _content_height(self) -> int:
        height = 2 * SHADOW + TITLE_BAR_HEIGHT + PADDING_TOP + self._blocks_height() + PADDING_BOTTOM
        return int(min(self._height_cap(), height))

    # ----- animation loop -----

    def _opacity(self, now: float) -> float:
        if self._fade_at is None or now < self._fade_at:
            return 1.0
        return max(0.0, 1.0 - (now - self._fade_at) / self._active_fade_seconds)

    def _reset(self) -> None:
        had_content = bool(self._blocks)
        self._blocks = []
        self._user_scroll = 0.0
        self._drag_offset = None
        self._glide.stop()
        self.unsetCursor()
        self._highlight = None
        self._waiting_highlight = None
        self._stroke_seed = 0
        self._hold_until = 0.0
        self._title = DEFAULT_TITLE
        self._fade_at = None
        self._last_writing_point = None
        self._last_scroll_offset = 0.0
        self._timer.stop()
        if self.isVisible():
            self.hide()
        self.resize(self.card_width + 2 * SHADOW, self._content_height())
        if had_content:
            self.faded.emit()

    def _tick(self) -> None:
        now = time.monotonic()
        if self._fade_at is not None and self._opacity(now) <= 0:
            self._reset()
            return
        for block in self._blocks:
            if block.kind == "link" and not block.link_emitted and now >= block.starts_at and block.box is not None:
                block.link_emitted = True
                self._stroke_target(block)  # fixed now: a note written later can't move the line's start
                self.link_started.emit(LinkRequest(self, block.text, block.box, block.seed, block.starts_at))
        self._note_scroll(now)
        moving = any(block.is_moving(now) for block in self._blocks) or self._highlight_active(now)
        fading = self._fade_at is not None and now >= self._fade_at
        if moving or fading:
            self._timer.setInterval(FRAME_INTERVAL_MS)
            self.update()
            if moving and not fading:
                self._emit_writing_point(now)
        elif self._fade_at is not None:
            self._timer.setInterval(IDLE_CHECK_INTERVAL_MS)
        else:
            self.update()
            self._timer.stop()

    def _note_scroll(self, now: float) -> None:
        """Say `scrolled` when the content's scroll offset has changed since last time (checked on ticks and wheel)."""
        offset = self.scroll_offset(now)
        if offset != self._last_scroll_offset:
            self._last_scroll_offset = offset
            self.scrolled.emit()

    def _emit_writing_point(self, now: float) -> None:
        if now - self._last_writing_emit < WRITING_POINT_INTERVAL_SECONDS:
            return
        local = self._pen_position(now)
        if local is None:
            return
        global_point = self.mapToGlobal(local.toPoint())
        key = (global_point.x(), global_point.y())
        if key != self._last_writing_point:
            self._last_writing_point = key
            self._last_writing_emit = now
            self.writing_point.emit(global_point)

    # ----- geometry shared by painting and the pen -----

    def _paper_rect(self) -> QRectF:
        return QRectF(SHADOW, SHADOW, self.width() - 2 * SHADOW, self.height() - 2 * SHADOW)

    def _block_tops(self, now: float | None = None) -> list[float]:
        paper = self._paper_rect()
        y = paper.top() + TITLE_BAR_HEIGHT + PADDING_TOP - self.scroll_offset(now)
        tops = []
        for block in self._blocks:
            tops.append(y)
            if block.height > 0:
                y += block.height + BLOCK_GAP
        return tops

    def _text_left(self, block: _Block) -> float:
        indent = {"note": NOTE_INDENT, "step": STEP_NUMBER_DIAMETER + STEP_NUMBER_GAP}.get(block.kind, 0)
        if block.kind in ("code", "table"):
            indent = MONO_BLOCK_INSET
        return self._paper_rect().left() + PADDING_X + indent

    def _typed_count(self, block: _Block, now: float) -> int:
        speed = TEXT_STYLES[block.kind][3]
        total = len(block.text) + len(block.sub_text)
        return typed_characters(now - block.starts_at, self._characters_per_second * speed, total)

    def _pen_position(self, now: float) -> QPointF | None:
        """Where the pen is: the newest text or diagram still being written, otherwise a playing animation."""
        started = [
            (block, top)
            for block, top in zip(self._blocks, self._block_tops(now), strict=False)
            if block.starts_at <= now and block.is_moving(now)
        ]
        for block, _ in reversed(started):
            if block.kind in ("ring", "link") and block.progress(now) < 1.0:
                tip = self._stroke_pen(block, now)
                if tip is not None:  # None: names nothing (or failed), nothing to trace
                    return tip  # a stroke being drawn beats everything, even a HIGHLIGHT
        if self._highlight_active(now) and self._scene_painter.highlight_rect is not None:
            return self._scene_painter.highlight_rect.center()  # a ringed object beats the writing
        for block, top in reversed(started):
            if block.progress(now) >= 1.0 or block.kind in ("ring", "link"):
                continue
            if block.kind == "step":
                return self._step_pen(block, top, now)
            if block.kind in TEXT_STYLES:
                return self._text_pen(block, top, now)
            if block.kind == "diagram" and block.diagram is not None:
                area = self._diagram_area(top, block.height)
                layout = block.diagram_layout or layout_diagram(block.diagram, area.width(), area.height())
                shown = min(len(block.diagram.nodes) - 1, int((now - block.starts_at) / NODE_APPEAR_SECONDS))
                x, y, width, height = layout.boxes[max(0, shown)]
                return QPointF(area.left() + x + width / 2, area.top() + y + height)
        for block, top in reversed(started):
            if block.kind == "animation":
                # The scene's busiest object when it has one (circles, plots), otherwise the panel's middle.
                return self._scene_painter.focus_point or self._animation_area(top).center()
        return None

    def _text_pen(self, block: _Block, top: float, now: float) -> QPointF:
        return self._line_pen(block.lines, self._typed_count(block, now), block.kind, self._text_left(block), top)

    def _line_pen(self, lines: list[str], remaining: int, kind: str, left: float, top: float) -> QPointF:
        line_height, metrics = TEXT_STYLES[kind][2], self._metrics[kind]
        for index, line in enumerate(lines):
            if remaining <= len(line) or index == len(lines) - 1:
                x = left + metrics.horizontalAdvance(line[: max(0, remaining)])
                return QPointF(x + 4, top + (index + 1) * line_height - 8)
            remaining -= len(line) + 1
        return QPointF(left, top)

    def _step_pen(self, block: _Block, top: float, now: float) -> QPointF:
        """Along the step text and sub-line while typing, then the tip of the sketch stroke."""
        elapsed = now - block.starts_at
        if block.sketch and elapsed >= block.typing_seconds:
            drawn = partial_subpaths(block.sketch, (elapsed - block.typing_seconds) / SKETCH_DRAW_SECONDS)
            if drawn:
                x, y = drawn[-1][-1]
                origin = self._sketch_origin(block, top)
                return QPointF(origin.x() + x, origin.y() + y)
        typed, left = self._typed_count(block, now), self._text_left(block)
        if typed <= len(block.text) or not block.sub_lines:
            return self._line_pen(block.lines, typed, "step", left, top)
        below = top + len(block.lines) * TEXT_STYLES["step"][2]
        return self._line_pen(block.sub_lines, typed - len(block.text), "subline", left, below)

    def _sketch_origin(self, block: _Block, top: float) -> QPointF:
        paper = self._paper_rect()
        return QPointF(paper.right() - PADDING_X - SKETCH_BOX[0], top + (block.height - SKETCH_BOX[1]) / 2)

    def _diagram_area(self, top: float, block_height: float = DIAGRAM_BLOCK_HEIGHT) -> QRectF:
        paper = self._paper_rect()
        return QRectF(paper.left() + PADDING_X - 8, top + 6, paper.width() - 2 * PADDING_X + 16, block_height - 16)

    def _animation_area(self, top: float) -> QRectF:
        paper = self._paper_rect()
        return QRectF(paper.left() + PADDING_X - 10, top, paper.width() - 2 * PADDING_X + 20, ANIMATION_BLOCK_HEIGHT)

    # ----- mouse: drag by the title bar, x to close, wheel to scroll -----

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position()
        if self.close_button_rect().contains(position):
            return  # handled on release, so a press that slides off doesn't close
        if self._title_bar_rect().contains(position):
            self._glide.stop()  # your drag wins over a glide out of a mark's way
            self._hold_fade()
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        position = event.position()
        self._hold_fade()
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            return
        hovered = self.close_button_rect().contains(position)
        if hovered != self._close_hovered:
            self._close_hovered = hovered
            self.update()
        if hovered:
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
            self._user_position = self.pos()
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if self.close_button_rect().contains(event.position()):
            self._dismissed = True  # gone for the rest of this answer
            self.clear()
            self.closed.emit()

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._close_hovered:
            self._close_hovered = False
            self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt override)
        notches = event.angleDelta().y() / 120
        if not notches or not self._blocks:
            return
        self._hold_fade()
        now = time.monotonic()
        previous_scroll = self._user_scroll
        self._user_scroll = 0.0
        bottom = self.scroll_offset(now)  # how far down the newest line is
        self._user_scroll = max(0.0, min(bottom, previous_scroll + notches * WHEEL_PIXELS_PER_NOTCH))
        self._note_scroll(now)
        self.update()
        event.accept()

    def moveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().moveEvent(event)
        self.moved.emit()

    # ----- painting -----

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt override)
        now = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setOpacity(self._opacity(now))
        paper = self._paper_rect()
        for spread in range(SHADOW, 0, -3):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, int(10 * (1 - spread / SHADOW)) + 3))
            painter.drawRoundedRect(paper.adjusted(-spread / 2, -spread / 4, spread / 2, spread), 18, 18)
        card_shape = QPainterPath()
        card_shape.addRoundedRect(paper, 16, 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(PAPER_COLOR)
        painter.drawPath(card_shape)

        painter.save()
        painter.setClipPath(card_shape)
        painter.fillRect(QRectF(paper.left(), paper.top(), paper.width(), TITLE_BAR_HEIGHT), TITLE_BAR_COLOR)
        painter.restore()
        painter.setFont(self._title_font)
        painter.setPen(TITLE_TEXT_COLOR)
        painter.drawText(
            QRectF(paper.left() + 16, paper.top(), paper.width() - 32, TITLE_BAR_HEIGHT),
            Qt.AlignmentFlag.AlignCenter,
            self._title,
        )
        self._paint_close_button(painter)

        painter.save()
        painter.setClipRect(
            QRectF(paper.left(), paper.top() + TITLE_BAR_HEIGHT, paper.width(), paper.height() - TITLE_BAR_HEIGHT)
        )
        for block, top in zip(self._blocks, self._block_tops(now), strict=False):
            if now < block.starts_at or top > paper.bottom() or top + block.height < paper.top():
                continue
            try:
                if block.kind == "step":
                    self._paint_step(painter, block, top, now)
                elif block.kind in TEXT_STYLES:
                    self._paint_text(painter, block, top, now)
                elif block.kind == "diagram":
                    self._paint_diagram(painter, block, top, now)
                elif block.kind == "animation":
                    self._paint_animation(painter, block, top, now)
                elif block.kind == "pending":
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 60))
                    painter.drawRoundedRect(self._animation_area(top), 12, 12)
            except Exception:  # one bad block must never take the card (or the app) down
                logger.exception("Painting a %s block failed", block.kind)
        self._paint_rings(painter, now)
        painter.restore()
        painter.end()

    def _paint_rings(self, painter: QPainter, now: float) -> None:
        painter.setPen(
            QPen(GREEN, RING_WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        try:
            rings = self._ring_rects(now)
        except Exception:  # one bad ring must never take the card down
            logger.exception("Finding rings failed")
            return
        for block, rect in rings:
            try:
                points = self._ring_stroke(block, rect, now)
                if len(points) > 1:
                    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
            except Exception:
                self._log_stroke_failure(block, "Painting")

    def _paint_close_button(self, painter: QPainter) -> None:
        button = self.close_button_rect()
        painter.save()
        if self._close_hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 22))
            painter.drawEllipse(button)
        painter.setPen(QPen(TITLE_TEXT_COLOR, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        inset = button.width() * 0.32
        cross = button.adjusted(inset, inset, -inset, -inset)
        painter.drawLine(cross.topLeft(), cross.bottomRight())
        painter.drawLine(cross.topRight(), cross.bottomLeft())
        painter.restore()

    def _paint_text(self, painter: QPainter, block: _Block, top: float, now: float) -> None:
        _, _, line_height, _ = TEXT_STYLES[block.kind]
        painter.setFont(self._fonts[block.kind])
        painter.setPen(SOFT_INK_COLOR if block.kind == "note" else INK_COLOR)
        remaining = self._typed_count(block, now)
        left = self._text_left(block)
        if block.kind == "note" and remaining > 0:
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GREEN)
            painter.drawEllipse(QPointF(left - 10, top + line_height - 14), 3.2, 3.2)
            painter.restore()
        mono = block.kind in ("code", "table")
        if mono:  # lines are drawn MONO_BLOCK_INSET lower than text blocks, on a tinted rounded rectangle
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(MONO_BLOCK_FILL)
            paper = self._paper_rect()
            painter.drawRoundedRect(
                QRectF(paper.left() + PADDING_X, top, paper.width() - 2 * PADDING_X, block.height - 4), 8, 8
            )
            painter.restore()
        shift = MONO_BLOCK_INSET if mono else 0
        for index, line in enumerate(block.lines):
            visible = line[: max(0, remaining)]
            remaining -= len(line) + 1
            if visible:
                painter.drawText(QPointF(left, top + shift + (index + 1) * line_height - 8), visible)

    def _paint_step(self, painter: QPainter, block: _Block, top: float, now: float) -> None:
        left = self._text_left(block)
        diameter = STEP_NUMBER_DIAMETER
        circle = QRectF(left - STEP_NUMBER_GAP - diameter, top + 3, diameter, diameter)
        painter.setPen(QPen(CIRCLE_COLOR, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        painter.setFont(ui_font(12, QFont.Weight.DemiBold))
        painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, str(block.step_number))
        typed = self._typed_count(block, now)
        below = top
        for kind, lines, color, remaining in (
            ("step", block.lines, INK_COLOR, typed),
            ("subline", block.sub_lines or [], SOFT_INK_COLOR, typed - len(block.text)),
        ):
            painter.setFont(self._fonts[kind])
            painter.setPen(color)
            line_height = TEXT_STYLES[kind][2]
            for index, line in enumerate(lines):
                if remaining > 0:
                    painter.drawText(QPointF(left, below + (index + 1) * line_height - 8), line[:remaining])
                remaining -= len(line) + 1
            below += len(lines) * line_height
        fraction = (now - block.starts_at - block.typing_seconds) / SKETCH_DRAW_SECONDS
        if not block.sketch or fraction <= 0:
            return
        painter.save()
        painter.translate(self._sketch_origin(block, top))
        painter.setPen(QPen(INK_COLOR, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(NODE_FILL if fraction >= 1.0 else Qt.BrushStyle.NoBrush)
        for points in partial_subpaths(block.sketch, fraction):
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(QPointF(*point))
            painter.drawPath(path)
        painter.restore()

    def _paint_diagram(self, painter: QPainter, block: _Block, top: float, now: float) -> None:
        diagram = block.diagram
        assert diagram is not None
        area = self._diagram_area(top, block.height)
        layout = block.diagram_layout or layout_diagram(diagram, area.width(), area.height())
        elapsed = now - block.starts_at
        node_count = len(diagram.nodes)
        for edge_index, (source, target) in enumerate(diagram.edges):
            edge_progress = (elapsed - node_count * NODE_APPEAR_SECONDS - edge_index * EDGE_DRAW_SECONDS) / (
                EDGE_DRAW_SECONDS
            )
            if edge_progress <= 0:
                continue
            progress = ease_in_out(min(1.0, edge_progress))
            painter.setPen(QPen(ARROW_COLOR, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            start, end, control = self._edge_geometry(layout, source, target, area)
            if control is None:
                tip = QPointF(
                    start.x() + (end.x() - start.x()) * progress, start.y() + (end.y() - start.y()) * progress
                )
                painter.drawLine(start, tip)
                if progress >= 1.0:
                    self._paint_arrowhead(painter, start, end)
            else:
                path = QPainterPath(start)
                steps = max(2, int(24 * progress))
                for step in range(1, steps + 1):
                    u = progress * step / steps
                    path.lineTo(
                        QPointF(
                            (1 - u) ** 2 * start.x() + 2 * (1 - u) * u * control.x() + u * u * end.x(),
                            (1 - u) ** 2 * start.y() + 2 * (1 - u) * u * control.y() + u * u * end.y(),
                        )
                    )
                painter.drawPath(path)
                if progress >= 1.0:
                    self._paint_arrowhead(painter, control, end)
        label_font = self._label_font
        if layout.font_scale < 1.0:
            label_font = ui_font(max(11, round(13 * layout.font_scale)), QFont.Weight.Medium)
        painter.setFont(label_font)
        line_height = LABEL_LINE_HEIGHT * layout.font_scale
        for node_index, label in enumerate(diagram.nodes):
            appear = (elapsed - node_index * NODE_APPEAR_SECONDS) / NODE_APPEAR_SECONDS
            if appear <= 0:
                continue
            appear = ease_in_out(min(1.0, appear))
            x, y, width, height = layout.boxes[node_index]
            scale = 0.85 + 0.15 * appear
            box = QRectF(
                area.left() + x + width * (1 - scale) / 2,
                area.top() + y + height * (1 - scale) / 2,
                width * scale,
                height * scale,
            )
            painter.save()
            painter.setOpacity(painter.opacity() * appear)
            path = QPainterPath()
            path.addRoundedRect(box, 10, 10)
            painter.setPen(QPen(GREEN, 1.6))
            painter.setBrush(NODE_FILL)
            painter.drawPath(path)
            painter.setPen(INK_COLOR)
            lines = layout.lines.get(node_index, (label,))
            lines_top = box.center().y() - len(lines) * line_height / 2
            for line_index, line in enumerate(lines):
                line_rect = QRectF(box.left(), lines_top + line_index * line_height, box.width(), line_height)
                painter.drawText(line_rect, Qt.AlignmentFlag.AlignCenter, line)
            painter.restore()

    @staticmethod
    def _edge_geometry(layout, source: int, target: int, area: QRectF):
        """(start, end, control or None): straight edges between box borders; loop-backs as a curve."""
        sx, sy, sw, sh = layout.boxes[source]
        tx, ty, tw, th = layout.boxes[target]
        if (source, target) in layout.back_edges:
            if layout.horizontal:
                start = QPointF(area.left() + sx + sw / 2, area.top() + sy)
                end = QPointF(area.left() + tx + tw / 2, area.top() + ty)
                lift = max(18.0, abs(start.x() - end.x()) * 0.25)
                return start, end, QPointF((start.x() + end.x()) / 2, min(start.y(), end.y()) - lift)
            start = QPointF(area.left() + sx + sw, area.top() + sy + sh / 2)
            end = QPointF(area.left() + tx + tw, area.top() + ty + th / 2)
            lift = max(18.0, abs(start.y() - end.y()) * 0.25)
            return start, end, QPointF(max(start.x(), end.x()) + lift, (start.y() + end.y()) / 2)
        source_center = QPointF(area.left() + sx + sw / 2, area.top() + sy + sh / 2)
        target_center = QPointF(area.left() + tx + tw / 2, area.top() + ty + th / 2)

        def boundary(center: QPointF, width: float, height: float, toward: QPointF) -> QPointF:
            dx, dy = toward.x() - center.x(), toward.y() - center.y()
            if dx == 0 and dy == 0:
                return center
            scale = min((width / 2) / abs(dx) if dx else math.inf, (height / 2) / abs(dy) if dy else math.inf)
            return QPointF(center.x() + dx * scale, center.y() + dy * scale)

        return boundary(source_center, sw, sh, target_center), boundary(target_center, tw, th, source_center), None

    @staticmethod
    def _paint_arrowhead(painter: QPainter, start: QPointF, end: QPointF) -> None:
        angle = math.atan2(end.y() - start.y(), end.x() - start.x())
        size = 8.0
        left = QPointF(end.x() - size * math.cos(angle - 0.45), end.y() - size * math.sin(angle - 0.45))
        right = QPointF(end.x() - size * math.cos(angle + 0.45), end.y() - size * math.sin(angle + 0.45))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ARROW_COLOR)
        painter.drawPolygon(QPolygonF([end, left, right]))

    def _paint_animation(self, painter: QPainter, block: _Block, top: float, now: float) -> None:
        scene = block.scene
        assert scene is not None
        area = self._animation_area(top)
        appear = min(1.0, (now - block.starts_at) / BLOCK_FADE_SECONDS)
        scene_time = max(0.0, min(scene.duration, now - block.starts_at))
        highlight = None
        if self._highlight is not None and self._highlight[2] is block and self._highlight_active(now):
            highlight = (self._highlight[0], now - self._highlight[1])
        finished = highlight is None and appear >= 1.0 and now - block.starts_at >= scene.duration
        if not finished:
            block.still = None  # playing, fading in or ringed: paint live (re-cached once it settles)
            painter.save()
            painter.setOpacity(painter.opacity() * appear)
            self._paint_animation_contents(painter, area, scene, scene_time, highlight)
            painter.restore()
            block.label_rects = {k: r.translated(0, -top) for k, r in self._scene_painter.label_rects.items()}
            return
        # Keyed on the logical size and the screen's pixel ratio: at 125% scaling the pixmap's own size is rounded,
        # so comparing it to the area would never match, and a move to another monitor needs a sharper picture.
        still_key = (area.width(), area.height(), self.devicePixelRatioF() or 1.0)
        if block.still is None or block.still_key != still_key:
            block.still = self._render_still(scene, area)
            block.still_key = still_key
            block.label_rects = {k: r.translated(0, -top) for k, r in self._scene_painter.label_rects.items()}
        painter.drawPixmap(area.topLeft(), block.still)

    def _paint_animation_contents(
        self, painter: QPainter, area: QRectF, scene: Scene, t: float, highlight: tuple[str, float] | None
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ANIMATION_PANEL)
        painter.drawRoundedRect(area, 12, 12)
        self._scene_painter.paint(painter, area, scene, t, highlight=highlight)

    def _render_still(self, scene: Scene, area: QRectF) -> QPixmap:
        """The animation's last frame as a picture at the screen's pixel ratio (sharp on scaled displays)."""
        ratio = self.devicePixelRatioF() or 1.0
        still = QPixmap(max(1, math.ceil(area.width() * ratio)), max(1, math.ceil(area.height() * ratio)))
        still.setDevicePixelRatio(ratio)
        still.fill(Qt.GlobalColor.transparent)
        still_painter = QPainter(still)
        still_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        still_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        # Painted at the block's real position, so the painter's focus point stays in card coordinates.
        still_painter.translate(-area.left(), -area.top())
        self._paint_animation_contents(still_painter, area, scene, scene.duration, None)
        still_painter.end()
        return still
