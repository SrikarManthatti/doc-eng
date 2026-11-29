from doceng.config import Settings


def test_settings_load_prefixed_environment_variables(monkeypatch) -> None:
    monkeypatch.setenv("DOCENG_RATE_LIMIT_REQUESTS", "8")
    monkeypatch.setenv("DOCENG_RATE_LIMIT_WINDOW_SECONDS", "90")

    settings = Settings(_env_file=None)

    assert settings.rate_limit_requests == 8
    assert settings.rate_limit_window_seconds == 90
