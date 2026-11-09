import math

import pytest

from clicky.card_strokes import (
    fit_subpaths,
    link_points,
    match_item,
    nearest_edge_anchor,
    partial_polyline,
    ring_points,
    rounded_box_points,
)


def test_link_ends_on_the_target_edge_facing_the_start():
    points = link_points((0, 100), (300, 80, 400, 120), seed=1)
    assert points[0] == (0, 100)
    end_x, end_y = points[-1]
    assert 292 <= end_x <= 300 and 80 <= end_y <= 120


def test_link_bows_sideways_by_seed():
    up = link_points((0, 0), (400, -10, 500, 10), seed=1)
    down = link_points((0, 0), (400, -10, 500, 10), seed=2)
    assert (up[16][1] > 0) != (down[16][1] > 0)


def test_rounded_box_surrounds_the_target_and_closes():
    pts = rounded_box_points((100, 100, 200, 150), seed=3)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert min(xs) < 100 and max(xs) > 200 and min(ys) < 100 and max(ys) > 150
    assert math.dist(pts[0], pts[-1]) < 40


def test_fit_subpaths_keeps_aspect_and_flips_y():
    fitted = fit_subpaths([[(0, 0), (2, 1)]], (0, 0, 64, 32))
    assert fitted[0][0] == pytest.approx((0, 32)) and fitted[0][1] == pytest.approx((64, 0))


def test_match_item_rules():
    items = [("step", "Mix dough"), ("note", "chill overnight"), ("step", "Chill overnight"), ("label", "rain")]
    assert match_item("step 2", items) == 2
    assert match_item("CHILL OVERNIGHT", items) == 2  # newest exact match
    assert match_item("mix", items) == 0  # prefix
    assert match_item("rain", items) == 3
    assert match_item("step 5", items) is None and match_item("xy", items) is None


def test_nearest_edge_anchor_faces_target():
    assert nearest_edge_anchor((0, 0, 400, 300), (900, 100, 950, 150)) == (400, 150)
    assert nearest_edge_anchor((500, 0, 900, 300), (0, 100, 50, 150)) == (500, 150)


def test_annotations_reexports_still_work():
    from clicky.annotations import ellipse_points
    from clicky.annotations import partial_polyline as old

    assert old is partial_polyline and ellipse_points((0, 0, 10, 10), seed=1) == ring_points((0, 0, 10, 10), seed=1)


def test_match_item_never_raises_on_odd_step_numbers():
    items = [("step", "Mix dough"), ("step", "Bake")]
    assert match_item("step ²", items) is None
    assert match_item("step " + "9" * 5000, items) is None
    assert match_item("step 0", items) is None


def test_match_item_exact_beats_newer_prefix():
    items = [("note", "chill"), ("note", "chill overnight")]
    assert match_item("chill", items) == 0


def test_geometry_never_raises_on_degenerate_input():
    inside = link_points((350, 100), (300, 80, 400, 120), seed=1)
    assert len(inside) >= 2
    assert fit_subpaths([], (0, 0, 10, 10)) == []
    assert len(fit_subpaths([[(3, 3)]], (0, 0, 10, 10))[0]) == 1
    assert len(rounded_box_points((50, 50, 50, 50), seed=1)) > 2
