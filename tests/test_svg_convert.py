import pytest

from clicky.paths import parse_path_data
from clicky.svg_convert import svg_to_path_data


def test_line_and_polyline_become_moves_and_lines():
    d = svg_to_path_data(
        '<svg viewBox="0 0 24 24"><line x1="2" y1="3" x2="10" y2="3"/><polyline points="1,1 5,5 9,1"/></svg>'
    )
    assert parse_path_data(d) and d.count("M") == 2


def test_circle_and_rounded_rect_become_closed_curves():
    d = svg_to_path_data(
        '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><rect x="2" y="2" width="8" height="6" rx="2"/></svg>'
    )
    subpaths = parse_path_data(d)
    xs = [x for sp in subpaths for x, _ in sp]
    assert min(xs) == pytest.approx(2, abs=0.2) and max(xs) == pytest.approx(16, abs=0.2)


def test_arc_command_is_approximated_with_curves():
    d = svg_to_path_data('<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0 1 16 0"/></svg>')
    pts = [p for sp in parse_path_data(d) for p in sp]
    assert pts[0] == pytest.approx((4, 12)) and pts[-1] == pytest.approx((20, 12))
    assert min(y for _, y in pts) == pytest.approx(4, abs=0.3)  # the top of the half circle


def test_relative_and_smooth_commands():
    d = svg_to_path_data('<svg viewBox="0 0 24 24"><path d="m2 2 h4 v4 s2 2 4 0 t4 0 z"/></svg>')
    assert parse_path_data(d)


def test_garbage_returns_none():
    assert svg_to_path_data("<svg") is None and svg_to_path_data('<svg viewBox="0 0 24 24"></svg>') is None


def test_output_uses_only_move_line_curve_close():
    d = svg_to_path_data(
        '<svg><ellipse cx="12" cy="12" rx="8" ry="3"/><path d="M2 2q4 4 8 0M3 3a1 1 0 00 2 2z"/></svg>'
    )
    assert d and set(c for c in d if c.isalpha()) <= set("MLCZ")


def test_compact_arc_flags_parse():
    d = svg_to_path_data('<svg><path d="M4 12a8 8 0 018 8"/></svg>')
    pts = [p for sp in parse_path_data(d) for p in sp]
    assert pts[-1] == pytest.approx((12, 20))
