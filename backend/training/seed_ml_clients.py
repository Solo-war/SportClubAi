"""Store historical plans and visits locally. Only acknowledge events after ingestion."""
from datetime import UTC, datetime
import os
from uuid import uuid5

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.demo.seed_ml_clients import Manifest, parser
from backend.training.db import Session
from backend.training.models import (
    Plan, PlanExecutionCheck, PlanItem, PlanOption, PlanRequest, PlanSessionRow,
)
from backend.training.plan_requests import save_options
from backend.training.publication import persist_version
from backend.training.validation import load_validation_inputs, validate_saved_plan
from backend.training.visit_models import OutboxEvent, Visit
from backend.training.workout_models import ExerciseResult, WorkoutSession


# Hold these specific rows for ordered offline delivery. The live relay must never send
# historical visits to the normal handler, which can create a "welcome back" message.
OFFLINE = datetime(9999, 1, 1, tzinfo=UTC)


def visit_payload(event_id, client_id, visit):
    return {
        "event_id": str(event_id), "visit_id": str(visit.id),
        "client_id": str(client_id), "occurred_at": visit.visited_at.isoformat(),
    }


def add_history(db, client, manifest):
    cid = client.client_id
    request_id = uuid5(cid, "synthetic_v1:request")
    previous = db.get(PlanRequest, request_id)
    plan = db.scalar(select(Plan).where(Plan.client_id == cid))
    if previous or plan:
        if (previous and plan and previous.client_id == cid and previous.confirmed_option_id
                and previous.created_at == manifest.created_at
                and (previous.context_snapshot or {}).get("data_source") == manifest.data_source):
            return
        raise SystemExit("UUID уже занят чужим планом или расчётом")

    inputs = load_validation_inputs(cid, client.plan.sessions)
    if (inputs.catalog.source != "synthetic" or inputs.context.context_version != uuid5(cid, "context")
            or inputs.context.profile_version != uuid5(cid, "profile")):
        raise SystemExit("Анкета или каталог не соответствуют учебному манифесту")
    validation = validate_saved_plan(inputs.context, client.plan.sessions, inputs.catalog)
    created = manifest.created_at
    request = PlanRequest(
        id=request_id, client_id=cid, initiated_by=cid, mode="new_plan",
        context_snapshot={**inputs.context.model_dump(mode="json"), "data_source": manifest.data_source},
        input_versions=inputs.versions.model_dump(mode="json"), result_status="options_ready",
        diagnostics=[], created_at=created,
    )
    db.add(request)
    db.flush()
    save_options(db, request_id, [client.plan])
    option = db.scalar(select(PlanOption).where(PlanOption.request_id == request_id))
    version = persist_version(db, cid, request, option, inputs, validation)
    version.published_at = created
    if validation.result != "passed":
        version.status, version.paused_reason = "paused", validation.reason_codes[0]
    db.get(Plan, version.plan_id).created_at = created
    db.get(PlanExecutionCheck, version.id).checked_at = created

    sessions = {s.weekday: s for s in db.scalars(
        select(PlanSessionRow).where(PlanSessionRow.plan_version_id == version.id)
    )}
    items = {day: db.scalars(select(PlanItem).where(PlanItem.plan_session_id == s.id)).all()
             for day, s in sessions.items()}
    for w in client.workouts:
        db.add(WorkoutSession(
            id=w.id, client_id=cid, plan_version_id=version.id, plan_session_id=sessions[w.weekday].id,
            started_at=w.started_at, recorded_at=w.started_at, rpe=w.rpe, high_fatigue=w.high_fatigue,
        ))
    for visit in client.visits:
        db.add(Visit(id=visit.id, client_id=cid, staff_id=manifest.coach_id,
                     visited_at=visit.visited_at, recorded_at=visit.visited_at))
    db.flush()
    for w in client.workouts:
        for item in items[w.weekday]:
            rx = item.prescription
            db.add(ExerciseResult(
                workout_id=w.id, item_id=item.id, sequence_no=item.position_no,
                completed_sets=rx["sets"], reps=rx.get("reps"), duration_seconds=rx.get("duration_seconds"),
            ))
    for v in client.visits:
        event_id = uuid5(v.id, "visit.confirmed")
        db.add(OutboxEvent(
            id=event_id, visit_id=v.id, event_type="visit.confirmed", created_at=v.visited_at,
            next_attempt_at=OFFLINE, payload=visit_payload(event_id, cid, v),
        ))


def ordered_events(db, manifest):
    expected = {uuid5(v.id, "visit.confirmed"): (c.client_id, v)
                for c in manifest.clients for v in c.visits}
    rows = db.scalars(select(OutboxEvent).where(OutboxEvent.id.in_(list(expected)))
                      .order_by(OutboxEvent.created_at, OutboxEvent.id)).all()
    if len(rows) != len(expected):
        raise SystemExit("Неполная история исходящих событий")
    for row in rows:
        cid, visit = expected[row.id]
        if (row.event_type != "visit.confirmed" or row.visit_id != visit.id or row.next_attempt_at != OFFLINE
                or row.created_at != visit.visited_at or row.payload != visit_payload(row.id, cid, visit)):
            raise SystemExit("Событие не соответствует манифесту")
    return rows


def main():
    args = parser()
    args.add_argument("--ack", action="store_true")
    options = args.parse_args()
    manifest = Manifest.load(options.manifest)
    if os.getenv("PLAN_CATALOG_SOURCE") != "synthetic" or not manifest.coach_id:
        raise SystemExit("Требуются PLAN_CATALOG_SOURCE=synthetic и заполненная база Clients")
    try:
        with Session() as db, db.begin():
            if options.ack:
                if not manifest.ingested:
                    raise SystemExit("Нет подтверждения от Engagement")
                rows = ordered_events(db, manifest)
                if manifest.events != [row.payload for row in rows]:
                    raise SystemExit("Неверное подтверждение от Engagement")
                now = datetime.now(UTC)
                for row in rows:
                    if row.delivered_at is None:
                        row.delivered_at = now
            else:
                for client in manifest.clients:
                    add_history(db, client, manifest)
                manifest.events = [row.payload for row in ordered_events(db, manifest)]
                manifest.ingested = False
    except IntegrityError:
        raise SystemExit("UUID уже занят, запись Training отменена") from None
    if not options.ack:
        manifest.save(options.manifest)
    print(f"Training: событий {len(manifest.events)}, подтверждение={options.ack}")


if __name__ == "__main__":
    main()
