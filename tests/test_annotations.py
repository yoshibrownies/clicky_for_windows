import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from clicky.annotations import CIRCLE_COLOR, AnnotationLayer, ellipse_points, partial_polyline, underline_points
from clicky.card_strokes import LINK_DRAW_SECONDS, LinkRequest
from clicky.controller import ScreenVisualEvent


class _FakeScreen:
    def __init__(self, name, geometry):
        self._name, self._geometry = name, geometry

    def name(self):
        return self._name

    def geometry(self):
        return self._geometry


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def test_underline_runs_left_to_right_just_under_the_text():
    points = underline_points(100, 300, 220, seed=3)
    xs = [x for x, _ in points]
    assert xs[0] == pytest.approx(100, abs=2) and xs[-1] == pytest.approx(300, abs=2)
    assert xs == sorted(xs)
    assert all(220 <= y <= 230 for _, y in points)  # a few px below the text's bottom edge, gentle wobble


def test_underline_is_deterministic_per_seed():
    assert underline_points(0, 50, 10, seed=1) == underline_points(0, 50, 10, seed=1)
    assert underline_points(0, 50, 10, seed=1) != underline_points(0, 50, 10, seed=2)


def test_ellipse_surrounds_the_box_and_overshoots_its_start():
    left, top, right, bottom = 400, 50, 480, 90
    points = ellipse_points((left, top, right, bottom), seed=0)
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    assert min(xs) < left and max(xs) > right and min(ys) < top and max(ys) > bottom
    assert len(points) > 40


@pytest.mark.parametrize("kind", ["underline", "circle"])
def test_mark_extent_covers_the_whole_drawn_stroke(kind):
    from clicky.annotations import CIRCLE_WIDTH, UNDERLINE_WIDTH, mark_extent

    box = (200, 300, 460, 326)
    left, top, right, bottom = mark_extent(kind, box)
    for seed in range(1, 8):
        if kind == "underline":
            points, half_pen = underline_points(200, 460, 326, seed=seed), UNDERLINE_WIDTH / 2
        else:
            points, half_pen = ellipse_points(box, seed=seed), CIRCLE_WIDTH / 2
        for x, y in points:
            assert left <= x - half_pen and x + half_pen <= right
            assert top <= y - half_pen and y + half_pen <= bottom
    assert (left, top) <= (200, 300) and right >= 460  # and the marked thing itself


def test_underline_is_a_see_through_highlighter_hugging_the_text():
    from clicky.annotations import UNDERLINE_COLOR, UNDERLINE_WIDTH

    assert UNDERLINE_COLOR.alpha() <= 140  # text under a stroke that lands low stays readable
    lowest = max(y for _, y in underline_points(0, 300, 100, seed=3)) + UNDERLINE_WIDTH / 2
    assert lowest <= 100 + 8  # the next line of text starts a few pixels below this one


def test_partial_polyline_grows_with_progress():
    points = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0)]
    assert partial_polyline(points, 0.0) == [(0.0, 0.0)]
    assert partial_polyline(points, 1.0) == points
    half = partial_polyline(points, 0.5)
    assert half[-1] == pytest.approx((10.0, 0.0))
    quarter = partial_polyline(points, 0.25)
    assert quarter[-1] == pytest.approx((5.0, 0.0))


def test_layer_draws_marks_then_fades_and_stops_its_timer(qt_app):
    screen_geometry = QGuiApplication.primaryScreen().geometry()
    origin_x, origin_y = screen_geometry.x(), screen_geometry.y()
    layer = AnnotationLayer(linger_seconds=0.1, fade_seconds=0.1)
    try:
        layer.add_mark(
            ScreenVisualEvent(
                kind="underline", fraction=0, box=(origin_x + 50, origin_y + 40, origin_x + 250, origin_y + 60)
            )
        )
        layer.add_mark(
            ScreenVisualEvent(
                kind="circle", fraction=0, box=(origin_x + 300, origin_y + 100, origin_x + 380, origin_y + 140)
            )
        )
        assert layer.is_animating
        pump(0.8)  # draw-in animations complete
        windows = layer.visible_windows()
        assert len(windows) == 1
        image = windows[0].grab().toImage()
        painted = sum(1 for x in range(40, 400, 4) for y in range(30, 160, 4) if image.pixelColor(x, y).alpha() > 0)
        assert painted > 20
        layer.finish()
        pump(0.6)
        assert layer.visible_windows() == []
        assert not layer.is_animating
    finally:
        layer.close_all()


def test_clear_removes_marks_quickly(qt_app):
    screen_geometry = QGuiApplication.primaryScreen().geometry()
    layer = AnnotationLayer(linger_seconds=10, fade_seconds=0.1)
    try:
        layer.add_mark(
            ScreenVisualEvent(
                kind="underline",
                fraction=0,
                box=(
                    screen_geometry.x() + 10,
                    screen_geometry.y() + 10,
                    screen_geometry.x() + 90,
                    screen_geometry.y() + 20,
                ),
            )
        )
        pump(0.1)
        layer.clear()
        pump(0.5)
        assert layer.visible_windows() == []
    finally:
        layer.close_all()


def test_mark_without_box_is_ignored(qt_app):
    layer = AnnotationLayer()
    try:
        layer.add_mark(ScreenVisualEvent(kind="underline", fraction=0, box=None))
        assert not layer.is_animating
    finally:
        layer.close_all()


def test_layer_says_when_every_mark_is_gone(qt_app):
    screen_geometry = QGuiApplication.primaryScreen().geometry()
    layer = AnnotationLayer(linger_seconds=0.05, fade_seconds=0.05)
    emptied = []
    layer.emptied.connect(lambda: emptied.append(True))
    try:
        x, y = screen_geometry.x(), screen_geometry.y()
        layer.add_mark(ScreenVisualEvent(kind="underline", fraction=0, box=(x + 50, y + 40, x + 250, y + 60)))
        pump(0.2)
        assert not emptied
        layer.finish()
        pump(0.6)
        assert emptied
    finally:
        layer.close_all()


def test_link_draws_line_then_box(qt_app):
    layer = AnnotationLayer()
    anchor = QPoint(100, 100)
    layer.add_link(
        LinkRequest(card=None, item="A", box=(500, 80, 600, 120), seed=1, started_at=time.monotonic()), lambda: anchor
    )
    window = layer.visible_windows()[0]
    kinds = [m.kind for m in window.marks]
    assert kinds == ["link_line", "link_box"]
    line, box = window.marks
    assert box.started_at == pytest.approx(line.started_at + LINK_DRAW_SECONDS)
    assert line.color == CIRCLE_COLOR
    layer.close_all()


def _link_boxes(layer):
    return [m for w in layer.visible_windows() for m in w.marks if m.kind == "link_box"]


def test_overlapping_link_boxes_become_one_shared_box(qt_app):
    layer = AnnotationLayer()
    now = time.monotonic()
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, now), lambda: QPoint(100, 100))
    layer.add_link(LinkRequest(None, "B", (580, 100, 700, 140), 2, now), lambda: QPoint(100, 300))
    first, second = _link_boxes(layer)
    assert first.points == second.points  # drawn as one box
    xs = [x for x, _ in first.points]
    ys = [y for _, y in first.points]
    origin = layer.visible_windows()[0].screen_geometry.topLeft()
    assert min(xs) < 500 - origin.x() and max(xs) > 700 - origin.x()  # around both targets
    assert min(ys) < 80 - origin.y() and max(ys) > 140 - origin.y()
    layer.close_all()


def test_a_link_to_the_same_thing_twice_draws_one_box(qt_app):
    layer = AnnotationLayer()
    now = time.monotonic()
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, now), lambda: QPoint(100, 100))
    layer.add_link(LinkRequest(None, "B", (502, 82, 598, 118), 5, now), lambda: QPoint(100, 300))
    first, second = _link_boxes(layer)
    assert first.points == second.points
    layer.close_all()


def test_lines_of_merged_links_end_at_the_shared_box(qt_app):
    layer = AnnotationLayer()
    now = time.monotonic()
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, now), lambda: QPoint(100, 100))
    layer.add_link(LinkRequest(None, "B", (580, 100, 700, 140), 2, now), lambda: QPoint(100, 110))
    window = layer.visible_windows()[0]
    origin = window.screen_geometry.topLeft()
    line_b = [m for m in window.marks if m.kind == "link_line"][1]
    assert line_b.points[-1][0] < 500 - origin.x()  # B comes from the left and stops at the shared box's edge
    layer.close_all()


def test_link_boxes_that_do_not_touch_stay_separate(qt_app):
    layer = AnnotationLayer()
    now = time.monotonic()
    layer.add_link(LinkRequest(None, "A", (100, 80, 200, 120), 1, now), lambda: QPoint(0, 0))
    layer.add_link(LinkRequest(None, "B", (400, 80, 500, 120), 2, now), lambda: QPoint(0, 0))
    first, second = _link_boxes(layer)
    assert max(x for x, _ in first.points) < min(x for x, _ in second.points)
    layer.close_all()


def test_removing_one_merged_link_keeps_the_other_box(qt_app):
    layer = AnnotationLayer()
    card_one, card_two = object(), object()
    now = time.monotonic()
    layer.add_link(LinkRequest(card_one, "A", (500, 80, 600, 120), 1, now), lambda: QPoint(100, 100))
    layer.add_link(LinkRequest(card_two, "B", (580, 100, 700, 140), 2, now), lambda: QPoint(100, 300))
    layer.remove_links_of(card_one)
    assert len(_link_boxes(layer)) == 1
    layer.close_all()


def test_link_start_follows_the_anchor(qt_app):
    layer = AnnotationLayer()
    anchor = {"p": QPoint(100, 100)}
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: anchor["p"])
    layer._timer.stop()
    anchor["p"] = QPoint(150, 300)
    layer.refresh_links()
    assert not layer.is_animating
    line = layer.visible_windows()[0].marks[0]
    origin = layer.visible_windows()[0].screen_geometry.topLeft()
    assert line.points[0] == (150 - origin.x(), 300 - origin.y())
    layer.close_all()


def test_remove_links_of_a_card_leaves_other_marks(qt_app):
    layer = AnnotationLayer()
    card = object()
    layer.add_link(LinkRequest(card, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    layer.add_mark(SimpleNamespace(kind="circle", box=(10, 10, 60, 40)))
    layer.remove_links_of(card)
    assert [m.kind for m in layer.visible_windows()[0].marks] == ["circle"]
    layer.close_all()


def test_links_fade_with_marks_after_the_reply(qt_app):
    layer = AnnotationLayer(linger_seconds=4.0)
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    layer.finish()
    assert all(m.fade_at is not None for m in layer.visible_windows()[0].marks)
    layer.close_all()


def test_a_link_starting_later_paints_nothing_yet(qt_app):
    layer = AnnotationLayer()
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic() + 5), lambda: QPoint(0, 0))
    window = layer.visible_windows()[0]
    window.grab()  # a negative elapsed time must not raise or draw
    layer.close_all()


def _raise():
    raise RuntimeError("card gone")


def test_add_link_with_a_bad_anchor_draws_only_the_box(qt_app):
    for bad in (_raise, lambda: None):
        layer = AnnotationLayer()
        layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), bad)
        assert [m.kind for m in layer.visible_windows()[0].marks] == ["link_box"]
        layer.close_all()


def test_refresh_keeps_last_good_line_and_other_links_still_refresh(qt_app):
    layer = AnnotationLayer()
    bad = {"fn": lambda: QPoint(100, 100)}
    good = {"p": QPoint(10, 10)}
    layer.add_link(LinkRequest("a", "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: bad["fn"]())
    layer.add_link(LinkRequest("b", "B", (500, 200, 600, 240), 2, time.monotonic()), lambda: good["p"])
    window = layer.visible_windows()[0]
    before = next(m for m in window.marks if m.kind == "link_line" and m.owner == "a").points
    for broken in (_raise, lambda: None):
        bad["fn"] = broken
        good["p"] = QPoint(33, 44)
        layer.refresh_links()
        origin = window.screen_geometry.topLeft()
        line_a = next(m for m in window.marks if m.kind == "link_line" and m.owner == "a")
        line_b = next(m for m in window.marks if m.kind == "link_line" and m.owner == "b")
        assert line_a.points == before
        assert line_b.points[0] == (33 - origin.x(), 44 - origin.y())
        good["p"] = QPoint(10, 10)
    layer.close_all()


def test_link_follows_the_anchor_onto_another_screen(qt_app, monkeypatch):
    layer = AnnotationLayer()
    real_screen = QGuiApplication.primaryScreen()
    other = _FakeScreen("other", QRect(5000, 0, 800, 600))
    monkeypatch.setattr(QGuiApplication, "screenAt", staticmethod(lambda p: other if p.x() >= 5000 else real_screen))
    anchor = {"p": QPoint(100, 100)}
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: anchor["p"])
    assert len(layer._windows) == 1
    layer.finish()
    anchor["p"] = QPoint(5100, 50)
    layer.refresh_links()
    assert len(layer._windows) == 2
    new_window = next(w for w in layer._windows.values() if w.screen_geometry.x() == 5000)
    line = next(m for m in new_window.marks if m.kind == "link_line")
    assert line.points[0] == (100, 50)
    assert line.fade_at is not None
    anchor["p"] = QPoint(100, 100)
    layer.refresh_links()
    assert not new_window.marks
    layer.close_all()


def test_a_link_starting_after_the_reply_still_fades(qt_app):
    layer = AnnotationLayer(linger_seconds=4.0)
    layer.add_mark(ScreenVisualEvent("underline", 0.0, box=(10, 10, 100, 30)))
    layer.finish()
    fade_at = layer.visible_windows()[0].marks[0].fade_at
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    links = [m for w in layer.visible_windows() for m in w.marks if m.link_id]
    assert links and all(m.fade_at == fade_at for m in links)
    layer.close_all()


def test_a_link_after_a_clear_does_not_inherit_the_clear_fade(qt_app):
    layer = AnnotationLayer(linger_seconds=4.0)
    layer.add_link(LinkRequest(None, "A", (500, 80, 600, 120), 1, time.monotonic()), lambda: QPoint(0, 0))
    layer.clear()
    layer.add_link(LinkRequest(None, "B", (500, 200, 600, 240), 2, time.monotonic()), lambda: QPoint(0, 0))
    new = [m for w in layer.visible_windows() for m in w.marks if m.link_id == 2]
    assert new and all(m.fade_at is None for m in new)
    layer.close_all()


def test_spotlight_dims_everything_but_a_circle_and_fades_with_the_reply(qt_app):
    from clicky.annotations import SPOTLIGHT_OPACITY

    layer = AnnotationLayer(linger_seconds=0.2, fade_seconds=0.1)
    geometry = QGuiApplication.primaryScreen().geometry()
    centre_x, centre_y = geometry.x() + 300, geometry.y() + 200
    layer.add_mark(
        ScreenVisualEvent(
            kind="spotlight", fraction=0.0, box=(centre_x - 80, centre_y - 80, centre_x + 80, centre_y + 80)
        )
    )
    window = layer.visible_windows()[0]
    pump(0.5)  # the dim has faded in
    image = window.grab().toImage()
    assert image.pixelColor(300, 200).alpha() == 0  # the circle is clear
    corner = image.pixelColor(5, 5)
    assert corner.alpha() == pytest.approx(SPOTLIGHT_OPACITY * 255, abs=6)
    assert (corner.red(), corner.green(), corner.blue()) == (0, 0, 0)
    layer.clear()
    pump(0.5)
    assert layer.visible_windows() == []


def test_spotlight_is_a_light_dim_not_a_blackout():
    from clicky.annotations import SPOTLIGHT_OPACITY

    assert SPOTLIGHT_OPACITY <= 0.3
