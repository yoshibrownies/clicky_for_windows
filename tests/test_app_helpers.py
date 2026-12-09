import logging
import sys
import threading

from clicky.app import choose_model_for_backend, install_exception_logging, mask_worker_url


def test_choose_model_for_backend():
    # Sonnet, not Opus: Opus with screenshots often passes the 14 s mark, which hands the answer to the Windows voice.
    assert choose_model_for_backend("subscription", "gpt-6.1-terra") == "claude-sonnet-5-5"
    assert choose_model_for_backend("subscription", "claude-opus-5-5") == "claude-opus-5-5"
    assert choose_model_for_backend("subscription", "claude-haiku-5-5") == "claude-haiku-5-5"
    assert choose_model_for_backend("api", "claude-sonnet-5-5") == "gpt-6.1-terra"
    assert choose_model_for_backend("api", "gpt-6-luna") == "gpt-6-luna"


def test_the_card_avoids_where_a_mark_is_drawn_not_just_the_marked_box():
    from types import SimpleNamespace

    from clicky.app import mark_avoid_rect

    underline = mark_avoid_rect(SimpleNamespace(kind="underline", box=(200, 300, 460, 326)))
    assert underline.top() <= 300 and underline.bottom() > 326  # the stroke sits under the text
    circle = mark_avoid_rect(SimpleNamespace(kind="circle", box=(200, 300, 460, 326)))
    assert circle.left() < 200 and circle.right() > 460 and circle.top() < 300 and circle.bottom() > 326
    link = mark_avoid_rect(SimpleNamespace(kind="link", box=(200, 300, 460, 326)))
    assert link.left() < 200 and link.bottom() > 326  # the link's box is padded round the target
    assert mark_avoid_rect(SimpleNamespace(kind="circle", box=None)) is None


def test_mask_worker_url_hides_the_spendable_host():
    masked = mask_worker_url("https://clicky-proxy.yoshi-secret.workers.dev")
    assert "yoshi-secret" not in masked
    assert masked.startswith("https://")
    assert mask_worker_url("http://127.0.0.1:8787") == "http://127.0.0.1:8787"  # local dev stays readable


def test_uncaught_exceptions_reach_the_log(caplog):
    previous_hooks = (sys.excepthook, threading.excepthook)
    try:
        install_exception_logging()
        with caplog.at_level(logging.CRITICAL, logger="clicky"):
            try:
                raise ValueError("boom in a Qt slot")
            except ValueError:
                sys.excepthook(*sys.exc_info())

            def crash_in_thread() -> None:
                raise RuntimeError("boom in a thread")

            worker = threading.Thread(target=crash_in_thread)
            worker.start()
            worker.join()
        messages = " ".join(record.getMessage() + str(record.exc_info) for record in caplog.records)
        assert "boom in a Qt slot" in messages
        assert "boom in a thread" in messages
    finally:
        sys.excepthook, threading.excepthook = previous_hooks


def test_escape_stops_speech_and_clears_the_screen():
    from clicky.app import build_escape_handler

    calls = []

    class FakeController:
        def stop_speaking(self) -> bool:
            calls.append("stop")
            return True

    visible = {"value": False}
    handle_escape = build_escape_handler(FakeController(), lambda: calls.append("clear"), lambda: visible["value"])
    handle_escape()
    assert calls == ["stop"]  # nothing on screen, but the voice still stops
    visible["value"] = True
    handle_escape()
    assert calls == ["stop", "stop", "clear"]


def test_clear_all_clears_every_card_and_link(qt_app):
    from PySide6.QtTest import QTest

    from clicky.annotations import AnnotationLayer
    from clicky.app import build_clear_controls
    from clicky.card_stack import CardStack

    class Quiet:
        def cancel(self):
            pass

        dismiss_bubble = hide_options = release_guide = cancel

        def isVisible(self):  # noqa: N802 (mirrors Qt)
            return False

        has_bubble = False

    stack = CardStack()
    layer = AnnotationLayer()
    try:
        stack.add_note("a")
        stack.open_card("b")
        stack.add_note("b")
        quiet = Quiet()
        clear_all, _visible = build_clear_controls(quiet, layer, stack, quiet, quiet)
        clear_all()
        QTest.qWait(300)
        assert not stack.is_visible()
    finally:
        stack.close()
        layer.close_all()


def _clear_fakes():
    calls = []

    class Fake:
        def __init__(self, name, visible=False):
            self.name, self.visible = name, visible

        def clear(self):
            calls.append(self.name)

        cancel = dismiss_bubble = hide_options = release_guide = forget_marks = clear

        def is_visible(self):
            return False

        def visible_windows(self):
            return []

        def isVisible(self):  # noqa: N802 (mirrors Qt)
            return self.visible

        has_bubble = False

    class FakePanel(Fake):
        def __init__(self, visible=False, task=False):
            super().__init__("panel", visible)
            self.task = task

        def clear_loose(self):
            calls.append("panel.clear_loose")

        def has_task(self):
            return self.task

    return calls, Fake, FakePanel


def test_clear_all_clears_the_panels_loose_items_only():
    from clicky.app import build_clear_controls

    calls, Fake, FakePanel = _clear_fakes()
    fakes = [Fake(name) for name in ("director", "layer", "cards", "chips", "overlay")]
    clear_all, _visible = build_clear_controls(*fakes, panel=FakePanel())
    clear_all()
    assert "panel.clear_loose" in calls


def test_a_panel_with_a_task_is_not_something_to_clear():
    from clicky.app import build_clear_controls

    _calls, Fake, FakePanel = _clear_fakes()
    fakes = [Fake(name) for name in ("director", "layer", "cards", "chips", "overlay")]
    _clear, visible = build_clear_controls(*fakes, panel=FakePanel(visible=True, task=True))
    assert not visible()
    _clear, visible = build_clear_controls(*fakes, panel=FakePanel(visible=True, task=False))
    assert visible()
    _clear, visible = build_clear_controls(*fakes)  # no panel: as before
    assert not visible()


def test_chips_sit_under_the_last_card(qt_app):
    from clicky.app import chips_anchor
    from clicky.card_stack import CardStack

    stack = CardStack()
    try:
        stack.add_note("a")
        stack.open_card("b")
        stack.add_note("b")
        assert chips_anchor(stack) == stack.cards()[1].geometry()
    finally:
        stack.close()


def test_route_card_event_sends_each_card_tag_to_the_stack():
    from types import SimpleNamespace

    from PySide6.QtCore import QPoint, QRect

    from clicky.app import route_card_event

    calls = []

    class Cards:
        def __getattr__(self, name):
            return lambda *args: calls.append((name, *args))

    def event(kind, text="", label="", box=None):
        return SimpleNamespace(kind=kind, text=text, label=label, box=box)

    cards = Cards()
    route_card_event(cards, event("title", "Topic", "wide"))
    route_card_event(cards, event("card", "Second"))
    route_card_event(cards, event("step", "Mix||"))
    route_card_event(cards, event("ring", "Mix"))
    route_card_event(cards, event("link", "Mix", box=(10, 20, 110, 70)))
    assert calls == [
        ("set_title", "Topic", True),
        ("open_card", "Second", False),
        ("add_step", "Mix||"),
        ("ring", "Mix"),
        ("link", "Mix", (10, 20, 110, 70)),
        ("avoid", QRect(QPoint(1, 11), QPoint(119, 79))),  # the link's padded box, not just its target
    ]


def test_route_card_event_plays_short_drawing_tags():
    from types import SimpleNamespace

    from clicky.app import route_card_event
    from clicky.scene import Scene

    played = []

    class Cards:
        def play_animation(self, scene):
            played.append(scene)

    route_card_event(Cards(), SimpleNamespace(kind="motion", label="compare", text="a = 3, b = 7", box=None))
    route_card_event(Cards(), SimpleNamespace(kind="motion", label="compare", text="a = x", box=None))
    route_card_event(Cards(), SimpleNamespace(kind="motion", label="nope", text="a = 3, b = 7", box=None))
    assert len(played) == 1 and isinstance(played[0], Scene)
    assert played[0].has_label("b")
