import json
import time
from unittest.mock import patch

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QApplication

from clicky.icons import ICON_NAMES
from clicky.lesson_card import (
    DEFAULT_TITLE,
    GENERIC_STEP_MARKER_SUBPATHS,
    LINK_BOX_SECONDS,
    LINK_DRAW_SECONDS,
    RING_DRAW_SECONDS,
    SHADOW,
    LessonCard,
    LinkRequest,
)
from clicky.scene import parse_scene
from clicky.scene_painter import ScenePainter


def pump(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def make_card(**options) -> LessonCard:
    card = LessonCard(**{"characters_per_second": 400, "linger_seconds": 0.2, "fade_seconds": 0.1, **options})
    card.show = lambda: None  # keep tests off the real screen
    return card


def tiny_scene(duration: float = 1.0):
    return parse_scene(
        json.dumps(
            {
                "duration": duration,
                "world": {"x": [0, 10], "y": [0, 10]},
                "objects": [{"type": "circle", "x": "t*5", "y": 5, "label": "ball"}],
            }
        )
    )


def test_blocks_appear_in_order_and_type_out(qt_app):
    card = make_card()
    try:
        card.set_title("drag forces")
        card.add_heading("What slows you down?")
        card.add_note("drag pushes against the motion")
        card.add_formula("F = ½ρCAv²")
        assert card.title == "drag forces"
        assert [kind for kind, _ in card.content_blocks()] == ["heading", "note", "formula"]
        assert card.revealed_fraction() < 1.0
        pump(0.6)
        assert card.revealed_fraction() == pytest.approx(1.0)
        assert not card.is_animating
        assert not card.grab().toImage().isNull()
    finally:
        card.close()


def test_default_title_until_one_is_set(qt_app):
    card = make_card()
    try:
        card.add_note("hello")
        assert card.title == DEFAULT_TITLE
    finally:
        card.close()


def test_writing_point_is_emitted_while_writing(qt_app):
    card = make_card(characters_per_second=60)
    points = []
    card.writing_point.connect(points.append)
    try:
        card.add_heading("What slows you down?")
        card.add_note("drag grows with the square of speed")
        pump(0.5)
        assert len(points) >= 3
        geometry = card.geometry()
        for point in points:
            assert geometry.left() - 5 <= point.x() <= geometry.right() + 5
            assert geometry.top() - 5 <= point.y() <= geometry.bottom() + 5
        assert len({(point.x(), point.y()) for point in points}) > 1  # the pen moves
    finally:
        card.close()


def test_diagram_and_animation_blocks(qt_app):
    card = make_card()
    try:
        card.set_diagram("drag -> slower; motion -> faster")
        card.play_animation(tiny_scene(duration=1.0))
        card.set_diagram("no arrows")  # ignored
        card.play_animation(None)  # ignored
        assert [kind for kind, _ in card.content_blocks()] == ["diagram", "animation"]
        pump(0.3)
        assert card.is_animating
        pump(3.0)  # queued behind the ~1.5 s diagram, then plays for 1 s
        assert not card.is_animating  # animation finished: timer stopped, last frame held
    finally:
        card.close()


def test_height_grows_then_caps_and_scrolls(qt_app):
    card = make_card(max_height=480)
    try:
        start_height = card.height()
        card.add_heading("A heading")
        card.add_note("one note")
        assert card.height() > start_height
        for index in range(12):
            card.add_note(f"note {index} that is long enough to wrap onto a second line on the card")
        assert card.height() <= 480
        assert card.scroll_offset(time.monotonic() + 60) > 0  # once everything is written, it scrolls
    finally:
        card.close()


def test_finish_lingers_then_fades_and_clear_empties(qt_app):
    card = LessonCard(characters_per_second=400, linger_seconds=0.15, fade_seconds=0.1)
    try:
        card.add_note("hello")
        assert card.isVisible()
        pump(0.1)
        card.finish()
        pump(0.6)
        assert not card.isVisible()
        card.add_note("again")
        card.clear()
        pump(0.4)
        assert not card.isVisible()
        assert card.content_blocks() == []
    finally:
        card.close()


def test_disabled_card_ignores_everything(qt_app):
    card = LessonCard()
    try:
        card.set_enabled(False)
        card.add_heading("x")
        card.add_note("y")
        card.play_animation(tiny_scene())
        assert not card.isVisible()
        assert card.content_blocks() == []
    finally:
        card.close()


def test_pen_and_scroll_follow_written_content_not_queued_blocks(qt_app):
    from clicky.lesson_card import SHADOW, TITLE_BAR_HEIGHT

    card = make_card(max_height=400, characters_per_second=40)
    try:
        card.add_heading("What slows you down?")
        for index in range(8):
            card.add_note(f"note number {index} about drag")
        card.add_formula("F = 1/2 rho C A v^2")
        pump(0.05)
        assert card.scroll_offset() == 0  # only the heading has started: nothing to scroll past yet
        pen = card._pen_position(time.monotonic())
        assert pen is not None
        assert SHADOW + TITLE_BAR_HEIGHT <= pen.y() <= card.height() - SHADOW
    finally:
        card.close()


def test_pen_prefers_new_writing_over_a_playing_animation(qt_app):
    card = make_card(characters_per_second=20)
    try:
        card.play_animation(tiny_scene(duration=6.0))
        card.add_note("the ball keeps rolling along")
        pump(0.9)  # the animation is still playing; the note started typing at 0.6 s
        pen = card._pen_position(time.monotonic())
        assert pen is not None
        note_top = card._block_tops()[1]
        assert pen.y() >= note_top
    finally:
        card.close()


def test_animation_alone_still_gives_the_pen_a_place(qt_app):
    card = make_card()
    try:
        card.play_animation(tiny_scene(duration=6.0))  # never painted here, so the scene has no focus point
        pump(0.1)
        assert card._pen_position(time.monotonic()) is not None
    finally:
        card.close()


def test_card_emits_faded_when_it_goes_away(qt_app):
    card = LessonCard(characters_per_second=400, linger_seconds=0.1, fade_seconds=0.1)
    faded = []
    card.faded.connect(lambda: faded.append(True))
    try:
        card.add_note("hello")
        pump(0.1)
        card.finish()
        pump(0.5)
        assert not card.isVisible()
        assert faded
    finally:
        card.close()


def test_height_cap_leaves_room_for_the_follow_up_chips(qt_app):
    from PySide6.QtGui import QGuiApplication

    from clicky.followup_chips import CHIP_GAP, CHIP_HEIGHT, MAX_CHIPS
    from clicky.followup_chips import SHADOW as CHIP_SHADOW

    card = LessonCard()
    try:
        available = QGuiApplication.primaryScreen().availableGeometry()
        chips_height = 2 * CHIP_SHADOW + MAX_CHIPS * CHIP_HEIGHT + (MAX_CHIPS - 1) * CHIP_GAP
        assert 56 + card._height_cap() + 8 + chips_height <= available.height()
    finally:
        card.close()


def test_highlight_rings_the_newest_animation_that_has_that_object(qt_app):
    import json

    from clicky.scene import parse_scene

    def labelled_scene(label):
        return parse_scene(json.dumps({"duration": 2, "objects": [{"type": "circle", "x": 1, "y": 1, "label": label}]}))

    card = make_card()
    try:
        card.start_reply()
        card.play_animation(labelled_scene("first cause"))
        card.play_animation(labelled_scene("you"))
        card.highlight("first cause")  # mentioned again while the later picture is up
        assert card._highlight is not None and card._highlight[2].scene.objects[0].label == "first cause"
        card.highlight("you")
        assert card._highlight[2].scene.objects[0].label == "you"
        card.highlight("nowhere")  # unknown labels still go to the newest picture (it may be a text object)
        assert card._highlight[2].scene.objects[0].label == "you"
    finally:
        card.close()


def test_a_diagram_with_long_labels_gets_a_taller_block_and_keeps_every_word(qt_app):
    card = make_card()
    try:
        card.start_reply()
        card.set_diagram(
            "sensory input arrives -> attention filters it -> working memory holds it -> sleep consolidates it"
        )
        block = card._blocks[-1]
        assert 190 < block.height <= 340
        layout = block.diagram_layout
        assert layout is not None
        for node, label in enumerate(block.diagram.nodes):
            assert " ".join(layout.lines[node]) == label  # wrapped, never cut
    finally:
        card.close()


# ---------- finished animations become still pictures ----------


def _dot_scene():
    import json

    from clicky.scene import parse_scene

    return parse_scene(
        json.dumps(
            {
                "duration": 1,
                "world": {"x": [0, 10], "y": [0, 10]},
                "objects": [{"type": "circle", "x": 5, "y": 5, "r": 30, "color": "red", "label": "dot"}],
            }
        )
    )


def _paint_block(card, block, now):
    from PySide6.QtGui import QImage, QPainter

    image = QImage(card.width(), card.height(), QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    card._paint_animation(painter, block, 60.0, now)
    painter.end()
    return image


def _counting_frames(scene):
    calls = []
    original = scene.frame

    def counted(t):
        calls.append(t)
        return original(t)

    scene.frame = counted
    return calls


def test_a_finished_animation_is_drawn_from_a_still_picture(qt_app):
    card = make_card()
    try:
        card.start_reply()
        card.play_animation(_dot_scene())
        block = card._blocks[-1]
        calls = _counting_frames(block.scene)
        done = block.starts_at + 2.0
        _paint_block(card, block, done)
        assert block.still is not None
        calls.clear()
        _paint_block(card, block, done + 0.5)
        assert calls == []  # not re-evaluated: the still picture was drawn
    finally:
        card.close()


def test_a_highlight_on_a_finished_animation_paints_live(qt_app):
    import time

    card = make_card()
    try:
        card.start_reply()
        card.play_animation(_dot_scene())
        block = card._blocks[-1]
        block.starts_at = time.monotonic() - 5.0  # long finished
        _paint_block(card, block, time.monotonic())
        assert block.still is not None
        calls = _counting_frames(block.scene)
        card.highlight("dot")
        _paint_block(card, block, time.monotonic() + 0.5)
        assert calls, "a ringed animation paints live so the ring can follow its object"
        assert card._scene_painter.highlight_rect is not None
    finally:
        card.close()


def test_the_still_picture_looks_like_the_live_drawing(qt_app):
    card = make_card()
    try:
        card.start_reply()
        card.play_animation(_dot_scene())
        block = card._blocks[-1]
        live = _paint_block(card, block, block.starts_at + block.scene.duration - 1e-3 + 0.0)  # last live frame
        block.still = None
        still = _paint_block(card, block, block.starts_at + 3.0)
        different = 0
        samples = 0
        for x in range(0, card.width(), 4):
            for y in range(0, card.height(), 4):
                a, b = live.pixelColor(x, y), still.pixelColor(x, y)
                samples += 1
                if (
                    max(
                        abs(a.red() - b.red()),
                        abs(a.green() - b.green()),
                        abs(a.blue() - b.blue()),
                        abs(a.alpha() - b.alpha()),
                    )
                    > 8
                ):
                    different += 1
        assert different / samples < 0.02
    finally:
        card.close()


def test_the_still_picture_is_reused_at_fractional_scaling_and_redrawn_when_scaling_changes(qt_app):
    card = make_card()
    try:
        card.start_reply()
        card.play_animation(_dot_scene())
        block = card._blocks[-1]
        renders = []
        original_render = card._render_still
        card._render_still = lambda scene, area: renders.append(1) or original_render(scene, area)
        ratio = {"value": 1.25}  # 125% display scaling, the usual Windows laptop setting
        card.devicePixelRatioF = lambda: ratio["value"]
        done = block.starts_at + 2.0
        _paint_block(card, block, done)
        _paint_block(card, block, done + 0.1)
        assert len(renders) == 1
        ratio["value"] = 2.0  # dragged onto a 200% monitor
        _paint_block(card, block, done + 0.2)
        assert len(renders) == 2
    finally:
        card.close()


def test_an_animation_goes_back_to_its_still_picture_once_the_ring_has_faded(qt_app):
    import time

    card = make_card()
    try:
        card.start_reply()
        card.play_animation(_dot_scene())
        block = card._blocks[-1]
        block.starts_at = time.monotonic() - 20.0
        card._highlight = ("dot", time.monotonic() - 10.0, block)  # ringed long ago; the ring is gone
        _paint_block(card, block, time.monotonic())
        calls = _counting_frames(block.scene)
        _paint_block(card, block, time.monotonic())
        assert block.still is not None and calls == []
    finally:
        card.close()


def test_wide_card_is_wider_and_wraps_later(qt_app):
    normal, wide = make_card(max_height=600), make_card(max_height=600, wide=True)
    try:
        assert wide.card_width == 680 and normal.card_width == 420
        text = "a fairly long note that will wrap on a narrow card but not on a wide one"
        normal.add_note(text)
        wide.add_note(text)
        assert len(wide._blocks[0].lines) < len(normal._blocks[0].lines)
        assert wide.width() == 680 + 2 * SHADOW
    finally:
        normal.close()
        wide.close()


def test_steps_number_themselves_per_card(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("Mix dough|Knead until smooth|rectangle")
        card.add_step("Chill overnight||")
        assert [(b.kind, b.step_number) for b in card._blocks] == [("step", 1), ("step", 2)]
        assert card.items() == [("step", "Mix dough"), ("step", "Chill overnight")]
    finally:
        card.close()


def test_step_with_sub_line_is_taller_and_bad_sketch_is_dropped(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("A|has a sub line|")
        card.add_step("B||flibbertigibbet")
        card.add_step("C||path:M 0 0 L")
        assert card._blocks[0].height > card._blocks[1].height
        assert card._blocks[1].sketch == GENERIC_STEP_MARKER_SUBPATHS
        assert card._blocks[2].sketch == GENERIC_STEP_MARKER_SUBPATHS
    finally:
        card.close()


def test_step_without_a_usable_sketch_gets_the_generic_marker(qt_app):
    card = make_card()
    try:
        card.add_step("A||flibbertigibbet")
        card.add_step("B||")
        assert card._blocks[0].sketch == GENERIC_STEP_MARKER_SUBPATHS
        assert card._blocks[1].sketch == GENERIC_STEP_MARKER_SUBPATHS
        assert len(GENERIC_STEP_MARKER_SUBPATHS) == 3
    finally:
        card.close()


def test_step_sketch_from_icon_and_path(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step(f"A||{ICON_NAMES[0]}")
        card.add_step("B||path:M 0 0 L 2 0 L 2 1 Z")
        assert card._blocks[0].sketch and card._blocks[1].sketch
    finally:
        card.close()


def test_step_paints_and_pen_moves_along_text(qt_app):
    card = make_card(max_height=600, characters_per_second=45)
    try:
        card.add_step("Mix dough|Knead|rectangle")
        card.grab()  # paints without error
        start = card._pen_position(card._blocks[0].starts_at + 0.05)
        later = card._pen_position(card._blocks[0].starts_at + 0.2)
        assert later.x() > start.x()
    finally:
        card.close()


def test_ring_waits_for_its_step_to_be_written(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("Mix dough||")
        card.add_step("Chill overnight||")
        card.add_step("Enclose butter||")
        card.ring("step 3")  # spoken before step 3 is written
        ring = card._blocks[-1]
        assert ring.kind == "ring" and ring.reveal_seconds == RING_DRAW_SECONDS and ring.height == 0
        assert ring.starts_at >= card._blocks[2].starts_at + card._blocks[2].reveal_seconds - 1e-6
        assert card.item_rect("step 3") is not None
    finally:
        card.close()


def test_rings_and_links_take_no_room(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("A||")
        before = card._blocks_height()
        card.ring("A")
        card.link("A", (1500, 300, 1600, 380))
        assert card._blocks_height() == before
    finally:
        card.close()


def test_pen_follows_the_ring_tip(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("Mix dough||")
        card.ring("Mix dough")
        ring = card._blocks[-1]
        a, b = card._pen_position(ring.starts_at + 0.1), card._pen_position(ring.starts_at + 0.4)
        assert a != b and card.item_rect("Mix dough").adjusted(-40, -40, 40, 40).contains(b)
        card.grab()  # paints the ring without error
    finally:
        card.close()


def test_ring_on_unknown_item_draws_nothing(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("Mix dough||")
        card.ring("nonsense")
        assert card.resolved_rings(time.monotonic() + 5) == []
    finally:
        card.close()


def test_rings_stay_until_card_clears(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("A||")
        card.ring("A")
        assert len(card.resolved_rings(time.monotonic() + 30)) == 1
        card._reset()
        assert card.resolved_rings(time.monotonic()) == []
    finally:
        card.close()


def test_ring_finds_a_scene_object(qt_app):
    card = make_card(max_height=600)
    try:
        card.play_animation(tiny_scene())
        rect = card.item_rect("ball")
        top = card._block_tops()[0]
        assert rect is not None and card._animation_area(top).contains(rect.center())
        card.ring("ball")
        assert len(card.resolved_rings(time.monotonic() + 30)) == 1
    finally:
        card.close()


def test_link_block_emits_once_when_its_turn_comes(qt_app):
    card = make_card(max_height=600)
    seen = []
    card.link_started.connect(seen.append)
    try:
        card.add_step("Mix dough||")
        card.link("Mix dough", (1500, 300, 1600, 380))
        card._tick()
        assert seen == []  # step still being written
        link = card._blocks[-1]
        assert link.kind == "link" and link.reveal_seconds == pytest.approx(LINK_DRAW_SECONDS + LINK_BOX_SECONDS)
        with patch("clicky.lesson_card.time.monotonic", return_value=link.starts_at + 0.01):
            card._tick()
            card._tick()
        assert len(seen) == 1 and isinstance(seen[0], LinkRequest)
        assert seen[0].item == "Mix dough" and seen[0].box == (1500, 300, 1600, 380) and seen[0].card is card
    finally:
        card.close()


def test_anchor_faces_target_and_falls_back_to_card_edge(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("Mix dough||")
        card.move(100, 100)
        right = card.anchor_for("Mix dough", (2000, 0, 2100, 50))
        left = card.anchor_for("Mix dough", (-900, 0, -800, 50))
        missing = card.anchor_for("nope", (2000, 0, 2100, 50))
        assert right.x() >= card.geometry().left() + card.card_width - 40
        assert left.x() <= card.geometry().left() + SHADOW + 40
        assert missing.x() == card.geometry().left() + SHADOW + card.card_width
    finally:
        card.close()


def test_pen_follows_link_tip_off_the_card(qt_app):
    card = make_card(max_height=600)
    try:
        card.add_step("A||")
        card.move(0, 0)
        card.link("A", (1500, 300, 1600, 380))
        link = card._blocks[-1]
        tip = card.mapToGlobal(card._pen_position(link.starts_at + LINK_DRAW_SECONDS * 0.9).toPoint())
        assert tip.x() > card.geometry().right()
        boxing = card.mapToGlobal(card._pen_position(link.starts_at + LINK_DRAW_SECONDS + 0.2).toPoint())
        assert 1480 <= boxing.x() <= 1620 and 280 <= boxing.y() <= 400
    finally:
        card.close()


def test_link_keeps_the_item_it_meant_when_its_turn_came(qt_app):
    card = make_card(max_height=600)
    box = (1500, 300, 1600, 380)
    try:
        card.add_step("Mix dough||")
        card.move(0, 0)
        card.link("Mix", box)
        link = card._blocks[-1]
        with patch("clicky.lesson_card.time.monotonic", return_value=link.starts_at + 0.01):
            card._tick()  # the link's turn: "Mix" means the step
            before = card.anchor_for("Mix", box)
            card.add_note("Mix well")  # would win the newest-match now
            after = card.anchor_for("Mix", box)
            step_middle = card._target_rect(card._blocks[0], "", link.starts_at + 0.01).center().y()
        assert after == before and after.y() == round(card.mapToGlobal(QPoint(0, 0)).y() + step_middle)
    finally:
        card.close()


def test_a_scene_that_fails_to_paint_never_breaks_rings(qt_app, monkeypatch):
    def broken_paint(*_args, **_kwargs):
        raise RuntimeError("bad scene")

    monkeypatch.setattr(ScenePainter, "paint", broken_paint)
    card = make_card(max_height=600)
    try:
        card.play_animation(tiny_scene())
        card.ring("ball")
        ring = card._blocks[-1]
        with patch("clicky.lesson_card.time.monotonic", return_value=ring.starts_at + 0.2):
            card.grab()
            card._tick()
            assert card.resolved_rings(ring.starts_at + 0.2) == []
        assert card._blocks[0].label_rects == {}
    finally:
        card.close()


def test_link_box_pen_eases_like_the_drawn_box(qt_app):
    from clicky.animation import ease_in_out
    from clicky.card_strokes import partial_polyline, rounded_box_points

    card = make_card(max_height=600)
    try:
        card.add_step("A||")
        card.move(0, 0)
        box = (1500, 300, 1600, 380)
        card.link("A", box)
        link = card._blocks[-1]
        tip = card._link_tip(link, link.starts_at + LINK_DRAW_SECONDS + LINK_BOX_SECONDS * 0.2)
        x, y = partial_polyline(rounded_box_points(tuple(map(float, box)), link.seed), ease_in_out(0.2))[-1]
        assert tip == QPointF(card.mapFromGlobal(QPoint(round(x), round(y))))
    finally:
        card.close()


def test_card_says_when_its_content_scrolls(qt_app):
    card = make_card(max_height=200)
    seen = []
    card.scrolled.connect(lambda: seen.append(True))
    try:
        card.add_note("first")
        card._tick()
        assert seen == []  # nothing scrolled yet
        for i in range(8):
            card.add_note(f"note number {i} that fills the little card")
        pump(0.6)
        assert seen  # auto-scroll as the content grew
        count = len(seen)
        card._tick()
        assert len(seen) == count  # no change, no signal
    finally:
        card.close()


def test_an_unfinished_ring_beats_a_highlight_for_the_pen(qt_app):
    from PySide6.QtCore import QRectF

    card = make_card(max_height=600)
    try:
        card.play_animation(tiny_scene(5.0))
        card.add_step("Mix dough||")
        card.ring("Mix dough")
        ring = card._blocks[-1]
        card.highlight("ball")
        card._highlight = ("ball", ring.starts_at, card._blocks[0])
        card._scene_painter.highlight_rect = QRectF(0, 0, 10, 10)
        now = ring.starts_at + 0.3
        assert card._pen_position(now) == card._stroke_pen(ring, now)
        assert card._pen_position(ring.starts_at + RING_DRAW_SECONDS + 0.1) == QPointF(5, 5)  # ring done
    finally:
        card.close()


def test_a_failing_stroke_is_logged_once(qt_app, monkeypatch, caplog):
    card = make_card(max_height=600)
    try:
        card.add_step("A||")
        card.ring("A")
        ring = card._blocks[-1]

        def broken(*_args, **_kwargs):
            raise RuntimeError("bad stroke")

        monkeypatch.setattr(card, "_ring_stroke", broken)
        with caplog.at_level("ERROR", logger="clicky.lesson_card"):
            for offset in (0.1, 0.2, 0.3):
                with patch("clicky.lesson_card.time.monotonic", return_value=ring.starts_at + offset):
                    card._stroke_pen(ring, ring.starts_at + offset)
                    card.grab()
        failures = [r for r in caplog.records if r.exc_info]
        assert len(failures) == 1  # once for the block, not every frame
    finally:
        card.close()


def test_pending_animation_reserves_but_does_not_hold_the_queue(qt_app):
    card = make_card()
    try:
        card.add_note("first")
        card.reserve_animation("roll")
        card.add_note("after")
        placeholder, after = card._blocks[1], card._blocks[2]
        assert placeholder.kind == "pending" and after.starts_at <= placeholder.starts_at + 0.01
    finally:
        card.discard()


def test_scene_arriving_fills_its_slot(qt_app):
    card = make_card()
    try:
        card.reserve_animation("roll")
        card.add_note("after")
        assert card.fill_animation("roll", tiny_scene()) is True
        assert card._blocks[0].kind == "animation" and card._blocks[0].scene is not None
        assert card.fill_animation("roll", tiny_scene()) is False
        assert "ball" in [text for _, text in card.items()]  # rings on its labels now resolve
    finally:
        card.discard()


def test_unfilled_placeholder_is_dropped_and_the_gap_closes(qt_app):
    card = make_card()
    try:
        card.reserve_animation("roll")
        card.add_note("after")
        before = card._blocks_height()
        card.drop_pending(time.monotonic() + 1)
        assert [b.kind for b in card._blocks] == ["note"] and card._blocks_height() < before
    finally:
        card.discard()


def _ring_target_label(card):
    rings = [b for b in card._blocks if b.kind == "ring"]
    target = rings[0].target if rings else None
    return None if target is None else target[1]


def test_ring_waits_for_a_scene_on_its_way_then_targets_its_object(qt_app):
    card = make_card()
    try:
        card.add_note("first")
        card.reserve_animation("roll")
        card.ring("ball")
        ring = card._blocks[-1]
        assert ring.waiting and ring.reveal_seconds == 0 and card._resolve("ball") is None
        card.add_note("after")
        assert card._blocks[-1].starts_at <= ring.starts_at + 0.01  # it didn't hold the queue
        assert card._ring_rects(time.monotonic() + 1) == []  # nothing drawn, nothing cached
        assert not ring.target_resolved
        card.fill_animation("roll", tiny_scene())
        assert not ring.waiting and ring.target_resolved and _ring_target_label(card) == "ball"
        assert card._ring_rects(time.monotonic() + 0.01)
    finally:
        card.discard()


def test_ring_keeps_waiting_while_other_slots_remain_and_goes_when_none_do(qt_app):
    card = make_card()
    try:
        card.reserve_animation("a")
        card.reserve_animation("b")
        card.ring("zzz thing")
        card.fill_animation("a", tiny_scene())
        assert [b.kind for b in card._blocks] == ["animation", "pending", "ring"]
        card.drop_pending(time.monotonic())
        assert [b.kind for b in card._blocks] == ["animation"]
    finally:
        card.discard()


def test_a_waiting_ring_resolved_by_dropping_the_slots_starts_animating(qt_app):
    card = make_card()
    try:
        card.reserve_animation("roll")
        card.ring("later note")  # nothing called that yet: waits for the scene
        ring = card._blocks[-1]
        assert ring.waiting
        card.add_note("later note")  # now something is, but the ring still waits while the slot remains
        card._timer.stop()  # everything else has finished animating
        card.drop_pending(time.monotonic())
        assert not ring.waiting and ring.target_resolved
        assert card.is_animating  # the ring draws, rather than staying frozen
    finally:
        card.discard()


def test_ring_on_an_existing_item_does_not_wait(qt_app):
    card = make_card()
    try:
        card.add_note("first note")
        card.reserve_animation("roll")
        card.ring("first note")
        assert not card._blocks[-1].waiting and card._blocks[-1].reveal_seconds > 0
    finally:
        card.discard()


def test_highlight_waits_for_a_scene_on_its_way(qt_app):
    card = make_card()
    try:
        card.play_animation(tiny_scene())
        card.reserve_animation("roll")
        card.highlight("ghost")
        assert card.highlighted_label is None
        card.fill_animation("roll", tiny_scene())
        assert card.highlighted_label is None  # the new scene has no "ghost": still nothing
        card.reserve_animation("more")
        card.highlight("ball")  # the first animation has "ball": no waiting
        assert card.highlighted_label == "ball"
        card._highlight = None
        card.reserve_animation("late")
        card.highlight("zed")
        card.drop_pending(time.monotonic())
        assert card.highlighted_label is None and card._waiting_highlight is None
    finally:
        card.discard()


def test_highlight_lands_on_the_scene_that_arrives(qt_app):
    card = make_card()
    try:
        card.reserve_animation("roll")
        card.highlight("ball")
        assert card.highlighted_label is None
        card.fill_animation("roll", tiny_scene())
        assert card.highlighted_label == "ball" and card._highlight[2] is card._blocks[0]
    finally:
        card.discard()


def test_code_and_table_rows_are_monospace_blocks_that_paint():
    card = make_card()
    card.add_code("for x in items:\n    print(x)")
    card.add_table("name|age\nSam|31\nYoshi|19")
    kinds = [kind for kind, _ in card.content_blocks()]
    assert kinds == ["code", "table"]
    code_block, table_block = card._blocks
    assert code_block.lines == ["for x in items:", "    print(x)"]
    # columns are padded to one width each so they line up in a monospace font, with a rule under the header
    assert table_block.lines[0].startswith("name ") and "age" in table_block.lines[0]
    assert set(table_block.lines[1]) <= {"-", " "}
    assert [line.index("|") if "|" in line else None for line in table_block.lines[2:]] == [None, None]
    pump(0.3)
    assert not card.grab().isNull()


def test_a_long_code_line_is_cut_to_fit_the_card():
    card = make_card()
    card.add_code("x = " + "a" * 400)
    line = card._blocks[0].lines[0]
    assert len(line) < 100 and line.endswith("…")
