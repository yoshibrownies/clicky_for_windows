import json
from pathlib import Path

from clicky.paths import parse_path_data

CLICKY_DIR = Path(__file__).resolve().parent.parent / "clicky"


def _library() -> dict:
    return json.loads((CLICKY_DIR / "icon_library.json").read_text(encoding="utf-8"))


def test_library_has_many_icons_and_known_names():
    library = _library()
    assert library["source"].startswith("lucide-static@")
    icons = library["icons"]
    assert len(icons) >= 1000
    for name in ("coffee", "database", "server", "flame", "timer"):
        assert name in icons


def test_every_icon_parses_and_has_tags():
    for name, icon in _library()["icons"].items():
        assert parse_path_data(icon["d"]), name
        assert isinstance(icon["tags"], list) and all(isinstance(tag, str) for tag in icon["tags"]), name


def test_licence_text_is_isc():
    assert "ISC" in (CLICKY_DIR / "icon_library_LICENSE.txt").read_text(encoding="utf-8")
