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
        from_env=True,
    )


def test_bad_port_falls_back(monkeypatch):
    monkeypatch.setenv("EMAIL_SMTP_HOST", "h")
    monkeypatch.setenv("EMAIL_FROM", "a@b.c")
    monkeypatch.setenv("EMAIL_SMTP_PORT", "x")
    assert get_env_email_config().port == 587


class FakeRedis:
    def __init__(self):
        self.counts, self.expired = {}, {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        self.expired[key] = seconds


def test_daily_limit_setting(monkeypatch):
    from email_service.daily_limit import daily_limit

    monkeypatch.delenv("EMAIL_DAILY_LIMIT", raising=False)
    assert daily_limit() == 0
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "25")
    assert daily_limit() == 25
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "-1")
    assert daily_limit() == 0
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "lots")
    assert daily_limit() == 0


async def test_take_daily_slot_stops_at_the_limit():
    from email_service.daily_limit import take_daily_slot

    r = FakeRedis()
    assert [await take_daily_slot(2, r) for _ in range(4)] == [True, True, False, False]
    assert len(r.expired) == 1


async def test_sender_counts_only_the_default_sender(monkeypatch):
    from email_service import sender as sender_mod
    from email_service.sender import EmailSender, SendResult

    sent = []

    class Stub:
        async def send(self, to, subject, html, text=None):
            sent.append(to)
            return SendResult(success=True)

    async def fake_current(pool):
        return SMTPConfig(type="smtp", host="h", from_email="a@b.c", from_env=True)

    r = FakeRedis()

    async def slot(limit, client=None):
        from email_service.daily_limit import take_daily_slot

        return await take_daily_slot(limit, r)

    monkeypatch.setattr(sender_mod, "get_current_email_provider", fake_current)
    monkeypatch.setattr(sender_mod, "_build_provider", lambda c: Stub())
    monkeypatch.setattr(sender_mod, "take_daily_slot", slot)
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "1")

    s = EmailSender(pool=object())
    assert (await s.send("x@y.z", "s", "<p>h</p>")).success
    assert (await s.send("x@y.z", "s", "<p>h</p>")).error == "Daily email limit reached"
    assert sent == ["x@y.z"]
