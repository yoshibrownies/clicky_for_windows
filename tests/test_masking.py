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
