from email_service.repository import SMTPConfig, get_env_email_config


def test_no_config_without_host_and_from(monkeypatch):
    for k in ("EMAIL_SMTP_HOST", "EMAIL_FROM"):
        monkeypatch.delenv(k, raising=False)
    assert get_env_email_config() is None
    monkeypatch.setenv("EMAIL_SMTP_HOST", "smtp.example.com")
    assert get_env_email_config() is None


def test_reads_smtp_settings(monkeypatch):
    monkeypatch.setenv("EMAIL_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("EMAIL_FROM", "Omni <omni@example.com>")
    monkeypatch.setenv("EMAIL_SMTP_PORT", "465")
    monkeypatch.setenv("EMAIL_SMTP_USER", "u")
    monkeypatch.setenv("EMAIL_SMTP_PASSWORD", "p")
    monkeypatch.setenv("EMAIL_SMTP_SECURE", "true")
    assert get_env_email_config() == SMTPConfig(
        type="smtp",
        host="smtp.example.com",
        from_email="Omni <omni@example.com>",
        port=465,
        user="u",
        password="p",
        secure=True,
    )


def test_bad_port_falls_back(monkeypatch):
    monkeypatch.setenv("EMAIL_SMTP_HOST", "h")
    monkeypatch.setenv("EMAIL_FROM", "a@b.c")
    monkeypatch.setenv("EMAIL_SMTP_PORT", "x")
    assert get_env_email_config().port == 587
