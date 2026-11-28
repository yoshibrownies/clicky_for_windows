import json

from clicky.scene import parse_scene

WIDTH, HEIGHT = 420, 260
CUBE = {"x": [-1, 1], "y": [-1, 1], "z": [-1, 1]}


def space_scene(objects, **extra):
    data = {"duration": 4, "space": CUBE, "floor": False, "objects": objects}
    data.update(extra)
    scene = parse_scene(json.dumps(data))
    assert scene is not None and scene.space is not None
    return scene


def paint_to_image(scene, t, highlight=None):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter

    from clicky.scene_painter import ScenePainter

    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    scene_painter = ScenePainter()
    scene_painter.paint(painter, QRectF(0, 0, WIDTH, HEIGHT), scene, t, highlight)
    painter.end()
    return image, scene_painter


def painted_pixels(image):
    return sum(1 for x in range(0, WIDTH, 3) for y in range(0, HEIGHT, 3) if image.pixelColor(x, y).alpha() > 0)


def test_a_3d_scene_paints_its_solids(qt_app):
    empty, _ = paint_to_image(space_scene([{"type": "text", "x": 0, "y": 0, "z": 0, "text": "."}]), 2.0)
    image, _ = paint_to_image(
        space_scene(
            [
                {"type": "sphere", "x": -0.5, "y": 0, "z": 0, "r": 0.4},
                {"type": "box", "x": 0.5, "y": 0, "z": 0, "w": 0.6, "d": 0.6, "h": 0.6},
            ]
        ),
        2.0,
    )
    assert painted_pixels(image) > painted_pixels(empty) + 300


def test_the_lit_top_of_a_box_is_lighter_than_its_sides(qt_app):
    _, scene_painter = paint_to_image(
        space_scene([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1, "label": "crate"}]), 2.0
    )
    image, _ = paint_to_image(space_scene([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1}]), 2.0)
    box = scene_painter.label_rects["crate"]
    top = image.pixelColor(int(box.center().x()), int(box.top() + box.height() * 0.1))
    front = image.pixelColor(int(box.left() + box.width() * 0.25), int(box.bottom() - box.height() * 0.3))
    side = image.pixelColor(int(box.right() - box.width() * 0.25), int(box.bottom() - box.height() * 0.3))
    assert top.alpha() > 0 and front.alpha() > 0 and side.alpha() > 0
    assert top.lightness() > front.lightness() and top.lightness() > side.lightness()


def test_a_3d_object_can_be_highlighted_by_its_label(qt_app):
    scene = space_scene([{"type": "sphere", "x": 1, "y": 0, "z": 0, "r": 0.3, "label": "moon"}])
    _, scene_painter = paint_to_image(scene, 2.0, highlight=("moon", 0.5))
    ring = scene_painter.highlight_rect
    assert ring is not None
    assert ring.center().x() > WIDTH / 2  # the moon sits on the +x side, right of centre
    assert "moon" in scene_painter.label_rects


def test_the_buddy_looks_at_the_moving_ball(qt_app):
    def focus(x):
        scene = space_scene([{"type": "sphere", "x": x, "y": 0, "z": 0, "r": 0.2}], view={"turn": 0, "tilt": 0})
        return paint_to_image(scene, 2.0)[1].focus_point

    assert focus(-0.8).x() < WIDTH / 2 - 40
    assert focus(0.8).x() > WIDTH / 2 + 40


def test_axes_leave_room_for_their_tick_numbers(qt_app):
    sphere = [{"type": "sphere", "x": 1, "y": 0, "z": 0, "r": 0.2, "label": "ball"}]
    _, plain = paint_to_image(space_scene(sphere, view={"turn": 0, "tilt": 0}), 2.0)
    _, with_axes = paint_to_image(space_scene(sphere, view={"turn": 0, "tilt": 0}, axes={"x": "a"}), 2.0)
    assert with_axes.label_rects["ball"].width() < plain.label_rects["ball"].width() * 0.92  # drawn a little smaller


def test_tick_numbers_beyond_the_fitted_box_are_not_cut_off(qt_app):
    # Seen from the front the cube fills the space area's height, so the x axis's numbers hang below that area.
    scene = space_scene([{"type": "point", "x": 0, "y": 0, "z": 0}], view={"turn": 0, "tilt": 0}, axes={"x": "x"})
    image, _ = paint_to_image(scene, 2.0)
    below = sum(1 for x in range(WIDTH) for y in range(243, 258) if image.pixelColor(x, y).alpha() > 0)
    assert below > 20


def test_every_kind_with_floor_axes_title_and_caption_paints(qt_app):
    scene = space_scene(
        [
            {"type": "sphere", "x": 0, "y": 0, "z": 0.5, "r": 0.3, "label": "ball", "trail": True},
            {"type": "box", "x": -0.5, "y": 0.5, "z": -0.7, "w": 0.4, "d": 0.4, "h": 0.6, "turn": "t*30"},
            {"type": "rod", "x1": 0, "y1": 0, "z1": -1, "x2": 0, "y2": 0, "z2": 0.2, "r": 0.05},
            {"type": "cone", "x1": 0.6, "y1": -0.5, "z1": -1, "x2": 0.6, "y2": -0.5, "z2": -0.4, "r": 0.2},
            {"type": "point", "x": 0.8, "y": 0.8, "z": 0.8, "label": "p"},
            {"type": "line", "x1": -1, "y1": -1, "z1": 1, "x2": 1, "y2": -1, "z2": 1, "dashed": True},
            {"type": "arrow", "x": 0, "y": 0, "z": 0.5, "dx": 0.5, "dy": 0.2, "dz": 0.4, "label": "force"},
            {"type": "text", "x": -0.8, "y": 0, "z": 0.9, "text": "a note"},
            {"type": "curve", "x": "0.8*cos(s)", "y": "0.8*sin(s)", "z": "s/8", "from": 0, "to": "t*3"},
            {"type": "surface", "fn": "0.2*sin(2*x + t)*cos(2*y)", "x": [-1, 0], "y": [-1, 0]},
            {"type": "polygon", "points": [[0, 1, -1], [1, 1, -1], [1, 1, 0]], "color": "yellow"},
        ],
        title="everything",
        floor=True,
        axes={"x": "x", "y": "y", "z": "height"},
        captions=[{"at": 0, "text": "all at once"}],
    )
    image, scene_painter = paint_to_image(scene, 2.0)
    bare, _ = paint_to_image(
        space_scene([{"type": "text", "x": 0, "y": 0, "z": 0, "text": "."}], title="everything", floor=True,
                    axes={"x": "x", "y": "y", "z": "height"}, captions=[{"at": 0, "text": "all at once"}]),
        2.0,
    )  # fmt: skip
    assert painted_pixels(image) > painted_pixels(bare) + 400
    assert {"ball", "force", "p"} <= set(scene_painter.label_rects)
    assert len(scene_painter.text_rects) >= 4  # three labels and the text object
