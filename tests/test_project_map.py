import os
import subprocess
import time
from pathlib import Path

import pytest

from clicky.file_reader import read_for_model
from clicky.project_map import MAP_BUDGET_CHARS, _walk, build_project_map


def make_tree(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def test_map_lists_tree_skipping_noise(tmp_path):
    make_tree(
        tmp_path,
        {
            "app/main.py": "from app import db\n",
            "app/db.py": "",
            "node_modules/x/i.js": "",
            ".git/HEAD": "",
            "README.md": "# Demo\nA small app.\n",
        },
    )
    text, summary = build_project_map(tmp_path)
    assert "app/" in text and "main.py" in text and "node_modules" not in text and ".git" not in text
    assert "# Demo" in text and "files" in summary


def test_manifests_are_summarised(tmp_path):
    make_tree(
        tmp_path,
        {
            "package.json": '{"name": "web", "scripts": {"dev": "vite"}, "dependencies": {"react": "1"}}',
            "pyproject.toml": '[project]\nname = "svc"\ndependencies = ["httpx"]\n',
        },
    )
    text, _ = build_project_map(tmp_path)
    for word in ("web", "dev", "react", "svc", "httpx"):
        assert word in text


def test_internal_import_links(tmp_path):
    make_tree(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg import b\nimport os\n",
            "pkg/b.py": "",
            "web/index.ts": "import { x } from './util'\n",
            "web/util.ts": "",
        },
    )
    text, _ = build_project_map(tmp_path)
    assert "pkg.a -> pkg.b" in text and "web/index.ts -> web/util.ts" in text
    assert "-> os" not in text


def test_relative_python_imports_and_require(tmp_path):
    make_tree(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from . import b\nfrom .c import thing\n",
            "pkg/b.py": "",
            "pkg/c.py": "",
            "js/app.js": "const u = require('./lib/index')\n",
            "js/lib/index.js": "",
        },
    )
    text, _ = build_project_map(tmp_path)
    assert "pkg.a -> pkg.b" in text and "pkg.a -> pkg.c" in text
    assert "js/app.js -> js/lib/index.js" in text


def test_bad_python_file_is_skipped(tmp_path):
    make_tree(tmp_path, {"a.py": "def (:\n", "b.py": "import a\n"})
    text, _ = build_project_map(tmp_path)
    assert "b -> a" in text


def test_big_folders_are_summarised_and_budget_holds(tmp_path):
    make_tree(tmp_path, {f"data/f{i}.py": "import json\n" for i in range(3000)})
    started = time.monotonic()
    text, _ = build_project_map(tmp_path)
    assert time.monotonic() - started < 10 and len(text) <= MAP_BUDGET_CHARS and "more files" in text


def test_dotfolders_other_than_github_and_vscode_are_skipped(tmp_path):
    make_tree(tmp_path, {".github/ci.yml": "", ".vscode/s.json": "", ".cache/x.txt": "", "a.py": ""})
    text, _ = build_project_map(tmp_path)
    assert ".github" in text and ".vscode" in text and ".cache" not in text


def test_env_example_lists_names_only(tmp_path):
    make_tree(tmp_path, {".env.example": "API_HOST=https://example.test\nDEBUG=1\n"})
    text, _ = build_project_map(tmp_path)
    assert "API_HOST" in text and "DEBUG" in text and "example.test" not in text


def test_docker_files(tmp_path):
    make_tree(
        tmp_path,
        {
            "Dockerfile": "FROM python:3.13-slim\nRUN true\n",
            "docker-compose.yml": "services:\n  web:\n    image: x\n  db:\n    image: y\nvolumes:\n  data:\n",
        },
    )
    text, _ = build_project_map(tmp_path)
    assert "python:3.13-slim" in text and "web" in text and "db" in text


def test_folder_report_is_masked(tmp_path):
    secret_like = "a1B2" * 10
    make_tree(tmp_path, {"README.md": "token: " + secret_like})
    report = read_for_model(str(tmp_path))
    assert report.found and secret_like not in report.text and "project map" in report.text


def test_symlinked_folder_is_not_followed(tmp_path):
    outside = tmp_path / "outside"
    inside = tmp_path / "proj"
    make_tree(outside, {"secret_note.txt": "x"})
    inside.mkdir()
    try:
        os.symlink(outside, inside / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need privileges on this machine")
    text, _ = build_project_map(inside)
    assert "secret_note" not in text


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows thing")
def test_junction_is_not_followed(tmp_path):
    outside = tmp_path / "outside"
    inside = tmp_path / "proj"
    make_tree(outside, {"secret_note.txt": "x"})
    inside.mkdir()
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(inside / "jn"), str(outside)], capture_output=True)
    assert made.returncode == 0
    text, _ = build_project_map(inside)
    assert "secret_note" not in text and "jn" not in text


def test_empty_folder(tmp_path):
    text, summary = build_project_map(tmp_path)
    assert "0 files" in summary and text


def test_deep_tree_finishes_fast_and_says_it_stopped(tmp_path):
    deepest = tmp_path.joinpath(*[f"d{i}" for i in range(40)])
    deepest.mkdir(parents=True)
    (deepest / "leaf.py").write_text("")
    started = time.monotonic()
    text, _ = build_project_map(tmp_path)
    assert time.monotonic() - started < 5
    assert "walk stopped early: 1 folders not looked at" in text and "leaf.py" not in text


def test_wide_tree_of_empty_folders_finishes_fast_and_says_it_stopped(tmp_path):
    for index in range(6000):
        (tmp_path / f"e{index:05d}").mkdir()
    started = time.monotonic()
    text, _ = build_project_map(tmp_path)
    assert time.monotonic() - started < 5
    assert "walk stopped early" in text and "not looked at" in text


def test_walk_stops_at_the_deadline(tmp_path):
    for index in range(5):
        (tmp_path / f"f{index}").mkdir()
    ticks = iter(range(0, 1000, 10))
    walk = _walk(tmp_path, seconds=15, clock=lambda: next(ticks))
    assert walk.stopped_early and walk.unvisited_folders >= 1


def test_whitespace_padded_file_is_parsed_quickly(tmp_path):
    padded = "import" + " " * 200_000 + "x\n"
    make_tree(tmp_path, {"a.js": padded, "b.js": "", "c.js": "import './b'\n" + padded})
    started = time.monotonic()
    text, _ = build_project_map(tmp_path)
    assert time.monotonic() - started < 1 and "c.js -> b.js" in text
