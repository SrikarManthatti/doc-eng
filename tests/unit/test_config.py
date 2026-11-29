from doceng.config import Settings


def test_settings_load_prefixed_environment_variables(monkeypatch) -> None:
    monkeypatch.setenv("DOCENG_RATE_LIMIT_REQUESTS", "8")
    monkeypatch.setenv("DOCENG_RATE_LIMIT_WINDOW_SECONDS", "90")

    settings = Settings(_env_file=None)

    assert settings.rate_limit_requests == 8
    assert settings.rate_limit_window_seconds == 90


def test_document_size_limits_match_intake_policy() -> None:
    settings = Settings(_env_file=None)

    assert settings.max_document_size_bytes == 1024 * 1024
    assert settings.max_request_size_bytes == 10 * 1024 * 1024
    assert settings.max_documents == 100
