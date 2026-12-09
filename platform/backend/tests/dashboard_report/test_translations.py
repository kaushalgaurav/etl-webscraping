"""Report translation: stored memory first, then Sarvam, every number checked."""
import uuid

import pytest

from app.models import ReportTranslation
from app.modules.dashboard_report import translations
from app.modules.dashboard_report.languages import LANGUAGES
from app.modules.dashboard_report.translations import Translator, numbers_match

HI = LANGUAGES["hi"]


class FakeSarvam:
    """Answers from a dict; records every call."""

    def __init__(self, answers: dict[str, str] | None = None):
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []

    def translate(self, text, target):
        self.calls.append(("translate", text))
        return self.answers.get(text, "अनुवाद " + text)

    def transliterate(self, text, target):
        self.calls.append(("transliterate", text))
        return self.answers.get(text, "लिप्यंतरण")


@pytest.fixture(autouse=True)
def _empty_memory(db):
    db.query(ReportTranslation).delete()
    db.commit()


def test_numbers_match_allows_rewritten_numbers():
    assert numbers_match("Ranges from 2.50 in A to 1.48 in B, a 41.0% gap.",
                         "A में 2.5 से B में 1.48 तक, 41% का अंतर।")
    assert numbers_match("1,438 deliveries", "1438 प्रसव")
    assert numbers_match("41.0% gap", "४१% का अंतर")
    assert numbers_match("+6.2% since 2023-24", "2023-24 से 6.2% की वृद्धि")


def test_numbers_match_refuses_a_dropped_or_changed_number():
    assert not numbers_match("from 2.50 to 1.48", "2.50 से")
    assert not numbers_match("from 2.50 to 1.48", "2.50 से 1.84 तक")


def test_same_text_twice_is_one_call(db):
    fake = FakeSarvam({"Overall insights": "समग्र निष्कर्ष"})
    t = Translator(db, HI, fake)
    assert t.text("Overall insights") == "समग्र निष्कर्ष"
    assert Translator(db, HI, fake).text("Overall insights") == "समग्र निष्कर्ष"
    assert fake.calls == [("translate", "Overall insights")]


def test_a_failed_number_check_keeps_english_and_stores_nothing(db):
    english = "13.7 in Meghalaya."
    fake = FakeSarvam({english: "मेघालय में 31.7।"})
    t = Translator(db, HI, fake)
    assert t.text(english) == english
    assert t.kept_english == 1
    assert db.query(ReportTranslation).count() == 0


def test_a_person_correction_is_used_without_a_call(db):
    english = "Maternal deaths"
    fake = FakeSarvam()
    Translator(db, HI, fake).text(english, kind="label")
    row = db.query(ReportTranslation).one()
    translations.correct(db, row.key, "मातृ मृत्यु")
    fake.calls.clear()
    assert Translator(db, HI, fake).text(english, kind="label") == "मातृ मृत्यु"
    assert fake.calls == []
    assert db.query(ReportTranslation).one().origin == "person"


def test_states_come_from_the_fixed_list(db):
    fake = FakeSarvam()
    t = Translator(db, HI, fake)
    assert t.place("Bihar") == "बिहार"
    assert t.place("All India") == "अखिल भारत"
    assert fake.calls == []


def test_districts_are_transliterated_once(db):
    fake = FakeSarvam({"East Garo Hills": "ईस्ट गारो हिल्स"})
    t = Translator(db, HI, fake)
    assert t.place("East Garo Hills") == "ईस्ट गारो हिल्स"
    assert t.place("East Garo Hills") == "ईस्ट गारो हिल्स"
    assert fake.calls == [("transliterate", "East Garo Hills")]


def test_texts_without_letters_are_not_sent(db):
    fake = FakeSarvam()
    t = Translator(db, HI, fake)
    assert t.text("54.8%") == "54.8%"
    assert t.text("") == ""
    assert t.text("—") == "—"
    assert fake.calls == []


def test_entries_lists_and_correct_refuses_unknown_ids(db):
    Translator(db, HI, FakeSarvam()).text("Notes & Sources")
    listed = translations.entries(db, "hi", None, "Notes", 10)
    assert listed[0]["source_text"] == "Notes & Sources" and listed[0]["origin"] == "sarvam"
    with pytest.raises(LookupError):
        translations.correct(db, str(uuid.uuid4()), "x")


def test_a_correction_must_keep_the_numbers(db):
    english = "13.7 in Meghalaya."
    Translator(db, HI, FakeSarvam({english: "मेघालय में 13.7।"})).text(english)
    row = db.query(ReportTranslation).one()
    with pytest.raises(ValueError, match="numbers"):
        translations.correct(db, row.key, "मेघालय में 31.7।")
    assert db.query(ReportTranslation).one().origin == "sarvam"


def test_units_must_match_too():
    assert numbers_match("a 0.9 pts gap", "0.9 अंक का अंतर")
    assert numbers_match("a 0.9 pts gap", "0.9 प्रतिशत अंक का अंतर")
    assert numbers_match("54.8% of births", "54.8 प्रतिशत जन्म")
    assert numbers_match("116.24 Cr people", "116.24 करोड़ लोग")
    assert not numbers_match("a 0.9 pts gap", "0.9% का अंतर")
    assert not numbers_match("2.15 L doses", "2.15 लीटर खुराक")


def test_financial_years_may_be_written_out():
    assert numbers_match("since 2023-24", "2023-2024 से")
    assert not numbers_match("since 2023-24", "2022-2023 से")


def test_ranks_are_sent_as_numbers(db):
    english = "54.8% in Bihar (3rd of 36 states)."
    fake = FakeSarvam({"54.8% in Bihar (rank 3 of 36 states).": "बिहार में 54.8% (36 राज्यों में रैंक 3)।"})
    assert Translator(db, HI, fake).text(english) == "बिहार में 54.8% (36 राज्यों में रैंक 3)।"
    assert fake.calls == [("translate", "54.8% in Bihar (rank 3 of 36 states).")]


def test_a_failed_text_is_asked_once_per_job_and_counted_once_per_report(db):
    english = "13.7 in Meghalaya."
    fake = FakeSarvam({english: "मेघालय में 31.7।"})
    t = Translator(db, HI, fake)
    t.new_report()
    assert t.text(english) == english and t.text(english) == english
    assert t.kept_english == 1
    t.new_report()
    assert t.kept_english == 0
    assert t.text(english) == english and t.kept_english == 1
    assert fake.calls == [("translate", english)]


def test_a_refused_text_stays_english(db):
    from app.modules.dashboard_report.sarvam import SarvamError

    class Refuses(FakeSarvam):
        def translate(self, text, target):
            raise SarvamError("Sarvam answered 400: bad input", fatal=False)

    t = Translator(db, HI, Refuses())
    assert t.text("Overall insights") == "Overall insights" and t.kept_english == 1
