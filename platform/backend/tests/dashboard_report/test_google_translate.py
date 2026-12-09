"""Google Cloud Translation client (never the real service) and choosing the service."""
import pytest

from app.core.config import settings
from app.modules.dashboard_report import google_translate, languages, sarvam, translation
from app.modules.dashboard_report.translations import Translator
from app.models import ReportTranslation
from tests.dashboard_report.test_languages import _Reply, _Session


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(google_translate.time, "sleep", lambda s: None)


@pytest.fixture
def keys(monkeypatch):
    def set_keys(google=None, sarvam_key=None):
        monkeypatch.setattr(settings, "google_translate_api_key", google)
        monkeypatch.setattr(settings, "sarvam_api_key", sarvam_key)
        translation.set_client(None)
    yield set_keys
    translation.set_client(None)


def _client(session):
    return google_translate.Client("g-123", "https://translate.example/v2", rpm=6000, session=session)


def _ok(text):
    return _Reply(200, {"data": {"translations": [{"translatedText": text}]}})


def test_translate_sends_plain_text_with_the_key_in_a_header(no_sleep):
    session = _Session(_ok("संस्थागत प्रसवों में 2023-24 से 6.2% की वृद्धि हुई है।"))
    out = _client(session).translate("Institutional deliveries rose 6.2% since 2023-24.",
                                     languages.LANGUAGES["hi"])
    assert out == "संस्थागत प्रसवों में 2023-24 से 6.2% की वृद्धि हुई है।"
    sent = session.sent[0]
    assert sent["url"] == "https://translate.example/v2" and "g-123" not in sent["url"]
    assert sent["headers"]["x-goog-api-key"] == "g-123"
    assert sent["json"] == {"q": 'Institutional deliveries rose <span translate="no">6.2</span>% since '
                                 '<span translate="no">2023-24</span>.',
                            "source": "en", "target": "hi", "format": "html"}


def test_numbers_come_back_as_digits_and_html_is_taken_off(no_sleep):
    answer = ('<span translate="no">4</span> में से <span translate="no">2</span> संकेतकों पर '
              '&quot;<span translate="no">1st</span>&quot; &amp; R&amp;D')
    session = _Session(_ok(answer))
    out = _client(session).translate('2 of 4 indicators, "1st" & R&D <b>', "hi")
    assert out == '4 में से 2 संकेतकों पर "1st" & R&D'
    assert session.sent[0]["json"]["q"] == ('<span translate="no">2</span> of <span translate="no">4</span> '
                                            'indicators, "<span translate="no">1st</span>" &amp; R&amp;D &lt;b&gt;')


def test_a_place_name_is_sent_as_a_translation(no_sleep):
    session = _Session(_ok("पटना"))
    assert _client(session).transliterate("Patna", "hi") == "पटना"
    assert session.sent[0]["json"]["q"] == "Patna"


def test_rate_limit_is_retried(no_sleep):
    session = _Session(_Reply(429, {}), _ok("ठीक"))
    assert _client(session).translate("Fine", "hi") == "ठीक"
    assert len(session.sent) == 2


def test_a_bad_key_is_fatal_but_a_refused_text_is_not(no_sleep):
    bad_key = _Reply(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}})
    with pytest.raises(translation.TranslationError, match="GOOGLE_TRANSLATE_API_KEY") as err:
        _client(_Session(bad_key)).translate("x", "hi")
    assert err.value.fatal is True
    with pytest.raises(translation.TranslationError) as refused:
        _client(_Session(_Reply(400, {"error": {"message": "Invalid Value"}}))).translate("x", "hi")
    assert refused.value.fatal is False


def test_forbidden_says_why_and_stops(no_sleep):
    reply = _Reply(403, {"error": {"message": "Cloud Translation API has not been used in project 1"}})
    with pytest.raises(translation.TranslationError, match="has not been used") as err:
        _client(_Session(reply)).translate("x", "hi")
    assert err.value.fatal is True


def test_an_answer_without_a_translation_is_not_fatal(no_sleep):
    with pytest.raises(translation.TranslationError) as err:
        _client(_Session(_Reply(200, {"data": {"translations": []}}))).translate("x", "hi")
    assert err.value.fatal is False


def test_google_is_used_when_its_key_is_set(keys):
    keys(google="g", sarvam_key="s")
    assert translation.provider() == "google"
    assert isinstance(translation.get_client(), google_translate.Client)
    keys(google=None, sarvam_key="s")
    assert translation.provider() == "sarvam"
    assert isinstance(translation.get_client(), sarvam.Client)


def test_hindi_offered_with_only_a_google_key(keys):
    keys(google="g")
    assert [lang.code for lang in languages.available()] == ["en", "hi"]
    keys()
    assert [lang.code for lang in languages.available()] == ["en"]
    with pytest.raises(translation.TranslationError, match="GOOGLE_TRANSLATE_API_KEY"):
        translation.get_client()


def test_stored_translations_name_the_service(db, no_sleep):
    db.query(ReportTranslation).delete()
    db.commit()
    session = _Session(_ok("संस्थागत प्रसवों में 6.2% की वृद्धि हुई।"))
    t = Translator(db, languages.LANGUAGES["hi"], _client(session))
    assert t.text("Institutional deliveries rose 6.2%.") == "संस्थागत प्रसवों में 6.2% की वृद्धि हुई।"
    row = db.query(ReportTranslation).one()
    assert row.origin == "google"


def test_spaces_google_puts_around_kept_numbers_are_taken_off(no_sleep):
    answer = 'पूर्वी खासी हिल्स का हिस्सा सबसे बड़ा ( <span translate="no">22.5</span> %) है। मेघालय में <span translate="no">30,302</span> ।'
    out = _client(_Session(_ok(answer))).translate("East Khasi Hills has the largest share (22.5%). 30,302 in Meghalaya.", "hi")
    assert out == "पूर्वी खासी हिल्स का हिस्सा सबसे बड़ा (22.5%) है। मेघालय में 30,302।"
