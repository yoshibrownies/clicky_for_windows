import pytest

from clicky.icons import ICON_NAMES, LIBRARY_ICON_COUNT, _library, find_icon, icon_subpaths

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
    from clicky.prompts import ALL_PROMPT_TEXT as COMPANION_SYSTEM_PROMPT

    lowered = COMPANION_SYSTEM_PROMPT.lower()
    assert "longer side" in lowered and "exactly at x, y" in lowered


def test_find_icon_by_name_tag_and_words():
    assert find_icon("coffee") == "coffee"
    assert find_icon("database") == "database"
    assert find_icon("heat water") in {"flame", "kettle", "heater", "thermometer", "droplet"}  # head noun: water
    assert find_icon("flibbertigibbet") is None and find_icon("") is None
    assert find_icon(None) is None


def test_find_icon_is_deterministic_and_spaces_equal_hyphens():
    assert find_icon("arrow right") == find_icon("arrow-right") == "arrow-right"
    assert find_icon("Coffee  ") == "coffee"


def test_the_library_is_loaded_lazily_and_counted():
    assert len(_library()) == LIBRARY_ICON_COUNT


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


@pytest.mark.parametrize("words", ["not an icon", "a b c", "flibbertigibbet", "the", "a"])
def test_unknown_or_empty_words_find_nothing(words):
    assert find_icon(words) is None and icon_subpaths(words) is None


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("browser", "app-window"),
        ("money", "banknote"),
        ("string", "quote"),
        ("error", "circle-alert"),
        ("api", "plug"),
        ("queue", "list-ordered"),
        ("loop", "repeat"),
        ("password", "key-round"),
        ("heat", "flame"),
        ("water", "droplet"),
    ],
)
def test_common_concepts_resolve_through_aliases(words, expected):
    assert find_icon(words) == expected


def test_a_tag_alone_never_makes_a_single_word_match():
    assert find_icon("cell") is None  # tags only: would otherwise draw an unrelated icon


def test_kettle_photo_and_sync_find_a_picture():
    assert find_icon("kettle") == "cooking-pot"
    assert find_icon("photo") == "image"
    assert find_icon("sync") == "refresh-cw"


def test_every_alias_points_at_a_real_icon():
    from clicky.icons import ICON_ALIASES

    assert 30 <= len(ICON_ALIASES) <= 60
    assert all(target in _library() for target in ICON_ALIASES.values())


def test_icon_subpaths_prefers_hand_made_figures_for_any_case():
    from clicky.icons import _build_icon

    assert icon_subpaths(" Gear ") == _build_icon("gear")


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("coffee beans", "bean"),  # the head noun "beans" names the bean icon
        ("paper filter", "filter"),
        ("hot water", "droplet"),  # "water" aliases to a droplet; "hot" is no icon
        ("mug of tea", "coffee"),
    ],
)
def test_short_phrases_fall_back_to_the_word_that_names_an_icon(words, expected):
    assert find_icon(words) == expected


def test_a_phrase_of_words_that_name_no_icon_finds_nothing():
    assert find_icon("flibber gibbet wibble") is None


@pytest.mark.parametrize("words", ["machine learning", "electric current", "request response", "memory leak"])
def test_modifier_words_never_stand_for_a_phrase(words):
    assert find_icon(words) is None


@pytest.mark.parametrize("words", ["tea bag", "power plant"])
def test_a_head_noun_never_borrows_a_compound_icon_with_another_meaning(words):
    assert find_icon(words) is None  # not iv-bag / plant-pot: nothing beats a wrong picture


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("stack", "layers"),  # not file-stack
        ("test", "clipboard-check"),  # not test-tube
        ("bag", "shopping-bag"),  # not iv-bag
        ("plant", "sprout"),  # not plant-pot
        ("tree", "tree-deciduous"),  # not list-tree
        ("server", "server"),  # a name equal to the word wins over names holding it
        ("tall server", "server"),
        ("call stack", "layers"),
    ],
)
def test_polysemous_words_use_a_clear_general_icon(words, expected):
    assert find_icon(words) == expected


def test_compound_names_with_only_a_shape_or_number_besides_the_word_still_match():
    from clicky.icons import _plain_name_match

    assert _plain_name_match("message-circle", frozenset({"message"}))
    assert _plain_name_match("trash-2", frozenset({"trash"}))
    assert not _plain_name_match("plant-pot", frozenset({"plant"}))
    assert not _plain_name_match("iv-bag", frozenset({"bag"}))


def test_solo_aliases_point_at_real_icons_and_only_apply_alone():
    from clicky.icons import ICON_ALIASES, SOLO_ICON_ALIASES

    assert all(target in _library() for target in SOLO_ICON_ALIASES.values())
    assert not set(SOLO_ICON_ALIASES) & set(ICON_ALIASES)
    assert find_icon("bag") == "shopping-bag" and find_icon("tea bag") is None
