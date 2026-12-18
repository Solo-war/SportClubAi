from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from sqlalchemy import DateTime, ForeignKey, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.clients.auth import Client, require_client
from backend.clients.db import Base, database
from backend.common import internal

router = APIRouter()
PATH = '/api/v1/clients/me/activity-import/consent'
Actor = Annotated[UUID, Depends(require_client)]
DB = Annotated[Session, Depends(database)]


class ActivityConsent(Base):
    __tablename__ = 'activity_consents'
    client_id: Mapped[UUID] = mapped_column(ForeignKey('clients.id', ondelete='CASCADE'), primary_key=True)
    consent_version: Mapped[UUID]
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def state(db: Session, actor: UUID):
    row = db.get(ActivityConsent, actor)
    account = db.get(Client, actor)
    return {
        'client_id': actor, 'consent_version': row.consent_version if row else None,
        'active': bool(row and row.revoked_at is None and account and account.role == 'client' and account.disabled_at is None),
        'revoked_at': row.revoked_at if row else None,
    }


@router.get(PATH)
def get_consent(actor: Actor, db: DB):
    return state(db, actor)


@router.post(PATH)
def grant_consent(actor: Actor, db: DB):
    db.scalar(select(Client.id).where(Client.id == actor).with_for_update())
    row = db.get(ActivityConsent, actor)
    if row is None:
        db.add(ActivityConsent(client_id=actor, consent_version=uuid4(), granted_at=datetime.now(timezone.utc)))
    elif row.revoked_at is not None:
        row.consent_version = uuid4()
        row.granted_at = datetime.now(timezone.utc)
        row.revoked_at = None
    db.commit()
    return state(db, actor)


@router.delete(PATH)
def revoke_consent(actor: Actor, db: DB):
    db.scalar(select(Client.id).where(Client.id == actor).with_for_update())
    row = db.get(ActivityConsent, actor)
    if row and row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return state(db, actor)


@router.get('/internal/v1/clients/{client_id}/activity-consent', dependencies=[Depends(internal)])
def internal_consent(client_id: UUID, db: DB):
    return state(db, client_id)
