from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QGuiApplication

from clicky.card_stack import CardStack, place_beside
from clicky.lesson_card import LessonCard


def make_stack() -> CardStack:
    def factory(wide: bool) -> LessonCard:
        card = LessonCard(characters_per_second=400, linger_seconds=0.2, fade_seconds=0.1, wide=wide)
        card.show = lambda: None  # keep tests off the real screen
        return card

    return CardStack(factory)


def test_place_beside_right_then_left_then_below():
    avail = QRect(0, 0, 1920, 1080)
    assert place_beside(QRect(100, 50, 444, 400), QSize(444, 300), avail) == QPoint(560, 50)
    assert place_beside(QRect(1400, 50, 444, 400), QSize(444, 300), avail) == QPoint(940, 50)
    assert place_beside(QRect(700, 50, 704, 400), QSize(704, 300), avail).y() == 50 + 400 + 16


def test_open_card_adds_up_to_three_and_routes_content(qt_app):
    stack = make_stack()
    stack.add_note("first")
    stack.open_card("second", wide=True)
    stack.add_step("Mix||")
    stack.open_card("third")
    stack.open_card("fourth")
    stack.add_note("still third")
    cards = stack.cards()
    assert len(cards) == 3 and cards[1].card_width == 680 and cards[1].title == "second"
    assert cards[2].content_blocks()[-1] == ("note", "still third")


def test_ring_goes_to_the_card_that_has_the_item(qt_app):
    stack = make_stack()
    stack.add_step("Mix dough||")
    stack.open_card("other")
    stack.ring("Mix dough")
    assert stack.cards()[0]._blocks[-1].kind == "ring"


def test_clear_removes_every_card_and_reports_each(qt_app):
    stack = CardStack()  # real cards: visibility decides when the last one is gone
    gone = []
    faded = []
    stack.card_faded.connect(gone.append)
    stack.faded.connect(lambda: faded.append(True))
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    stack.open_card("c")
    stack.add_note("c")
    for card in stack.cards():
        card._reset()
    assert len(gone) == 3 and faded == [True]


def test_new_reply_starts_with_one_card(qt_app):
    stack = CardStack()  # real cards: visibility decides when the last one is gone
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    for card in stack.cards():
        card._reset()
    stack.start_reply()
    stack.add_note("fresh")
    assert [len(c.content_blocks()) for c in stack.cards()] == [1, 0]


def test_second_card_keeps_its_placed_spot(qt_app):
    stack = CardStack()  # real cards: visibility decides when the last one is gone
    stack.add_note("first")
    stack.open_card("second")
    stack.add_note("second note")
    first, second = stack.cards()
    screen = QGuiApplication.screenAt(first.geometry().center()) or QGuiApplication.primaryScreen()
    expected = place_beside(first.geometry(), second.size(), screen.availableGeometry())
    assert second.pos() == expected
    assert second.pos() != first.pos()
