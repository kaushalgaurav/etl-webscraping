"""Report languages offered, and the Sarvam client (never the real service)."""
import pytest

from app.core.config import settings
from app.modules.dashboard_report import languages, sarvam


class _Reply:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


class _Session:
    """Answers each post with the next reply and records what was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.sent.append({"url": url, "json": json, "headers": headers})
        return self.replies.pop(0)


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(sarvam.time, "sleep", lambda s: None)


def _client(session):
    return sarvam.Client("k-123", "https://api.example", rpm=6000, session=session)


def test_only_english_without_a_key(monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", None)
    assert [lang.code for lang in languages.available()] == ["en"]


def test_hindi_offered_with_a_key(monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", "k")
    assert [lang.code for lang in languages.available()] == ["en", "hi"]
    assert languages.public()[1] == {"code": "hi", "name": "हिन्दी", "english_name": "Hindi"}


def test_unknown_and_unavailable_languages_are_refused_differently(monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", None)
    with pytest.raises(languages.LanguageError, match="Unknown language"):
        languages.check("xx")
    with pytest.raises(languages.LanguageError, match="SARVAM_API_KEY"):
        languages.check("hi")
    assert languages.check("en").code == "en"


def test_translate_sends_the_documented_body(no_sleep):
    session = _Session(_Reply(200, {"translated_text": "नमस्ते", "request_id": "r"}))
    assert _client(session).translate("Hello", "hi-IN") == "नमस्ते"
    sent = session.sent[0]
    assert sent["url"] == "https://api.example/translate"
    assert sent["headers"]["api-subscription-key"] == "k-123"
    assert sent["json"] == {"input": "Hello", "source_language_code": "en-IN", "target_language_code": "hi-IN",
                            "model": "sarvam-translate:v1", "mode": "formal",
                            "numerals_format": "international"}


def test_transliterate_returns_the_text(no_sleep):
    session = _Session(_Reply(200, {"transliterated_text": "पटना"}))
    assert _client(session).transliterate("Patna", "hi-IN") == "पटना"
    assert session.sent[0]["url"] == "https://api.example/transliterate"
    assert session.sent[0]["json"]["target_language_code"] == "hi-IN"


def test_rate_limit_is_retried(no_sleep):
    session = _Session(_Reply(429, {"error": {"message": "Rate limit exceeded"}}),
                       _Reply(200, {"translated_text": "ठीक"}))
    assert _client(session).translate("Fine", "hi-IN") == "ठीक"
    assert len(session.sent) == 2


def test_empty_credit_is_not_retried(no_sleep):
    session = _Session(_Reply(402, {"error": {"code": "insufficient_quota_error"}}))
    with pytest.raises(sarvam.SarvamError, match="credit"):
        _client(session).translate("Fine", "hi-IN")
    assert len(session.sent) == 1


def test_text_over_the_limit_is_not_sent(no_sleep):
    session = _Session()
    with pytest.raises(sarvam.SarvamError, match="2,000"):
        _client(session).translate("x" * 2001, "hi-IN")
    assert session.sent == []


def test_no_key_no_client(monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", None)
    sarvam.set_client(None)
    with pytest.raises(sarvam.SarvamError, match="SARVAM_API_KEY"):
        sarvam.get_client()


def test_a_refused_text_is_not_fatal_but_a_refused_key_is(no_sleep):
    with pytest.raises(sarvam.SarvamError) as bad_input:
        _client(_Session(_Reply(400, {"error": {"message": "bad input"}}))).translate("x", "hi-IN")
    assert bad_input.value.fatal is False
    with pytest.raises(sarvam.SarvamError) as bad_key:
        _client(_Session(_Reply(403, {}))).translate("x", "hi-IN")
    assert bad_key.value.fatal is True
