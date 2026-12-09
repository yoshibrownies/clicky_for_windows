import pytest

from clicky.config import ConfigError, load_settings


def test_reads_values_and_strips_trailing_slash():
    settings = load_settings(
        {
            "CLICKY_WORKER_URL": "https://clicky-proxy.example.workers.dev/",
            "CLICKY_HOTKEY": "right_ctrl",
            "CLICKY_MODEL": "claude-sonnet-5-5",
            "CLICKY_EFFORT": "medium",
        }
    )
    assert settings.worker_base_url == "https://clicky-proxy.example.workers.dev"
    assert settings.hotkey == "right_ctrl"
    assert settings.model == "claude-sonnet-5-5"
    assert settings.effort == "medium"
    assert settings.chat_url == "https://clicky-proxy.example.workers.dev/chat"
    assert settings.tts_url == "https://clicky-proxy.example.workers.dev/tts"
    assert settings.transcribe_token_url == "https://clicky-proxy.example.workers.dev/transcribe-token"


def test_defaults():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787"})
    assert settings.hotkey == "win+alt"
    assert settings.model == "claude-sonnet-5-5"
    assert settings.effort == "medium"


def test_blank_values_fall_back_to_defaults():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_HOTKEY": "  "})
    assert settings.hotkey == "win+alt"


@pytest.mark.parametrize("bad_url", [None, "", "   ", "clicky-proxy.workers.dev", "ftp://x.dev"])
def test_missing_or_invalid_worker_url_raises(bad_url):
    environment = {} if bad_url is None else {"CLICKY_WORKER_URL": bad_url}
    with pytest.raises(ConfigError):
        load_settings(environment)


def test_placeholder_url_is_rejected():
    with pytest.raises(ConfigError, match="placeholder"):
        load_settings({"CLICKY_WORKER_URL": "https://clicky-proxy.your-subdomain.workers.dev"})


def test_invalid_effort_raises():
    with pytest.raises(ConfigError):
        load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_EFFORT": "turbo"})


def test_effort_levels_and_models_for_the_tray():
    from clicky.config import AVAILABLE_MODELS, EFFORT_LEVELS

    assert EFFORT_LEVELS == {"low": "Fast", "medium": "Balanced", "high": "Deep"}
    assert "gpt-6.1-sol" in AVAILABLE_MODELS
    # Claude is hidden while the Worker's Anthropic key is rejected (401); its code path stays for later.
    assert not any(model.startswith("claude") for model in AVAILABLE_MODELS)


def test_voice_defaults_to_kokoro_af_heart():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787"})
    assert settings.voice_engine == "kokoro"
    assert settings.kokoro_voice == "af_heart"


def test_voice_engine_and_kokoro_voice_are_read_case_insensitively():
    settings = load_settings(
        {"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_VOICE": "ElevenLabs", "CLICKY_KOKORO_VOICE": "bf_emma"}
    )
    assert settings.voice_engine == "elevenlabs"
    assert settings.kokoro_voice == "bf_emma"


def test_unknown_voice_engine_is_a_config_error():
    with pytest.raises(ConfigError, match="CLICKY_VOICE"):
        load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_VOICE": "siri"})


def test_backend_defaults_to_subscription_with_a_claude_model():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787"})
    assert settings.backend == "subscription"
    assert settings.model == "claude-sonnet-5-5"


def test_backend_api_can_still_be_chosen_and_keeps_the_gpt_default():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_BACKEND": "api"})
    assert settings.backend == "api"
    assert settings.model == "gpt-6.1-terra"


def test_backend_subscription_read_case_insensitive():
    settings = load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_BACKEND": "Subscription"})
    assert settings.backend == "subscription"


def test_bad_backend_raises_config_error():
    with pytest.raises(ConfigError, match="CLICKY_BACKEND"):
        load_settings({"CLICKY_WORKER_URL": "http://localhost:8787", "CLICKY_BACKEND": "free"})


def test_models_for_backend():
    from clicky.config import AVAILABLE_MODELS, SUBSCRIPTION_MODELS, models_for_backend

    assert models_for_backend("api") == AVAILABLE_MODELS
    assert models_for_backend("subscription") == SUBSCRIPTION_MODELS
    assert list(SUBSCRIPTION_MODELS) == ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]


def test_edit_folders_are_off_by_default_and_read_from_a_semicolon_list():
    base = {"CLICKY_WORKER_URL": "https://example.workers.dev"}
    assert load_settings(base).edit_folders == ()
    listed = load_settings({**base, "CLICKY_EDIT_FOLDERS": "C:\notes; D:\\work ;;"})
    assert listed.edit_folders == ("C:\notes", r"D:\work")
