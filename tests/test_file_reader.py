import json

from clicky.file_reader import decode_text, read_for_model


def test_valid_json_report_has_numbered_masked_lines(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{\n  "name": "x",\n  "token": "abc"\n}')
    report = read_for_model(str(path))
    assert report.found and "   2| " in report.text and '"abc"' not in report.text
    assert "JSON is valid" in report.text and "1 value hidden" in report.summary


def test_json_error_gives_line_and_column(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{\n  "a": 1,\n}')
    text = read_for_model(str(path)).text
    # Python's own position: the stray comma at the end of line 2.
    assert "JSON error at line 2, column 9" in text and "trailing comma" in text.lower()


def test_comments_are_called_out(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{\n  // note\n  "a": 1\n}')
    assert "comments" in read_for_model(str(path)).text


def test_toml_error(tmp_path):
    path = tmp_path / "p.toml"
    path.write_text("[a]\nb = \n")
    assert "TOML error at line 2" in read_for_model(str(path)).text


def test_windows_encodings(tmp_path):
    utf16 = tmp_path / "u16.json"
    utf16.write_bytes('{"a": 1}'.encode("utf-16"))
    bom = tmp_path / "bom.json"
    bom.write_bytes('{"a": 1}'.encode("utf-8-sig"))
    assert "JSON is valid" in read_for_model(str(utf16)).text and "UTF-16" in read_for_model(str(utf16)).text
    assert "byte-order mark" in read_for_model(str(bom)).text
    assert decode_text("café".encode("cp1252")) == ("café", "cp1252")


def test_paths_and_programs_are_checked(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"command": "surely-not-a-real-program-xyz", "args": ["C:\\\\definitely\\\\missing\\\\x.js"]}')
    text = read_for_model(str(path)).text
    assert "surely-not-a-real-program-xyz" in text and "not on PATH" in text
    assert "C:\\definitely\\missing\\x.js" in text and "not found" in text


def test_refused_and_binary_files(tmp_path):
    key = tmp_path / "id_ed25519"
    key.write_text("PRIVATE KEY MATERIAL")
    report = read_for_model(str(key))
    assert "MATERIAL" not in report.text and "won't read" in report.text
    blob = tmp_path / "x.bin"
    blob.write_bytes(b"\x00\x01" * 100)
    assert "binary" in read_for_model(str(blob)).text


def test_big_log_sends_its_tail(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("".join(f"line {i}\n" for i in range(20000)))
    text = read_for_model(str(log)).text
    assert "line 19999" in text and "line 5\n" not in text


def test_missing_file_lists_the_nearest_folder(tmp_path, monkeypatch):
    (tmp_path / "real app").mkdir()
    (tmp_path / "real app" / "config.json").write_text("{}")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    report = read_for_model("%APPDATA%\\my app\\config.json")
    assert not report.found and "not found" in report.text and "real app" in report.text


def test_folder_gets_a_project_map(tmp_path):
    (tmp_path / "a.py").write_text("")
    report = read_for_model(str(tmp_path))
    assert report.found and report.summary.startswith("project map:") and "project map" in report.text


def test_big_text_file_sends_first_lines(tmp_path):
    big = tmp_path / "data.csv"
    big.write_text("".join(f"row {i}\n" for i in range(20000)))
    text = read_for_model(str(big)).text
    assert "row 299" in text and "row 300" not in text


def test_unc_targets_are_refused_without_touching_them(monkeypatch):
    monkeypatch.setenv("ONEDRIVE", "\\\\evil-server\\share")  # a common folder variable that points at a share
    for target in ("\\\\evil-server\\share\\a.json", "//evil-server/share/a.json", "%ONEDRIVE%\\a.json"):
        report = read_for_model(target)
        assert "aren't read" in report.text and report.found and "Content:" not in report.text, target


def test_unc_values_inside_a_file_are_not_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEDRIVE", "\\\\evil-server\\share")
    path = tmp_path / "c.json"
    # JSON-escaped: the parsed values are \\evil-server\share\x, //evil-server/share/x and %ONEDRIVE%\x
    path.write_text('{"a": "\\\\\\\\evil-server\\\\share\\\\x", "b": "//evil-server/share/x", "c": "%ONEDRIVE%\\\\x"}')
    text = read_for_model(str(path)).text
    assert text.count("network path, not checked") == 3 and "not found" not in text


def test_big_utf8_file_cut_mid_character_still_decodes_as_utf8(tmp_path):
    big = tmp_path / "data.csv"
    # 3-byte characters: 64 KiB is not a multiple of 3, so the head read ends mid-character.
    big.write_bytes(("é€" * 40000).encode("utf-8"))
    text = read_for_model(str(big)).text
    assert "UTF-8" in text and "cp1252" not in text and "€" in text and "â‚¬" not in text


def test_nt_namespace_and_relative_paths_are_refused_without_touching_them(monkeypatch):
    import builtins
    import os
    import pathlib

    touches = []

    def touched(*args, **kwargs):
        touches.append(args)
        raise OSError(f"filesystem touched: {args!r}")

    with monkeypatch.context() as patch:  # scoped, so pytest can still report a failure
        for name in ("exists", "is_dir", "is_file", "stat", "lstat", "open", "iterdir"):
            patch.setattr(pathlib.Path, name, touched)
        patch.setattr(builtins, "open", touched)
        patch.setattr(os, "listdir", touched)
        patch.setattr(os, "stat", touched)
        network = read_for_model(r"\??\UNC\host.example\share\x.json")
        device = read_for_model(r"\\?\UNC\host\share\x.json")
        relative = read_for_model(r"settings\x.json")
    assert touches == []
    assert "aren't read" in network.text and "Content:" not in network.text
    assert "aren't read" in device.text
    assert "full path" in relative.text and "Content:" not in relative.text


def test_nt_namespace_values_inside_a_file_are_not_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC", r"\??\UNC\evil-server\share")
    path = tmp_path / "c.json"
    path.write_text('{"a": "%PUBLIC%\\\\x"}')
    text = read_for_model(str(path)).text
    assert "network path, not checked" in text and "exists" not in text


def _stand_in_value() -> str:
    """A made-up variable value (built at runtime) that must never reach the model."""
    return "Zq" + "7x" * 8


def test_unlisted_variables_never_reach_the_report(tmp_path, monkeypatch):
    secret = _stand_in_value()
    monkeypatch.setenv("CLICKY_STAND_IN", secret)
    inside = tmp_path / "c.json"
    inside.write_text('{"a": "C:\\\\%CLICKY_STAND_IN%\\\\x"}')
    for target in (
        r"C:\%CLICKY_STAND_IN%\settings.json",
        r"%CLICKY_STAND_IN%\settings.json",
        r"C:\$CLICKY_STAND_IN\settings.json",
        str(inside),
    ):
        report = read_for_model(target)
        assert secret not in report.text and secret not in report.summary, target
    assert "full path" in read_for_model(r"C:\%CLICKY_STAND_IN%\settings.json").text


def test_common_folder_variables_still_expand(tmp_path, monkeypatch):
    roaming = tmp_path / "Roaming Data"
    (roaming / "my app").mkdir(parents=True)
    (roaming / "my app" / "config.json").write_text('{"a": 1}')
    monkeypatch.setenv("APPDATA", str(roaming))
    for target in (r"%APPDATA%\my app\config.json", "%appdata%/my app/config.json"):
        report = read_for_model(target)
        assert "JSON is valid" in report.text and str(roaming) in report.text, target


def test_every_report_line_is_masked(tmp_path):
    token_name = "ghp" + "_" + "x1" * 18
    folder = tmp_path / token_name
    folder.mkdir()
    (folder / "a.py").write_text("")
    (folder / "c.json").write_text("{}")
    for target in (folder, folder / "c.json", folder / "missing.json", folder / "id_rsa"):
        report = read_for_model(str(target))
        assert token_name not in report.text and token_name not in report.summary, target


def test_refusals_survive_windows_path_forms(tmp_path):
    key = tmp_path / "dummy.ppk"
    key.write_text("KEY MATERIAL")
    (tmp_path / "sub").mkdir()
    for target in (
        str(key) + ".",
        str(key) + " ",
        str(key) + ". .",
        str(key) + "::$DATA",
        str(tmp_path / "sub" / ".." / "dummy.ppk"),
        str(tmp_path / "nowhere" / ".." / "dummy.ppk."),
    ):
        report = read_for_model(target)
        assert "MATERIAL" not in report.text and "Content:" not in report.text, target
        assert report.summary.startswith("refused"), target

    store = tmp_path / "Microsoft" / "Credentials"
    store.mkdir(parents=True)
    (store / "blob.txt").write_text("CRED MATERIAL")
    for target in (
        str(tmp_path / "Microsoft" / "other" / ".." / "Credentials" / "blob.txt"),
        str(tmp_path / "Microsoft." / "Credentials " / "blob.txt"),
    ):
        report = read_for_model(target)
        assert "MATERIAL" not in report.text and "credential store" in report.text, target


def test_netrc_and_pgpass_are_refused(tmp_path):
    for name in (".netrc", "_netrc", ".pgpass", ".NETRC"):
        path = tmp_path / name
        path.write_text("machine x login y password z-MATERIAL")
        report = read_for_model(str(path))
        assert "MATERIAL" not in report.text and "won't read" in report.text, name


def test_jsonc_with_comments_is_reported_valid(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{\n  // editor font\n  "editor.fontSize": 14,\n  /* theme */ "workbench.colorTheme": "Dark"\n}')
    report = read_for_model(str(path))
    assert "valid JSON with comments (JSONC)" in report.text and "JSON error" not in report.text
    assert "not valid strict JSON" in report.text
    assert "valid (with comments)" in report.summary and "invalid" not in report.summary


def test_short_8_3_names_are_refused_on_the_text_alone(tmp_path):
    marker = "SHORTNAME" + "-MATERIAL"
    for parts in (
        ("MICROS~1", "CREDEN~1", "blob.txt"),
        ("NETRC~1",),
        ("GIT-CR~1",),
        ("ID_ED2~1",),
        ("VAULT~1.KDB",),
    ):
        target = tmp_path.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(marker)
        report = read_for_model(str(target))
        assert marker not in report.text and "Content:" not in report.text, parts
        assert report.summary.startswith("refused") and "short (8.3)" in report.text, parts


def test_a_tilde_name_without_a_digit_is_still_read(tmp_path):
    path = tmp_path / "notes~old.txt"
    path.write_text("plain notes")
    report = read_for_model(str(path))
    assert "plain notes" in report.text and not report.summary.startswith("refused")


def test_pgpass_conf_is_refused(tmp_path):
    path = tmp_path / "PGPASS.CONF"
    path.write_text("localhost:5432:db:user:pg-MATERIAL")
    report = read_for_model(str(path))
    assert "MATERIAL" not in report.text and "won't read" in report.text


def test_pretty_printed_args_arrays_hide_short_flag_values(tmp_path):
    token_value = "t" + "k" + "9"
    password_value = "p" + "w" + "7"
    path = tmp_path / "launch.json"
    path.write_text(
        json.dumps(
            {"configurations": [{"args": ["--port", "8080", "--token", token_value, "--password", password_value]}]},
            indent=2,
        )
    )
    report = read_for_model(str(path))
    assert token_value not in report.text and password_value not in report.text
    assert '"8080"' in report.text


def test_value_checks_skip_short_names_without_touching_them(monkeypatch):
    import pathlib

    from clicky.file_reader import _check_values

    def touched(*args, **kwargs):
        raise AssertionError(f"filesystem touched: {args!r}")

    with monkeypatch.context() as patch:  # scoped, so pytest can still report a failure
        for name in ("exists", "is_dir", "is_file", "stat"):
            patch.setattr(pathlib.Path, name, touched)
        try:
            lines = _check_values({"path": "C:\\PROGRA~1\\app\\x.exe"})
        except AssertionError as error:
            lines = [str(error)]
    assert lines == ['path "C:\\PROGRA~1\\app\\x.exe": short name, not checked']
