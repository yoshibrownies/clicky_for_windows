from pathlib import Path

import pytest

from clicky.executor import KNOWN_SITES, Executor


@pytest.fixture
def start_menu(tmp_path):
    root = tmp_path / "Programs"
    (root / "Accessories").mkdir(parents=True)
    for name in (
        "Notepad.lnk",
        "Calculator.lnk",
        "Spotify.lnk",
        "Windows PowerShell.lnk",
        "Command Prompt.lnk",
        "Visual Studio Code.lnk",
        "Visual Studio Installer.lnk",
        "Accessories/Paint.lnk",
        "Uninstall Thing.url",  # not a shortcut we launch
    ):
        (root / name).write_text("", encoding="utf-8")
    return root


class Recorder:
    def __init__(self):
        self.launched: list[str] = []
        self.urls: list[str] = []

    def launch(self, path):
        self.launched.append(Path(path).name)

    def open_url(self, url):
        self.urls.append(url)
        return True


@pytest.fixture
def recorder():
    return Recorder()


def make(start_menu, recorder, **options):
    return Executor(start_menu_dirs=[start_menu], launch=recorder.launch, open_url=recorder.open_url, **options)


def test_opens_a_start_menu_app_by_name_ignoring_case_and_the(start_menu, recorder):
    executor = make(start_menu, recorder)
    result = executor.open_app("the notepad")
    assert (result.ok, result.message) == (True, "opened Notepad.")
    assert executor.open_app("PAINT").ok  # in a sub folder
    assert recorder.launched == ["Notepad.lnk", "Paint.lnk"]


def test_a_unique_partial_name_works_but_an_ambiguous_one_is_not_guessed(start_menu, recorder):
    executor = make(start_menu, recorder)
    assert executor.open_app("spot").ok
    ambiguous = executor.open_app("visual studio")
    assert not ambiguous.ok and "more than one" in ambiguous.message
    assert recorder.launched == ["Spotify.lnk"]


def test_an_unknown_app_is_reported_not_claimed(start_menu, recorder):
    result = make(start_menu, recorder).open_app("photoshopp")
    assert (result.ok, recorder.launched) == (False, [])
    assert "can't find" in result.message


def test_a_launch_error_is_not_reported_as_opened(start_menu, recorder):
    def failing(path):
        raise OSError("blocked")

    executor = Executor(start_menu_dirs=[start_menu], launch=failing, open_url=recorder.open_url)
    result = executor.open_app("notepad")
    assert not result.ok and "opened" not in result.message


@pytest.mark.parametrize("name", ["powershell", "windows powershell", "command prompt"])
def test_the_model_may_not_open_a_shell_but_the_user_may(start_menu, recorder, name):
    executor = make(start_menu, recorder)
    refused = executor.open_app(name, from_model=True)
    assert not refused.ok and "ask you yourself" in refused.message
    assert recorder.launched == []
    assert executor.open_app(name).ok  # a spoken "open powershell" is the user's own words


def test_known_sites_and_searches(start_menu, recorder):
    executor = make(start_menu, recorder)
    assert executor.open_site("YouTube").ok
    assert recorder.urls[-1] == KNOWN_SITES["youtube"]
    assert executor.open_site("not a known site") is None
    search = executor.web_search("how tall is everest?")
    assert search.ok and recorder.urls[-1].startswith("https://www.google.com/search?q=how+tall+is+everest")
    assert not executor.web_search("x" * 500).ok
    assert not executor.web_search("bad\x00text").ok
    assert all(url.startswith("https://") for url in KNOWN_SITES.values())


def test_a_browser_that_will_not_open_is_not_reported_as_opened(start_menu):
    executor = Executor(start_menu_dirs=[start_menu], launch=lambda p: None, open_url=lambda url: False)
    assert not executor.open_site("youtube").ok


def test_start_menu_list_is_cached_briefly(start_menu, recorder):
    clock = [0.0]
    executor = make(start_menu, recorder, clock=lambda: clock[0])
    assert executor.open_app("notepad").ok
    (start_menu / "Brand New App.lnk").write_text("", encoding="utf-8")
    assert not executor.open_app("brand new app").ok  # still the cached list
    clock[0] += 120
    assert executor.open_app("brand new app").ok


def test_built_in_windows_apps_open_without_a_start_menu_shortcut(tmp_path, recorder):
    empty = tmp_path / "empty"
    empty.mkdir()
    executor = Executor(start_menu_dirs=[empty], launch=recorder.launch, open_url=recorder.open_url)
    for name in ("notepad", "the calculator", "Paint", "file explorer", "task manager"):
        assert executor.open_app(name).ok, name
    assert recorder.launched == ["notepad.exe", "calc.exe", "mspaint.exe", "explorer.exe", "taskmgr.exe"]
    assert executor.open_app("notepad").message == "opened Notepad."


def test_a_start_menu_shortcut_wins_over_the_built_in_name(start_menu, recorder):
    executor = make(start_menu, recorder)
    executor.open_app("notepad")
    assert recorder.launched == ["Notepad.lnk"]


def test_a_leading_windows_in_a_shortcut_name_is_optional(tmp_path, recorder):
    root = tmp_path / "p"
    root.mkdir()
    for name in ("Windows PowerShell.lnk", "Windows PowerShell (x86).lnk", "Windows PowerShell ISE.lnk"):
        (root / name).write_text("", encoding="utf-8")
    executor = Executor(start_menu_dirs=[root], launch=recorder.launch, open_url=recorder.open_url)
    assert executor.open_app("powershell").ok
    assert recorder.launched == ["Windows PowerShell.lnk"]
    assert not executor.open_app("powershell", from_model=True).ok  # still a shell: the model may not
