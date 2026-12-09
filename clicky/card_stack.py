"""Up to three lesson cards per reply, placed beside each other; the newest card takes new content."""

import math
import time
from collections.abc import Callable, Sequence

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Signal
from PySide6.QtGui import QGuiApplication

from clicky.card_strokes import match_item
from clicky.lesson_card import LessonCard
from clicky.visuals import MAX_CARDS

CARD_GAP = 16


def place_beside(
    previous: QRect, size: QSize, available: QRect, gap: int = CARD_GAP, occupied: Sequence[QRect] = ()
) -> QPoint:
    """Top-left for a card next to `previous`: right of it if it fits, else left, else below (clamped on screen).

    A right or left spot that would overlap any `occupied` rect is skipped.
    """

    def free(spot: QPoint) -> bool:
        return not any(QRect(spot, size).intersects(rect) for rect in occupied)

    right = QPoint(previous.right() + 1 + gap, previous.top())
    if right.x() + size.width() - 1 <= available.right() and free(right):
        return right
    left = QPoint(previous.left() - gap - size.width(), previous.top())
    if left.x() >= available.left() and free(left):
        return left
    x = max(available.left(), min(previous.left(), available.right() + 1 - size.width()))
    y = max(available.top(), min(previous.bottom() + 1 + gap, available.bottom() + 1 - size.height()))
    return QPoint(x, y)


class CardStack(QObject):
    writing_point = Signal(object)
    faded = Signal()  # the last card is gone
    appeared = Signal()
    moved = Signal()
    scrolled = Signal()  # some card's content scrolled (its links' anchors moved)
    closed = Signal()
    link_started = Signal(object)
    card_faded = Signal(object)  # one card is gone (carries it, so its links can be removed)

    def __init__(self, card_factory: Callable[[bool], LessonCard] = lambda wide: LessonCard(wide=wide)) -> None:
        super().__init__()
        self._factory = card_factory
        self._cards: list[LessonCard] = []
        self._in_use = 1  # how many cards the current reply has opened
        self._enabled = True
        self._marks: list[tuple[QRect, float]] = []  # live avoid rects (global) with their expiry
        self._keep_out: QRect | None = None  # fixed area every card keeps clear of (the task panel)
        self._opening = False
        self._first_named = False  # this reply has titled or written on the first card

    def cards(self) -> list[LessonCard]:
        return list(self._cards)

    def is_visible(self) -> bool:
        return any(card.isVisible() for card in self._cards)

    def last_geometry(self) -> QRect | None:
        for card in reversed(self._cards[: self._in_use]):
            if card.isVisible():
                return card.geometry()
        return None

    def _make_card(self, wide: bool) -> LessonCard:
        card = self._factory(wide)
        card.set_enabled(self._enabled)
        self._replay_marks(card)
        card.set_keep_out(self._keep_out)
        card.writing_point.connect(lambda point, card=card: self._forward_pen(card, point))
        card.appeared.connect(self.appeared)
        card.moved.connect(self.moved)
        card.scrolled.connect(self.scrolled)
        card.closed.connect(self.closed)
        card.link_started.connect(self.link_started)
        card.faded.connect(lambda card=card: self._on_card_faded(card))
        self._cards.append(card)
        return card

    def _in_use_cards(self) -> list[LessonCard]:
        return self._cards[: self._in_use]

    def _forward_pen(self, card: LessonCard, point: QPoint) -> None:
        """One pen for the buddy: a card that isn't writing (an animation playing on) yields to one that is."""
        now = time.monotonic()
        if not card.is_writing(now) and any(
            other.is_writing(now) for other in self._in_use_cards() if other is not card
        ):
            return
        self.writing_point.emit(point)

    def _join_queue(self, card: LessonCard) -> LessonCard:
        """The cards share one write queue: `card`'s next block waits for every other card's writing."""
        if self._in_use == 1:
            self._first_named = True  # content on the first card: a [CARD] after it opens a second one
        others = [other.queue_end() for other in self._in_use_cards() if other is not card]
        card.hold_until(max(others, default=0.0))
        return card

    def _on_card_faded(self, card: LessonCard) -> None:
        self.card_faded.emit(card)
        if self._opening:
            return
        if not self.is_visible():
            self._in_use = 1
            self.faded.emit()

    def _current(self) -> LessonCard:
        if not self._cards:
            self._make_card(False)
        return self._cards[min(self._in_use, len(self._cards)) - 1]

    def set_title(self, text: str, wide: bool = False) -> None:
        if not self._cards:
            self._make_card(wide)
        card = self._current()
        if self._in_use == 1:
            self._first_named = True
            card.set_wide(wide)
        card.set_title(text)

    def _live_marks(self) -> list[tuple[QRect, float]]:
        now = time.monotonic()
        self._marks = [(rect, expires) for rect, expires in self._marks if expires > now]
        return list(self._marks)

    def _replay_marks(self, card: LessonCard) -> None:
        card.forget_marks()
        now = time.monotonic()
        for rect, expires in self._live_marks():
            card.avoid(rect, None if math.isinf(expires) else expires - now)

    def open_card(self, title: str, wide: bool = False) -> None:
        if not self._first_named and self._in_use == 1:
            self.set_title(title, wide)  # a reply's first [CARD] names the first card, like [TITLE]
            return
        if self._in_use >= MAX_CARDS:
            return
        previous = self._current()
        self._opening = True
        try:
            if self._in_use < len(self._cards):
                card = self._cards[self._in_use]
                if card.isVisible() or card.content_blocks():
                    card.discard()  # still fading from the last reply: start clean so width and spot apply
                self._replay_marks(card)
            else:
                card = self._make_card(wide)
        finally:
            self._opening = False
        card.set_wide(wide)
        screen = QGuiApplication.screenAt(previous.geometry().center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            cards = [c.geometry() for c in self._cards[: self._in_use]]
            marks = [rect for rect, _ in self._live_marks()]
            if self._keep_out is not None:
                marks.append(self._keep_out)
            spot = place_beside(previous.geometry(), card.size(), available, occupied=cards + marks)
            if QRect(spot, card.size()).intersects(previous.geometry()) or any(
                QRect(spot, card.size()).intersects(rect) for rect in cards
            ):
                spot = place_beside(previous.geometry(), card.size(), available, occupied=cards)
            card.place_at(spot)
        self._in_use += 1
        card.set_title(title)

    def add_heading(self, text: str) -> None:
        self._join_queue(self._current()).add_heading(text)

    def add_note(self, text: str) -> None:
        self._join_queue(self._current()).add_note(text)

    def add_formula(self, text: str) -> None:
        self._join_queue(self._current()).add_formula(text)

    def add_code(self, text: str) -> None:
        self._join_queue(self._current()).add_code(text)

    def add_table(self, text: str) -> None:
        self._join_queue(self._current()).add_table(text)

    def add_step(self, spec: str) -> None:
        self._join_queue(self._current()).add_step(spec)

    def set_diagram(self, spec: str) -> None:
        self._join_queue(self._current()).set_diagram(spec)

    def play_animation(self, scene) -> None:
        self._join_queue(self._current()).play_animation(scene)

    def reserve_animation(self, name: str) -> None:
        self._join_queue(self._current()).reserve_animation(name)

    def fill_animation(self, name: str, scene) -> bool:
        """Fill the newest slot kept for `name`, on whichever card holds it."""
        for card in reversed(self._in_use_cards()):
            if card.has_pending(name) and card.fill_animation(name, scene):
                return True
        return False

    def drop_pending(self, after: float) -> None:
        for card in self._cards:  # every card, in use or not: nothing of a finished reply may keep a faint panel
            card.drop_pending(after)

    def _card_with_pending(self) -> LessonCard | None:
        return next((card for card in reversed(self._in_use_cards()) if card.has_pending()), None)

    def highlight(self, label: str) -> None:
        for card in reversed(self._in_use_cards()):
            if card.has_animation_label(label):
                card.highlight(label)
                return
        (self._card_with_pending() or self._current()).highlight(label)

    def _card_with(self, item: str) -> LessonCard:
        for card in reversed(self._cards[: self._in_use]):
            if match_item(item, card.items()) is not None:
                return card
        return self._card_with_pending() or self._current()

    def ring(self, item: str) -> None:
        self._join_queue(self._card_with(item)).ring(item)

    def link(self, item: str, box: tuple[int, int, int, int]) -> None:
        self._join_queue(self._card_with(item)).link(item, box)

    def anchor_for(self, card: LessonCard, item: str, toward: tuple[int, int, int, int]) -> QPoint:
        return card.anchor_for(item, toward)

    def finish(self) -> None:
        for card in self._cards:
            card.finish()

    def clear(self) -> None:
        self._first_named = False
        for card in self._cards:
            card.clear()

    def start_reply(self) -> None:
        self._in_use = 1
        self._first_named = False
        for card in self._cards:
            card.start_reply()
        if self._cards:
            self._cards[0].place_at(None)

    def close(self) -> None:
        for card in self._cards:
            card.close()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for card in self._cards:
            card.set_enabled(enabled)

    def raise_cards(self) -> None:
        """Put the visible cards above the screen marks, so a mark the card couldn't get away from never covers its
        writing (the buddy is raised after this and stays on top of everything)."""
        for card in self._cards:
            if card.isVisible():
                card.raise_()

    def set_keep_out(self, rect: QRect | None) -> None:
        self._keep_out = None if rect is None else QRect(rect)
        for card in self._cards:
            card.set_keep_out(self._keep_out)

    def forget_marks(self) -> None:
        self._marks = []
        for card in self._cards:
            card.forget_marks()

    def avoid(self, rect: QRect, seconds: float | None = None) -> None:
        expires = math.inf if seconds is None else time.monotonic() + seconds
        self._marks.append((QRect(rect), expires))
        for card in self._cards:
            card.avoid(rect, seconds)
