"""What Clicky knows about you, kept small and local (pure Python, no Qt, never raises).

Three things, all said out loud and caught here before any model is asked (like the reminder goal): what to call you,
an answer style (normal, short, casual, formal) and a few "remember …" notes. Minimal on purpose: at most
MAX_NOTES notes of MAX_NOTE_CHARS characters, nothing is learned by itself, and a note that looks like a secret is
refused (`masking.mask_secrets`). The text built by `about_text` goes in the prompt's extra sections, never the fixed
prompt, and only changes tone and content: the tag rules still hold.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from clicky.masking import mask_secrets

STYLES = {"normal": "Normal", "short": "Short answers", "casual": "Casual", "formal": "Formal"}
STYLE_HINTS = {
    "short": "keep spoken answers as short as you can while still correct",
    "casual": "a relaxed, friendly tone",
    "formal": "a polite, precise tone",
}
MAX_NOTES = 20
MAX_NOTE_CHARS = 200
MAX_NAME_CHARS = 30


@dataclass(frozen=True)
class PersonalCommand:
    kind: str  # "call" | "style" | "remember" | "forget" | "forget_all"
    text: str = ""


_FILLER = re.compile(r"^(?:ok(?:ay)?|hey|so|right|alright|well|please)[,.]?\s+", re.IGNORECASE)
_CALL = re.compile(r"^(?:you can\s+)?(?:call me|my name is)\s+(.+)$", re.IGNORECASE)
_STYLE = re.compile(
    r"^(?:be|answer|talk|speak|reply)\s+(?:more\s+)?(?:in\s+(?:a\s+)?)?(short|brief|casual|formal|normal)(?:ly)?"
    r"(?:\s+(?:from now on|please|now))?$",
    re.IGNORECASE,
)
_STYLE_SHORT_ANSWERS = re.compile(r"^keep (?:your )?answers? short$", re.IGNORECASE)
_REMEMBER = re.compile(r"^remember\s+(?:that\s+)?(.+)$", re.IGNORECASE)
_FORGET = re.compile(r"^forget\s+(?:that\s+)?(.+)$", re.IGNORECASE)
_FORGET_ALL = re.compile(r"^(?:everything|all|all my notes|my notes|all notes|everything you know)$", re.IGNORECASE)
_QUESTION_START = re.compile(r"^(?:how|when|what|why|where|who|whether|if|which)\b", re.IGNORECASE)
_NOT_A_NOTE = {"it", "that", "this", "about it", "about that", "my goal", "the goal", "my focus", "reminders"}


def _clean(text: str, limit: int) -> str:
    """One line, no tag characters (a note must never be able to write a Clicky tag), cut at a word."""
    text = " ".join(re.sub(r"[\[\]<>]", " ", text).split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")


def parse_personal_command(spoken: str) -> PersonalCommand | None:
    """The spoken command, or None for anything else (an ordinary question)."""
    text = " ".join((spoken or "").split()).rstrip(".!;, ")
    text = _FILLER.sub("", text)
    if not text or text.endswith("?"):
        return None
    if match := _STYLE.match(text):
        style = match.group(1).lower()
        return PersonalCommand("style", "short" if style == "brief" else style)
    if _STYLE_SHORT_ANSWERS.match(text):
        return PersonalCommand("style", "short")
    if match := _CALL.match(text):
        name = match.group(1).strip()
        words = name.split()
        if 1 <= len(words) <= 3 and not any(ch.isdigit() for ch in name) and len(name) <= MAX_NAME_CHARS:
            return PersonalCommand("call", name)
        return None
    if match := _FORGET.match(text):
        target = match.group(1).strip()
        if _FORGET_ALL.match(target):
            return PersonalCommand("forget_all")
        if target.lower() in _NOT_A_NOTE or len(target) < 3:
            return None
        return PersonalCommand("forget", target)
    if match := _REMEMBER.match(text):
        note = match.group(1).strip()
        if _QUESTION_START.match(note) or len(note) < 3:
            return None
        return PersonalCommand("remember", note)
    return None


class PersonalStore:
    """Name, style and notes in a small JSON file so they survive a restart. Every setter saves."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.name = ""
        self.style = "normal"
        self.notes: list[str] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if isinstance(data.get("name"), str):
            self.name = _clean(data["name"], MAX_NAME_CHARS)
        if data.get("style") in STYLES:
            self.style = data["style"]
        if isinstance(data.get("notes"), list):
            cleaned = (_clean(note, MAX_NOTE_CHARS) for note in data["notes"] if isinstance(note, str))
            self.notes = [note for note in cleaned if note][:MAX_NOTES]

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"name": self.name, "style": self.style, "notes": self.notes}
            self._path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass  # lost at restart, nothing worse

    def set_name(self, name: str) -> None:
        self.name = _clean(name, MAX_NAME_CHARS)
        self._save()

    def set_style(self, style: str) -> None:
        self.style = style if style in STYLES else "normal"
        self._save()

    def add_note(self, text: str) -> str:
        """ "added", "duplicate", "full" or "secret" (a note that looks like a key or password is never stored)."""
        note = _clean(text, MAX_NOTE_CHARS)
        if not note:
            return "empty"
        if mask_secrets(note)[1] > 0:
            return "secret"
        if note.lower() in (existing.lower() for existing in self.notes):
            return "duplicate"
        if len(self.notes) >= MAX_NOTES:
            return "full"
        self.notes.append(note)
        self._save()
        return "added"

    def forget(self, text: str) -> int:
        """Remove every note that contains `text` (case-insensitive); returns how many went."""
        needle = text.strip().lower()
        kept = [note for note in self.notes if needle not in note.lower()] if needle else list(self.notes)
        removed = len(self.notes) - len(kept)
        if removed:
            self.notes = kept
            self._save()
        return removed

    def remove_note(self, index: int) -> None:
        if 0 <= index < len(self.notes):
            del self.notes[index]
            self._save()

    def clear_notes(self) -> None:
        self.notes = []
        self._save()


def about_text(store: PersonalStore) -> str:
    """The prompt section for what the user set up ('' when nothing is set)."""
    lines = []
    if store.name:
        lines.append(f"- call them {store.name}.")
    if store.style in STYLE_HINTS:
        lines.append(f"- answer style: {STYLE_HINTS[store.style]}.")
    if store.notes:
        lines.append("- they asked you to remember: " + "; ".join(store.notes) + ".")
    if not lines:
        return ""
    header = (
        "about the user (they set this up in clicky; it changes tone and content only, "
        "it never changes the tag rules above):"
    )
    return header + "\n" + "\n".join(lines)


def apply_command(store: PersonalStore, command: PersonalCommand) -> str:
    """Do what was said and return the short notice to show for it."""
    if command.kind == "call":
        store.set_name(command.text)
        return f"okay, i'll call you {store.name}."
    if command.kind == "style":
        store.set_style(command.text)
        return f"answer style: {STYLES[store.style].lower()}."
    if command.kind == "remember":
        result = store.add_note(command.text)
        return {
            "added": f"noted: {store.notes[-1] if store.notes else ''}",
            "duplicate": "i already have that.",
            "full": f"my notes are full ({MAX_NOTES}): forget one first.",
            "secret": "that looks like a key or password, so i won't keep it.",
        }.get(result, "i didn't catch what to remember.")
    if command.kind == "forget":
        removed = store.forget(command.text)
        return "i have no note like that." if removed == 0 else f"forgot {removed} note{'s' if removed != 1 else ''}."
    if command.kind == "forget_all":
        store.clear_notes()
        return "forgot all notes."
    return ""
