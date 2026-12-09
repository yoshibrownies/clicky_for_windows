"""The closed set of things Clicky may do on its own (no Qt). Every tool reports success honestly: a message that
says "opened X" is only produced after the launch call returned without an error.

Safe set: open a Start Menu app by name, open a well-known site, open a web search. Nothing here takes a path, runs a
command line or passes arguments. When the *model* asks (`from_model=True`) shells and admin tools are refused:
those need the user's own spoken "open …". Timers and reminders live in Clicky itself (timers.py), not here.
`launch` and `open_url` are injected so tests never open anything.
"""

from __future__ import annotations

import os
import re
import time
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

KNOWN_SITES = {
    "youtube": "https://www.youtube.com/",
    "google": "https://www.google.com/",
    "gmail": "https://mail.google.com/",
    "google calendar": "https://calendar.google.com/",
    "google drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/",
    "google maps": "https://www.google.com/maps",
    "github": "https://github.com/",
    "wikipedia": "https://www.wikipedia.org/",
    "claude": "https://claude.ai/",
    "chatgpt": "https://chatgpt.com/",
    "outlook": "https://outlook.live.com/",
    "linkedin": "https://www.linkedin.com/",
    "reddit": "https://www.reddit.com/",
    "netflix": "https://www.netflix.com/",
    "spotify web": "https://open.spotify.com/",
}
# Apps whose names mean "a way to run any command": the model may never open these by itself.
_SHELL_NAME_PATTERN = re.compile(
    r"powershell|command prompt|\bcmd\b|terminal|registry|regedit|task scheduler|services|computer management|"
    r"group policy|windows security|\brun\b|wsl|bash|git bash",
    re.IGNORECASE,
)
# Classic Windows apps that have no Start Menu shortcut file (they are system or Store apps). A closed list of
# program names with no arguments, used only when no shortcut matched.
BUILTIN_APPS = {
    "notepad": ("Notepad", "notepad.exe"),
    "calculator": ("Calculator", "calc.exe"),
    "paint": ("Paint", "mspaint.exe"),
    "file explorer": ("File Explorer", "explorer.exe"),
    "task manager": ("Task Manager", "taskmgr.exe"),
    "snipping tool": ("Snipping Tool", "snippingtool.exe"),
    "settings": ("Settings", "ms-settings:"),
}
MAX_SEARCH_CHARS = 200
START_MENU_CACHE_SECONDS = 60.0


@dataclass(frozen=True)
class Result:
    ok: bool
    message: str


def _normalise(name: str) -> str:
    lowered = re.sub(r"[^a-z0-9 ]+", " ", name.lower())
    words = [word for word in lowered.split() if word != "the"]
    return " ".join(words)


def default_start_menu_dirs() -> list[Path]:
    folders = []
    for variable in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(variable)
        if base:
            folders.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return folders


class Executor:
    def __init__(
        self,
        *,
        start_menu_dirs: Sequence[Path] | None = None,
        launch: Callable[[str], object] | None = None,
        open_url: Callable[[str], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._dirs = list(start_menu_dirs) if start_menu_dirs is not None else default_start_menu_dirs()
        self._launch = launch or getattr(os, "startfile", None)
        self._open_url = open_url or webbrowser.open
        self._clock = clock
        self._apps: dict[str, tuple[str, Path]] | None = None
        self._apps_at = 0.0

    def _start_menu_apps(self) -> dict[str, tuple[str, Path]]:
        """normalised name -> (shown name, shortcut). Cached for a minute: scanning the folders touches the disk."""
        now = self._clock()
        if self._apps is not None and now - self._apps_at < START_MENU_CACHE_SECONDS:
            return self._apps
        apps: dict[str, tuple[str, Path]] = {}
        for folder in self._dirs:
            try:
                for shortcut in sorted(folder.rglob("*.lnk")):
                    apps.setdefault(_normalise(shortcut.stem), (shortcut.stem, shortcut))
                    if _normalise(shortcut.stem).startswith("windows "):  # "powershell" for "Windows PowerShell"
                        apps.setdefault(_normalise(shortcut.stem)[len("windows ") :], (shortcut.stem, shortcut))
            except OSError:
                continue
        self._apps, self._apps_at = apps, now
        return apps

    def find_app(self, name: str) -> tuple[Path | None, str, list[str]]:
        """(shortcut, shown name, ambiguous candidates): an exact name wins; otherwise one unique partial match."""
        wanted = _normalise(name)
        apps = self._start_menu_apps()
        if not wanted:
            return None, "", []
        if wanted in apps:
            shown, shortcut = apps[wanted]
            return shortcut, shown, []
        partial = [entry for key, entry in apps.items() if key.startswith(wanted) or f" {wanted}" in f" {key}"]
        if len(partial) == 1:
            return partial[0][1], partial[0][0], []
        return None, "", sorted({shown for shown, _ in partial})[:4]

    def open_app(self, name: str, *, from_model: bool = False) -> Result:
        shortcut, shown, ambiguous = self.find_app(name)
        if shortcut is None and not ambiguous and _normalise(name) in BUILTIN_APPS:
            shown, program = BUILTIN_APPS[_normalise(name)]
            return self._launch_target(program, shown)
        if shortcut is None and ambiguous:
            return Result(False, "more than one app matches: " + ", ".join(ambiguous) + ".")
        if shortcut is None:
            return Result(False, f"i can't find an app called {name[:40]}.")
        if from_model and _SHELL_NAME_PATTERN.search(shown):
            return Result(
                False, f'i won\'t open {shown} on my own: say "open {shown.lower()}" yourself if you want it.'
            )
        return self._launch_target(str(shortcut), shown)

    def _launch_target(self, target: str, shown: str) -> Result:
        if self._launch is None:
            return Result(False, "this computer can't open apps from here.")
        try:
            self._launch(target)
        except Exception as launch_error:
            return Result(False, f"couldn't open {shown}: {str(launch_error)[:80]}")
        return Result(True, f"opened {shown}.")

    def open_site(self, name: str) -> Result | None:
        """A well-known site by name, or None when the name isn't one of them."""
        url = KNOWN_SITES.get(_normalise(name))
        if url is None:
            return None
        return self._open(url, name.strip().title() if name.islower() else name.strip())

    def web_search(self, query: str) -> Result:
        text = " ".join((query or "").split())
        if not text or len(text) > MAX_SEARCH_CHARS or any(ord(character) < 32 for character in query or ""):
            return Result(False, "that isn't something i can search for.")
        return self._open("https://www.google.com/search?q=" + quote_plus(text), f"a search for {text}")

    def _open(self, url: str, shown: str) -> Result:
        try:
            opened = self._open_url(url)
        except Exception as open_error:
            return Result(False, f"couldn't open {shown}: {str(open_error)[:80]}")
        return Result(True, f"opened {shown}.") if opened else Result(False, f"couldn't open {shown}.")
