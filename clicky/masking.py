"""Hide secret-looking values before text leaves the machine. Pure Python, no Qt.

Three rules, in order: values of keys/variables/flags whose name has a secret-ish whole word, well-known token
shapes anywhere, and long unbroken mixed letter+digit runs (never touching paths, URLs or dotted names).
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

# name (optionally quoted) separator value; horizontal whitespace only so a match never spans lines.
_KEY_VALUE = re.compile(
    r"""(?P<name>["']?[A-Za-z_\-][\w.\-]*["']?)[ \t]*(?P<sep>[:=])[ \t]*"""
    r"""(?P<value>"[^"\n]*"|'[^'\n]*'|(?:(?:Bearer|Basic|Token)[ \t]+)?[^\s,;{}\[\]"']+)""",
    re.IGNORECASE,
)
_COMMAND_LINE_FLAG = re.compile(r"(?P<flag>(?<![\w-])--?[A-Za-z][\w.\-]*)[ \t]+(?P<value>[^\s\-][^\s]*)")
_ENV_LINE = re.compile(
    r"^(?P<head>[ \t]*(?:export[ \t]+)?[A-Za-z_][\w.]*[ \t]*=[ \t]*)(?P<value>.*?)[ \t]*$", re.MULTILINE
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
            _NOT_AFTER_NAME_CHAR + r"eyJ[\w\-]+\.[\w\-]+\.[\w\-]+",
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
    return hidden_marker(len(value))


def _already_hidden(value: str) -> bool:
    return _HIDDEN_PREFIX in value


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
            value = match.group("value")
            if not value or _already_hidden(value) or match.group("head").lstrip().startswith("#"):
                return match.group(0)
            count += 1
            return match.group("head") + _hide_value(value)

        text = _ENV_LINE.sub(hide_env, text)

    def hide_named(match: re.Match) -> str:
        nonlocal count
        value = match.group("value")
        if not _is_secret_name(match.group("name")) or _already_hidden(value):
            return match.group(0)
        count += 1
        return text_before(match) + _hide_value(value)

    def text_before(match: re.Match) -> str:
        return match.string[match.start() : match.start("value")]

    text = _KEY_VALUE.sub(hide_named, text)

    def hide_flag(match: re.Match) -> str:
        nonlocal count
        value = match.group("value")
        if not _is_secret_name(match.group("flag")) or _already_hidden(value):
            return match.group(0)
        count += 1
        return match.group("flag") + " " + hidden_marker(len(value))

    text = _COMMAND_LINE_FLAG.sub(hide_flag, text)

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
