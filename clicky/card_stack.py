"""Up to three lesson cards per reply, placed beside each other; the newest card takes new content."""

from collections.abc import Callable

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Signal
from PySide6.QtGui import QGuiApplication

from clicky.card_strokes import match_item
from clicky.lesson_card import LessonCard
from clicky.visuals import MAX_CARDS

CARD_GAP = 16


def place_beside(previous: QRect, size: QSize, available: QRect, gap: int = CARD_GAP) -> QPoint:
    """Top-left for a card next to `previous`: right of it if it fits, else left, else below (clamped on screen)."""
    right = previous.right() + 1 + gap
    if right + size.width() - 1 <= available.right():
        return QPoint(right, previous.top())
    left = previous.left() - gap - size.width()
    if left >= available.left():
        return QPoint(left, previous.top())
    x = max(available.left(), min(previous.left(), available.right() + 1 - size.width()))
    y = max(available.top(), min(previous.bottom() + 1 + gap, available.bottom() + 1 - size.height()))
    return QPoint(x, y)


class CardStack(QObject):
    writing_point = Signal(object)
    faded = Signal()  # the last card is gone
    appeared = Signal()
    moved = Signal()
    closed = Signal()
    link_started = Signal(object)
    card_faded = Signal(object)  # one card is gone (carries it, so its links can be removed)

    def __init__(self, card_factory: Callable[[bool], LessonCard] = lambda wide: LessonCard(wide=wide)) -> None:
        super().__init__()
        self._factory = card_factory
        self._cards: list[LessonCard] = []
        self._in_use = 1  # how many cards the current reply has opened
        self._enabled = True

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
        card.writing_point.connect(self.writing_point)
        card.appeared.connect(self.appeared)
        card.moved.connect(self.moved)
        card.closed.connect(self.closed)
        card.link_started.connect(self.link_started)
        card.faded.connect(lambda card=card: self._on_card_faded(card))
        self._cards.append(card)
        return card

    def _on_card_faded(self, card: LessonCard) -> None:
        self.card_faded.emit(card)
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
            card.set_wide(wide)
        card.set_title(text)

    def open_card(self, title: str, wide: bool = False) -> None:
        if self._in_use >= MAX_CARDS:
            return
        previous = self._current()
        card = self._cards[self._in_use] if self._in_use < len(self._cards) else self._make_card(wide)
        card.set_wide(wide)
        screen = QGuiApplication.screenAt(previous.geometry().center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            card.place_at(place_beside(previous.geometry(), card.size(), screen.availableGeometry()))
        self._in_use += 1
        card.set_title(title)

    def add_heading(self, text: str) -> None:
        self._current().add_heading(text)

    def add_note(self, text: str) -> None:
        self._current().add_note(text)

    def add_formula(self, text: str) -> None:
        self._current().add_formula(text)

    def add_step(self, spec: str) -> None:
        self._current().add_step(spec)

    def set_diagram(self, spec: str) -> None:
        self._current().set_diagram(spec)

    def play_animation(self, scene) -> None:
        self._current().play_animation(scene)

    def highlight(self, label: str) -> None:
        self._current().highlight(label)

    def _card_with(self, item: str) -> LessonCard:
        for card in reversed(self._cards[: self._in_use]):
            if match_item(item, card.items()) is not None:
                return card
        return self._current()

    def ring(self, item: str) -> None:
        self._card_with(item).ring(item)

    def link(self, item: str, box: tuple[int, int, int, int]) -> None:
        self._card_with(item).link(item, box)

    def anchor_for(self, card: LessonCard, item: str, toward: tuple[int, int, int, int]) -> QPoint:
        return card.anchor_for(item, toward)

    def finish(self) -> None:
        for card in self._cards:
            card.finish()

    def clear(self) -> None:
        for card in self._cards:
            card.clear()

    def start_reply(self) -> None:
        self._in_use = 1
        for card in self._cards:
            card.start_reply()
        if self._cards:
            self._cards[0].place_at(None)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for card in self._cards:
            card.set_enabled(enabled)

    def forget_marks(self) -> None:
        for card in self._cards:
            card.forget_marks()

    def avoid(self, rect: QRect, seconds: float | None = None) -> None:
        for card in self._cards:
            card.avoid(rect, seconds)
