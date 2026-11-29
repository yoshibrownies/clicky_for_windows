import contextlib
import os
import pathlib

from clicky.actions import (
    MAX_COPIES,
    Action,
    parse_actions,
    resolve_open_target,
)


def test_copy_block_keeps_text_exactly():
    text = 'say this. <copy label="settings" how="add">{"a": ["b"], "path": "C:\\\\Users\\\\me"}\n  next line</copy>'
    (action,) = parse_actions(text)
    assert action == Action("copy", "settings", '{"a": ["b"], "path": "C:\\\\Users\\\\me"}\n  next line', "add")


def test_unknown_how_becomes_paste_and_caps_apply():
    blocks = "".join(f'<copy label="c{i}" how="shout">x{i}</copy>' for i in range(5))
    assert [a.how for a in parse_actions(blocks)] == ["paste"] * MAX_COPIES


def test_open_and_read_tags_become_actions():
    actions = parse_actions("go [OPEN:display settings|ms-settings:display] and [READ:%APPDATA%\\my app\\config.json]")
    assert actions == (
        Action("open", "display settings", "ms-settings:display"),
        Action("read", "%APPDATA%\\my app\\config.json", "%APPDATA%\\my app\\config.json"),
    )


def test_open_without_label_uses_the_target_and_empty_copy_is_dropped():
    assert parse_actions("[OPEN:https://git-scm.com]") == (
        Action("open", "https://git-scm.com", "https://git-scm.com"),
    )
    assert parse_actions('<copy label="x">\n  </copy>') == ()


def test_copy_text_drops_one_leading_newline_and_trailing_whitespace():
    (action,) = parse_actions('<copy label="x" how="run">\ngit status\n\n</copy>')
    assert action.payload == "git status" and action.how == "run"


def test_half_streamed_copy_block_is_never_spoken():
    from clicky.visuals import visible_text

    assert visible_text('click run. <copy label="x" how="run">git sta') == "click run."
    assert visible_text("click run. <cop") == "click run."


def test_first_block_start_finds_copy_or_scene():
    from clicky.visuals import first_block_start

    assert first_block_start('ab <COPY label="x">y</copy> <scene name="s">{}</scene>') == 3
    assert first_block_start("no blocks") == -1


def test_https_link_shows_its_host():
    target = resolve_open_target("https://git-scm.com/downloads")
    assert target.ok and target.url == "https://git-scm.com/downloads" and target.display == "git-scm.com"


def test_settings_page():
    assert resolve_open_target("ms-settings:display").display == "Windows Settings: display"
    assert not resolve_open_target("ms-settings:../../x").ok


def test_existing_folder_and_text_file_open(tmp_path, monkeypatch):
    (tmp_path / "my app").mkdir()
    (tmp_path / "my app" / "config.json").write_text("{}")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert resolve_open_target("%APPDATA%\\my app").is_local
    assert resolve_open_target("%APPDATA%/my app/config.json").ok


def test_refuses_programs_scripts_links_and_unc(tmp_path):
    for name in ("run.exe", "a.bat", "a.cmd", "a.ps1", "a.vbs", "a.js", "a.py", "a.lnk", "a.url", "a.reg", "a.msi"):
        (tmp_path / name).write_text("x")
        assert not resolve_open_target(str(tmp_path / name)).ok, name
    for bad in (
        "file:///C:/Windows/notepad.exe",
        "javascript:alert(1)",
        "http://example.com",
        "ftp://x",
        "\\\\server\\share",
        str(tmp_path / "missing.txt"),
    ):
        assert not resolve_open_target(bad).ok, bad


def test_localhost_http_and_dotfiles_ok(tmp_path):
    assert resolve_open_target("http://localhost:3000/x").ok
    (tmp_path / ".gitignore").write_text("x")
    assert resolve_open_target(str(tmp_path / ".gitignore")).ok


def test_dotfiles_use_an_explicit_allowlist(tmp_path):
    for name in (".bat", ".exe", ".cmd", ".ps1", ".vbs", ".lnk", ".url", ".reg", ".msi", ".random"):
        (tmp_path / name).write_text("x")
        assert not resolve_open_target(str(tmp_path / name)).ok, name
    for name in (".gitignore", "." + "env", ".GITCONFIG"):
        (tmp_path / name).write_text("x")
        assert resolve_open_target(str(tmp_path / name)).ok, name


def test_https_refuses_backslash_and_userinfo_spoofs():
    assert not resolve_open_target("https://evil.com\\@good.com/").ok
    assert not resolve_open_target("https://good.com@evil.com/").ok
    assert not resolve_open_target("https://user:pw@good.com/").ok


class FilesystemTouched(Exception):
    pass


@contextlib.contextmanager
def _no_filesystem(monkeypatch):
    """Inside the block any filesystem call is recorded: these targets must be refused on their text alone.

    Scoped (not left patched until teardown) so pytest itself can still report a failure.
    """
    touches = []

    def touched(*args, **kwargs):
        touches.append(args)
        raise FilesystemTouched(repr(args))

    with monkeypatch.context() as patch:
        for name in ("exists", "is_dir", "is_file", "stat", "lstat", "resolve"):
            patch.setattr(pathlib.Path, name, touched)
        patch.setattr(os, "stat", touched)
        patch.setattr(os.path, "exists", touched)
        patch.setattr(os.path, "isdir", touched)
        patch.setattr(os.path, "isfile", touched)
        yield touches


UNSAFE_LOCAL_TARGETS = (
    r"\\server\share\x.json",
    "//server/share/x.json",
    r"\??\UNC\host.example\share\x.json",
    r"\??\C:\Windows",
    "/??/UNC/host/share/x",
    r"\\?\C:\x",
    r"\\?\UNC\host\share",
    r"\\.\PhysicalDrive0",
    r"relative\x.json",
    "x.json",
    r"..\x",
    "C:x.json",
    r"\Windows\x",
)


def test_only_drive_absolute_paths_are_safe_local_paths(monkeypatch):
    from clicky.actions import is_safe_local_path, safe_local_path

    monkeypatch.setenv("PUBLIC", r"\??\UNC\host\share")  # common folder variables pointing somewhere unsafe
    monkeypatch.setenv("ONEDRIVE", "somewhere")
    unsafe = (*UNSAFE_LOCAL_TARGETS, r"%PUBLIC%\x", r"%ONEDRIVE%\x", r"C:\%NOT_A_FOLDER_VARIABLE%\x", "", "  ")
    safe = (r"C:\Users\me\x.json", "c:/x/y", r'"D:\a b\c.toml"')
    with _no_filesystem(monkeypatch) as touches:
        unsafe_results = [(target, safe_local_path(target), is_safe_local_path(target)) for target in unsafe]
        safe_results = [(target, is_safe_local_path(target)) for target in safe]
    assert touches == []
    for target, path, flag in unsafe_results:
        assert path is None and not flag, target
    for target, flag in safe_results:
        assert flag, target


def test_unsafe_local_open_targets_are_refused_without_touching_them(monkeypatch):
    with _no_filesystem(monkeypatch) as touches:
        results = [(target, resolve_open_target(target)) for target in UNSAFE_LOCAL_TARGETS]
        nt_unc = resolve_open_target(r"\??\UNC\h\s")
    assert touches == []
    for target, result in results:
        assert not result.ok, target
    assert "network" in nt_unc.reason


def _stand_in_value() -> str:
    """A made-up variable value (built at runtime) that must never reach the model or an open target."""
    return "Zq" + "7x" * 8


def test_only_common_folder_variables_are_expanded(tmp_path, monkeypatch):
    from clicky.actions import expand_user_path, safe_local_path

    secret = _stand_in_value()
    monkeypatch.setenv("CLICKY_STAND_IN", secret)
    for target in (
        r"C:\%CLICKY_STAND_IN%\settings.json",
        r"%CLICKY_STAND_IN%\settings.json",
        r"C:\%clicky_stand_in%\x",
        r"C:\$CLICKY_STAND_IN\x",
        r"C:\${CLICKY_STAND_IN}\x",
    ):
        path = safe_local_path(target)
        assert path is None or secret not in str(path), target
        assert secret not in str(expand_user_path(target)), target
        result = resolve_open_target(target)
        assert secret not in result.url + result.display + result.reason, target
    assert safe_local_path(r"C:\%CLICKY_STAND_IN%\settings.json") is None

    roaming = tmp_path / "Roaming Data"
    (roaming / "my app").mkdir(parents=True)
    (roaming / "my app" / "config.json").write_text("{}")
    monkeypatch.setenv("APPDATA", str(roaming))
    assert safe_local_path(r"%appdata%\my app\config.json") == roaming / "my app" / "config.json"
    assert safe_local_path("%APPDATA%/my app/config.json") == roaming / "my app" / "config.json"
    assert resolve_open_target(r'"%AppData%\my app\config.json"').ok


def test_alternate_data_streams_are_not_local_paths(tmp_path):
    from clicky.actions import safe_local_path

    notes = tmp_path / "notes.txt"
    notes.write_text("x")
    for target in (str(notes) + "::$DATA", str(notes) + ":hidden", str(notes) + ":hidden:$DATA"):
        assert safe_local_path(target) is None, target
        assert not resolve_open_target(target).ok, target


def test_names_windows_turns_into_devices_are_not_local_paths(monkeypatch):
    from clicky.actions import safe_local_path

    # GetFullPathName maps NUL in any folder (also with trailing dots/spaces) to the device path `\\.\nul`.
    targets = (r"C:\x\nul", r"C:\x\nul ", r"C:\x\NUL. .")
    with _no_filesystem(monkeypatch) as touches:
        results = [(target, safe_local_path(target), resolve_open_target(target)) for target in targets]
    assert touches == []
    for target, path, open_target in results:
        assert path is None and not open_target.ok, target


def test_tags_inside_an_unfinished_copy_block_are_not_buttons():
    text = 'run this <copy label="x" how="run">echo [OPEN:https://example.com] [READ:C:\\x\\y.json] and'
    assert parse_actions(text) == ()


def test_copy_like_prose_does_not_end_the_spoken_part():
    from clicky.visuals import first_block_start

    assert first_block_start("see the <copyright> notice") == -1
    text = 'the <copyright> line. <copy label="x">y</copy>'
    assert first_block_start(text) == text.index("<copy label")
    assert first_block_start("a <scenery> b") == -1


def test_open_refuses_short_8_3_name_components(tmp_path):
    folder = tmp_path / "PROGRA~1"
    folder.mkdir()
    (folder / "a.txt").write_text("x")
    (tmp_path / "notes~old.txt").write_text("x")
    assert "short (8.3)" in resolve_open_target(str(folder / "a.txt")).reason
    assert "short (8.3)" in resolve_open_target(str(folder)).reason
    assert resolve_open_target(str(tmp_path / "notes~old.txt")).ok
