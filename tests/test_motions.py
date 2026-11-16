import pytest

from clicky.motions import expand_motion

EXAMPLES = [
    ("merge", '"ada"|"ben"|"cara" => "ada, ben, cara" | with: ", "', {'"ada"', '"ben"', '"cara"', "result"}),
    ("split", '"a,b,c" => "a"|"b"|"c" | at: ","', {'"a"', '"b"', '"c"'}),
    (
        "exchange",
        "app -> database: SELECT items | database -> app: 3 rows",
        {"app", "database", "SELECT items", "3 rows"},
    ),
    ("change", "total = 1000 | total = 1050 | total = 1102.50", {"total"}),
    ("compare", "a = 3, b = 7, c = 5", {"a", "b", "c"}),
]


@pytest.mark.parametrize("kind, body, labels", EXAMPLES)
def test_each_motion_expands_to_a_labelled_scene(kind, body, labels):
    scene = expand_motion(kind, body)
    assert scene is not None and 3 <= scene.duration <= 6
    assert all(scene.has_label(label) for label in labels)


@pytest.mark.parametrize(
    "kind, body",
    [
        ("merge", "no arrow here"),
        ("exchange", "a -> b"),
        ("compare", "a = x"),
        ("change", "a = 1 | b = 2"),
        ("merge", "|".join(["p"] * 7) + " => r"),
        ("nope", "a => b"),
    ],
)
def test_bad_motion_bodies_are_dropped(kind, body):
    assert expand_motion(kind, body) is None


def test_exchange_boxes_get_icons_when_one_matches():
    scene = expand_motion("exchange", "laptop -> database: query | database -> laptop: rows")
    assert sum(obj.kind == "icon" for obj in scene.objects) == 2


@pytest.mark.parametrize(
    "kind, body",
    [
        ("merge", ""),
        ("merge", " => r"),
        ("merge", "a|b => "),
        ("split", "whole => "),
        ("split", "w => " + "|".join(["p"] * 7)),
        ("exchange", ""),
        ("exchange", "a -> a: self"),
        ("exchange", "a -> b: m | b -> c: m | c -> d: m | d -> e: m"),  # 5 boxes
        ("exchange", " | ".join(["a -> b: m"] * 7)),  # 7 hops
        ("exchange", "a -> : m"),
        ("change", "total = 1"),  # one value is not a change
        ("change", " | ".join(["n = 1"] * 7)),
        ("change", "no equals | here"),
        ("compare", ""),
        ("compare", "a = 1, b = inf"),
        ("compare", ", ".join(f"x{i} = {i}" for i in range(7))),
        ("compare", "a = 0, b = 0"),  # nothing to draw a bar for
        ("merge", "a" * 25 + "|b => c"),  # labels are at most 24 characters
        ("merge", 123),
        (None, "a => b"),
    ],
)
def test_more_bad_bodies_are_dropped(kind, body):
    assert expand_motion(kind, body) is None


def test_separators_inside_quotes_are_text():
    scene = expand_motion("merge", '"a:b"|"c" => "a:bc" | with: "|"')
    assert scene is not None
    assert scene.has_label('"a:b"') and scene.has_label('"a:bc"') and scene.has_label('"|"')
    scene = expand_motion("split", '"x => y" => "x"|"y" | at: " => "')
    assert scene is not None and scene.has_label('"x => y"') and scene.has_label('"x"')
    scene = expand_motion("exchange", 'app -> api: "GET a:b" | api -> app: "->"')
    assert scene is not None and scene.has_label('"GET a:b"') and scene.has_label('"->"')


def test_merge_without_glue_and_split_without_mark():
    assert expand_motion("merge", "2|3|4 => 9") is not None
    assert expand_motion("split", "problem => part 1|part 2") is not None


def test_duration_grows_with_parts_within_limits():
    short = expand_motion("compare", "a = 1, b = 2")
    longer = expand_motion("compare", "a = 1, b = 2, c = 3, d = 4, e = 5")
    longest = expand_motion("exchange", " | ".join(["a -> b: m", "b -> a: n"] * 3))
    assert short.duration == 3.0
    assert longer.duration == pytest.approx(5.2)
    assert longest.duration == 6.0


def test_change_and_compare_shapes():
    change = expand_motion("change", "total = 1000 | total = 1050 | total = 1102.50")
    assert any(obj.kind == "rect" for obj in change.objects)
    values = [obj.text(change.duration) for obj in change.objects if obj.text is not None]
    assert "1102.50" in values
    compare = expand_motion("compare", "label a = 3, label b = 7, label c = 5")
    bars = [obj for obj in compare.objects if obj.kind == "rect"]
    assert len(bars) == 3
    heights = [bar.numbers["h"](compare.duration, 0.0) for bar in bars]
    assert heights[1] > heights[2] > heights[0] > 0
    assert compare.has_label("label b")


def test_parts_carry_labels_that_rings_can_find():
    scene = expand_motion("exchange", "app -> database: SELECT items | database -> app: 3 rows")
    labels = {obj.label for obj in scene.objects}
    assert {"app", "database", "SELECT items", "3 rows"} <= labels


def test_exchange_messages_are_labelled_once_on_their_resting_text():
    scene = expand_motion("exchange", "app -> database: SELECT items | database -> app: 3 rows")
    for message in ("SELECT items", "3 rows"):
        labelled = [obj for obj in scene.objects if obj.label == message]
        assert len(labelled) == 1, message  # [RING:message] finds the settled text, not the moving packet
        assert labelled[0].text is not None and labelled[0].text(scene.duration) == message


def test_last_frame_is_complete():
    """Everything that stays has arrived by the end (the card keeps a still of the last frame)."""
    for kind, body, _ in EXAMPLES:
        scene = expand_motion(kind, body)
        frame = scene.frame(scene.duration)
        assert frame and all(item.entrance > 0.99 for item in frame), kind


@pytest.mark.parametrize("kind, body, _labels", EXAMPLES)
def test_motions_paint_offscreen(qt_app, kind, body, _labels):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter

    from clicky.scene_painter import ScenePainter

    scene = expand_motion(kind, body)
    painter_tool = ScenePainter()
    for fraction in (0.25, 0.5, 1.0):
        image = QImage(600, 250, QImage.Format.Format_ARGB32)
        image.fill(QColor(255, 255, 255))
        painter = QPainter(image)
        painter_tool.paint(painter, QRectF(0, 0, 600, 250), scene, scene.duration * fraction)
        painter.end()
        blank = QColor(255, 255, 255).rgb()
        assert any(image.pixel(x, y) != blank for x in range(0, 600, 3) for y in range(0, 250, 3)), (kind, fraction)
