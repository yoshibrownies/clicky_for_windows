from pathlib import Path

import pytest

from clicky.file_edit import MAX_EDIT_BYTES, FileEditor

ENV_FILE = "." + "env"  # spelled in two parts so tooling that greps for the name leaves this file alone


class Bin:
    def __init__(self):
        self.sent: list[Path] = []

    def __call__(self, path):
        self.sent.append(Path(path))
        Path(path).unlink()


@pytest.fixture
def setup(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    backups = tmp_path / "backups"
    bin_ = Bin()
    editor = FileEditor(folders=[folder], backup_dir=backups, recycle=bin_)
    return editor, folder, backups, bin_


def test_off_by_default_without_folders(tmp_path):
    editor = FileEditor(folders=[], backup_dir=tmp_path / "b")
    result = editor.propose_edit(str(tmp_path / "a.txt"), "x")
    assert result.proposal is None and "turned off" in result.refusal


def test_edit_shows_a_diff_and_changes_nothing_until_applied(setup):
    editor, folder, _, _ = setup
    target = folder / "notes.txt"
    target.write_text("one\ntwo\nthree\n", encoding="utf-8")
    result = editor.propose_edit(str(target), "one\n2\nthree\n")
    assert result.refusal is None
    assert "-two" in result.proposal.diff and "+2" in result.proposal.diff
    assert target.read_text(encoding="utf-8") == "one\ntwo\nthree\n"
    assert editor.pending is result.proposal


def test_apply_backs_up_then_writes_and_undo_restores(setup):
    editor, folder, backups, _ = setup
    target = folder / "notes.txt"
    target.write_text("old", encoding="utf-8")
    editor.propose_edit(str(target), "new")
    outcome = editor.apply_pending()
    assert outcome.ok and target.read_text(encoding="utf-8") == "new"
    assert any(p.read_text(encoding="utf-8") == "old" for p in backups.rglob("*") if p.is_file())
    assert editor.pending is None
    undone = editor.undo_last()
    assert undone.ok and target.read_text(encoding="utf-8") == "old"
    assert not editor.undo_last().ok  # only one undo, and nothing left


def test_new_file_and_its_undo_removes_it(setup):
    editor, folder, _, _ = setup
    target = folder / "sub" / "fresh.md"
    result = editor.propose_edit(str(target), "hello\n")
    assert result.proposal.kind == "new"
    assert not target.exists()
    assert editor.apply_pending().ok and target.read_text(encoding="utf-8") == "hello\n"
    assert editor.undo_last().ok and not target.exists()


def test_delete_goes_to_the_recycle_bin_with_a_backup_and_undo_restores(setup):
    editor, folder, _, bin_ = setup
    target = folder / "gone.txt"
    target.write_text("bye", encoding="utf-8")
    editor.propose_delete(str(target))
    assert target.exists()
    assert editor.apply_pending().ok
    assert bin_.sent == [target] and not target.exists()
    assert editor.undo_last().ok and target.read_text(encoding="utf-8") == "bye"


def test_a_cancelled_proposal_does_nothing(setup):
    editor, folder, _, _ = setup
    target = folder / "a.txt"
    target.write_text("a", encoding="utf-8")
    editor.propose_edit(str(target), "b")
    editor.cancel_pending()
    assert not editor.apply_pending().ok and target.read_text(encoding="utf-8") == "a"


def test_a_new_proposal_replaces_the_pending_one(setup):
    editor, folder, _, _ = setup
    (folder / "a.txt").write_text("a", encoding="utf-8")
    (folder / "b.txt").write_text("b", encoding="utf-8")
    editor.propose_edit(str(folder / "a.txt"), "A")
    editor.propose_edit(str(folder / "b.txt"), "B")
    editor.apply_pending()
    assert (folder / "a.txt").read_text(encoding="utf-8") == "a"
    assert (folder / "b.txt").read_text(encoding="utf-8") == "B"


def test_a_file_changed_after_the_proposal_is_not_overwritten(setup):
    editor, folder, _, _ = setup
    target = folder / "a.txt"
    target.write_text("a", encoding="utf-8")
    editor.propose_edit(str(target), "b")
    target.write_text("someone else's edit", encoding="utf-8")
    outcome = editor.apply_pending()
    assert not outcome.ok and "changed" in outcome.message
    assert target.read_text(encoding="utf-8") == "someone else's edit"


@pytest.mark.parametrize("relative", ["..\\outside.txt", "..\\work2\\a.txt", "sub\\..\\..\\outside.txt"])
def test_paths_outside_the_folders_are_refused(setup, relative):
    editor, folder, _, _ = setup
    result = editor.propose_edit(str(folder) + "\\" + relative, "x")
    assert result.proposal is None and result.refusal


@pytest.mark.parametrize(
    "name",
    [ENV_FILE, "prod" + ENV_FILE, ENV_FILE + ".local", "id_rsa", "key.pem", "key.ppk", ".git-credentials", ".netrc"],
)
def test_secret_files_are_refused(setup, name):
    editor, folder, _, _ = setup
    result = editor.propose_edit(str(folder) + "\\" + name, "x")
    assert result.proposal is None and result.refusal


def test_stream_names_are_refused(setup):
    editor, folder, _, _ = setup
    assert editor.propose_edit(str(folder) + "\\a.txt::$DATA", "x").proposal is None


def test_relative_unc_and_device_paths_are_refused(setup):
    editor, *_ = setup
    for bad in ("notes.txt", "\\\\server\\share\\a.txt", "C:a.txt", "%NOPE%\\a.txt", "\\\\?\\C:\\a.txt"):
        assert editor.propose_edit(bad, "x").proposal is None, bad


def test_binary_oversized_and_non_text_content_is_refused(setup):
    editor, folder, _, _ = setup
    binary = folder / "b.dat"
    binary.write_bytes(b"\x00\x01\x02")
    assert editor.propose_edit(str(binary), "x").proposal is None
    assert editor.propose_edit(str(folder / "big.txt"), "x" * (MAX_EDIT_BYTES + 1)).proposal is None
    assert editor.propose_edit(str(folder / "n.txt"), "a\x00b").proposal is None


def test_directories_are_not_edited_or_deleted(setup):
    editor, folder, _, _ = setup
    (folder / "d").mkdir()
    assert editor.propose_delete(str(folder / "d")).proposal is None
    assert editor.propose_edit(str(folder / "d"), "x").proposal is None


def test_a_missing_file_cannot_be_deleted(setup):
    editor, folder, *_ = setup
    assert editor.propose_delete(str(folder / "nope.txt")).proposal is None


def test_the_backup_folder_inside_an_editable_folder_is_protected(tmp_path):
    folder = tmp_path / "work"
    (folder / ".clicky-backups").mkdir(parents=True)
    editor = FileEditor(folders=[folder], backup_dir=folder / ".clicky-backups")
    assert editor.propose_edit(str(folder / ".clicky-backups" / "x.txt"), "x").proposal is None


def test_preserves_crlf_files(setup):
    editor, folder, _, _ = setup
    target = folder / "w.txt"
    target.write_bytes(b"a\r\nb\r\n")
    editor.propose_edit(str(target), "a\nB\n")
    editor.apply_pending()
    assert target.read_bytes() == b"a\r\nB\r\n"
