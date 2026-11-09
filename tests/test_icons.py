import pytest

from clicky.icons import ICON_NAMES, LIBRARY_ICON_COUNT, find_icon, icon_subpaths

EXPECTED = {
    "person",
    "head",
    "lightbulb",
    "clock",
    "gear",
    "eye",
    "die",
    "heart",
}


def test_the_library_has_the_planned_figures():
    assert set(ICON_NAMES) == EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_icon_parses_and_fits_its_unit_box(name):
    subpaths = icon_subpaths(name)
    assert subpaths
    points = [point for points in subpaths for point in points]
    assert all(-0.56 <= x <= 0.56 and -0.06 <= y <= 1.06 for x, y in points)


def test_unknown_icons_are_none():
    assert icon_subpaths("flibbertigibbet") is None
    assert icon_subpaths(None) is None


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_icon_sits_on_its_anchor_and_fills_its_size(name):
    points = [point for points in icon_subpaths(name) for point in points]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    assert min(ys) == pytest.approx(0.0, abs=1e-9)  # stands exactly on its anchor
    assert max(max(ys) - min(ys), max(xs) - min(xs)) == pytest.approx(1.0, abs=1e-9)  # size = longer side
    assert (min(xs) + max(xs)) / 2 == pytest.approx(0.0, abs=1e-9)  # centred on x


def test_the_prompt_describes_icon_size_as_the_longer_side():
    from clicky.prompts import COMPANION_SYSTEM_PROMPT

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "longer side" in lowered and "exactly at x, y" in lowered


def test_find_icon_by_name_tag_and_words():
    assert find_icon("coffee") == "coffee"
    assert find_icon("database") == "database"
    assert find_icon("heat water") in {"flame", "heater", "thermometer", "waves", "droplets"}
    assert find_icon("flibbertigibbet") is None and find_icon("") is None
    assert find_icon(None) is None


def test_find_icon_is_deterministic_and_spaces_equal_hyphens():
    assert find_icon("arrow right") == find_icon("arrow-right") == "arrow-right"
    assert find_icon("Coffee  ") == "coffee"


def test_the_library_is_loaded_lazily_and_counted():
    assert LIBRARY_ICON_COUNT > 2000


def test_icon_subpaths_accepts_words_and_keeps_hand_made_figures():
    from clicky.icons import _build_icon

    assert icon_subpaths("gear") == _build_icon("gear")  # hand-made wins over any library "gear"
    subpaths = icon_subpaths("coffee cup")
    ys = [y for sp in subpaths for _, y in sp]
    xs = [x for sp in subpaths for x, _ in sp]
    assert min(ys) == pytest.approx(0, abs=1e-6) and max(max(xs) - min(xs), max(ys)) == pytest.approx(1, abs=1e-6)
    assert (min(xs) + max(xs)) / 2 == pytest.approx(0, abs=1e-6)


def test_library_outlines_stand_upright():
    # Lucide's "arrow-up" points up in SVG (y down); after normalising its head must be at the top (larger y).
    subpaths = icon_subpaths("arrow-up")
    points = [point for sp in subpaths for point in sp]
    top_points = [x for x, y in points if y > 0.95]
    assert top_points and all(abs(x) < 0.05 for x in top_points)
