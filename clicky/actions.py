"""Copy blocks and [OPEN:] / [READ:] tags from the model's reply, plus the allowlist for what may be opened.

Parsing only: nothing here copies, opens or reads anything. A click in the panel does that, and the open
target is checked again at click time (`resolve_open_target`).
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from clicky.visuals import (
    COPY_BLOCK_PATTERN,
    EDIT_BLOCK_PATTERN,
    UNFINISHED_COPY_BLOCK_PATTERN,
    UNFINISHED_EDIT_BLOCK_PATTERN,
    find_tags,
)

MAX_COPIES = 3
MAX_OPENS = 3
MAX_READS = 2
MAX_COPY_TEXT = 4000
MAX_COPY_LABEL = 50
MAX_OPEN_LABEL = 40
MAX_ACTION_TARGET = 300

COPY_HOW_WORDS = {
    "replace": "replace the whole file with it",
    "add": "add it to what's already there",
    "run": "paste it into a terminal",
    "paste": "paste it where it goes",
}
CHOOSE_TARGET = "?"

_ATTRIBUTE_PATTERN = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_SCHEME_PATTERN = re.compile(r"[A-Za-z]{2,}:")
_SETTINGS_PAGE_PATTERN = re.compile(r"[a-z0-9-]*")
_DRIVE_ABSOLUTE_PATTERN = re.compile(r"[A-Za-z]:[\\/]")
_LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1"})
# The only %VARIABLES% a model-written path may use: common folders. Any other %X% stays as written (and so is
# refused as not a full path), so a path can never carry another variable's value (a token, say) to the model.
PATH_VARIABLES = frozenset(
    {
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "TEMP",
        "TMP",
        "HOMEDRIVE",
        "HOMEPATH",
        "SYSTEMROOT",
        "WINDIR",
        "ONEDRIVE",
        "PUBLIC",
        "ALLUSERSPROFILE",
    }
)
_PERCENT_VARIABLE_PATTERN = re.compile(r"%([^%\\/]+)%")
_OPENABLE_DOTFILES = frozenset(
    {
        ".gitignore",
        ".gitattributes",
        ".gitconfig",
        ".env",
        ".editorconfig",
        ".npmrc",
        ".nvmrc",
        ".prettierrc",
        ".eslintrc",
        ".bashrc",
        ".bash_profile",
        ".profile",
        ".zshrc",
    }
)
_OPENABLE_FILE_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".json",
        ".jsonc",
        ".toml",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".conf",
        ".log",
        ".csv",
        ".xml",
        ".env",
        ".properties",
        ".gitconfig",
    }
)


@dataclass(frozen=True)
class Action:
    kind: str  # "copy" | "open" | "read"
    label: str  # copy: label attr; open: label; read: the target as written
    payload: str  # copy: exact text; open/read: target as written
    how: str = ""  # copy only: a COPY_HOW_WORDS key


@dataclass(frozen=True)
class OpenTarget:
    ok: bool
    url: str  # https/http URL or ms-settings: URI, or a local path string; "" when refused
    display: str  # host, "Windows Settings: <page>", or the path
    is_local: bool = False
    reason: str = ""  # why it was refused


def expand_path_variables(text: str) -> str:
    """Expand %VAR% only for `PATH_VARIABLES` (any case), and ~. Other %X%, $X and ${X} stay as written: unlike
    `os.path.expandvars`, this never puts an arbitrary environment variable's value into a path."""

    def expand(match: re.Match) -> str:
        name = match.group(1).upper()
        if name not in PATH_VARIABLES:
            return match.group(0)
        return os.environ.get(name, match.group(0))

    return os.path.expanduser(_PERCENT_VARIABLE_PATTERN.sub(expand, text))


def expand_user_path(text: str) -> Path:
    """A path as the model writes it: common-folder %VARS% and ~ expanded (`expand_path_variables`), surrounding
    quotes stripped. Text only, no disk access."""
    cleaned = text.strip().strip("\"'").strip()
    return Path(expand_path_variables(cleaned))


def looks_like_network_path(text: str | Path) -> bool:
    """UNC (`\\\\server\\share`, `//server/share`), NT-namespace (`\\??\\...`) and device (`\\\\?\\...`, `\\\\.\\...`)
    paths. Touching a UNC one, also when reached through `\\??\\UNC\\` or `\\\\?\\UNC\\`, makes Windows authenticate to
    that server over SMB. Text only."""
    normalized = str(text).strip().strip("\"'").strip().replace("/", "\\")
    return normalized.startswith(("\\\\", "\\??\\"))


def safe_local_path(text: str | Path) -> Path | None:
    """The path, if after common-folder %VAR% / ~ expansion it is drive-absolute (`C:\\...` or `C:/...`); None for
    anything else: UNC, NT-namespace and device paths, relative and drive-relative (`C:x`) paths, a %VAR% left
    unexpanded (not a common folder, or not set), any ":" after the drive's (an NTFS stream like `file::$DATA`
    reads a file under another name), and names Windows turns into a device (`nul`). Decided on the text alone, so
    call it BEFORE any filesystem call on a path the model wrote."""
    raw = str(text).strip().strip("\"'").strip()
    if not raw or any(ord(character) < 32 for character in raw) or looks_like_network_path(raw):
        return None
    expanded = expand_path_variables(raw)
    if (
        not _DRIVE_ABSOLUTE_PATTERN.match(expanded)
        or looks_like_network_path(expanded)
        or ":" in expanded[2:]
        or _PERCENT_VARIABLE_PATTERN.search(expanded)
        # What Windows really opens (GetFullPathName, text only): `C:\x\nul ` becomes the device path `\\.\nul`.
        or looks_like_network_path(os.path.abspath(expanded))
    ):
        return None
    return Path(expanded)


_SHORT_NAME_TAIL = re.compile(r"~\d+(?:\.[^.]*)?$")
SHORT_NAME_REASON = "short (8.3) file names aren't read — use the full name"


def has_short_name_component(path: str | Path) -> bool:
    """True when a path component looks like a Windows 8.3 short name (`PROGRA~1`, `VAULT~1.KDB`): it can stand for a
    long name the refusal rules would have caught. Decided on the text alone, never expanded."""
    parts = re.split(r"[\\/]+", str(path))
    return any(_SHORT_NAME_TAIL.search(part.rstrip(". ")) for part in parts)


def is_safe_local_path(text: str | Path) -> bool:
    return safe_local_path(text) is not None


def _copy_action(match: re.Match) -> Action | None:
    attributes = dict(_ATTRIBUTE_PATTERN.findall(match.group(1)))
    body = match.group(2)
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]
    body = body.rstrip()
    if not body.strip() or len(body) > MAX_COPY_TEXT:
        return None
    how = attributes.get("how", "").strip().lower()
    if how not in COPY_HOW_WORDS:
        how = "paste"
    label = attributes.get("label", "").strip()[:MAX_COPY_LABEL] or "text"
    return Action("copy", label, body, how)


def _open_action(body: str) -> Action | None:
    label, separator, target = body.partition("|")
    if not separator:
        label, target = body, body
    label, target = label.strip(), target.strip()
    if not target or len(target) > MAX_ACTION_TARGET:
        return None
    return Action("open", (label or target)[:MAX_OPEN_LABEL], target)


def _read_action(body: str) -> Action | None:
    target = body.strip()
    if not target or len(target) > MAX_ACTION_TARGET:
        return None
    return Action("read", target, target)


def parse_actions(full_text: str) -> tuple[Action, ...]:
    """Copy blocks, [OPEN:] and [READ:] tags in order of appearance, capped per kind."""
    found: list[tuple[int, Action]] = []
    for match in COPY_BLOCK_PATTERN.finditer(full_text):
        action = _copy_action(match)
        if action is not None:
            found.append((match.start(), action))

    # Blank the copy blocks (same length), and a half-streamed one at the end, so a tag written inside text to copy
    # is never taken as an action.
    def blank(match: re.Match) -> str:
        return " " * len(match.group(0))

    tag_text = UNFINISHED_COPY_BLOCK_PATTERN.sub(blank, COPY_BLOCK_PATTERN.sub(blank, full_text))
    tag_text = UNFINISHED_EDIT_BLOCK_PATTERN.sub(blank, EDIT_BLOCK_PATTERN.sub(blank, tag_text))
    for tag in find_tags(tag_text):
        if not tag.closed:
            continue
        action = (
            _open_action(tag.body) if tag.name == "OPEN" else _read_action(tag.body) if tag.name == "READ" else None
        )
        if action is not None:
            found.append((tag.start, action))
    found.sort(key=lambda item: item[0])
    caps = {"copy": MAX_COPIES, "open": MAX_OPENS, "read": MAX_READS}
    counts = {"copy": 0, "open": 0, "read": 0}
    kept: list[Action] = []
    for _, action in found:
        if counts[action.kind] < caps[action.kind]:
            counts[action.kind] += 1
            kept.append(action)
    return tuple(kept)


def _refuse(reason: str) -> OpenTarget:
    return OpenTarget(False, "", "", reason=reason)


def resolve_open_target(target: str) -> OpenTarget:
    """Decide whether a target may be opened: web links, Windows Settings pages, existing folders and text files.
    Touches the disk for a local target, so the GUI thread uses `resolve_open_target_text` and runs
    `check_local_open_target` in a worker."""
    decided = resolve_open_target_text(target)
    return decided if isinstance(decided, OpenTarget) else check_local_open_target(decided)


def resolve_open_target_text(target: str) -> OpenTarget | Path:
    """Every check that needs only the text (scheme, allowlist, drive-absolute, network, short name): the final
    answer for links, Settings pages and refusals, or the drive-absolute local path whose existence and type
    `check_local_open_target` still has to look up on disk. Never touches the disk."""
    text = target.strip().strip("\"'").strip()
    if not text or len(text) > MAX_ACTION_TARGET or any(ord(character) < 32 for character in text):
        return _refuse("not a usable target")
    lowered = text.lower()
    if lowered.startswith("https://") or lowered.startswith("http://"):
        if "\\" in text:
            return _refuse("link contains a backslash")
        try:
            parsed = urlparse(text)
            if "@" in parsed.netloc:
                return _refuse("link contains a username")
            host = (parsed.hostname or "").lower()
        except ValueError:
            return _refuse("not a valid link")
        if not host:
            return _refuse("link has no host")
        if lowered.startswith("http://") and host not in _LOCAL_HTTP_HOSTS:
            return _refuse("only https links are opened")
        return OpenTarget(True, text, host)
    if lowered.startswith("ms-settings:"):
        page = lowered[len("ms-settings:") :]
        if not _SETTINGS_PAGE_PATTERN.fullmatch(page):
            return _refuse("not a Windows Settings page")
        return OpenTarget(True, "ms-settings:" + page, f"Windows Settings: {page}")
    if _SCHEME_PATTERN.match(text):
        return _refuse("that kind of link isn't opened")
    path = safe_local_path(text)  # decided on the text: no disk call ever happens for UNC, \??\ or relative paths
    if path is None:
        if looks_like_network_path(text) or looks_like_network_path(expand_user_path(text)):
            return _refuse("network paths aren't opened")
        return _refuse("only full paths that start with a drive letter are opened")
    if has_short_name_component(path):
        return _refuse(SHORT_NAME_REASON)
    return path


def check_local_open_target(path: Path) -> OpenTarget:
    """The disk part for a path `resolve_open_target_text` passed: an existing folder, or an existing plain text
    file. Can block on a slow or disconnected drive, so never call it on the GUI thread."""
    expanded = str(path)
    try:
        if path.is_dir():
            return OpenTarget(True, expanded, expanded, is_local=True)
        if not path.is_file():
            return _refuse("not found")
    except (OSError, ValueError):
        return _refuse("not found")
    name = path.name.lower()
    is_dotfile = name in _OPENABLE_DOTFILES
    if path.suffix.lower() in _OPENABLE_FILE_SUFFIXES or is_dotfile:
        return OpenTarget(True, expanded, expanded, is_local=True)
    return _refuse("opens a program or a file type that isn't a plain text file")
