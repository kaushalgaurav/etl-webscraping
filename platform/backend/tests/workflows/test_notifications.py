"""Notifications and the partner filter (Task 13, engine part)."""
from app.models import Notification
from app.modules.workflows import notifications
from app.modules.workflows.scope import partner_filter


def test_notify_and_list_partner_wide(db):
    notifications.notify(db, 41, "refresh_succeeded", "Done", "All good", link={"run_id": "r1"})
    notifications.notify(db, 41, "refresh_failed", "Mine", "For one user", user_id="u1")
    notifications.notify(db, 42, "refresh_failed", "Other partner", "x")
    notifications.notify(db, None, "refresh_failed", "No partner", "x")
    u1 = notifications.list_for(db, 41, "u1")
    assert {n.title for n in u1} == {"Done", "Mine"}
    assert {n.title for n in notifications.list_for(db, 41, "u2")} == {"Done"}
    assert {n.title for n in notifications.list_for(db, None, None)} >= {"No partner"}
    assert "Other partner" not in {n.title for n in notifications.list_for(db, None, None)}


def test_mark_read_and_unread_only(db):
    note = notifications.notify(db, 43, "refresh_partial", "P", "b")
    assert [n.id for n in notifications.list_for(db, 43, None, unread_only=True)] == [note.id]
    notifications.mark_read(db, note.id)
    assert notifications.list_for(db, 43, None, unread_only=True) == []
    assert db.get(Notification, note.id).read_at is not None


def test_partner_filter_is_strict(db):
    notifications.notify(db, None, "k", "null-partner", "b")
    notifications.notify(db, 44, "k", "p44", "b")
    titles = lambda pid: {n.title for n in db.query(Notification)  # noqa: E731
                          .filter(partner_filter(Notification.partner_id, pid))}
    assert "p44" not in titles(None) and "null-partner" in titles(None)
    assert titles(44) == {"p44"}
