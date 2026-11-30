"""In-app notifications: a run finished, failed or needs review (later: monitoring alerts).

The portal reads them; sending email or SMS is left to the portal.
"""
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.partner import resolve_partner_id
from app.models import Notification, utcnow
from app.modules.workflows.scope import partner_filter


def notify(db: Session, partner_id: int | None, kind: str, title: str, body: str,
           link: dict | None = None, user_id: str | None = None) -> Notification:
    note = Notification(partner_id=resolve_partner_id(partner_id), user_id=user_id, kind=kind, title=title,
                        body=body, link=link)
    db.add(note); db.commit(); db.refresh(note)
    return note


def list_for(db: Session, partner_id: int | None, user_id: str | None,
             unread_only: bool = False, limit: int = 50) -> list[Notification]:
    """The user's own notifications plus the partner-wide ones, newest first."""
    q = db.query(Notification).filter(partner_filter(Notification.partner_id, partner_id))
    if user_id is None:
        q = q.filter(Notification.user_id.is_(None))
    else:
        q = q.filter(or_(Notification.user_id.is_(None), Notification.user_id == user_id))
    if unread_only:
        q = q.filter(Notification.read_at.is_(None))
    return q.order_by(Notification.created_at.desc()).limit(limit).all()


def mark_read(db: Session, notification_id: str) -> None:
    note = db.get(Notification, notification_id)
    if note is None:
        raise KeyError(notification_id)
    if note.read_at is None:
        note.read_at = utcnow()
        db.commit()
