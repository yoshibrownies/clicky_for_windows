"""Built-in general-purpose figures for illustrations (pure Python, no Qt). Kept small and topic-free on purpose:
anything specific to a subject is drawn by the model with `path`, so illustrations fit whatever is asked.

Each icon is sketched roughly in a unit box (y up) and normalised when built: its bottom centre is (0, 0) and its
longer side is 1, so a scene places it exactly with x, y and a size (its longer side in world units). Icons are
made of several short path pieces.
"""

from __future__ import annotations

import json
import math
import re
from functools import cache
from pathlib import Path

from clicky.paths import Subpaths, parse_path_data

CIRCLE_HANDLE = 0.5523  # cubic-Bézier handle length for a quarter circle, as a fraction of the radius


def _circle(center_x: float, center_y: float, radius: float) -> str:
    k = radius * CIRCLE_HANDLE
    x, y, r = center_x, center_y, radius
    return (
        f"M {x + r} {y} C {x + r} {y + k} {x + k} {y + r} {x} {y + r} "
        f"C {x - k} {y + r} {x - r} {y + k} {x - r} {y} "
        f"C {x - r} {y - k} {x - k} {y - r} {x} {y - r} "
        f"C {x + k} {y - r} {x + r} {y - k} {x + r} {y} Z"
    )


def _gear(teeth: int = 8, outer: float = 0.45, inner: float = 0.35, center_y: float = 0.5) -> str:
    points = []
    for index in range(teeth * 4):
        angle = 2 * math.pi * index / (teeth * 4)
        radius = outer if index % 4 in (1, 2) else inner
        points.append(f"{radius * math.cos(angle):.3f} {center_y + radius * math.sin(angle):.3f}")
    return "M " + " L ".join(points) + " Z"


_ICON_PIECES: dict[str, tuple[str, ...]] = {
    "person": (
        _circle(0, 0.84, 0.13),
        "M -0.3 0 L -0.3 0.42 C -0.3 0.6 -0.18 0.66 0 0.66 C 0.18 0.66 0.3 0.6 0.3 0.42 L 0.3 0 Z",
    ),
    "head": (
        "M -0.18 0 L -0.18 0.3 C -0.4 0.4 -0.42 0.85 -0.1 0.97 C 0.15 1.04 0.38 0.9 0.38 0.65 "
        "L 0.46 0.5 L 0.38 0.46 L 0.38 0.36 C 0.38 0.28 0.3 0.25 0.18 0.25 L 0.18 0",
    ),
    "lightbulb": (
        "M -0.12 0.25 C -0.12 0.4 -0.32 0.5 -0.32 0.7 C -0.32 0.88 -0.17 1 0 1 "
        "C 0.17 1 0.32 0.88 0.32 0.7 C 0.32 0.5 0.12 0.4 0.12 0.25 Z",
        "M -0.12 0.18 L 0.12 0.18",
        "M -0.1 0.1 L 0.1 0.1",
        "M -0.05 0.02 L 0.05 0.02",
        "M -0.06 0.3 L -0.06 0.55 L 0 0.62 L 0.06 0.55 L 0.06 0.3",
    ),
    "clock": (
        _circle(0, 0.5, 0.45),
        "M 0 0.5 L 0 0.8",
        "M 0 0.5 L 0.2 0.5",
        "M 0 0.88 L 0 0.94",
        "M 0.38 0.5 L 0.44 0.5",
        "M 0 0.12 L 0 0.06",
        "M -0.38 0.5 L -0.44 0.5",
    ),
    "gear": (_gear(), _circle(0, 0.5, 0.13)),
    "eye": (
        "M -0.48 0.5 Q 0 0.86 0.48 0.5 Q 0 0.14 -0.48 0.5 Z",
        _circle(0, 0.5, 0.17),
        _circle(0, 0.5, 0.07),
    ),
    "die": (
        "M -0.32 0.1 L 0.32 0.1 Q 0.4 0.1 0.4 0.18 L 0.4 0.82 Q 0.4 0.9 0.32 0.9 L -0.32 0.9 "
        "Q -0.4 0.9 -0.4 0.82 L -0.4 0.18 Q -0.4 0.1 -0.32 0.1 Z",
        _circle(0, 0.5, 0.06),
        _circle(-0.2, 0.3, 0.06),
        _circle(0.2, 0.3, 0.06),
        _circle(-0.2, 0.7, 0.06),
        _circle(0.2, 0.7, 0.06),
    ),
    "heart": (
        "M 0 0.1 C -0.35 0.4 -0.5 0.6 -0.42 0.8 C -0.34 0.98 -0.08 0.98 0 0.78 "
        "C 0.08 0.98 0.34 0.98 0.42 0.8 C 0.5 0.6 0.35 0.4 0 0.1 Z",
    ),
}

ICON_NAMES: tuple[str, ...] = tuple(_ICON_PIECES)


LIBRARY_PATH = Path(__file__).parent / "icon_library.json"
LIBRARY_ICON_COUNT = 2171  # Lucide icons in icon_library.json (checked by a test)
LIBRARY_VIEWBOX = 24.0
MAX_ICON_WORDS = 3
_WORDS_PATTERN = re.compile(r"[a-z0-9]+")


@cache
def _library() -> dict[str, dict]:
    """The converted Lucide library, read once on first use; an unreadable file means no library icons."""
    try:
        icons = json.loads(LIBRARY_PATH.read_text(encoding="utf-8")).get("icons", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return icons if isinstance(icons, dict) else {}


def _word_forms(word: str) -> frozenset[str]:
    return frozenset({word, word[:-1]} if len(word) > 3 and word.endswith("s") else {word})


STOP_WORDS = frozenset(
    ["a", "an", "the", "of", "not", "is", "to", "and", "for", "in", "on", "with", "it", "this", "that"]
)

# Common concepts whose Lucide picture is not named after them. Checked before scoring; every target must exist
# in the library (tested). Kept short and topic-free.
ICON_ALIASES: dict[str, str] = {
    "browser": "app-window",
    "window": "app-window",
    "internet": "globe",
    "web": "globe",
    "website": "globe",
    "money": "banknote",
    "cash": "banknote",
    "string": "quote",
    "text": "type",
    "error": "circle-alert",
    "warning": "triangle-alert",
    "api": "plug",
    "queue": "list-ordered",
    "number": "hash",
    "function": "square-function",
    "variable": "variable",
    "loop": "repeat",
    "iteration": "repeat",
    "user": "user",
    "file": "file",
    "folder": "folder",
    "email": "mail",
    "phone": "smartphone",
    "cloud": "cloud",
    "password": "key-round",
    "security": "shield",
    "time": "clock",
    "heat": "flame",
    "fire": "flame",
    "water": "droplet",
    "chart": "chart-bar",
    "graph": "chart-bar",
    "code": "code",
    "idea": "lightbulb",
    "search": "search",
    "settings": "settings",
    "network": "network",
    "memory": "memory-stick",
    "cpu": "cpu",
    "storage": "database",
    "gear": "cog",
    "mug": "coffee",
    "tea": "coffee",
    "cup": "coffee",
    "stack": "layers",
    "test": "clipboard-check",
    "cart": "shopping-cart",
    "alarm": "alarm-clock",
    "question": "circle-question-mark",
    "robot": "bot",
    "kettle": "cooking-pot",
    "photo": "image",
    "sync": "refresh-cw",
}

# Words with several meanings: their picture is used only when the word stands alone. With other words ("tea bag",
# "power plant") the meaning may differ, so nothing is drawn rather than a wrong picture. Every target exists (tested).
SOLO_ICON_ALIASES: dict[str, str] = {
    "bag": "shopping-bag",
    "plant": "sprout",
    "tree": "tree-deciduous",
}

# Parts of a Lucide name that only vary the drawing (a frame, a direction, a variant number). A name made of a word
# plus only these still pictures that word ("message-circle", "trash-2"); any other part gives it another meaning
# ("plant-pot", "iv-bag", "file-stack", "test-tube").
MODIFIER_PARTS = frozenset(
    {"circle", "square", "round", "simple", "alt", "up", "down", "left", "right", "cw", "ccw", "asc", "desc", "in"}
)


def _plain_name_match(name: str, forms: frozenset[str]) -> bool:
    """Whether `name` pictures the word (one of `forms`): it holds the word and otherwise only modifier parts."""
    parts = name.split("-")
    if not forms & set(parts):
        return False
    return all(part in forms or part in MODIFIER_PARTS or part.isdigit() for part in parts)


@cache
def find_icon(words) -> str | None:
    """The library icon that best matches 1-3 words, or None (an unknown word draws nothing rather than a wrong
    picture). Stop words and single letters are ignored; an alias for the whole phrase wins; then an exact name beats a
    name holding all the words, which beats name-or-tags holding all of them (several words only, and one must be in
    the name), which beats a partial match (most of the words, one of them a whole part of the name; never a tag alone).
    A single word only matches a name that is the word plus modifier parts (`_plain_name_match`): "stack" never finds
    "file-stack". Otherwise, with several words, only the last word (the head noun) counts: its alias (not a solo
    alias), else the name equal to it, else a name that is it plus modifier parts. Rarer words count more; ties go to
    the shorter name."""
    if not isinstance(words, str):
        return None
    tokens = [t for t in _WORDS_PATTERN.findall(words.lower()) if len(t) > 1 and t not in STOP_WORDS][:MAX_ICON_WORDS]
    if not tokens:
        return None
    library = _library()
    phrase = " ".join(tokens)
    alias = ICON_ALIASES.get(phrase) or SOLO_ICON_ALIASES.get(phrase)
    if alias in library:
        return alias
    wanted = [_word_forms(token) for token in tokens]
    exact_name = "-".join(tokens)
    several = len(tokens) > 1
    matches = []  # (name, per-word in-name flags, per-word in-name-or-tags flags)
    for name, entry in library.items():
        name_tokens = set(name.split("-"))
        tag_tokens = {tag.lower() for tag in entry.get("tags", ())}
        in_name = [bool(forms & name_tokens) for forms in wanted]
        in_either = [in_name[i] or bool(forms & tag_tokens) for i, forms in enumerate(wanted)]
        if any(in_either):
            matches.append((name, in_name, in_either))
    rarity = [1 / max(1, sum(1 for _, _, either in matches if either[i])) for i in range(len(wanted))]
    best: tuple | None = None
    for name, in_name, in_either in matches:
        if name == exact_name:
            tier = 4
        elif not several and not _plain_name_match(name, wanted[0]):
            continue  # a single word inside a name with another meaning ("test" in "test-tube")
        elif all(in_name):
            tier = 3
        elif several and all(in_either) and any(in_name):
            tier = 2
        elif any(in_name) and sum(in_either) * 2 > len(tokens):  # most words, one in the name; never a tag alone
            tier = 1
        else:
            continue
        weight = sum(rarity[i] for i, hit in enumerate(in_either) if hit)
        score = (tier, weight, sum(in_name), -len(name), [-ord(c) for c in name])
        if best is None or score > best[0]:
            best = (score, name)
    if best and best[0][0] >= 2:
        return best[1]
    if several:  # only the head noun (the last word) may stand for the phrase; modifiers never do
        head = tokens[-1]
        if ICON_ALIASES.get(head) in library:
            return ICON_ALIASES[head]
        forms = _word_forms(head)
        if head in library:
            return head
        named = sorted((name for name in library if _plain_name_match(name, forms)), key=lambda n: (len(n), n))
        return named[0] if named else None
    return best[1] if best else None


def icon_subpaths(name) -> Subpaths | None:
    """The icon's normalised outline (bottom centre at 0, 0; longer side 1; y up), or None when nothing matches.
    Accepts the hand-made figure names first, then any 1-3 words that find a library icon."""
    if not isinstance(name, str):
        return None
    name = name.strip().lower()
    if name in _ICON_PIECES:
        return _build_icon(name)
    library_name = find_icon(name)
    return _build_library_icon(library_name) if library_name else None


@cache
def _build_library_icon(name: str) -> Subpaths | None:
    parsed = parse_path_data(_library()[name].get("d", ""))
    # Lucide is drawn y down in a 24 x 24 box; flip to y up, then normalise exactly like the hand-made figures.
    return _normalise([[(x, LIBRARY_VIEWBOX - y) for x, y in points] for points in parsed]) if parsed else None


@cache
def _build_icon(name: str) -> Subpaths | None:
    subpaths: Subpaths = []
    for piece in _ICON_PIECES[name]:
        parsed = parse_path_data(piece)
        if parsed:
            subpaths.extend(parsed)
    return _normalise(subpaths)


def _normalise(subpaths: Subpaths) -> Subpaths | None:
    if not subpaths:
        return None
    # Normalise to what the drawing really covers, so every figure stands exactly on its anchor (bottom centre)
    # and its longer side is 1 — however much of its sketch box the artwork happens to use.
    xs = [x for points in subpaths for x, _ in points]
    ys = [y for points in subpaths for _, y in points]
    longest = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    centre_x, bottom = (min(xs) + max(xs)) / 2, min(ys)
    return [[((x - centre_x) / longest, (y - bottom) / longest) for x, y in points] for points in subpaths]
