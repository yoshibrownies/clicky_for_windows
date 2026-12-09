"""File-change requests in a reply (pure Python, never raises): `<edit path="C:\\full\\path">complete new text</edit>`
(changes or creates a file) and `[DELETE:C:\\full\\path]`. Only the first request in a reply counts. Parsing decides
nothing about whether a path is allowed: `file_edit.FileEditor` does, and it only ever makes a proposal that waits for
the user's yes. Anything written inside a copy block is text to copy, not a request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from clicky.visuals import COPY_BLOCK_PATTERN, EDIT_BLOCK_PATTERN, UNFINISHED_COPY_BLOCK_PATTERN, find_tags

MAX_PATH_TEXT = 260
_PATH_ATTRIBUTE = re.compile(r"""path\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)


@dataclass(frozen=True)
class EditRequest:
    kind: str  # "edit" (a change or a new file: the editor tells which) | "delete"
    path: str
    new_text: str | None = None


def _blank(match: re.Match) -> str:
    return " " * len(match.group(0))


def parse_edit_request(full_text: str) -> EditRequest | None:
    visible = UNFINISHED_COPY_BLOCK_PATTERN.sub(_blank, COPY_BLOCK_PATTERN.sub(_blank, full_text))
    candidates: list[tuple[int, EditRequest]] = []
    for match in EDIT_BLOCK_PATTERN.finditer(visible):
        attribute = _PATH_ATTRIBUTE.search(match.group(1))
        path = ((attribute.group(1) or attribute.group(2) or "") if attribute else "").strip()
        if path and len(path) <= MAX_PATH_TEXT:
            body = match.group(2)
            body = body[2:] if body.startswith("\r\n") else body[1:] if body.startswith("\n") else body
            candidates.append((match.start(), EditRequest("edit", path, body)))
    blanked = EDIT_BLOCK_PATTERN.sub(_blank, visible)
    for tag in find_tags(blanked):
        if tag.name == "DELETE" and tag.closed:
            path = tag.body.strip().strip("\"'")
            if path and len(path) <= MAX_PATH_TEXT:
                candidates.append((tag.start, EditRequest("delete", path)))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None
