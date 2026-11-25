import json

import pytest

from clicky.scene import parse_scene


def scene_3d(objects, **extra):
    data = {"title": "space", "duration": 4, "space": {"x": [-2, 2], "y": [-2, 2], "z": [0, 4]}, "objects": objects}
    data.update(extra)
    return parse_scene(json.dumps(data))


SPHERE = {"type": "sphere", "x": 0, "y": 0, "z": 1, "r": 0.5, "label": "ball"}


def test_a_scene_with_space_is_3d_with_its_ranges_and_default_view():
    scene = scene_3d([SPHERE])
    assert scene is not None and scene.space is not None
    assert (scene.space.x, scene.space.y, scene.space.z) == ((-2, 2), (-2, 2), (0, 4))
    assert scene.space.view_at(0.0) == pytest.approx((-30.0, 20.0))
    assert scene.space.floor is True and scene.space.axes is None


def test_a_2d_scene_has_no_space():
    scene = parse_scene(json.dumps({"objects": [{"type": "circle", "x": 1, "y": 1}]}))
    assert scene is not None and scene.space is None


def test_the_view_can_turn_with_a_formula_and_tilt_is_kept_sensible():
    scene = scene_3d([SPHERE], view={"turn": "-30 + 10*t", "tilt": 120})
    turn, tilt = scene.space.view_at(2.0)
    assert turn == pytest.approx(-10.0)
    assert tilt == pytest.approx(85.0)


def test_a_view_formula_that_fails_falls_back_to_the_default():
    scene = scene_3d([SPHERE], view={"turn": "log(t - 5)", "tilt": "sqrt(t - 9)"})
    assert scene.space.view_at(1.0) == pytest.approx((-30.0, 20.0))


def test_bad_space_ranges_fall_back_to_a_default_box():
    scene = parse_scene(json.dumps({"space": {"x": [3, 1]}, "objects": [SPHERE]}))
    assert scene.space is not None
    assert (scene.space.x, scene.space.y, scene.space.z) == ((-5, 5), (-5, 5), (-5, 5))


def test_axes_with_three_labels_and_no_floor():
    scene = scene_3d([SPHERE], axes={"x": "east", "y": "north", "z": "height"}, floor=False)
    assert scene.space.axes == ("east", "north", "height")
    assert scene.space.floor is False


@pytest.mark.parametrize(
    "raw",
    [
        {"type": "sphere", "x": 0, "y": 0, "z": 1, "r": 0.5},
        {"type": "box", "x": 0, "y": 0, "z": 1, "w": 1, "d": 1, "h": 2},
        {"type": "rod", "x1": 0, "y1": 0, "z1": 0, "x2": 0, "y2": 0, "z2": 2, "r": 0.1},
        {"type": "cone", "x1": 0, "y1": 0, "z1": 0, "x2": 0, "y2": 0, "z2": 2, "r": 0.5},
        {"type": "point", "x": 0, "y": 0, "z": 1},
        {"type": "line", "x1": 0, "y1": 0, "z1": 0, "x2": 1, "y2": 1, "z2": 1},
        {"type": "arrow", "x": 0, "y": 0, "z": 0, "dx": 1, "dy": 0, "dz": 1},
        {"type": "text", "x": 0, "y": 0, "z": 3, "text": "top"},
        {"type": "curve", "x": "cos(s)", "y": "sin(s)", "z": "s/4", "from": 0, "to": 6},
        {"type": "surface", "fn": "x*y/4"},
        {"type": "polygon", "points": [[0, 0, 0], [1, 0, 0], [0, 1, 1]]},
    ],
)
def test_every_3d_kind_parses_in_a_3d_scene(raw):
    scene = scene_3d([raw])
    assert scene is not None
    assert [item.kind for item in scene.frame(1.0)] == [raw["type"]]


@pytest.mark.parametrize(
    "raw",
    [
        {"type": "sphere", "x": 0, "y": 0, "r": 0.5},  # no z
        {"type": "point", "x": 0, "y": 0},  # a 2D point
        {"type": "arrow", "x": 0, "y": 0, "z": 0, "dx": 1, "dy": 0},  # no dz
        {"type": "sphere", "x": 0, "y": 0, "z": 1},  # no r
        {"type": "polygon", "points": [[0, 0, 0], [1, 0, 0]]},  # too few points
        {"type": "polygon", "points": [[0, 0, 0], [1, 0], [0, 1, 1]]},  # a 2D point in it
        {"type": "polygon", "points": [[0, 0, i % 2] for i in range(13)]},  # too many
        {"type": "curve", "x": "x", "y": "0", "z": "0", "from": 0, "to": 1},  # curves use s, not x
        {"type": "surface", "fn": "z + 1"},  # surfaces are z = fn(x, y)
        {"type": "circle", "x": 1, "y": 1},  # 2D-only kinds don't belong in space
        {"type": "rect", "x": 0, "y": 0, "w": 1, "h": 1},
    ],
)
def test_invalid_or_2d_only_objects_are_skipped_in_a_3d_scene(raw):
    assert scene_3d([raw, SPHERE]).frame(1.0)[0].kind == "sphere"


def test_3d_only_kinds_are_skipped_in_a_2d_scene():
    scene = parse_scene(json.dumps({"objects": [SPHERE, {"type": "circle", "x": 1, "y": 1}]}))
    assert [item.kind for item in scene.frame(1.0)] == ["circle"]


def test_a_box_turns_about_its_middle_and_defaults_to_no_turn():
    still = scene_3d([{"type": "box", "x": 0, "y": 0, "z": 1, "w": 2, "d": 1, "h": 2}]).frame(1.0)[0]
    turning = scene_3d([{"type": "box", "x": 0, "y": 0, "z": 1, "w": 2, "d": 1, "h": 2, "turn": "t*90"}]).frame(1.0)[0]
    assert still.values["turn"] == 0.0
    assert turning.values["turn"] == pytest.approx(90.0)


def test_a_curve_is_sampled_in_s_from_its_start_to_its_end():
    scene = scene_3d([{"type": "curve", "x": "s", "y": "2*s", "z": "t", "from": 0, "to": 1}])
    points = scene.frame(3.0)[0].points3d
    assert len(points) > 10
    assert points[0] == pytest.approx((0.0, 0.0, 3.0))
    assert points[-1] == pytest.approx((1.0, 2.0, 3.0))


def test_a_curve_whose_end_grows_draws_itself():
    scene = scene_3d([{"type": "curve", "x": "s", "y": "0", "z": "0", "from": 0, "to": "t"}])
    assert scene.frame(0.5)[0].points3d[-1][0] == pytest.approx(0.5)
    assert scene.frame(1.5)[0].points3d[-1][0] == pytest.approx(1.5)


def test_a_surface_samples_its_height_over_its_ranges():
    scene = scene_3d([{"type": "surface", "fn": "x + 10*y + t", "x": [0, 1], "y": [0, 2]}])
    grid = scene.frame(1.0)[0].surface
    assert grid[0][0] == pytest.approx((0.0, 0.0, 1.0))
    assert grid[0][-1] == pytest.approx((1.0, 0.0, 2.0))
    assert grid[-1][-1] == pytest.approx((1.0, 2.0, 22.0))


def test_a_surface_covers_the_space_floor_when_no_ranges_are_given():
    grid = scene_3d([{"type": "surface", "fn": "0"}]).frame(1.0)[0].surface
    assert grid[0][0][:2] == pytest.approx((-2.0, -2.0))
    assert grid[-1][-1][:2] == pytest.approx((2.0, 2.0))


def test_surface_points_where_the_formula_fails_have_no_height():
    grid = scene_3d([{"type": "surface", "fn": "sqrt(x)", "x": [-1, 1], "y": [0, 1]}]).frame(1.0)[0].surface
    assert grid[0][0][2] is None  # sqrt(-1)
    assert grid[0][-1][2] == pytest.approx(1.0)


def test_a_polygon_keeps_its_points():
    scene = scene_3d([{"type": "polygon", "points": [[0, 0, 0], [1, 0, 0], [1, 1, 2]]}])
    assert scene.frame(1.0)[0].points3d == [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 2.0)]


def test_a_moving_sphere_leaves_a_3d_trail():
    scene = scene_3d([{"type": "sphere", "x": "t", "y": 0, "z": "2*t", "r": 0.2, "trail": True}])
    trail = scene.frame(1.0)[0].trail3d
    assert trail[0] == pytest.approx((0.0, 0.0, 0.0))
    assert trail[-1] == pytest.approx((1.0, 0.0, 2.0))


def test_at_most_two_surfaces_and_curves_count_as_plots():
    surfaces = [{"type": "surface", "fn": f"{index}"} for index in range(4)]
    curves = [{"type": "curve", "x": "s", "y": "0", "z": f"{index}", "from": 0, "to": 1} for index in range(9)]
    kinds = [item.kind for item in scene_3d(surfaces + curves).frame(1.0)]
    assert kinds.count("surface") == 2
    assert kinds.count("curve") == 6


def test_a_3d_label_is_found_for_highlights():
    assert scene_3d([SPHERE]).has_label("Ball")
