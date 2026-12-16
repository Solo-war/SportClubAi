"""Insert demo accounts and versioned questionnaires in Clients, without upserts."""
import os
import secrets
from time import monotonic
from uuid import uuid5

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from backend.demo.seed_ml_clients import Manifest, parser


def seed_accounts(db, manifest, password):
    from backend.clients.auth import Client, StaffClientAccess, password_hash
    from backend.clients.input_provenance import record_client_limitation_declaration
    from backend.clients.questionnaire import LEVELS, validate_answers
    from backend.clients.questionnaire_models import Context, Profile, Revision

    coach = db.scalar(select(Client).where(Client.username == "coach", Client.role == "staff"))
    if coach is None:
        raise SystemExit("Сначала создайте сотрудника coach")

    names = {client.client_id: f"ml-demo-{i:03d}" for i, client in enumerate(manifest.clients, 1)}
    existing = db.scalars(select(Client).where(or_(Client.id.in_(list(names)), Client.username.in_(list(names.values())))))
    seen = set()
    for user in existing:
        revision = db.get(Revision, uuid5(user.id, "revision"))
        if (names.get(user.id) != user.username or user.role != "client" or not revision
                or revision.client_id != user.id or revision.created_at != manifest.created_at
                or not db.get(StaffClientAccess, (coach.id, user.id))):
            raise SystemExit(f"Имя или UUID {names.get(user.id, user.username)} уже заняты. Проверьте манифест.")
        seen.add(user.id)

    created = manifest.created_at
    for client in manifest.clients:
        cid = client.client_id
        if cid in seen:
            continue
        answers = validate_answers(client.answers.model_dump(), complete=True)
        level = answers["experience_level"]
        salt = secrets.token_hex(16)
        db.add(Client(id=cid, username=names[cid], role="client", data_origin="synthetic_v1", password_hash=f"{salt}:{password_hash(password, salt)}"))
        db.flush()
        revision = Revision(
            id=uuid5(cid, "revision"), client_id=cid, state="completed", revision_no=1,
            answers=answers, created_at=created, completed_at=created,
        )
        db.add(revision)
        db.flush()
        record_client_limitation_declaration(db, cid, revision)
        profile = Profile(
            id=uuid5(cid, "profile"), client_id=cid, questionnaire_revision_id=revision.id,
            profile_rule_version="profile-mvp-1", training_level=level, created_at=created,
            explanation=f"Учебные данные synthetic_v1. Уровень «{LEVELS[level]}» выбран по ответу о тренировочном опыте.",
        )
        db.add(profile)
        db.flush()
        db.add(Context(
            client_id=cid, completed_revision_id=revision.id, profile_id=profile.id,
            context_version=uuid5(cid, "context"), updated_at=created,
        ))
        db.add(StaffClientAccess(staff_id=coach.id, client_id=cid))
    manifest.coach_id = coach.id
    return len(names) - len(seen)


def main():
    path = parser().parse_args().manifest
    password = os.getenv("ML_DEMO_PASSWORD", "")
    if not 1 <= len(password) <= 256:
        raise SystemExit("Задайте ML_DEMO_PASSWORD длиной от 1 до 256 символов")
    manifest = Manifest.load(path)
    from backend.clients.db import Session

    start = monotonic()
    try:
        with Session.begin() as db:
            count = seed_accounts(db, manifest, password)
    except IntegrityError:
        raise SystemExit("Имя или UUID уже заняты, запись Clients отменена") from None
    manifest.save(path)
    print(f"Clients: создано {count}, {monotonic() - start:.2f} с")


if __name__ == "__main__":
    main()
