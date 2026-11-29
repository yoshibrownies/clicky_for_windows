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
    monkeypatch.setenv("SHARE_ROOT", "\\\\evil-server\\share")
    for target in ("\\\\evil-server\\share\\a.json", "//evil-server/share/a.json", "%SHARE_ROOT%\\a.json"):
        report = read_for_model(target)
        assert "aren't read" in report.text and report.found and "Content:" not in report.text, target


def test_unc_values_inside_a_file_are_not_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("SHARE_ROOT", "\\\\evil-server\\share")
    path = tmp_path / "c.json"
    # JSON-escaped: the parsed values are \\evil-server\share\x, //evil-server/share/x and %SHARE_ROOT%\x
    path.write_text(
        '{"a": "\\\\\\\\evil-server\\\\share\\\\x", "b": "//evil-server/share/x", "c": "%SHARE_ROOT%\\\\x"}'
    )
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
    monkeypatch.setenv("NT_ROOT", r"\??\UNC\evil-server\share")
    path = tmp_path / "c.json"
    path.write_text('{"a": "%NT_ROOT%\\\\x"}')
    text = read_for_model(str(path)).text
    assert "network path, not checked" in text and "exists" not in text
