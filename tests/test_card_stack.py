import time
from unittest.mock import patch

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


def test_raise_cards_puts_every_visible_card_above_the_screen_marks(qt_app):
    stack = make_stack()
    stack.set_title("first")
    raised = []
    for card in stack.cards():
        card.isVisible = lambda: True
        card.raise_ = lambda card=card: raised.append(card)
    stack.raise_cards()
    assert raised == stack.cards()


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
    stack.set_title("t")  # a reply's first [CARD] would name the first card instead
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


def _block_end(block) -> float:
    return block.starts_at + block.reveal_seconds


def test_a_new_card_waits_for_the_previous_cards_writing(qt_app):
    stack = make_stack()
    stack.set_title("t")
    for i in range(4):
        stack.add_note(f"a fairly long note that takes a while to type out number {i}")
    stack.open_card("second")
    stack.add_note("second card note")
    first, second = stack.cards()
    assert first.queue_end() == _block_end(first._blocks[-1])
    assert second._blocks[0].starts_at >= first.queue_end() - 1e-6


def test_a_ring_on_an_earlier_card_joins_the_queue_both_ways(qt_app):
    stack = make_stack()
    stack.add_step("Mix dough||")
    stack.open_card("second")
    stack.add_note("a note on the second card that types for a little while")
    stack.ring("Mix dough")
    stack.add_note("after the ring")
    first, second = stack.cards()
    ring = first._blocks[-1]
    assert ring.kind == "ring" and ring.starts_at >= _block_end(second._blocks[0]) - 1e-6
    assert second._blocks[-1].starts_at >= _block_end(ring) - 1e-6


def test_the_buddy_follows_one_card_at_a_time(qt_app):
    import time

    from PySide6.QtWidgets import QApplication

    stack = make_stack()
    owners = []
    try:
        stack.set_title("t")
        for i in range(4):
            stack.add_note(f"a fairly long note that takes a while to type out number {i}")
        stack.open_card("second")
        stack.add_note("second card note being typed after the first one")
        first, second = stack.cards()
        assert not first.geometry().intersects(second.geometry())

        def owner(point) -> str:
            return "0" if first.geometry().contains(point) else ("1" if second.geometry().contains(point) else "?")

        stack.writing_point.connect(lambda point: owners.append(owner(point)))
        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        sequence = "".join(owners)
        assert "0" in sequence and "1" in sequence
        assert sequence.strip("?") == "0" * sequence.count("0") + "1" * sequence.count("1")
    finally:
        stack.close()


def test_a_writing_card_silences_another_cards_animation(qt_app):
    stack = make_stack()
    seen = []
    stack.writing_point.connect(seen.append)
    stack.add_note("first")
    stack.open_card("second")
    stack.add_note("second card note being typed")
    first, second = stack.cards()
    writing = second._blocks[0].starts_at + 0.005
    with patch("clicky.card_stack.time.monotonic", return_value=writing):
        first.writing_point.emit(QPoint(1, 1))  # e.g. an animation still playing on the first card
        assert seen == []
        second.writing_point.emit(QPoint(2, 2))
    assert seen == [QPoint(2, 2)]


def test_the_first_card_tag_of_a_reply_names_the_first_card(qt_app):
    stack = make_stack()
    stack.open_card("only card", wide=True)
    stack.add_note("hello")
    cards = stack.cards()
    assert len(cards) == 1 and cards[0].title == "only card" and cards[0].card_width == 680


def test_title_then_card_still_opens_a_second_card(qt_app):
    stack = make_stack()
    stack.set_title("a")
    stack.open_card("b")
    stack.add_note("on b")
    cards = stack.cards()
    assert [c.title for c in cards] == ["a", "b"] and cards[1].content_blocks() == [("note", "on b")]


def test_each_reply_starts_by_naming_the_first_card_again(qt_app):
    stack = make_stack()
    stack.add_note("old")
    stack.clear()
    stack.start_reply()
    stack.open_card("fresh")
    assert len(stack.cards()) == 1 and stack.cards()[0].title == "fresh"


def test_title_and_width_survive_a_question_asked_while_the_card_is_up(qt_app):
    import time

    from PySide6.QtWidgets import QApplication

    stack = CardStack()  # real cards: clear() fades only a visible card
    try:
        stack.set_title("old")
        stack.add_note("old note")
        for _ in range(5):
            QApplication.processEvents()
        stack.forget_marks()
        stack.clear()
        stack.start_reply()
        time.sleep(0.25)  # past the start of the 0.2 s clear fade, before a tick resets the card
        stack.set_title("new topic", True)
        stack.add_note("fresh")
        card = stack.cards()[0]
        assert card.title == "new topic" and card.card_width == 680
        assert card.content_blocks() == [("note", "fresh")]
    finally:
        stack.close()


def test_stack_forwards_scrolling(qt_app):
    stack = make_stack()
    seen = []
    stack.scrolled.connect(lambda: seen.append(True))
    stack.add_note("a")
    stack.cards()[0].scrolled.emit()
    assert seen == [True]


def test_stack_fills_and_drops_pending_animations_on_the_card_that_holds_them(qt_app):
    from tests.test_lesson_card import tiny_scene

    stack = make_stack()
    stack.add_note("first")
    stack.reserve_animation("roll")
    stack.open_card("second")
    stack.reserve_animation("spin")
    first, second = stack.cards()[:2]
    assert stack.fill_animation("roll", tiny_scene()) is True
    assert first.content_blocks()[-1][0] == "animation"
    stack.drop_pending(time.monotonic() + 1)
    assert [kind for kind, _ in second.content_blocks()] == []
    assert stack.fill_animation("spin", tiny_scene()) is False


def test_stack_routes_a_waiting_ring_to_the_card_holding_the_placeholder(qt_app):
    from tests.test_lesson_card import tiny_scene

    stack = make_stack()
    stack.add_note("first")
    stack.open_card("second")
    stack.reserve_animation("roll")
    stack.open_card("third")
    stack.add_note("third note")
    stack.ring("ball")
    first, second, third = stack.cards()[:3]
    assert second.content_blocks()[-1] == ("ring", "ball")
    assert not any(kind == "ring" for kind, _ in third.content_blocks())
    stack.fill_animation("roll", tiny_scene())
    assert second._blocks[-1].target is not None


def test_stack_keep_out_reaches_existing_and_later_cards(qt_app):
    stack = make_stack()
    stack.add_note("first")
    area = QRect(0, 0, 50, 50)
    stack.set_keep_out(area)
    assert stack.cards()[0]._keep_out == area
    stack.open_card("second")
    stack.add_note("x")
    assert stack.cards()[1]._keep_out == area
    stack.forget_marks()
    assert all(card._keep_out == area for card in stack.cards())
    stack.set_keep_out(None)
    assert all(card._keep_out is None for card in stack.cards())
