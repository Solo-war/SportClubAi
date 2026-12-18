from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import DateTime, String, delete, select, tuple_
from sqlalchemy.orm import Mapped, mapped_column

from backend.auth_client import clients_call
from backend.common import ApiError
from backend.training.locking import lock_client
from backend.training.models import Base
from backend.training.plan_requests import Actor, DB
from backend.training.timestamps import Rfc3339Datetime

router = APIRouter(prefix='/api/v1/workouts/imported-activity')


class ImportedActivity(Base):
    __tablename__ = 'imported_activity'
    client_id: Mapped[UUID] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    record_type: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_package: Mapped[str] = mapped_column(String(256), primary_key=True)
    source_record_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    consent_version: Mapped[UUID]
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exercise_type: Mapped[int | None]
    steps: Mapped[int | None]
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ActivityRecord(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: Literal['health_connect']
    record_type: Literal['exercise_session', 'steps']
    source_package: str = Field(min_length=1, max_length=256, pattern=r'^[A-Za-z0-9._]+$')
    source_record_id: str = Field(min_length=1, max_length=256, pattern=r'^\S+$')
    start_at: Rfc3339Datetime
    end_at: Rfc3339Datetime
    source_modified_at: Rfc3339Datetime | None = None
    exercise_type: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None = None
    steps: Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)] | None = None

    @model_validator(mode='after')
    def validate_activity(self):
        now = datetime.now(timezone.utc)
        if not now - timedelta(days=30) <= self.start_at < self.end_at <= now:
            raise ValueError('Activity must be within the last 30 days')
        if self.source_modified_at and self.source_modified_at > now:
            raise ValueError('Invalid source modification time')
        if self.record_type == 'steps':
            if self.steps is None or self.exercise_type is not None:
                raise ValueError('Expected step count')
        elif self.exercise_type is None or self.steps is not None:
            raise ValueError('Expected exercise type')
        return self


class ActivityBatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    consent_version: UUID
    records: list[ActivityRecord] = Field(min_length=1, max_length=100)


KEY_FIELDS = ('source', 'record_type', 'source_package', 'source_record_id')
CONTENT_FIELDS = ('start_at', 'end_at', 'exercise_type', 'steps')


def record_key(row):
    return tuple(getattr(row, field) for field in KEY_FIELDS)


def check_consent(actor: UUID, version: UUID):
    data = clients_call(f'/internal/v1/clients/{actor}/activity-consent')
    if data.get('client_id') != str(actor) or type(data.get('active')) is not bool:
        raise ApiError(503, 'PROFILE_SERVICE_UNAVAILABLE', 'Сервис клиентов временно недоступен')
    if not data['active']:
        raise ApiError(403, 'ACTIVITY_CONSENT_REQUIRED', 'Требуется согласие на импорт активности')
    if data.get('consent_version') != str(version):
        raise ApiError(409, 'STALE_ACTIVITY_CONSENT', 'Согласие изменилось, повторите синхронизацию')


@router.post('')
def import_activity(data: ActivityBatch, actor: Actor, db: DB):
    check_consent(actor, data.consent_version)
    lock_client(db, actor)
    keys = [record_key(row) for row in data.records]
    existing = {record_key(row): row for row in db.scalars(select(ImportedActivity).where(
        ImportedActivity.client_id == actor,
        tuple_(*(getattr(ImportedActivity, field) for field in KEY_FIELDS)).in_(keys),
    ))}
    result = {'inserted': 0, 'updated': 0, 'unchanged': 0}
    for incoming in data.records:
        key = record_key(incoming)
        current = existing.get(key)
        if current is None:
            current = ImportedActivity(client_id=actor, consent_version=data.consent_version,
                                       imported_at=datetime.now(timezone.utc), **incoming.model_dump())
            existing[key] = current
            db.add(current)
            result['inserted'] += 1
            continue
        old_time, new_time = current.source_modified_at, incoming.source_modified_at
        equal_content = all(getattr(current, field) == getattr(incoming, field) for field in CONTENT_FIELDS)
        if old_time and new_time and new_time > old_time:
            for field in (*CONTENT_FIELDS, 'source_modified_at'):
                setattr(current, field, getattr(incoming, field))
            current.consent_version = data.consent_version
            current.imported_at = datetime.now(timezone.utc)
            result['updated'] += 1
        elif equal_content or (old_time and new_time and new_time < old_time):
            result['unchanged'] += 1
        else:
            raise ApiError(409, 'ACTIVITY_RECORD_CONFLICT', 'Получены разные данные одной версии записи')
    # Consent lives in Clients; recheck after validation and before storing the batch.
    check_consent(actor, data.consent_version)
    db.commit()
    return result


@router.get('')
def list_activity(actor: Actor, db: DB, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                  offset: Annotated[int, Query(ge=0)] = 0):
    rows = list(db.scalars(select(ImportedActivity).where(ImportedActivity.client_id == actor)
        .order_by(ImportedActivity.start_at.desc(), *[getattr(ImportedActivity, field) for field in KEY_FIELDS])
        .offset(offset).limit(limit + 1)))
    fields = (*KEY_FIELDS, *CONTENT_FIELDS, 'source_modified_at', 'imported_at')
    return {'items': [{field: getattr(row, field) for field in fields} for row in rows[:limit]],
            'has_more': len(rows) > limit}


@router.delete('')
def delete_activity(actor: Actor, db: DB):
    lock_client(db, actor)
    count = db.execute(delete(ImportedActivity).where(ImportedActivity.client_id == actor)).rowcount
    db.commit()
    return {'deleted': count}
