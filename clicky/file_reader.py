"""Read a file the user allowed and turn it into a masked text report for the model.

Pure Python, no Qt: runs in a worker thread (`asyncio.to_thread`). `read_for_model` never raises.
"""

import codecs
import contextlib
import json
import os
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

from clicky.actions import (
    SHORT_NAME_REASON,
    expand_user_path,
    has_short_name_component,
    looks_like_network_path,
    safe_local_path,
)
from clicky.masking import mask_secrets

MAX_READ_BYTES = 64 * 1024
HEAD_LINES = 300
LOG_TAIL_LINES = 200
MAX_PATH_CHECKS = 20
MAX_MISSING_LISTING = 30
BINARY_SNIFF_BYTES = 8192

_PRIVATE_KEY_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa")
_REFUSED_SUFFIXES = {
    ".pem": "private key or certificate",
    ".key": "private key",
    ".pfx": "private key or certificate",
    ".p12": "private key or certificate",
    ".ppk": "private key",
    ".kdbx": "password store",
}
_BROWSER_STORE_NAMES = {"login data", "cookies", "web data"}
_CREDENTIAL_FILE_NAMES = {".netrc", "_netrc", ".pgpass", "pgpass.conf"}
_CREDENTIAL_FOLDERS = (("microsoft", "credentials"), ("microsoft", "protect"), ("microsoft", "vault"))
_ENCODING_LABELS = {"utf-8": "UTF-8", "utf-8-sig": "UTF-8 with BOM", "utf-16": "UTF-16", "cp1252": "cp1252"}
JSONC_VALID_LINE = "File is valid JSON with comments (JSONC)."
_PATH_NOTE = "Clicky's PATH may differ from other apps' PATH, so 'not on PATH' here is a hint, not proof."


@dataclass(frozen=True)
class FileReport:
    text: str  # sent to the model (masked), starts with a header line naming the path
    summary: str  # one line for history/log
    found: bool


def decode_text(raw: bytes) -> tuple[str, str]:
    """Decode what Windows tools write: UTF-8 (± BOM), UTF-16 with BOM, else cp1252."""
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace"), "utf-8-sig"
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def _windows_name(part: str) -> str:
    """A path component the way Windows opens it: trailing dots and spaces dropped, any case."""
    return part.rstrip(". ").lower()


def normalized_path(path: Path) -> Path:
    """The path Windows will actually open: ".." resolved and trailing dots/spaces dropped (GetFullPathName). Text
    only, no disk access; `path` must already be drive-absolute (`actions.safe_local_path`)."""
    return Path(os.path.abspath(path))


def _refusal_reason(path: Path) -> str | None:
    """Why this file is never read, or None. Checked on the normalised path, component names as Windows reads them,
    so `key.ppk.`, `key.ppk ` and `Microsoft\\x\\..\\Credentials` can't slip past."""
    parts = [_windows_name(part) for part in normalized_path(path).parts]
    name = parts[-1] if parts else ""
    if has_short_name_component("\\".join(parts)):
        return SHORT_NAME_REASON
    if name.startswith(_PRIVATE_KEY_PREFIXES):
        return "private key"
    if name == ".git-credentials":
        return "stored git credentials"
    if name in _CREDENTIAL_FILE_NAMES:
        return "stored passwords"
    if name in _BROWSER_STORE_NAMES:
        return "browser profile data"
    reason = _REFUSED_SUFFIXES.get(os.path.splitext(name)[1])
    if reason:
        return reason
    for folder in _CREDENTIAL_FOLDERS:
        for index in range(len(parts) - len(folder) + 1):
            if tuple(parts[index : index + len(folder)]) == folder:
                return "Windows credential store"
    return None


def _is_env_file(path: Path) -> bool:
    name = path.name.lower()
    return name == ".env" or name.startswith(".env.") or name.endswith(".env")


def _has_comments(text: str) -> bool:
    """True when the text has // or /* */ comments outside of JSON strings."""
    index, in_string = 0, False
    while index < len(text):
        char = text[index]
        if in_string:
            if char == "\\":
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif text.startswith(("//", "/*"), index):
            return True
        index += 1
    return False


def _strip_comments(text: str) -> str:
    out, index, in_string = [], 0, False
    while index < len(text):
        char = text[index]
        if in_string:
            out.append(char)
            if char == "\\" and index + 1 < len(text):
                out.append(text[index + 1])
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            out.append(char)
        elif text.startswith("//", index):
            while index < len(text) and text[index] != "\n":
                index += 1
            continue
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = len(text) if end == -1 else end + 2
            continue
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _is_absolute_windows_path(value: str) -> bool:
    return (
        bool(re.match(r"^(?:[A-Za-z]:[\\/]|%[^%\s]+%|~[\\/]?|\\\\|//)", value))
        and "\n" not in value
        and len(value) < 400
    )


def is_network_path(path: str | Path) -> bool:
    """UNC, `//server`, NT-namespace (`\\??\\`) and device paths (see `actions.looks_like_network_path`). Only picks
    the wording of a refusal: whether a path may be touched at all is `actions.safe_local_path`."""
    return looks_like_network_path(path)


def _walk_strings(node: object, key: str = ""):
    if isinstance(node, dict):
        for child_key, child in node.items():
            yield from _walk_strings(child, str(child_key))
    elif isinstance(node, list):
        for child in node:
            yield from _walk_strings(child, key)
    elif isinstance(node, str):
        yield key, node


def _check_values(parsed: object) -> list[str]:
    lines: list[str] = []
    checked = 0
    skipped = 0
    seen: set[tuple[str, str]] = set()
    programs_checked = False
    for key, value in _walk_strings(parsed):
        stripped = value.strip()
        is_program = (
            key.lower() == "command"
            and stripped
            and not re.search(r"[\\/\s]", stripped)
            and not _is_absolute_windows_path(stripped)
        )
        is_path = not is_program and _is_absolute_windows_path(stripped)
        if not (is_program or is_path) or (key, stripped) in seen:
            continue
        seen.add((key, stripped))
        if checked >= MAX_PATH_CHECKS:
            skipped += 1
            continue
        checked += 1
        if is_program:
            programs_checked = True
            found = shutil.which(stripped)
            lines.append(
                f'command "{stripped}": on PATH for Clicky ({found})'
                if found
                else f'command "{stripped}": not on PATH for Clicky'
            )
        else:
            expanded = safe_local_path(stripped)  # on the text alone, before any disk access
            if expanded is None:
                network = is_network_path(stripped) or is_network_path(expand_user_path(stripped))
                lines.append(
                    f'path "{stripped}": ' + ("network path" if network else "not a full path") + ", not checked"
                )
                continue
            if has_short_name_component(expanded):  # may stand for a refused long name: not even statted
                lines.append(f'path "{stripped}": short name, not checked')
                continue
            try:
                exists = expanded.exists()
            except (OSError, ValueError):
                exists = False
            lines.append(f'path "{stripped}": ' + ("exists" if exists else "not found"))
    if skipped:
        lines.append(f"({skipped} more paths or programs not checked; limit is {MAX_PATH_CHECKS})")
    if programs_checked:
        lines.append(_PATH_NOTE)
    return lines


def check_structured(path: Path, text: str, encoding: str) -> list[str]:
    """Deterministic checks for .json/.jsonc/.toml: encoding quirks, syntax, paths and programs."""
    suffix = path.suffix.lower()
    if suffix not in (".json", ".jsonc", ".toml"):
        return []
    lines: list[str] = []
    if encoding == "utf-8-sig":
        lines.append("File starts with a UTF-8 byte-order mark; some apps can't read that.")
    elif encoding == "utf-16":
        lines.append("File is UTF-16 (has a byte-order mark); some apps can't read that.")
    parsed: object = None
    ok = False
    if suffix == ".toml":
        try:
            parsed, ok = tomllib.loads(text), True
            lines.append("TOML is valid.")
        except tomllib.TOMLDecodeError as error:
            lines.append(_toml_error_line(error, text))
    else:
        try:
            parsed, ok = json.loads(text), True
            lines.append("JSON is valid.")
        except json.JSONDecodeError as error:
            has_comments = _has_comments(text)
            if has_comments:
                with contextlib.suppress(json.JSONDecodeError):
                    parsed, ok = json.loads(_strip_comments(text)), True
            if ok:  # only the comments stop a strict parse (a VS Code-style settings file)
                lines.append(JSONC_VALID_LINE)
            else:
                lines.append(f"JSON error at line {error.lineno}, column {error.colno}: {error.msg}")
                lines.append(_source_line(text, error.lineno))
            if has_comments:
                lines.append(
                    "The file has comments (// or /* */): fine for apps that accept comments, not valid strict JSON "
                    "(apps that don't accept comments will reject it)."
                )
    if ok:
        lines.extend(_check_values(parsed))
    return [line for line in lines if line]


def _toml_error_line(error: tomllib.TOMLDecodeError, text: str) -> str:
    message = str(error)
    match = re.search(r"line (\d+), column (\d+)", message)
    if not match:
        return f"TOML error: {message}"
    line_number = int(match.group(1))
    base = message[: match.start()].rstrip(" (")
    return f"TOML error at line {line_number}, column {match.group(2)}: {base}\n" + _source_line(text, line_number)


def _source_line(text: str, line_number: int) -> str:
    source = text.splitlines()
    if 1 <= line_number <= len(source):
        return f"  line {line_number}: {source[line_number - 1].strip()}"
    return ""


def _numbered(lines: list[str], first_number: int = 1) -> str:
    return "\n".join(f"{number:>4}| {line}" for number, line in enumerate(lines, first_number))


def _missing_report(path: Path) -> FileReport:
    parent = path.parent
    while not parent.is_dir() and parent != parent.parent:
        parent = parent.parent
    text = f"File not found at {path}."
    if parent.is_dir():
        try:
            names = sorted(os.listdir(parent), key=str.lower)
        except OSError:
            names = []
        listed = [name + ("/" if (parent / name).is_dir() else "") for name in names[:MAX_MISSING_LISTING]]
        more = f" (and {len(names) - MAX_MISSING_LISTING} more)" if len(names) > MAX_MISSING_LISTING else ""
        text += f"\nClosest existing folder: {parent}\nIt contains: {', '.join(listed) or '(empty)'}{more}"
    return FileReport(text=text, summary="not found", found=False)


def _read_chunk(path: Path, size: int, tail: bool) -> bytes:
    with open(path, "rb") as handle:
        if tail and size > MAX_READ_BYTES:
            handle.seek(size - MAX_READ_BYTES)
            return handle.read(MAX_READ_BYTES)
        return handle.read(MAX_READ_BYTES)


def _trim_partial_utf8(raw: bytes, *, start: bool, end: bool) -> bytes:
    """Drop a UTF-8 character cut in half by a byte-limited read, so the rest still decodes as UTF-8."""
    if start:
        skip = 0
        while skip < 3 and skip < len(raw) and 0x80 <= raw[skip] <= 0xBF:
            skip += 1
        raw = raw[skip:]
    if end:
        for back in range(1, min(4, len(raw)) + 1):
            byte = raw[-back]
            if byte < 0x80:
                break
            if byte >= 0xC0:  # lead byte: how many bytes does its character need?
                needed = 2 if byte < 0xE0 else 3 if byte < 0xF0 else 4
                if needed > back:
                    raw = raw[:-back]
                break
    return raw


def _read_file(path: Path) -> FileReport:
    size = path.stat().st_size
    is_log = path.suffix.lower() in (".log", ".txt")
    truncated = size > MAX_READ_BYTES
    raw = _read_chunk(path, size, tail=is_log)
    bom_utf16 = raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    if not bom_utf16 and b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return FileReport(
            text=f"File: {path}\nThis looks like a binary file ({size:,} bytes), so its content isn't sent.",
            summary=f"binary, {size:,} bytes",
            found=True,
        )
    if truncated and is_log:
        # A tail read starts mid-line (and mid-BOM): drop the partial first line.
        raw = raw[raw.find(b"\n") + 1 :] if b"\n" in raw else raw
    if truncated:
        even_length = raw[: len(raw) // 2 * 2]  # UTF-16 units are two bytes
        raw = even_length if bom_utf16 else _trim_partial_utf8(raw, start=is_log, end=not is_log)
    text, encoding = decode_text(raw)

    kind = {".json": "JSON", ".jsonc": "JSON", ".toml": "TOML"}.get(path.suffix.lower(), "text")
    checks = [] if truncated else check_structured(path, text, encoding)
    if truncated and path.suffix.lower() in (".json", ".jsonc", ".toml"):
        checks = [f"File is over {MAX_READ_BYTES // 1024} KB, so syntax and path checks were skipped."]

    all_lines = text.splitlines()
    first_number = 1
    note = ""
    if truncated and is_log:
        shown = all_lines[-LOG_TAIL_LINES:]
        note = f"Showing the last {len(shown)} lines of a {size:,}-byte file (numbering restarts at 1)."
    elif truncated:
        shown = all_lines[:HEAD_LINES]
        note = f"Showing the first {len(shown)} lines of a {size:,}-byte file."
    else:
        shown = all_lines

    masked, hidden = mask_secrets(_numbered(shown, first_number), env_file=False)
    if _is_env_file(path):
        masked, hidden = mask_secrets("\n".join(shown), env_file=True)
        masked = _numbered(masked.split("\n"), first_number)
    masked_checks, _ = mask_secrets("\n".join(checks))

    header = f"File: {path} ({size:,} bytes, {_ENCODING_LABELS[encoding]})"
    parts = [header]
    if note:
        parts.append(note)
    if hidden:
        parts.append(f"{hidden} secret-looking value{'s' if hidden != 1 else ''} hidden as ‹hidden: N chars›.")
    if masked_checks:
        parts.append("Checks:\n" + masked_checks)
    parts.append("Content:\n" + masked)

    status = ""
    if any(line.startswith(("JSON is valid", "TOML is valid")) for line in checks):
        status = "valid"
    elif JSONC_VALID_LINE in checks:
        status = "valid (with comments)"
    elif any("error at line" in line for line in checks):
        status = "invalid"
    summary_bits = [kind, f"{len(all_lines)} lines" if not truncated else f"{size:,} bytes"]
    if status:
        summary_bits.append(status)
    if hidden:
        summary_bits.append(f"{hidden} value{'s' if hidden != 1 else ''} hidden")
    return FileReport(text="\n".join(parts), summary=", ".join(summary_bits), found=True)


def read_for_model(path_text: str) -> FileReport:
    """The report to send the model for a file, masked as a whole (headers, paths and listings too). Never raises."""
    report = _unmasked_report(path_text)
    try:
        text, _ = mask_secrets(report.text)
        summary, _ = mask_secrets(report.summary)
    except Exception:  # never raise into the worker thread, and never send unmasked text
        return FileReport(text="Couldn't read that file.", summary="read error", found=False)
    return FileReport(text=text, summary=summary, found=report.found)


def _unmasked_report(path_text: str) -> FileReport:
    try:
        if not path_text.strip():
            return FileReport(text="No file path was given.", summary="no path", found=False)
        written = expand_user_path(path_text)  # text only
        path = safe_local_path(path_text)  # decided on the text, before any disk access
        if path is None:
            if is_network_path(written) or is_network_path(path_text):
                return FileReport(
                    text=f"File: {written}\nNetwork paths aren't read (touching one can send Windows credentials to "
                    "that server); nothing was sent.",
                    summary="refused (network path)",
                    found=True,
                )
            return FileReport(
                text=f"File: {path_text.strip()}\nClicky only reads full paths that start with a drive letter "
                "(like C:\\folder\\file.json; only common folder variables such as %APPDATA% work); nothing was read.",
                summary="refused (not a full path)",
                found=True,
            )
        path = normalized_path(path)  # what Windows opens: refusals and the read itself use the same path
        reason = _refusal_reason(path)
        if reason:
            return FileReport(
                text=f"File: {path}\nClicky won't read this file ({reason}); nothing was sent.",
                summary=f"refused ({reason})",
                found=True,
            )
        if not path.exists():
            return _missing_report(path)
        if path.is_dir():
            from clicky.project_map import build_project_map  # lazy: project_map imports decode_text from here

            map_text, map_summary = build_project_map(path)
            return FileReport(text=f"folder {path}: project map\n{map_text}", summary=map_summary, found=True)
        return _read_file(path)
    except OSError as error:
        return FileReport(text=f"Couldn't read {path_text}: {error}", summary="read error", found=False)
    except Exception as error:  # never raise into the worker thread
        return FileReport(text=f"Couldn't read {path_text}: {error!r}", summary="read error", found=False)
