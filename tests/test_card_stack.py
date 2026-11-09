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


def _screen_rect(card) -> QRect:
    screen = QGuiApplication.screenAt(card.geometry().center()) or QGuiApplication.primaryScreen()
    return screen.availableGeometry()


class _WideScreen:
    @staticmethod
    def availableGeometry() -> QRect:  # noqa: N802 (Qt name)
        return QRect(0, 0, 1920, 1080)


class _FakeGuiApplication:
    @staticmethod
    def screenAt(point):  # noqa: N802 (Qt name)
        return _WideScreen()

    @staticmethod
    def primaryScreen():  # noqa: N802 (Qt name)
        return _WideScreen()


def test_new_card_avoids_marks_drawn_before_it_opened(qt_app, monkeypatch):
    monkeypatch.setattr("clicky.card_stack.QGuiApplication", _FakeGuiApplication)
    stack = make_stack()
    stack.add_note("first")
    first = stack.cards()[0]
    first.move(100, 50)
    right_spot = QPoint(first.geometry().right() + 1 + 16, first.geometry().top())
    mark = QRect(right_spot, first.size())  # exactly where card 2 would go
    stack.avoid(mark)
    stack.open_card("second")
    stack.add_note("x")
    second = stack.cards()[1]
    assert second.pos() != right_spot
    assert not second.geometry().intersects(mark)


def test_forget_marks_clears_the_stacks_marks(qt_app):
    stack = make_stack()
    stack.add_note("first")
    stack.avoid(QRect(0, 0, 50, 50))
    stack.forget_marks()
    assert stack._live_marks() == []


def test_reused_visible_spare_gets_spot_and_width(qt_app):
    stack = CardStack()
    stack.add_note("a")
    stack.open_card("b")
    stack.add_note("b")
    stack.start_reply()
    spare = stack.cards()[1]
    assert spare.isVisible()  # still up from the last reply
    first = stack.cards()[0]
    stack.open_card("again", wide=True)
    assert spare.card_width == 680 and spare.title == "again"
    spare.add_note("fresh")
    expected = place_beside(first.geometry(), spare.size(), _screen_rect(first), occupied=[first.geometry()])
    assert spare.pos() == expected


def test_third_card_never_lands_on_the_first(qt_app, monkeypatch):
    monkeypatch.setattr("clicky.card_stack.QGuiApplication", _FakeGuiApplication)
    stack = make_stack()
    stack.add_note("first")
    first = stack.cards()[0]
    width = first.width()
    right_edge_x = 1920 - width - 5
    first.move(right_edge_x - 16 - width, 50)  # card 2 lands right of it, against the right edge
    stack.open_card("second")
    stack.add_note("two")
    second = stack.cards()[1]
    assert second.geometry().right() + 1 + 16 + width > 1920  # nothing fits right of card 2
    stack.open_card("third")
    stack.add_note("three")
    third = stack.cards()[2]
    assert not third.geometry().intersects(first.geometry())
    assert not third.geometry().intersects(second.geometry())
