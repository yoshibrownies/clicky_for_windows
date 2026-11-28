"""A compact, masked "project map" of a folder: tree, manifests, README and internal import links.

Pure Python, no Qt: runs in a worker thread. Never follows symlinks or junctions, skips entries it can't read, and
stops at the file and parse caps so a huge tree stays fast.
"""

import ast
import json
import os
import posixpath
import re
import time
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from clicky.file_reader import decode_text
from clicky.masking import mask_secrets

MAX_TREE_DEPTH = 3
MAX_DIR_ENTRIES = 25
MAX_PARSED_FILES = 400
MAX_IMPORT_LINKS = 80
MAP_BUDGET_CHARS = 24_000
SKIPPED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        "dist",
        "build",
        "out",
        ".next",
        "target",
        "coverage",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        ".idea",
    }
)

_KEPT_DOT_DIRS = frozenset({".github", ".vscode"})
_MAX_WALKED_FILES = 20_000  # the walk itself stops at these limits, so a drive-sized folder still answers quickly
_MAX_WALKED_DIRS = 5_000
_MAX_WALK_DEPTH = 8
_WALK_SECONDS = 3.0
_MAX_SCANNED_BYTES = 64 * 1024  # of a source file, for the import scan
_MAX_MANIFEST_BYTES = 256 * 1024
_MAX_MANIFESTS = 30
_README_LINES = 60
_LIST_CAP = 30
_JS_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts")
_SECTION_CHARS = {"tree": 9000, "manifests": 6000, "readme": 3000, "imports": 6000}
_CUT_LINE = "… (map cut to fit)"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_JS_IMPORT = re.compile(r"""(?:\bfrom|\bimport|\brequire\s{0,20}\()\s{0,20}\(?\s{0,20}['"](\.[^'"\r\n]{0,200})['"]""")


class _Walk:
    """Everything one pass over the folder finds."""

    def __init__(self) -> None:
        self.dirs: dict[str, list[str]] = {}  # relative dir -> sorted sub-folder names
        self.files: dict[str, list[str]] = {}  # relative dir -> sorted file names
        self.file_count = 0
        self.stopped_early = False
        self.unvisited_folders = 0


def _is_link(entry: os.DirEntry) -> bool:
    try:
        return entry.is_symlink() or entry.is_junction()
    except OSError:
        return True


def _keeps_dir(name: str) -> bool:
    lowered = name.lower()
    if lowered in SKIPPED_DIRS:
        return False
    return not (lowered.startswith(".") and lowered not in _KEPT_DOT_DIRS)


def _walk(
    root: Path,
    *,
    max_files: int = _MAX_WALKED_FILES,
    max_dirs: int = _MAX_WALKED_DIRS,
    max_depth: int = _MAX_WALK_DEPTH,
    seconds: float = _WALK_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> _Walk:
    """Walk breadth-bounded: one cap, the depth limit or the deadline ends the walk, and the rest is counted unseen."""
    walk = _Walk()
    deadline = clock() + seconds
    stack = [("", 0)]
    while stack:
        if walk.file_count >= max_files or len(walk.dirs) >= max_dirs or clock() > deadline:
            walk.stopped_early = True
            walk.unvisited_folders += len(stack)
            break
        relative, depth = stack.pop()
        try:
            with os.scandir(root / relative if relative else root) as entries:
                listing = sorted(entries, key=lambda item: item.name.lower())
        except OSError:
            continue
        sub_dirs: list[str] = []
        file_names: list[str] = []
        file_cap_hit = False
        for entry in listing:
            if _is_link(entry):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if is_dir and _keeps_dir(entry.name):
                sub_dirs.append(entry.name)
            elif is_file:
                if walk.file_count >= max_files:
                    file_cap_hit = True
                    continue
                file_names.append(entry.name)
                walk.file_count += 1
        walk.dirs[relative] = sub_dirs
        walk.files[relative] = file_names
        if file_cap_hit or depth >= max_depth:
            walk.stopped_early = True
            walk.unvisited_folders += len(sub_dirs)
            continue
        stack.extend(reversed([(f"{relative}/{name}" if relative else name, depth + 1) for name in sub_dirs]))
    return walk


def _all_files(walk: _Walk) -> list[str]:
    paths: list[str] = []
    for relative in sorted(walk.files, key=str.lower):
        prefix = f"{relative}/" if relative else ""
        paths.extend(prefix + name for name in walk.files[relative])
    return paths


def _read_text(path: Path, limit: int) -> str | None:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(limit)
    except OSError:
        return None
    return decode_text(raw)[0]


def _tree_lines(walk: _Walk, root_name: str) -> list[str]:
    lines = [f"{root_name}/"]

    def visit(relative: str, depth: int) -> None:
        indent = "  " * depth
        sub_dirs = walk.dirs.get(relative, [])
        file_names = walk.files.get(relative, [])
        entries = [(name, True) for name in sub_dirs] + [(name, False) for name in file_names]
        for name, is_dir in entries[:MAX_DIR_ENTRIES]:
            child = f"{relative}/{name}" if relative else name
            unseen = " (not looked at)" if is_dir and child not in walk.files else ""
            lines.append(f"{indent}  {name}{'/' if is_dir else ''}{unseen}")
            if is_dir and depth + 1 < MAX_TREE_DEPTH:
                visit(child, depth + 1)
        rest = entries[MAX_DIR_ENTRIES:]
        if rest:
            folders = sum(1 for _, is_dir in rest if is_dir)
            rest_files = [name for name, is_dir in rest if not is_dir]
            kinds = Counter((Path(name).suffix.lower() or "no extension") for name in rest_files)
            parts = []
            if folders:
                parts.append(f"{folders} more folders")
            if rest_files:
                breakdown = ", ".join(f"{count} {kind}" for kind, count in kinds.most_common(6))
                parts.append(f"{len(rest_files)} more files: {breakdown}")
            lines.append(f"{indent}  … " + ", ".join(parts))

    visit("", 0)
    return lines


def _capped(names: list[str], cap: int = _LIST_CAP) -> str:
    shown = ", ".join(names[:cap])
    return shown + (f" (+{len(names) - cap} more)" if len(names) > cap else "")


def _requirement_name(spec: str) -> str | None:
    match = _NAME.match(spec.strip())
    return match.group(0) if match else None


def _package_json(text: str) -> str:
    data = json.loads(text)
    parts = [f"name {data.get('name', '?')}"]
    if isinstance(data.get("scripts"), dict):
        parts.append("scripts: " + _capped(list(data["scripts"])))
    dependencies = [*(data.get("dependencies") or {}), *(data.get("devDependencies") or {})]
    if dependencies:
        parts.append("dependencies: " + _capped(dependencies))
    return "; ".join(parts)


def _pyproject(text: str) -> str:
    data = tomllib.loads(text)
    project = data.get("project", {})
    poetry = data.get("tool", {}).get("poetry", {})
    parts = [f"name {project.get('name') or poetry.get('name') or '?'}"]
    names = [n for n in (_requirement_name(d) for d in project.get("dependencies", [])) if n]
    names += [name for name in poetry.get("dependencies", {}) if name.lower() != "python"]
    if names:
        parts.append("dependencies: " + _capped(names))
    scripts = list(project.get("scripts", {})) + list(poetry.get("scripts", {}))
    if scripts:
        parts.append("scripts: " + _capped(scripts))
    return "; ".join(parts)


def _requirements(text: str) -> str:
    names = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "-")):
            name = _requirement_name(stripped)
            if name:
                names.append(name)
    return "packages: " + (_capped(names) or "(none)")


def _cargo(text: str) -> str:
    data = tomllib.loads(text)
    parts = [f"name {data.get('package', {}).get('name', '?')}"]
    if data.get("dependencies"):
        parts.append("dependencies: " + _capped(list(data["dependencies"])))
    return "; ".join(parts)


def _go_mod(text: str) -> str:
    module = re.search(r"^module\s+(\S+)", text, re.MULTILINE)
    required = re.findall(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+v[\w.\-+]+", text, re.MULTILINE)
    parts = [f"module {module.group(1) if module else '?'}"]
    if required:
        parts.append("requires: " + _capped(required))
    return "; ".join(parts)


def _csproj(text: str) -> str:
    packages = re.findall(r'<PackageReference\s+Include="([^"]+)"', text)
    return "packages: " + (_capped(packages) or "(none)")


def _compose(text: str) -> str:
    services: list[str] = []
    in_services, child_indent = False, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            in_services = line.strip().rstrip(":") == "services" and line.strip().endswith(":")
            child_indent = None
        elif in_services:
            child_indent = indent if child_indent is None else child_indent
            match = re.match(r"([\w.\-]+):\s*$", line.strip())
            if match and indent == child_indent:
                services.append(match.group(1))
    return "services: " + (_capped(services) or "(none found)")


def _dockerfile(text: str) -> str:
    bases = [line.strip()[5:].strip() for line in text.splitlines() if line.strip().upper().startswith("FROM ")]
    return "FROM " + (_capped(bases) or "(none)")


def _env_example(text: str) -> str:
    names = re.findall(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", text, re.MULTILINE)
    return "variables (names only): " + (_capped(names) or "(none)")


def _manifest_kind(name: str):
    lowered = name.lower()
    if lowered == "package.json":
        return _package_json
    if lowered == "pyproject.toml":
        return _pyproject
    if lowered.startswith("requirements") and lowered.endswith(".txt"):
        return _requirements
    if lowered == "cargo.toml":
        return _cargo
    if lowered == "go.mod":
        return _go_mod
    if lowered.endswith(".csproj"):
        return _csproj
    if lowered.startswith("docker-compose.") and lowered.endswith((".yml", ".yaml")):
        return _compose
    if lowered == "dockerfile":
        return _dockerfile
    if lowered == ".env.example":
        return _env_example
    return None


def _manifest_lines(root: Path, paths: list[str]) -> tuple[list[str], int]:
    lines: list[str] = []
    count = 0
    for relative in paths:
        summarise = _manifest_kind(posixpath.basename(relative))
        if summarise is None:
            continue
        if count >= _MAX_MANIFESTS:
            lines.append("… more manifests not listed")
            break
        text = _read_text(root / relative, _MAX_MANIFEST_BYTES)
        if text is None:
            continue
        try:
            lines.append(f"{relative}: {summarise(text)}")
        except Exception:  # a broken manifest is skipped, not fatal
            lines.append(f"{relative}: couldn't be parsed")
        count += 1
    return lines, count


def _readme_lines(root: Path, walk: _Walk) -> list[str]:
    for name in walk.files.get("", []):
        if name.lower().startswith("readme"):
            text = _read_text(root / name, _MAX_MANIFEST_BYTES)
            if text is None:
                return []
            head = [line[:200] for line in text.splitlines()[:_README_LINES]]
            return [f"{name} (first {len(head)} lines):", *head]
    return []


def _python_module(relative: str) -> str:
    parts = relative[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_links(source: str, text: str, modules: set[str]) -> list[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    is_package = posixpath.basename(source) == "__init__.py"
    own = _python_module(source)
    package = own if is_package else own.rpartition(".")[0]
    targets: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                for size in range(len(parts), 0, -1):
                    candidate = ".".join(parts[:size])
                    if candidate in modules:
                        targets.append(candidate)
                        break
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                package_parts = package.split(".") if package else []
                levels_up = node.level - 1
                if levels_up > len(package_parts):
                    continue
                anchor = package_parts[: len(package_parts) - levels_up]
                base = ".".join([*anchor, *([node.module] if node.module else [])])
            for alias in node.names:
                joined = f"{base}.{alias.name}" if base else alias.name
                if joined in modules:
                    targets.append(joined)
                elif base in modules:
                    targets.append(base)
    return [target for target in targets if target != own]


def _js_target(source: str, spec: str, known: set[str]) -> str | None:
    base = posixpath.normpath(posixpath.join(posixpath.dirname(source), spec))
    if base.startswith("../") or base == "..":
        return None
    candidates = [base] if base.endswith(_JS_SUFFIXES) else []
    candidates += [base + suffix for suffix in _JS_SUFFIXES]
    candidates += [f"{base}/index{suffix}" for suffix in _JS_SUFFIXES]
    return next((candidate for candidate in candidates if candidate in known), None)


def _import_links(root: Path, paths: list[str]) -> tuple[list[str], int]:
    python_files = [p for p in paths if p.endswith(".py")]
    js_files = [p for p in paths if p.endswith(_JS_SUFFIXES)]
    modules = {_python_module(p) for p in python_files if _python_module(p)}
    known_js = set(js_files)
    counts: Counter[tuple[str, str]] = Counter()
    parsed = 0
    for relative in python_files + js_files:
        if parsed >= MAX_PARSED_FILES:
            break
        text = _read_text(root / relative, _MAX_SCANNED_BYTES)
        if text is None:
            continue
        parsed += 1
        if relative.endswith(".py"):
            source = _python_module(relative)
            for target in _python_links(relative, text, modules):
                if source:
                    counts[(source, target)] += 1
        else:
            for spec in _JS_IMPORT.findall(text):
                target = _js_target(relative, spec, known_js)
                if target and target != relative:
                    counts[(relative, target)] += 1
    ordered = sorted(counts.items())
    lines = [f"{source} -> {target} ({count})" for (source, target), count in ordered[:MAX_IMPORT_LINKS]]
    if len(ordered) > MAX_IMPORT_LINKS:
        lines.append(f"… {len(ordered) - MAX_IMPORT_LINKS} more links not listed")
    return lines, len(ordered)


def _cap_lines(lines: list[str], budget: int) -> list[str]:
    kept: list[str] = []
    used = 0
    for line in lines:
        used += len(line) + 1
        if used > budget:
            kept.append("… (section cut)")
            break
        kept.append(line)
    return kept


def _cut_to_budget(text: str, budget: int) -> str:
    if len(text) <= budget:
        return text
    room = budget - len(_CUT_LINE) - 1
    cut = text[:room].rsplit("\n", 1)[0] if room > 0 else ""
    return cut + "\n" + _CUT_LINE


def build_project_map(folder: Path) -> tuple[str, str]:
    """(masked map text, one-line summary) for a folder. Never follows links; caps keep it fast."""
    walk = _walk(folder)
    paths = _all_files(walk)
    manifests, manifest_count = _manifest_lines(folder, paths)
    imports, link_count = _import_links(folder, paths)

    sections = [("tree", ["tree:", *_tree_lines(walk, folder.name or str(folder))])]
    if walk.stopped_early:
        sections[0][1].append(f"… walk stopped early: {walk.unvisited_folders} folders not looked at")
    if manifests:
        sections.append(("manifests", ["manifests:", *manifests]))
    readme = _readme_lines(folder, walk)
    if readme:
        sections.append(("readme", ["readme:", *readme]))
    if imports:
        sections.append(("imports", ["imports:", *imports]))

    blocks = ["\n".join(_cap_lines(lines, _SECTION_CHARS[name])) for name, lines in sections]
    masked, hidden = mask_secrets("\n\n".join(blocks))
    text = _cut_to_budget(masked, MAP_BUDGET_CHARS)
    summary = f"project map: {walk.file_count} files, {manifest_count} manifests, {link_count} import links"
    if hidden:
        summary += f", {hidden} value{'s' if hidden != 1 else ''} hidden"
    return text, summary
