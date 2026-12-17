"""dash_template_matches: which survey figure fills each Sambodhi template indicator, and how
(rule | assistant | person). A person's choice or rejection is never overwritten by a run."""
import itertools

import pytest
from sqlalchemy.exc import OperationalError

from app.modules.kpi import template_store as store
from app.modules.kpi.template_store import Match

_ids = itertools.count(960_000)
A, B = "rmnch__live_births", "demographic__total_live_births"


def _active(db, s):
    return {(r.indicator_id, r.figure_key, r.how) for r in store.load(db, s) if r.status == "active"}


def test_replace_auto_keeps_person_rows(db):
    s = next(_ids)
    store.choose(db, s, A, "web:x:births", "admin-1")
    store.replace_auto(db, s, [Match(A, "web:x:other", "rule", "same name and unit"),
                               Match(B, "web:x:births", "assistant", "births reported")])
    assert _active(db, s) == {(A, "web:x:births", "person"), (B, "web:x:births", "assistant")}


def test_replace_auto_drops_the_previous_run(db):
    s = next(_ids)
    store.replace_auto(db, s, [Match(A, "web:x:a", "rule", "")])
    store.replace_auto(db, s, [Match(B, "web:x:b", "rule", "")])
    assert _active(db, s) == {(B, "web:x:b", "rule")}


def test_rejected_pair_is_not_matched_again(db):
    s = next(_ids)
    store.replace_auto(db, s, [Match(A, "web:x:a", "assistant", "")])
    store.reject(db, s, A, "web:x:a", "admin-1")
    store.replace_auto(db, s, [Match(A, "web:x:a", "assistant", ""), Match(B, "web:x:b", "rule", "")])
    assert _active(db, s) == {(B, "web:x:b", "rule")}
    [rejected] = [r for r in store.load(db, s) if r.status == "rejected"]
    assert (rejected.indicator_id, rejected.figure_key, rejected.how) == (A, "web:x:a", "person")


def test_year_note_and_evidence_kept(db):
    s = next(_ids)
    store.replace_auto(db, s, [Match(A, "web:x:a", "rule", "same name and unit",
                                     year_note="Template asks for 2019-20; this value is for 2023-24")])
    [row] = store.load(db, s)
    assert row.evidence == "same name and unit"
    assert row.year_note == "Template asks for 2019-20; this value is for 2023-24"


def test_clear_person_hands_back_to_runs(db):
    s = next(_ids)
    store.choose(db, s, A, "web:x:a", "admin-1")
    store.reject(db, s, A, "web:x:b", "admin-1")
    store.clear_person(db, s, A)
    store.replace_auto(db, s, [Match(A, "web:x:b", "rule", "")])
    assert _active(db, s) == {(A, "web:x:b", "rule")}


class _NoTable:
    def query(self, *a, **k):
        raise OperationalError("SELECT", {}, Exception("no such table: dash_template_matches"))

    def rollback(self):
        pass


def test_missing_table():
    assert store.load(_NoTable(), 1) is None
    with pytest.raises(store.TableMissing):
        store.choose(_NoTable(), 1, A, "web:x:a", None)
