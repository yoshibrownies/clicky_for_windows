import json
import math

import pytest

from clicky.scene import SURFACE_GRID, parse_scene
from clicky.space import PIXEL_LIMIT, build_frame, make_camera

RECT = (0.0, 0.0, 400.0, 300.0)
CUBE_SPACE = {"x": [-1, 1], "y": [-1, 1], "z": [-1, 1]}


def scene_of(objects, **extra):
    data = {"duration": 4, "space": CUBE_SPACE, "floor": False, "objects": objects}
    data.update(extra)
    scene = parse_scene(json.dumps(data))
    assert scene is not None and scene.space is not None
    return scene


def frame_of(objects, t=2.0, **extra):
    scene = scene_of(objects, **extra)
    return build_frame(scene.frame(t), scene.space, t, RECT)


def camera_for(turn, tilt):
    return make_camera(scene_of([SPHERE], view={"turn": turn, "tilt": tilt}).space, 0.0, RECT)


SPHERE = {"type": "sphere", "x": 0, "y": 0, "z": 0, "r": 0.3, "label": "ball"}


def kinds(frame, kind):
    return [mark for mark in frame.marks if mark.kind == kind]


# --- the camera ---


def test_front_view_puts_x_right_z_up_and_y_away():
    camera = camera_for(0, 0)
    centre_x, centre_y, _ = camera.project((0, 0, 0))
    right_x, _, _ = camera.project((1, 0, 0))
    _, up_y, _ = camera.project((0, 0, 1))
    _, _, near_depth = camera.project((0, -1, 0))
    _, _, far_depth = camera.project((0, 1, 0))
    assert right_x > centre_x + 50
    assert up_y < centre_y - 50  # pixels grow downwards
    assert far_depth > near_depth


def test_turning_the_view_90_degrees_swings_x_away_and_y_to_the_left():
    camera = camera_for(90, 0)
    centre_x, _, centre_depth = camera.project((0, 0, 0))
    _, _, x_depth = camera.project((1, 0, 0))
    y_x, _, _ = camera.project((0, 1, 0))
    assert x_depth > centre_depth + 0.5
    assert y_x < centre_x - 50


def test_looking_straight_down_puts_y_up_the_screen_and_z_toward_you():
    camera = camera_for(0, 85)
    _, centre_y, centre_depth = camera.project((0, 0, 0))
    _, far_y, _ = camera.project((0, 1, 0))
    _, _, top_depth = camera.project((0, 0, 1))
    assert far_y < centre_y - 50
    assert top_depth < centre_depth - 0.5


def test_the_space_box_fits_the_rectangle_at_every_turn_and_fills_it():
    space = scene_of([SPHERE], view={"turn": "t*15", "tilt": 20}, duration=24).space  # a full turn
    corners = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    widest = tallest = 0.0
    for step in range(24):  # t*15 degrees: a full turn
        camera = make_camera(space, float(step), RECT)
        points = [camera.project(corner)[:2] for corner in corners]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        assert min(xs) >= -0.5 and max(xs) <= 400.5
        assert min(ys) >= -0.5 and max(ys) <= 300.5
        widest, tallest = max(widest, max(xs) - min(xs)), max(tallest, max(ys) - min(ys))
    assert widest >= 0.97 * 400 or tallest >= 0.97 * 300


def test_a_still_view_is_fitted_closer_than_one_that_turns_all_the_way_round():
    still = make_camera(scene_of([SPHERE], view={"turn": 0, "tilt": 20}).space, 0.0, RECT)
    spinning = make_camera(scene_of([SPHERE], view={"turn": "t*90", "tilt": 20}).space, 0.0, RECT)  # 360 in 4 s
    assert still.scale > spinning.scale * 1.05
    tilting = scene_of([SPHERE], view={"turn": 0, "tilt": "t*20"}).space  # 0 to 80 degrees over the scene
    corners = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    for t in (0.0, 1.3, 2.7, 4.0):
        camera = make_camera(tilting, t, RECT)
        ys = [camera.project(corner)[1] for corner in corners]
        assert min(ys) >= -0.5 and max(ys) <= 300.5


def corner_extents(space_ranges, **extra):
    scene = parse_scene(
        json.dumps({"space": space_ranges, "view": {"turn": 0, "tilt": 0}, "objects": [SPHERE], **extra})
    )
    camera = make_camera(scene.space, 0.0, RECT)
    ranges = [space_ranges[name] for name in ("x", "y", "z")]
    points = [camera.project((x, y, z))[:2] for x in ranges[0] for y in ranges[1] for z in ranges[2]]
    width = max(p[0] for p in points) - min(p[0] for p in points)
    height = max(p[1] for p in points) - min(p[1] for p in points)
    return width, height


def test_a_graph_with_axes_is_stretched_to_a_cube_but_a_plain_scene_keeps_true_proportions():
    tall = {"x": [-1, 1], "y": [-1, 1], "z": [0, 8]}
    graph_width, graph_height = corner_extents(tall, axes={"x": "x", "y": "y", "z": "z"})
    plain_width, plain_height = corner_extents(tall)
    assert 0.8 < graph_height / graph_width < 1.5
    assert plain_height / plain_width > 3


def test_light_falls_on_a_stretched_slope_as_on_the_slope_it_looks_like():
    def surface_shades(fn, z_range):
        data = {"duration": 4, "floor": False, "axes": {"x": "x"}, "space": {"x": [-1, 1], "y": [-1, 1], "z": z_range},
                "view": {"turn": 150, "tilt": 30}, "objects": [{"type": "surface", "fn": fn}]}  # fmt: skip
        scene = parse_scene(json.dumps(data))
        return sorted(
            round(face.shade, 4) for face in kinds(build_frame(scene.frame(2.0), scene.space, 2.0, RECT), "face")
        )

    looks_like = surface_shades("x", [-1, 1])
    assert looks_like[0] > 0.6  # the lit side faces the camera here, so the light matters
    assert surface_shades("10*x", [-10, 10]) == pytest.approx(looks_like, abs=1e-3)


def test_the_zoom_does_not_change_as_the_view_turns():
    space = scene_of([SPHERE], view={"turn": "t*40", "tilt": 20}).space
    sizes = {round(make_camera(space, float(t), RECT).scale, 6) for t in range(9)}
    assert len(sizes) == 1


def test_nearer_things_look_bigger():
    near = frame_of([{**SPHERE, "y": -0.8, "color": "blue"}], view={"turn": 0, "tilt": 0})
    far = frame_of([{**SPHERE, "y": 0.8, "color": "blue"}], view={"turn": 0, "tilt": 0})
    assert kinds(near, "ball")[0].radius > kinds(far, "ball")[0].radius * 1.1


def test_absurd_numbers_stay_finite_and_on_a_sane_canvas():
    frame = frame_of(
        [
            {"type": "sphere", "x": 1e9, "y": -1e9, "z": 1e9, "r": 1e9},
            {"type": "line", "x1": 0, "y1": -1e9, "z1": 0, "x2": 1e9, "y2": 1e9, "z2": -1e9},
            {"type": "point", "x": 0, "y": -50, "z": 0},  # behind the camera
        ]
    )
    for mark in frame.marks:
        for x, y in mark.points:
            assert math.isfinite(x) and math.isfinite(y)
            assert abs(x) <= PIXEL_LIMIT and abs(y) <= PIXEL_LIMIT
        assert math.isfinite(mark.radius) and mark.radius <= PIXEL_LIMIT


# --- solids, culling and light ---


def test_a_box_from_outside_shows_its_three_facing_sides():
    frame = frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1}])
    assert len(kinds(frame, "face")) == 3


def test_a_box_with_a_negative_size_is_not_drawn_inside_out():
    flipped = frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": -1, "d": 1, "h": -1}])
    normal = frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1}])

    def faces(frame):
        return sorted(sorted((round(x, 3), round(y, 3)) for x, y in face.points) for face in kinds(frame, "face"))

    assert faces(flipped) == faces(normal)


def test_the_top_of_a_box_is_the_brightest_side():
    faces = kinds(frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1}]), "face")
    top = min(faces, key=lambda face: sum(y for _, y in face.points) / len(face.points))
    assert top.shade == max(face.shade for face in faces)
    assert top.shade > min(face.shade for face in faces) + 0.05


def test_a_turned_box_is_wider_on_screen_from_the_front():
    straight = frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1.4, "d": 0.2, "h": 0.5, "turn": 90}],
                        view={"turn": 0, "tilt": 0})  # fmt: skip
    across = frame_of(
        [{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1.4, "d": 0.2, "h": 0.5}], view={"turn": 0, "tilt": 0}
    )
    width = lambda frame: frame.placed[0].bounds[2] - frame.placed[0].bounds[0]  # noqa: E731
    assert width(across) > 3 * width(straight)


def test_a_rod_shows_some_sides_and_one_end_and_spans_its_two_points():
    frame = frame_of([{"type": "rod", "x1": 0, "y1": 0, "z1": -1, "x2": 0, "y2": 0, "z2": 1, "r": 0.1}])
    faces = kinds(frame, "face")
    assert 3 <= len(faces) <= 12
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    _, bottom_y, _ = camera.project((0, 0, -1))
    _, top_y, _ = camera.project((0, 0, 1))
    left, top, right, bottom = frame.placed[0].bounds
    assert top == pytest.approx(top_y, abs=8) and bottom == pytest.approx(bottom_y, abs=8)


def test_a_cone_has_faces_and_its_tip_inside_its_bounds():
    frame = frame_of([{"type": "cone", "x1": 0, "y1": 0, "z1": -1, "x2": 0, "y2": 0, "z2": 1, "r": 0.5}])
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    tip_x, tip_y, _ = camera.project((0, 0, 1))
    left, top, right, bottom = frame.placed[0].bounds
    assert kinds(frame, "face")
    assert left - 1 <= tip_x <= right + 1 and top - 1 <= tip_y <= bottom + 1


def test_a_polygon_is_seen_from_both_sides():
    flat = {"type": "polygon", "points": [[-1, 0, -1], [1, 0, -1], [1, 0, 1], [-1, 0, 1]]}
    assert len(kinds(frame_of([flat], view={"turn": -30}), "face")) == 1
    assert len(kinds(frame_of([flat], view={"turn": 150}), "face")) == 1


def test_a_surface_is_a_grid_of_faces_and_skips_cells_where_it_fails():
    whole = frame_of([{"type": "surface", "fn": "x*y"}])
    half = frame_of([{"type": "surface", "fn": "sqrt(x)"}])
    assert len(kinds(whole, "face")) == SURFACE_GRID**2
    assert 0 < len(kinds(half, "face")) < SURFACE_GRID**2 * 0.6


# --- depth order ---


def test_far_things_are_drawn_before_near_things_whatever_the_listed_order():
    frame = frame_of(
        [{**SPHERE, "y": -0.7, "color": "blue"}, {**SPHERE, "y": 0.7, "color": "red"}], view={"turn": 0, "tilt": 10}
    )
    assert [mark.color for mark in kinds(frame, "ball")] == ["red", "blue"]


def test_a_long_line_is_cut_into_pieces_that_run_from_end_to_end():
    frame = frame_of([{"type": "line", "x1": -1, "y1": -1, "z1": 0, "x2": 1, "y2": 1, "z2": 0}])
    pieces = kinds(frame, "line")
    assert len(pieces) > 1
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    ends = {pieces[0].points[0], pieces[-1].points[-1], pieces[0].points[-1], pieces[-1].points[0]}
    start, end = camera.project((-1, -1, 0))[:2], camera.project((1, 1, 0))[:2]
    assert any(p == pytest.approx(start) for p in ends) and any(p == pytest.approx(end) for p in ends)


def test_an_arrow_gets_a_head_at_its_tip_unless_it_points_straight_at_you():
    frame = frame_of([{"type": "arrow", "x": 0, "y": 0, "z": 0, "dx": 1, "dy": 0, "dz": 0}])
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    heads = kinds(frame, "head")
    assert len(heads) == 1
    assert heads[0].points[0] == pytest.approx(camera.project((1, 0, 0))[:2])
    at_you = frame_of(
        [{"type": "arrow", "x": 0, "y": 0, "z": 0, "dx": 0, "dy": -1, "dz": 0}], view={"turn": 0, "tilt": 0}
    )
    assert kinds(at_you, "head") == []


def test_a_curve_does_not_bridge_a_break():
    frame = frame_of([{"type": "curve", "x": "s", "y": "0", "z": "sqrt(abs(s) - 0.3)", "from": -1, "to": 1}])
    pieces = kinds(frame, "line")
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    gap_left, gap_right = camera.project((-0.3, 0, 0))[0], camera.project((0.3, 0, 0))[0]
    for piece in pieces:
        xs = [x for x, _ in piece.points]
        assert not (min(xs) < gap_left - 2 and max(xs) > gap_right + 2)


# --- what the painter needs ---


def test_every_drawn_object_is_placed_with_bounds_and_a_label_spot_beside_it():
    frame = frame_of([SPHERE])
    placed = frame.placed[0]
    assert placed.item.label == "ball"
    left, top, right, bottom = placed.bounds
    assert right > left and bottom > top
    assert placed.anchor[0] > right


def test_text_is_placed_where_its_point_projects():
    frame = frame_of([{"type": "text", "x": 1, "y": 0, "z": 1, "text": "corner"}])
    camera = make_camera(scene_of([SPHERE]).space, 2.0, RECT)
    assert frame.placed[0].anchor == pytest.approx(camera.project((1, 0, 1))[:2])


def test_a_point_keeps_its_pixel_size():
    small_space = frame_of([{"type": "point", "x": 0, "y": 0, "z": 0, "r": 6}])
    big = parse_scene(json.dumps({"space": {"x": [-50, 50], "y": [-50, 50], "z": [-50, 50]},
                                  "objects": [{"type": "point", "x": 0, "y": 0, "z": 0, "r": 6}]}))  # fmt: skip
    big_frame = build_frame(big.frame(2.0), big.space, 2.0, RECT)
    assert kinds(small_space, "dot")[0].radius == pytest.approx(kinds(big_frame, "dot")[0].radius)


def test_objects_grow_in_when_they_appear():
    scene = scene_of([{**SPHERE, "start": 1}, {"type": "line", "x1": -1, "y1": 0, "z1": 0, "x2": 1, "y2": 0, "z2": 0}])
    entering = build_frame(scene.frame(1.1), scene.space, 1.1, RECT)
    settled = build_frame(scene.frame(3.0), scene.space, 3.0, RECT)
    assert kinds(entering, "ball")[0].radius < kinds(settled, "ball")[0].radius
    assert kinds(entering, "ball")[0].alpha < 1.0


def test_opacity_reaches_the_marks():
    frame = frame_of([{"type": "box", "x": 0, "y": 0, "z": 0, "w": 1, "d": 1, "h": 1, "opacity": 0.4}])
    assert all(face.alpha == pytest.approx(0.4) for face in kinds(frame, "face"))


def test_a_trail_is_fainter_than_what_leaves_it():
    frame = frame_of([{"type": "sphere", "x": "cos(t)", "y": "sin(t)", "z": 0, "r": 0.1, "trail": True}])
    ball = kinds(frame, "ball")[0]
    trail = [mark for mark in kinds(frame, "line")]
    assert trail and all(mark.alpha < ball.alpha for mark in trail)


def test_the_floor_and_axes_show_only_when_asked():
    plain = frame_of([SPHERE])
    dressed = frame_of([SPHERE], floor=True, axes={"x": "east", "y": "north", "z": "up"})
    assert plain.guides == [] and plain.texts == []
    assert dressed.guides
    assert {"east", "north", "up"} <= {text.text for text in dressed.texts}
    assert len(dressed.texts) > 3  # tick numbers too
