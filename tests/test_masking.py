from clicky.masking import hidden_marker, mask_secrets

TOKEN_PREFIXES = ("sk-ant-", "sk-", "ghp_", "gho_", "github_pat_", "xoxb-", "AKIA", "AIza", "glpat-", "hf_")


def test_masks_named_values():
    text = '{"api_key": "abc123", "author": "Ada", "keybindings": "x", "clientSecret": "s3"}'
    masked, count = mask_secrets(text)
    assert "abc123" not in masked and '"s3"' not in masked
    assert '"Ada"' in masked and '"keybindings": "x"' in masked
    assert count == 2
    masked, count = mask_secrets("app --token hunter2 --verbose")
    assert "hunter2" not in masked and "--verbose" in masked and count == 1
    masked, count = mask_secrets("GITHUB_TOKEN=x1\nNAME=bob", env_file=True)
    assert "x1" not in masked and "bob" not in masked and count == 2


def test_masks_token_shapes_anywhere():
    for prefix in TOKEN_PREFIXES:
        value = prefix + "x1" * 20
        masked, count = mask_secrets(f"please use {value} for the call")
        assert value not in masked and count == 1, prefix
    jwt = ".".join("eyJ" + "a" * 12 for _ in range(3))
    masked, count = mask_secrets(f"header {jwt} end")
    assert jwt not in masked and count == 1


def test_keeps_paths_urls_and_words():
    path_line = '"command": "C:/Users/name/AppData/Roaming/npm/node_modules/some-package-name/dist/index.js"'
    assert mask_secrets(path_line) == (path_line, 0)
    url = "https://example.com/a/very/long/path/with/many/segments/in/it"
    assert mask_secrets(url) == (url, 0)
    word = "averyveryverylongidentifiernamewithoutdigits"
    assert mask_secrets(word) == (word, 0)
    run = "ab12" * 9
    masked, count = mask_secrets(f"value {run} here")
    assert run not in masked and count == 1
    assert hidden_marker(40) == "‹hidden: 40 chars›"


def test_long_unbroken_inputs_finish_quickly():
    import time

    size = 64 * 1024
    inputs = [
        "a" * size,
        "=" * size,
        "-" * size,
        "a1" * (size // 2),
        '{"k":"v",' * (size // 9),
        "eyJ-" * (size // 4),
        '"a":' * (size // 4),
        "a-" * (size // 2),
    ]
    for text in inputs:
        started = time.perf_counter()
        mask_secrets(text)
        mask_secrets(text, env_file=True)
        assert time.perf_counter() - started < 1.0, text[:12]


def test_commented_out_env_assignments_are_hidden():
    masked, count = mask_secrets("#DB_PASS_OLD=hunter2\n# export API=abc\nNAME=bob", env_file=True)
    assert "hunter2" not in masked and "abc" not in masked and "bob" not in masked
    assert count == 3


def test_multi_word_and_escaped_values_are_fully_hidden():
    masked, _ = mask_secrets("password: my secret phrase\nname: ok")
    assert "secret" not in masked and "phrase" not in masked and "name: ok" in masked
    masked, count = mask_secrets('run --password "my pass" --verbose')
    assert "pass" not in masked.replace("password", "") and "--verbose" in masked and count == 1
    masked, _ = mask_secrets(r'{"password": "ab\"cd", "x": 1}')
    assert "cd" not in masked and '"x": 1' in masked


def test_non_secret_name_does_not_swallow_a_secret_later_on_the_line():
    masked, count = mask_secrets("title: hello token=abc123")
    assert "abc123" not in masked and "title: hello" in masked and count == 1


def test_unterminated_quote_is_hidden_to_the_end_of_the_line():
    masked, count = mask_secrets('{"api_key": "abcdefgh')
    assert "abcdefgh" not in masked and count == 1


def test_url_credentials_password_is_hidden():
    masked, count = mask_secrets("clone https://bob:hunter2@example.com/repo.git now")
    assert "hunter2" not in masked
    assert "https://bob:" in masked and "@example.com/repo.git" in masked and count == 1


def test_secret_flag_in_a_json_array_hides_the_next_item():
    value = "hun" + "ter" + "22"
    for text in (
        '"args": ["--password", "' + value + '"]',
        "args = ['-token', '" + value + "', '--verbose']",
        '["--api-key","' + value + '"]',
    ):
        masked, count = mask_secrets(text)
        assert value not in masked and count == 1, text
    kept = '"args": ["--port", "8080", "--name", "my-server"]'
    assert mask_secrets(kept) == (kept, 0)


def test_key_chords_stay_visible_but_secrets_under_key_do_not():
    for chord in ("ctrl+shift+p", "f5", "ctrl+k ctrl+c", "alt+enter", "escape", "shift+alt+down", "ctrl+`", "cmd+s"):
        text = '{"key": "' + chord + '", "command": "workbench.action.x"}'
        assert mask_secrets(text) == (text, 0), chord
    assert mask_secrets("key = ctrl+alt+t") == ("key = ctrl+alt+t", 0)
    for secret in ("a9" + "Zr" * 6, "hunterpass", "s3cr3t-v4lue"):
        masked, count = mask_secrets('{"key": "' + secret + '"}')
        assert secret not in masked and count == 1, secret
    masked, count = mask_secrets('{"apikey": "ctrl+shift+p"}')
    assert "ctrl+shift+p" not in masked and count == 1
