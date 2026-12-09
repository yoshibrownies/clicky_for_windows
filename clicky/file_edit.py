"""Editing files the user asked for, behind a diff and a yes (pure Python, no Qt, never executes anything).

Off unless the user lists folders. A proposal changes nothing: it holds the diff and the exact text; only
`apply_pending` writes (after the user's click or spoken yes, decided by the caller). Before any write the old file
is copied to the backup folder, deletes go to the Recycle Bin, and one `undo_last` puts the previous state back.
Refused: paths outside the folders (decided on the text with `actions.safe_local_path` and then on the resolved
real path, so links and `..` can't escape), secret files (`file_reader` rules and env files), binary or huge
content, directories, and a file that changed after the diff was shown.
"""

from __future__ import annotations

import difflib
import os
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from clicky.actions import safe_local_path
from clicky.file_reader import _is_env_file, _refusal_reason, decode_text, normalized_path

MAX_EDIT_BYTES = 200 * 1024
MAX_DIFF_CHARS = 6000
_BACKUP_FOLDER_NAME = ".clicky-backups"


@dataclass(frozen=True)
class Proposal:
    kind: str  # "edit" | "new" | "delete"
    path: Path
    new_text: str | None
    old_bytes: bytes | None  # what the file held when the diff was made
    diff: str
    newline: str = "\n"


@dataclass(frozen=True)
class Proposed:
    proposal: Proposal | None
    refusal: str | None = None


@dataclass(frozen=True)
class Outcome:
    ok: bool
    message: str


@dataclass
class _Undo:
    path: Path
    backup: Path | None  # None: the file did not exist before (undo = remove it)


def _contains(parent: Path, child: Path) -> bool:
    parent_text, child_text = os.path.normcase(str(parent)), os.path.normcase(str(child))
    return child_text == parent_text or child_text.startswith(parent_text.rstrip("\\/") + os.sep)


def send_to_recycle_bin(path: Path) -> None:
    """Windows Recycle Bin through SHFileOperationW (ctypes, no dependency)."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    delete_operation, allow_undo, no_confirmation, silent, no_error_ui = 3, 0x40, 0x10, 0x4, 0x400
    operation = SHFILEOPSTRUCTW()
    operation.wFunc = delete_operation
    operation.pFrom = str(path) + "\0\0"
    operation.fFlags = allow_undo | no_confirmation | silent | no_error_ui
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise OSError(f"Recycle Bin refused (code {result})")


class FileEditor:
    def __init__(
        self,
        *,
        folders: Sequence[Path],
        backup_dir: Path,
        recycle: Callable[[Path], None] = send_to_recycle_bin,
    ) -> None:
        self._folders = [Path(os.path.abspath(folder)) for folder in folders]
        self._backup_dir = Path(backup_dir)
        self._recycle = recycle
        self.pending: Proposal | None = None
        self._undo: _Undo | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._folders)

    def _vet(self, path_text: str) -> tuple[Path | None, str | None]:
        if not self._folders:
            return None, "file editing is turned off: add a folder to the editable folders first."
        path = safe_local_path(path_text)
        if path is None:
            return None, "that isn't a full local path."
        path = normalized_path(path)
        if _refusal_reason(path) or _is_env_file(path):
            return None, "i don't edit secret or credential files."
        real = Path(os.path.realpath(path))
        for folder in self._folders:
            if _contains(folder, path) and _contains(Path(os.path.realpath(folder)), real):
                if _BACKUP_FOLDER_NAME in (part.lower() for part in path.parts) or _contains(self._backup_dir, real):
                    return None, "that is clicky's own backup folder."
                return path, None
        return None, "that file is outside the folders i may edit."

    def propose_edit(self, path_text: str, new_text: str) -> Proposed:
        path, refusal = self._vet(path_text)
        if path is None:
            return Proposed(None, refusal)
        if "\x00" in new_text or len(new_text.encode("utf-8")) > MAX_EDIT_BYTES:
            return Proposed(None, "that text is binary or too big to edit.")
        if path.is_dir():
            return Proposed(None, "that is a folder, not a file.")
        newline = "\n"
        if path.exists():
            try:
                old_bytes = path.read_bytes()
            except OSError as read_error:
                return Proposed(None, f"couldn't read it: {str(read_error)[:60]}")
            if len(old_bytes) > MAX_EDIT_BYTES or b"\x00" in old_bytes[:8192]:
                return Proposed(None, "that file is binary or too big to edit.")
            old_text, _ = decode_text(old_bytes)
            newline = "\r\n" if "\r\n" in old_text else "\n"
            kind = "edit"
            before = old_text.replace("\r\n", "\n")
        else:
            old_bytes, kind, before = None, "new", ""
        diff = "".join(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                new_text.replace("\r\n", "\n").splitlines(keepends=True),
                fromfile=path.name if kind == "edit" else "(new file)",
                tofile=path.name,
            )
        )
        if kind == "edit" and not diff:
            return Proposed(None, "nothing would change.")
        return self._hold(Proposal(kind, path, new_text, old_bytes, diff[:MAX_DIFF_CHARS], newline))

    def propose_delete(self, path_text: str) -> Proposed:
        path, refusal = self._vet(path_text)
        if path is None:
            return Proposed(None, refusal)
        if not path.is_file():
            return Proposed(None, "that file doesn't exist.")
        try:
            old_bytes = path.read_bytes()
        except OSError as read_error:
            return Proposed(None, f"couldn't read it: {str(read_error)[:60]}")
        return self._hold(Proposal("delete", path, None, old_bytes, f"delete {path.name} (to the Recycle Bin)"))

    def _hold(self, proposal: Proposal) -> Proposed:
        self.pending = proposal
        return Proposed(proposal)

    def cancel_pending(self) -> None:
        self.pending = None

    def apply_pending(self) -> Outcome:
        proposal, self.pending = self.pending, None
        if proposal is None:
            return Outcome(False, "there is nothing waiting to apply.")
        path = proposal.path
        try:
            current = path.read_bytes() if path.exists() else None
            if current != proposal.old_bytes:
                return Outcome(False, f"{path.name} changed since i showed you the change, so i left it alone.")
            backup = self._backup(path) if current is not None else None
            if proposal.kind == "delete":
                self._recycle(path)
                self._undo = _Undo(path, backup)
                return Outcome(True, f"moved {path.name} to the Recycle Bin.")
            path.parent.mkdir(parents=True, exist_ok=True)
            data = (proposal.new_text or "").replace("\r\n", "\n").replace("\n", proposal.newline).encode("utf-8")
            path.write_bytes(data)
            self._undo = _Undo(path, backup)
            return Outcome(True, f"{'created' if proposal.kind == 'new' else 'changed'} {path.name}.")
        except OSError as write_error:
            return Outcome(False, f"couldn't change {path.name}: {str(write_error)[:80]}")

    def _backup(self, path: Path) -> Path:
        folder = self._backup_dir / time.strftime("%Y%m%d-%H%M%S")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / path.name
        counter = 1
        while target.exists():
            target = folder / f"{counter}-{path.name}"
            counter += 1
        shutil.copy2(path, target)
        return target

    def undo_last(self) -> Outcome:
        undo, self._undo = self._undo, None
        if undo is None:
            return Outcome(False, "there is nothing to undo.")
        try:
            if undo.backup is None:
                if undo.path.exists():
                    undo.path.unlink()
                return Outcome(True, f"removed {undo.path.name} again.")
            undo.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(undo.backup, undo.path)
            return Outcome(True, f"put {undo.path.name} back the way it was.")
        except OSError as undo_error:
            return Outcome(False, f"couldn't undo: {str(undo_error)[:80]}")
