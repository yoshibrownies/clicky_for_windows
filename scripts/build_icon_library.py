"""Build Clicky's icon library once from the Lucide icon package (ISC licence), checking the download's integrity hash.

Run from the repo: python scripts/build_icon_library.py
Downloads `lucide-static` (pinned version below) from the official npm registry, verifies the tarball against the
registry's `dist.integrity` (sha512), reads only the SVG icons, the tags file and the licence out of it (as data;
nothing from the package is ever run), converts each icon to path data (`clicky/svg_convert.py`) and writes
`clicky/icon_library.json` and `clicky/icon_library_LICENSE.txt`. Clicky never downloads icons at run time.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import tarfile
import tempfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so `clicky` imports when run as a script

from clicky.paths import MAX_PATH_COMMANDS, MAX_PATH_LENGTH, parse_path_data  # noqa: E402
from clicky.svg_convert import svg_to_path_data  # noqa: E402

PACKAGE_NAME = "lucide-static"
# Published 2026-10-21 (more than two weeks before this build, 2026-11-10); licence ISC.
PINNED_VERSION = "1.61.0"
REGISTRY_URL = "https://registry.npmjs.org"
CHUNK_SIZE = 1024 * 1024
DECIMAL_STEPS = (2, 1)  # coordinate rounding to try, most exact first, so an icon fits parse_path_data's limits
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "clicky"
LIBRARY_PATH = OUTPUT_DIR / "icon_library.json"
LICENSE_PATH = OUTPUT_DIR / "icon_library_LICENSE.txt"


def integrity_of(path: Path) -> str:
    """The npm-style `sha512-<base64>` integrity string of a file."""
    digest = hashlib.sha512()
    with path.open("rb") as file:
        while chunk := file.read(CHUNK_SIZE):
            digest.update(chunk)
    return "sha512-" + base64.b64encode(digest.digest()).decode("ascii")


def download_tarball(client: httpx.Client, destination: Path) -> str:
    """Fetch the pinned tarball, keeping it only if it matches the registry's integrity hash. Returns that hash."""
    metadata = client.get(f"{REGISTRY_URL}/{PACKAGE_NAME}/{PINNED_VERSION}")
    metadata.raise_for_status()
    dist = metadata.json()["dist"]
    expected_integrity, tarball_url = dist["integrity"], dist["tarball"]
    if not tarball_url.startswith(REGISTRY_URL + "/"):
        raise ValueError(f"unexpected tarball location {tarball_url}")
    part_path = destination.with_name(destination.name + ".part")
    try:
        with client.stream("GET", tarball_url) as response, part_path.open("wb") as part_file:
            response.raise_for_status()
            for chunk in response.iter_bytes(CHUNK_SIZE):
                part_file.write(chunk)
        if integrity_of(part_path) != expected_integrity:
            raise ValueError("the package downloaded with the wrong integrity hash; deleted it, please try again")
        part_path.replace(destination)
    finally:
        part_path.unlink(missing_ok=True)
    return expected_integrity


def read_package(tarball_path: Path) -> tuple[dict[str, str], dict, str]:
    """(icon name -> SVG text, tags by name, licence text), read straight from the tarball as data."""
    svgs: dict[str, str] = {}
    tags: dict = {}
    licence = ""
    with tarfile.open(tarball_path, "r:gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            name = member.name.removeprefix("package/")
            if name.startswith("icons/") and name.endswith(".svg") and "/" not in name[len("icons/") :]:
                svgs[name[len("icons/") : -len(".svg")]] = archive.extractfile(member).read().decode("utf-8")
            elif name == "tags.json":
                tags = json.loads(archive.extractfile(member).read().decode("utf-8"))
            elif name == "LICENSE":
                licence = archive.extractfile(member).read().decode("utf-8")
    return svgs, tags, licence


def fits_parser(path_data: str | None) -> bool:
    if not path_data or len(path_data) > MAX_PATH_LENGTH:
        return False
    if sum(character.isalpha() for character in path_data) > MAX_PATH_COMMANDS:
        return False
    return parse_path_data(path_data) is not None


def build_icons(svgs: dict[str, str], tags: dict) -> tuple[dict[str, dict], list[str]]:
    """Convert every icon; returns (icons by name, names left out because they did not convert or fit)."""
    icons: dict[str, dict] = {}
    skipped: list[str] = []
    for name in sorted(svgs):
        path_data = None
        for decimals in DECIMAL_STEPS:
            candidate = svg_to_path_data(svgs[name], decimals)
            if fits_parser(candidate):
                path_data = candidate
                break
        if path_data is None:
            skipped.append(name)
            continue
        icon_tags = tags.get(name)
        if not isinstance(icon_tags, list) or not icon_tags:
            icon_tags = name.split("-")  # no shipped tags: the words of the name
        icons[name] = {"tags": [str(tag) for tag in icon_tags], "d": path_data}
    return icons, skipped


def main() -> int:
    timeout = httpx.Timeout(30.0, read=180.0)
    with (
        tempfile.TemporaryDirectory(prefix="clicky-lucide-") as temporary_dir,
        httpx.Client(timeout=timeout, headers={"user-agent": "clicky-windows/0.1"}, follow_redirects=True) as client,
    ):
        tarball_path = Path(temporary_dir) / f"{PACKAGE_NAME}-{PINNED_VERSION}.tgz"
        print(f"{PACKAGE_NAME}@{PINNED_VERSION}: downloading...")
        try:
            integrity = download_tarball(client, tarball_path)
        except (httpx.HTTPError, ValueError, KeyError) as download_error:
            print(f"failed: {download_error}")
            return 1
        print(f"integrity verified: {integrity}")
        svgs, tags, licence = read_package(tarball_path)
    if not svgs or "ISC" not in licence:
        print("the package did not contain icons and an ISC licence; nothing written")
        return 1
    icons, skipped = build_icons(svgs, tags)
    library = {"source": f"{PACKAGE_NAME}@{PINNED_VERSION}", "icons": icons}
    LIBRARY_PATH.write_text(json.dumps(library, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    LICENSE_PATH.write_text(licence, encoding="utf-8")
    print(f"{len(icons)} icons written ({LIBRARY_PATH.stat().st_size / 1024:.0f} KiB); {len(skipped)} skipped")
    if skipped:
        print("skipped: " + ", ".join(skipped))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
