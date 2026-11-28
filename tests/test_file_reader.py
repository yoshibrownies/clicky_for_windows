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
    assert "JSON error at line 3, column 1" in read_for_model(str(path)).text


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


def test_folder_is_a_stub_for_now(tmp_path):
    report = read_for_model(str(tmp_path))
    assert report.found and report.summary == "folder" and report.text == ""


def test_big_text_file_sends_first_lines(tmp_path):
    big = tmp_path / "data.csv"
    big.write_text("".join(f"row {i}\n" for i in range(20000)))
    text = read_for_model(str(big)).text
    assert "row 299" in text and "row 300" not in text
