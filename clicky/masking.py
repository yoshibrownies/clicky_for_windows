"""Hide secret-looking values before text leaves the machine. Pure Python, no Qt.

Three rules, in order: values of keys/variables/flags whose name has a secret-ish whole word (a flag also as
`"--password", "value"` in an argument list; a key chord like "ctrl+shift+p" under "key" stays visible), well-known
token shapes anywhere, and long unbroken mixed letter+digit runs (never touching paths, URLs or dotted names).
"""

import re

_HIDDEN_PREFIX = "‹hidden:"

SECRET_WORDS = frozenset(
    {
        "key",
        "apikey",
        "token",
        "secret",
        "password",
        "passwd",
        "pwd",
        "auth",
        "authorization",
        "credential",
        "credentials",
        "cookie",
        "session",
        "private",
        "bearer",
    }
)

# A complete quoted string; backslash escapes are allowed inside.
_QUOTED = r"""\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'"""
# name (optionally quoted) separator value. The name starts at a word boundary and is bounded, so a long unbroken
# run is tried once instead of at every position. Horizontal whitespace only: a match never spans lines.
# Value: a complete quoted string, a quote cut off by the end of the line (hidden to the end of the line), or an
# unquoted value running to the end of the line.
_KEY_VALUE = re.compile(
    r"""(?<![\w.\-])(?P<name>["']?[A-Za-z_\-][\w.\-]{0,79}["']?)[ \t]*(?P<sep>[:=])[ \t]*"""
    r"""(?P<value>""" + _QUOTED + r"""|["'][^\n]*|[^\s](?:[^\n]*[^\s])?)"""
)
# Value of a JSON-style `"name": value` when it is not quoted: one token.
_JSON_TOKEN = re.compile(r"""(?:(?:Bearer|Basic|Token)[ \t]+)?[^\s,;{}\[\]"']+""", re.IGNORECASE)
_COMMAND_LINE_FLAG = re.compile(
    r"(?P<flag>(?<![\w-])--?[A-Za-z][\w.\-]{0,79})[ \t]+(?P<value>" + _QUOTED + r"|[^\s\-][^\s]*)"
)
# The same in a JSON/TOML argument list: `"--password", "value"` (a quoted flag, a comma, the quoted value).
_ARRAY_FLAG = re.compile(
    r"""(?P<flag>(?<![\w-])(?P<quote>["'])--?[A-Za-z][\w.\-]{0,79}(?P=quote))(?P<sep>[ \t]*,\s*(?:\d+\|\s*)?)"""
    r"""(?P<value>""" + _QUOTED + r")"
)
# A keyboard shortcut, as keybinding files write it under "key": "ctrl+shift+p", "f5", "ctrl+k ctrl+c". A bare word
# only counts when it is a key's own name, so a letters-only secret under "key" is still hidden.
_KEY_MODIFIER = r"(?:ctrl|control|shift|alt|option|opt|cmd|command|win|meta|super)"
_KEY_NAME = (
    r"(?:escape|esc|enter|return|tab|space|backspace|delete|del|insert|ins|home|end|pageup|pagedown|pgup|pgdn"
    r"|up|down|left|right|capslock|numlock|scrolllock|pause|pausebreak|break|printscreen|prtsc|contextmenu|menu"
    r"|plus|minus|f[0-9]{1,2}|numpad_?[a-z0-9]+|oem_[a-z0-9]+|\[[A-Za-z0-9]+\]|[^\s\"'])"
)
_KEY_PRESS = rf"(?:{_KEY_MODIFIER}\+)*{_KEY_NAME}"
_KEY_CHORD = re.compile(rf"{_KEY_PRESS}(?: {_KEY_PRESS}){{0,3}}", re.IGNORECASE)
_URL_CREDENTIALS = re.compile(
    r"(?P<head>(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]{0,20}://[^\s:/@]{1,200}:)(?P<password>[^\s/@]{1,200})(?=@)"
)
_ENV_LINE = re.compile(
    r"^(?P<head>[ \t]*(?:#[ \t]*)?(?:export[ \t]+)?[A-Za-z_][\w.]*[ \t]*=[ \t]*)(?P<value>.*)$", re.MULTILINE
)
_PEM_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL)

_NOT_AFTER_NAME_CHAR = r"(?<![A-Za-z0-9])"
_TOKEN_SHAPES = re.compile(
    "|".join(
        (
            _NOT_AFTER_NAME_CHAR + r"sk-[A-Za-z0-9_\-]{16,}",
            _NOT_AFTER_NAME_CHAR + r"gh[pousr]_[A-Za-z0-9]{16,}",
            _NOT_AFTER_NAME_CHAR + r"github_pat_[A-Za-z0-9_]{16,}",
            _NOT_AFTER_NAME_CHAR + r"xox[abp]-[A-Za-z0-9\-]{10,}",
            _NOT_AFTER_NAME_CHAR + r"AKIA[A-Za-z0-9]{16,}",
            _NOT_AFTER_NAME_CHAR + r"AIza[A-Za-z0-9_\-]{20,}",
            _NOT_AFTER_NAME_CHAR + r"glpat-[A-Za-z0-9_\-]{16,}",
            _NOT_AFTER_NAME_CHAR + r"hf_[A-Za-z0-9]{16,}",
            _NOT_AFTER_NAME_CHAR + r"eyJ[\w\-]{1,2048}+\.[\w\-]{1,2048}+\.[\w\-]{1,2048}+",
        )
    )
)
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9_+=\-/\\.:])[A-Za-z0-9_+=\-]{32,}(?![A-Za-z0-9_+=\-/\\.:])")


def hidden_marker(length: int) -> str:
    return f"{_HIDDEN_PREFIX} {length} chars›"


def _name_words(name: str) -> set[str]:
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", spaced)
    return {word.lower() for word in re.split(r"[_\-.\s\"']+", spaced) if word}


def _is_secret_name(name: str) -> bool:
    return not _name_words(name).isdisjoint(SECRET_WORDS)


def _hide_value(value: str) -> str:
    """Replace a value (keeping its quotes) with the hidden marker."""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        return value[0] + hidden_marker(len(inner)) + value[-1]
    if value[:1] in ('"', "'"):  # quote cut off by the end of the line or of the file
        return value[0] + hidden_marker(len(value) - 1)
    return hidden_marker(len(value))


def _already_hidden(value: str) -> bool:
    return _HIDDEN_PREFIX in value


def _is_key_chord(name: str, value: str) -> bool:
    """A shortcut under a key named exactly "key" (keybindings.json): shown, so the model can read keybindings."""
    unquoted = value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value
    return name.strip("\"'").lower() == "key" and _KEY_CHORD.fullmatch(unquoted) is not None


def mask_secrets(text: str, *, env_file: bool = False) -> tuple[str, int]:
    """Returns (masked text, number of values hidden)."""
    count = 0

    def hide_pem(match: re.Match) -> str:
        nonlocal count
        count += 1
        block = match.group(0)
        return hidden_marker(len(block)) + "\n" * block.count("\n")

    text = _PEM_BLOCK.sub(hide_pem, text)

    if env_file:

        def hide_env(match: re.Match) -> str:
            nonlocal count
            value = match.group("value").rstrip()
            if not value or _already_hidden(value):
                return match.group(0)
            count += 1
            return match.group("head") + _hide_value(value)

        text = _ENV_LINE.sub(hide_env, text)

    # `name: value` / `name = value`. Scanned by hand so that a non-secret match does not swallow the rest of
    # its line: scanning resumes right after the separator.
    pieces: list[str] = []
    position = 0
    scan_from = 0
    while True:
        match = _KEY_VALUE.search(text, scan_from)
        if match is None:
            break
        value = match.group("value")
        name = match.group("name")
        if name[0] in "\"'" and value[0] not in "\"'":
            token = _JSON_TOKEN.match(value)
            value = token.group(0) if token else ""
        if not value or not _is_secret_name(name) or _already_hidden(value) or _is_key_chord(name, value):
            scan_from = match.end("sep")
            continue
        count += 1
        value_start = match.start("value")
        pieces.append(text[position:value_start])
        pieces.append(_hide_value(value))
        position = scan_from = value_start + len(value)
    pieces.append(text[position:])
    text = "".join(pieces)

    def hide_flag(match: re.Match) -> str:
        nonlocal count
        value = match.group("value")
        if not _is_secret_name(match.group("flag")) or _already_hidden(value):
            return match.group(0)
        count += 1
        return match.group("flag") + " " + _hide_value(value)

    text = _COMMAND_LINE_FLAG.sub(hide_flag, text)

    def hide_array_flag(match: re.Match) -> str:
        nonlocal count
        value = match.group("value")
        if not _is_secret_name(match.group("flag")) or _already_hidden(value):
            return match.group(0)
        count += 1
        return match.group("flag") + match.group("sep") + _hide_value(value)

    text = _ARRAY_FLAG.sub(hide_array_flag, text)

    def hide_url_password(match: re.Match) -> str:
        nonlocal count
        if _already_hidden(match.group("password")):
            return match.group(0)
        count += 1
        return match.group("head") + hidden_marker(len(match.group("password")))

    text = _URL_CREDENTIALS.sub(hide_url_password, text)

    def hide_shape(match: re.Match) -> str:
        nonlocal count
        count += 1
        return hidden_marker(len(match.group(0)))

    text = _TOKEN_SHAPES.sub(hide_shape, text)

    def hide_run(match: re.Match) -> str:
        nonlocal count
        run = match.group(0)
        if not (any(c.isalpha() for c in run) and any(c.isdigit() for c in run)):
            return run
        count += 1
        return hidden_marker(len(run))

    text = _LONG_RUN.sub(hide_run, text)
    return text, count
