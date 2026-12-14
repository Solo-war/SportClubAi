# Engagement Service & Automatic Campaigns Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the fourth FastAPI microservice (`Engagement`) with its own `engagement_db`, automatic scheduled retention campaigns via Celery Beat/Worker + Redis + Mailpit, reliable `visit.confirmed` delivery from `Training`, and client/staff Vue 3 screens covering acceptance scenarios `A01`, `A09`, `A10`, and `A11`.

**Architecture:** Extract shared session/staff verification into `backend/auth_client.py` (reused by `Training` and `Engagement`), add a `FOR UPDATE SKIP LOCKED` outbox relay inside `Training` (no 5th microservice), and add `backend/engagement/` with its own PostgreSQL role/database, indexed `next_check_at` campaign scheduling, idempotent logical deliveries, pre-send re-verification, and Vue 3 pages behind the single Nginx origin.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, psycopg 3, Alembic, Celery 5 + Redis 7, Python stdlib `smtplib` + `zoneinfo`, Mailpit, PostgreSQL 16, Nginx, Vue 3 + Vue Router, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-14-engagement-and-campaigns-design.md`

## Global Constraints

- Exactly four application FastAPI microservices: `clients`, `training`, `catalog`, `engagement` (`ARCHITECTURE.md` § 1); outbox relay belongs inside `training`.
- One PostgreSQL instance, three logical databases with isolated roles (`clients_db`, `training_db`, `engagement_db`), `REVOKE CONNECT ... FROM PUBLIC`; zero cross-DB SQL joins.
- Single Nginx public origin; `/internal/` returns `404` publicly; internal HTTP calls require `X-Service-Key`.
- Keep `clients_db` untouched: client delivery preferences and email address are owned by `Engagement` in `engagement_db`.
- Optional dependency extra `engagement = ["celery[redis]>=5.4,<6"]` gated by `ARG INSTALL_ENGAGEMENT=false` in `backend/Dockerfile` so `clients`, `training`, and `catalog` images stay lean.
- Use Python 3.12 stdlib `zoneinfo.ZoneInfo(CLUB_TIMEZONE)` (default `Asia/Novosibirsk`, no `pytz`), `smtplib` (no extra mail library), and timezone-aware UTC timestamps (`datetime.now(timezone.utc)`, never `utcnow()`).
- Strict role isolation: clients see only their own messages/preferences (`404` on foreign IDs); staff see only campaigns and client data scoped to their assigned `staff_client_ids`.

## Review Focus

1. **Out-of-order / late `visit.confirmed` event:** An older `occurred_at` arriving after a newer visit is recorded in `processed_events`, must not roll back `last_visited_at`, must not change `absence_period_key`, and must not restore previously cancelled messages (pinned in Task 3).
2. **Pre-send race with fresh visit or paused campaign:** If a new visit arrives or staff pauses the campaign after a message is queued in Redis but before Celery Worker sends it, the worker re-verifies `absence_period_key`, `campaign.status`, and client preferences in `engagement_db` and marks the message `cancelled` instead of sending (pinned in Task 5).
3. **Ambiguous SMTP failure after `DATA`:** On `smtplib.SMTPServerDisconnected` or socket timeout during send, the worker records `DeliveryAttempt(status="uncertain")` and sets `Message(status="uncertain")` without falsely marking `sent` or blindly re-sending (pinned in Task 5).
4. **Early OWL signal vs campaign threshold:** A client with 7 days absent and `risk_score = 0.50` surfaces `early_signal = True` in staff audience diagnostics, but `dispatch_due_campaigns` must not create or queue a message for a 14-day campaign until `days_absent >= 14` (pinned in Task 5).
5. **Cross-tenant & role isolation (`A01`):** Client A reading Client B's message returns `404`; a `client` role calling `/api/v1/staff/engagement/*` returns `403`; staff previewing audience or delivery history never sees unassigned clients (pinned in Tasks 6 and 7).

## Parallel Execution Waves (1 or Multiple Agents)

| Wave | Tasks | Agents | File Ownership / Isolation | Gate to Start Next Wave |
|---|---|---|---|---|
| **Wave 0** | **Task 1** | 1 agent (Native / sequential) | `backend/auth_client.py`, `backend/training/clients.py`, `backend/pyproject.toml`, `backend/Dockerfile`, `compose.yaml`, `.env.example`, `infra/postgres/init-engagement.sh`, `infra/nginx/default.conf`, `backend/engagement/db.py`, `alembic.ini`, `migrations/env.py`, `main.py` skeleton | `docker compose config` valid, `test_auth_client` & `engagement /health/ready` green |
| **Wave 1** | **Task 2**, **Task 3**, **Task 4** | Up to 3 agents in parallel (or 1 sequentially) | **T2:** `backend/training/*` + `test_outbox_relay.py` · **T3:** `backend/engagement/{models,clock,ingestion}.py` + `0001_engagement_core.py` + `test_engagement_ingestion.py` · **T4:** `src/*` + `tests/browser/{engagement-messages,staff-engagement}.spec.js` (zero overlap!) | T3 done unlocks Wave 2; T2 & T4 can finish anytime before Wave 4 |
| **Wave 2** | **Task 5**, **Task 6** | Up to 2 agents in parallel (or 1 sequentially) | **T5:** `backend/engagement/{campaigns,celery_app,mailer,tasks}.py` + `test_engagement_{campaigns,delivery}.py` · **T6:** `backend/engagement/messages_api.py` + `test_engagement_messages_api.py` (zero overlap!) | T5 & T6 green unlocks Wave 3 |
| **Wave 3** | **Task 7** | 1 agent (Native / sequential) | `backend/engagement/staff_api.py`, `backend/engagement/main.py` (router wiring), `backend/tests/test_engagement_staff_api.py` | All Engagement & Training unit/API tests green |
| **Wave 4** | **Task 8** | 1 agent (Native / sequential) | `backend/tests/test_engagement_live.py`, `tests/browser/engagement-live.spec.js`, `README.md`, `docs/project/2026-12-11-project-status.md` | Full Compose + Mailpit + `A09`–`A11` + Playwright + `npm run build` green |

---

### Task 1: Shared Auth Client & Engagement Service Infrastructure (Wave 0)

**Files:**
- Create: `backend/auth_client.py`
- Modify: `backend/training/clients.py:1-83`
- Modify: `backend/pyproject.toml:1-10`
- Modify: `backend/Dockerfile:1-21`
- Create: `infra/postgres/init-engagement.sh`
- Modify: `infra/nginx/default.conf:1-51`
- Modify: `compose.yaml:1-126`
- Modify: `.env.example:1-12`
- Create: `backend/engagement/__init__.py`
- Create: `backend/engagement/db.py`
- Create: `backend/engagement/alembic.ini`
- Create: `backend/engagement/migrations/env.py`
- Create: `backend/engagement/main.py`
- Test: `backend/tests/test_engagement_infra.py`

**Interfaces:**
- Consumes: `backend.common.{ApiError, COOKIE, application, internal, internal_headers}`; `Clients` internal routes `/internal/v1/auth/session`, `/internal/v1/auth/staff/clients`.
- Produces:
  - `backend.auth_client`: `StaffIdentity`, `clients_call(path: str, *, cookies: dict[str, str] | None = None) -> dict`, `check_session(request: Request) -> UUID`, `check_staff_session(request: Request) -> StaffIdentity`, `staff_client_ids(request: Request) -> list[UUID]`, `require_staff_client(request: Request, client_id: UUID) -> None`.
  - `backend.engagement.db`: `Base`, `engine()`, `session_factory()`, `database() -> Iterator[Session]`, `database_url() -> str`.
  - `backend.engagement.main`: `app` with `GET /health/ready` returning `{"status": "ready"}`.
  - Compose services: `engagement-db-init`, `redis` (`redis:7-alpine`), `mailpit` (`axllent/mailpit`), `engagement`, `celery-worker`, `celery-beat` (single instance).
  - Nginx routes: `/api/v1/messages` and `/api/v1/messages/` and `/api/v1/staff/engagement/` proxied to `http://engagement:8000`; `/internal/` remains `404`.

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_engagement_infra.py`:
```python
from fastapi.testclient import TestClient

from backend.auth_client import check_session, check_staff_session, staff_client_ids
from backend.engagement.main import app as engagement_app
from backend.training import clients as training_clients


def test_training_reuses_shared_auth_client():
    assert training_clients.check_session is check_session
    assert training_clients.check_staff_session is check_staff_session
    assert training_clients.staff_client_ids is staff_client_ids


def test_engagement_health_ready(monkeypatch):
    monkeypatch.setattr("backend.engagement.main.check_db_ready", lambda: True)
    client = TestClient(engagement_app)
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest backend/tests/test_engagement_infra.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.auth_client'`.

- [ ] **Step 3: Extract `backend/auth_client.py` and refactor `backend/training/clients.py`**

Move `StaffIdentity`, `clients_call`, `_session_cookies`, `_check_role_session`, `check_session`, `check_staff_session`, `staff_client_ids`, `require_staff_client` from `backend/training/clients.py` into `backend/auth_client.py`. Re-export them in `backend/training/clients.py` alongside `fetch_plan_context` so zero existing imports break.

- [ ] **Step 4: Add `engagement` dependency extra, Dockerfile arg, Postgres init, Nginx routes, Compose services, `.env.example`, and `backend/engagement/` skeleton**

- `backend/pyproject.toml`: add `engagement = ["celery[redis]>=5.4,<6"]` under `[project.optional-dependencies]`.
- `backend/Dockerfile`: add `ARG INSTALL_ENGAGEMENT=false` and `RUN if [ "$INSTALL_ENGAGEMENT" = "true" ]; then pip install --no-cache-dir '/tmp/project[engagement]'; fi` right after the `INSTALL_ONTOLOGY` layer.
- `infra/postgres/init-engagement.sh` (LF line endings): mirror `init-training.sh` to create role `engagement` with `ENGAGEMENT_DB_PASSWORD`, database `engagement_db OWNER engagement`, and `REVOKE CONNECT ON DATABASE engagement_db FROM PUBLIC`.
- `infra/nginx/default.conf`: add `location = /api/v1/messages`, `location /api/v1/messages/`, and `location /api/v1/staff/engagement/` proxying to `http://engagement:8000` before `location /api/`.
- `compose.yaml` & `.env.example`: add `ENGAGEMENT_DB_PASSWORD`, `CLUB_TIMEZONE=Asia/Novosibirsk`, `ENGAGEMENT_BEAT_INTERVAL_SECONDS=60`, `ENGAGEMENT_RELAY_INTERVAL_SECONDS=2`; add `engagement-db-init`, `redis` (`redis:7-alpine`, healthcheck `redis-cli ping`), `mailpit` (`axllent/mailpit`, `127.0.0.1:${MAILPIT_PORT:-8025}:8025`), `engagement` (`INSTALL_ENGAGEMENT=true`, Alembic upgrade + uvicorn, env `ENGAGEMENT_DB_PASSWORD`, `CLIENTS_URL`, `TRAINING_URL`, `REDIS_URL=redis://redis:6379/0`, `SMTP_HOST=mailpit`, `SMTP_PORT=1025`, `CLUB_TIMEZONE`), `celery-worker` (`celery -A backend.engagement.celery_app worker --loglevel=info`), and `celery-beat` (`celery -A backend.engagement.celery_app beat --loglevel=info --schedule=/tmp/celerybeat-schedule`); pass `ENGAGEMENT_URL: http://engagement:8000` into `training`; add `engagement` to `gateway` `depends_on`.
- `backend/engagement/{__init__.py,db.py,alembic.ini,migrations/env.py,main.py}`: mirror `backend/training/db.py` (lazy engine from `ENGAGEMENT_DB_PASSWORD` / `ENGAGEMENT_DATABASE_URL`) and expose `GET /health/ready` verifying `SELECT 1` via `check_db_ready()`.

- [ ] **Step 5: Run tests and validate Compose config**

Run: `python -m pytest backend/tests/test_engagement_infra.py backend/tests/test_staff_access.py -v` and `docker compose config -q`
Expected: PASS and exit code 0.

- [ ] **Step 6: Commit**

```bash
git add backend/auth_client.py backend/training/clients.py backend/pyproject.toml backend/Dockerfile infra/postgres/init-engagement.sh infra/nginx/default.conf compose.yaml .env.example backend/engagement backend/tests/test_engagement_infra.py
git commit -m "feat(engagement): add shared auth client and engagement service infrastructure"
```

---

### Task 2: Training Outbox Relay & Internal Active-Plan Summary (Wave 1 — Agent A)

**Files:**
- Create: `backend/training/migrations/versions/0008_outbox_delivery.py`
- Modify: `backend/training/visit_models.py:22-30`
- Create: `backend/training/outbox_relay.py`
- Modify: `backend/training/main.py:1-60`
- Test: `backend/tests/test_outbox_relay.py`

**Interfaces:**
- Consumes: `OutboxEvent` in `backend/training/visit_models.py`; `Plan`, `PlanVersion` in `backend/training/models.py`; `Engagement` internal endpoint `POST {ENGAGEMENT_URL}/internal/v1/events/visit-confirmed` with `X-Service-Key` and JSON body `{"event_id", "client_id", "visit_id", "occurred_at"}`.
- Produces:
  - `backend/training/outbox_relay.py`: `dispatch_outbox_batch(db: Session, *, sender: Callable[[dict[str, str]], None] | None = None, batch_size: int = 20, now: datetime | None = None) -> int` and `run_outbox_relay(stop_event: asyncio.Event, interval_seconds: float) -> None` started/stopped cleanly inside `training_lifespan`.
  - `Training` internal route: `GET /internal/v1/clients/{client_id}/active-plan-summary` (`Depends(internal)`) returning `{"has_current_plan": bool, "plan_version_id": UUID | None}`.

- [ ] **Step 1: Write the failing tests**

Create `backend/tests/test_outbox_relay.py`:
```python
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.training.outbox_relay import dispatch_outbox_batch
from backend.training.visit_models import OutboxEvent, Visit


def test_dispatch_outbox_marks_delivered_and_skips_on_second_run(training_db):
    # Insert Visit + OutboxEvent, run dispatch_outbox_batch with recording sender
    # Assert sent == 1, row.delivered_at is not None, second run sends 0
    ...


def test_dispatch_outbox_schedules_backoff_on_failure(training_db):
    # Sender raises RuntimeError("engagement down")
    # Assert delivered_at is None, attempt_count == 1, next_attempt_at > now, last_error populated
    # Assert immediate retry before next_attempt_at sends 0, retry after next_attempt_at succeeds
    ...


def test_internal_active_plan_summary_requires_service_key_and_reports_plan(training_client, seeded_active_plan):
    # Without X-Service-Key -> 403
    # With X-Service-Key for client with active plan -> 200 {"has_current_plan": True, "plan_version_id": ...}
    # For client without plan -> 200 {"has_current_plan": False, "plan_version_id": None}
    ...
```
*(Expand assertions directly using the repo's `training_db` / `TestClient` pattern.)*

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_outbox_relay.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.training.outbox_relay'`.

- [ ] **Step 3: Add migration `0008_outbox_delivery.py` and update `OutboxEvent`**

Add columns to `outbox_events`: `delivered_at: DateTime(timezone=True) | None`, `attempt_count: Integer (server_default="0")`, `next_attempt_at: DateTime(timezone=True) (server_default=func.now())`, `last_error: Text | None`, plus partial index `ix_outbox_pending` on `(next_attempt_at, created_at)` `WHERE delivered_at IS NULL`.

- [ ] **Step 4: Implement `backend/training/outbox_relay.py` and wire into `backend/training/main.py`**

- `dispatch_outbox_batch`: query pending `outbox_events` (`delivered_at IS NULL`, `next_attempt_at <= now`) ordered by `created_at` with `.with_for_update(skip_locked=True).limit(batch_size)`. For each row, POST `row.payload` to `{ENGAGEMENT_URL}/internal/v1/events/visit-confirmed` with `internal_headers()` (`timeout=5`); on HTTP 2xx set `delivered_at = now` and `last_error = None`; on error increment `attempt_count`, set capped exponential backoff `next_attempt_at = now + timedelta(seconds=min(300, 2 ** attempt_count))`, store truncated `last_error`.
- Wire background `asyncio.Task` for `run_outbox_relay` inside `training_lifespan` (disabled when `ENGAGEMENT_URL` is unset so unit tests don't spawn network loops) with clean cancellation on shutdown.
- Add `GET /internal/v1/clients/{client_id}/active-plan-summary` (`dependencies=[Depends(internal)]`) in `backend/training/main.py` querying current `PlanVersion` with status in `("active", "paused")`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_outbox_relay.py backend/tests/test_workout_journal.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/training/migrations/versions/0008_outbox_delivery.py backend/training/visit_models.py backend/training/outbox_relay.py backend/training/main.py backend/tests/test_outbox_relay.py
git commit -m "feat(training): add outbox relay for visit.confirmed and internal active plan summary"
```

---

### Task 3: Engagement Core Schema, Clock & Idempotent `visit.confirmed` Ingestion (Wave 1 — Agent B)

**Files:**
- Create: `backend/engagement/migrations/versions/0001_engagement_core.py`
- Create: `backend/engagement/models.py`
- Create: `backend/engagement/clock.py`
- Create: `backend/engagement/ingestion.py`
- Test: `backend/tests/test_engagement_ingestion.py`

**Interfaces:**
- Consumes: `backend.engagement.db.{Base, database}`, `backend.common.{ApiError, internal, internal_headers}`, `Training` internal route `GET {TRAINING_URL}/internal/v1/clients/{client_id}/active-plan-summary`.
- Produces:
  - `backend/engagement/clock.py`: `club_tz() -> ZoneInfo`, `utc_now(override_now: datetime | None = None) -> datetime`, `absence_days(last_visited_at: datetime, now: datetime) -> int`, `next_midnight_utc(after_days: int, from_dt: datetime) -> datetime`, `make_period_key(visited_at: datetime, visit_id: UUID) -> str`.
  - `backend/engagement/models.py`: SQLAlchemy 2.0 models `ProcessedEvent`, `ActivitySummary`, `DeliveryPreference`, `Campaign`, `Message`, `DeliveryAttempt`.
  - `backend/engagement/ingestion.py`: `router` with `POST /internal/v1/events/visit-confirmed` (`Depends(internal)`), plus service function `ingest_visit_confirmed(db: Session, event: VisitConfirmedEvent, *, has_plan_lookup: Callable[[UUID], bool] | None = None, now: datetime | None = None) -> IngestResult`.

- [ ] **Step 1: Write the failing tests (including Review Focus #1 & A09/A11)**

Create `backend/tests/test_engagement_ingestion.py` covering:
1. `test_ingest_visit_creates_summary_and_records_event`: first `visit.confirmed` creates `ActivitySummary` with `last_visited_at`, `absence_period_key`, and indexed `next_check_at`.
2. `test_duplicate_event_id_is_idempotent`: replaying identical `event_id` returns `status="duplicate"`, `cancelled_count=0`, no duplicate rows.
3. `test_late_out_of_order_visit_does_not_rollback_or_resurrect_cancelled` (**Review Focus #1**): after a newer visit cancels a queued message for period 1, delivering an older `occurred_at` (new `event_id`) returns `status="processed"`, preserves the newer `last_visited_at` and `absence_period_key`, and keeps the cancelled message `cancelled`.
4. `test_newer_visit_cancels_queued_messages_and_preserves_sent_history` (**A11**): when client has one `queued` and one `sent` message for an older period, a newer visit sets only the `queued` one to `cancelled` (`cancel_reason="RETURN_VISIT_CONFIRMED"`) and leaves `sent` untouched.
5. `test_return_after_break_with_active_plan_creates_plan_review_message` (**A11**): when `absence_days(previous_visit, new_visit) >= 7` and `has_plan_lookup(client_id)` is `True`, creates one idempotent inbox `Message` (`system_kind="return_plan_review"`, `action_path="/app/plans/current"`, `status="sent"`). When `has_plan_lookup` is `False` or break `< 7` days, creates none.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_ingestion.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `clock.py`, `models.py`, and Alembic migration `0001_engagement_core.py`**

Key schema constraints in `models.py` + `0001_engagement_core.py`:
- `processed_events`: `event_id (PK UUID)`, `event_type (Text)`, `processed_at (DateTime tz)`.
- `activity_summaries`: `client_id (PK UUID)`, `last_visit_id (UUID)`, `last_visited_at (DateTime tz)`, `absence_period_key (Text)`, `risk_score (Float nullable)`, `next_check_at (DateTime tz, indexed: ix_activity_summaries_next_check)`.
- `delivery_preferences`: `client_id (PK UUID)`, `inbox_enabled (Boolean default True)`, `email_enabled (Boolean default False)`, `email_address (String(254) nullable)`, `updated_at (DateTime tz)`.
- `campaigns`: `id (PK UUID)`, `name (String(160))`, `status (String(20) default "active")`, `absence_days_threshold (Integer >= 1, default 14)`, `channels (JSONB list[str])`, `subject_template (String(200))`, `body_template (Text)`, `action_path (String(120) nullable)`, `created_at`, `updated_at`.
- `messages`: `id (PK UUID)`, `client_id (UUID, indexed)`, `campaign_id (UUID FK campaigns.id nullable)`, `system_kind (String(40) nullable)`, `channel (String(16))`, `absence_period_key (Text)`, `status (String(20))` (`queued|sent|cancelled|failed|uncertain`), `subject (String(200))`, `body (Text)`, `action_path (String(120) nullable)`, `reason_code (String(64))`, `cancel_reason (String(64) nullable)`, `read_at (DateTime tz nullable)`, `sent_at (DateTime tz nullable)`, `created_at (DateTime tz)`.
  - Unique partial index `uq_messages_campaign_logical` on `(client_id, campaign_id, channel, absence_period_key) WHERE campaign_id IS NOT NULL`.
  - Unique partial index `uq_messages_system_logical` on `(client_id, system_kind, channel, absence_period_key) WHERE system_kind IS NOT NULL`.
- `delivery_attempts`: `id (PK UUID)`, `message_id (UUID FK messages.id, indexed)`, `channel (String(16))`, `status (String(20))` (`succeeded|failed|uncertain`), `error_message (Text nullable)`, `attempted_at (DateTime tz)`.

- [ ] **Step 4: Implement `backend/engagement/ingestion.py`**

Use PostgreSQL `insert(ProcessedEvent).on_conflict_do_nothing()` inside a transaction; lock `ActivitySummary` row (`with_for_update`) when updating; update `last_visited_at` & `absence_period_key` only when `summary is None or event.occurred_at > summary.last_visited_at`; cancel only `status == "queued"` messages with `absence_period_key != new_key`; query `Training` `/internal/v1/clients/{client_id}/active-plan-summary` (gracefully skipping prompt if `Training` returns error rather than failing visit ingestion) to create the `return_plan_review` inbox message on break `>= RETURN_BREAK_DAYS` (default `7`).

- [ ] **Step 5: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_ingestion.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/engagement/clock.py backend/engagement/models.py backend/engagement/ingestion.py backend/engagement/migrations/versions/0001_engagement_core.py backend/tests/test_engagement_ingestion.py
git commit -m "feat(engagement): add engagement_db schema and idempotent visit.confirmed ingestion"
```

---

### Task 4: Vue 3 Client Messages & Staff Engagement Screens + Mocked Playwright Tests (Wave 1 — Agent C)

**Files:**
- Create: `src/MessagesView.vue`
- Create: `src/StaffCampaignsView.vue`
- Create: `src/StaffDeliveriesView.vue`
- Modify: `src/router.js:1-29`
- Modify: `src/CurrentPlanView.vue` (add link to `/app/messages`)
- Modify: `src/ProfileView.vue` (add link to `/app/messages`)
- Modify: `src/StaffVisitsView.vue` (add nav links to `/staff/engagement/campaigns`, `/staff/engagement/deliveries`)
- Modify: `src/StaffReviewsView.vue` (add nav links to `/staff/engagement/campaigns`, `/staff/engagement/deliveries`)
- Test: `tests/browser/engagement-messages.spec.js`
- Test: `tests/browser/staff-engagement.spec.js`

**Interfaces:**
- Consumes (HTTP JSON contract locked in Spec § 4):
  - `GET /api/v1/messages`, `POST /api/v1/messages/:id/read`, `GET/PUT /api/v1/messages/preferences`
  - `GET/POST /api/v1/staff/engagement/campaigns`, `PATCH /api/v1/staff/engagement/campaigns/:id`, `GET /api/v1/staff/engagement/campaigns/:id/audience`, `GET /api/v1/staff/engagement/deliveries?campaign_id=&client_id=&status=`
- Produces:
  - Routes `/app/messages`, `/staff/engagement/campaigns`, `/staff/engagement/deliveries` in `src/router.js`.

- [ ] **Step 1: Write the failing mocked Playwright tests**

Create `tests/browser/engagement-messages.spec.js`:
- Empty state with `has_history: false` renders `"У вас пока нет сообщений"`; `has_history: true` with 0 unread renders `"Новых сообщений пока нет"`.
- Clicking a message marks it read (`POST /api/v1/messages/:id/read`); clicking an action link (`action_path: "/app/plans/current"`) navigates to `/app/plans/current`.
- Updating email & toggling channels sends `PUT /api/v1/messages/preferences` and shows saved status; 401 redirects to `/app/login`; network error shows retry button.

Create `tests/browser/staff-engagement.spec.js`:
- Campaign list empty state (`"Кампаний пока нет"`), creating a 14-day campaign, toggling pause/resume (`PATCH`), previewing audience (shows inclusion reason + separate early-signal badge, and empty audience state `"Подходящих получателей пока нет"`).
- Deliveries list filters by campaign/status (`queued`, `sent`, `cancelled`, `failed`, `uncertain`), opens attempt/error details, and shows `"По выбранным условиям отправок нет"` when empty.

- [ ] **Step 2: Run Playwright tests to verify they fail**

Run: `npx playwright test tests/browser/engagement-messages.spec.js tests/browser/staff-engagement.spec.js`
Expected: FAIL (routes redirect to `/`).

- [ ] **Step 3: Implement `MessagesView.vue`, `StaffCampaignsView.vue`, `StaffDeliveriesView.vue`, and wire `router.js` + nav links**

Reuse existing `.cabinet`, `.form-panel`, `.form-actions`, `[role="alert"]`, `[role="status"]` classes from `src/App.vue` and `api()` from `src/api/client.js` (zero extra CSS frameworks or dependencies). Follow exact copy strings from `UX_SCREEN_MAP.md` §§ 2–3.

- [ ] **Step 4: Run Playwright tests and Vite build**

Run: `npx playwright test tests/browser/engagement-messages.spec.js tests/browser/staff-engagement.spec.js` and `npm run build`
Expected: PASS and clean build.

- [ ] **Step 5: Commit**

```bash
git add src/MessagesView.vue src/StaffCampaignsView.vue src/StaffDeliveriesView.vue src/router.js src/CurrentPlanView.vue src/ProfileView.vue src/StaffVisitsView.vue src/StaffReviewsView.vue tests/browser/engagement-messages.spec.js tests/browser/staff-engagement.spec.js
git commit -m "feat(ui): add client messages and staff engagement campaign/delivery views"
```

---

### Task 5: Campaign Engine, Celery Beat/Worker & SMTP Mailpit Delivery (Wave 2 — Agent B1)

**Files:**
- Create: `backend/engagement/campaigns.py`
- Create: `backend/engagement/mailer.py`
- Create: `backend/engagement/celery_app.py`
- Create: `backend/engagement/tasks.py`
- Test: `backend/tests/test_engagement_campaigns.py`
- Test: `backend/tests/test_engagement_delivery.py`

**Interfaces:**
- Consumes: `backend.engagement.models.*`, `backend.engagement.clock.*`, `backend.engagement.db.session_factory`.
- Produces:
  - `backend/engagement/campaigns.py`: `AudienceCandidate`, `is_early_owl_signal(days_absent: int, risk_score: float | None) -> bool`, `preview_campaign_audience(db: Session, campaign: Campaign, *, allowed_client_ids: set[UUID] | None = None, now: datetime | None = None) -> list[AudienceCandidate]`, `queue_due_campaign_messages(db: Session, *, now: datetime | None = None) -> list[UUID]`, `deliver_message_now(db: Session, message_id: UUID, *, send_email: Callable[[str, str, str], None] | None = None, now: datetime | None = None) -> str`.
  - `backend/engagement/mailer.py`: `UncertainDeliveryError`, `send_smtp_email(to_address: str, subject: str, body: str) -> None`.
  - `backend/engagement/celery_app.py`: `celery_app` configured with `REDIS_URL`, JSON serialization, `beat_schedule` running `engagement.dispatch_due_campaigns` every `ENGAGEMENT_BEAT_INTERVAL_SECONDS`.
  - `backend/engagement/tasks.py`: Celery tasks `dispatch_due_campaigns(now_iso: str | None = None)` and `deliver_message(message_id: str, now_iso: str | None = None)`.

- [ ] **Step 1: Write the failing tests (including Review Focus #2, #3, #4 & A10)**

Create `backend/tests/test_engagement_campaigns.py`:
1. `test_early_owl_signal_does_not_trigger_14_day_campaign` (**Review Focus #4 & A10**): client absent 7 days with `risk_score = 0.50` has `early_signal=True` in preview, but `queue_due_campaign_messages` queues `0` messages for a 14-day campaign.
2. `test_14_day_campaign_creates_unique_logical_message_and_ignores_repeats` (**A10**): client absent 14 days gets 1 inbox + 1 email message (when both channels enabled); running `queue_due_campaign_messages` twice creates 0 duplicates.
3. `test_paused_campaign_and_disabled_channel_queue_nothing` (**A10**): paused campaign queues 0; client with `email_enabled=False` or `email_address=None` gets only inbox, never email.
4. `test_only_due_next_check_at_summaries_are_scanned`: summary with `next_check_at > now` is skipped without scanning full history; after checking, `next_check_at` advances to the next relevant day boundary.

Create `backend/tests/test_engagement_delivery.py`:
1. `test_worker_cancels_when_fresh_visit_or_pause_happened_before_send` (**Review Focus #2**): queue a message for period 1, then either ingest a newer visit (period 2) OR pause the campaign, then invoke `deliver_message_now`: assert status becomes `"cancelled"` and `send_email` was NEVER called.
2. `test_smtp_uncertain_disconnect_records_uncertain_status` (**Review Focus #3**): `send_email` raises `UncertainDeliveryError`; assert `Message.status == "uncertain"` and `DeliveryAttempt(status="uncertain")` is saved.
3. `test_inbox_and_email_success_mark_sent_with_attempt`: inbox transitions to `"sent"` with `sent_at`; email calls `send_email`, records `DeliveryAttempt(status="succeeded")`, transitions `Message.status == "sent"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_campaigns.py backend/tests/test_engagement_delivery.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `campaigns.py`, `mailer.py`, `celery_app.py`, `tasks.py`**

- `campaigns.py`: `queue_due_campaign_messages` queries `ActivitySummary.next_check_at <= now` (indexed), evaluates active campaigns, inserts `Message` rows via PostgreSQL `insert(...).on_conflict_do_nothing()`, and updates `next_check_at` to the earliest upcoming threshold day (or `+1 day` UTC boundary). `deliver_message_now` locks the `Message` row (`with_for_update`), re-checks `status == "queued"`, `summary.absence_period_key == message.absence_period_key`, `campaign.status == "active"`, and current `DeliveryPreference` before delivering.
- `mailer.py`: stdlib `smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=5)` + `EmailMessage`; wrap `smtplib.SMTPServerDisconnected` and `TimeoutError` during `send_message` into `UncertainDeliveryError`.
- `celery_app.py` & `tasks.py`: `dispatch_due_campaigns` calls `queue_due_campaign_messages` and enqueues `deliver_message.delay(str(mid))` for each newly created message ID.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_campaigns.py backend/tests/test_engagement_delivery.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/campaigns.py backend/engagement/mailer.py backend/engagement/celery_app.py backend/engagement/tasks.py backend/tests/test_engagement_campaigns.py backend/tests/test_engagement_delivery.py
git commit -m "feat(engagement): add campaign engine, Celery Beat/Worker tasks, and Mailpit SMTP mailer"
```

---

### Task 6: Client Messages & Delivery Preferences API (Wave 2 — Agent B2)

**Files:**
- Create: `backend/engagement/messages_api.py`
- Test: `backend/tests/test_engagement_messages_api.py`

**Interfaces:**
- Consumes: `backend.auth_client.check_session`, `backend.engagement.db.database`, `backend.engagement.models.{DeliveryPreference, Message}`.
- Produces:
  - `backend/engagement/messages_api.py`: `router` with prefix `/api/v1/messages`:
    - `GET /api/v1/messages` → `MessageListResponse(items, unread_count, has_history)` (returns only `channel == "inbox"` and `status == "sent"` messages belonging to `actor_id`, newest first)
    - `POST /api/v1/messages/{message_id}/read` → `MessageItem` (`404` if not found or belongs to another client)
    - `GET /api/v1/messages/preferences` → `PreferenceResponse(inbox_enabled, email_enabled, email_address)` (defaults to `True, False, None` if no row yet)
    - `PUT /api/v1/messages/preferences` → `PreferenceResponse` (validates `email_address` non-empty and valid `local@domain` format whenever `email_enabled=True`, else `422 INVALID_INPUT`).

- [ ] **Step 1: Write the failing tests (including Review Focus #5 & A01)**

Create `backend/tests/test_engagement_messages_api.py`:
1. `test_client_sees_only_own_sent_inbox_messages`: queued/cancelled/email messages and other clients' messages are excluded; `unread_count` and `has_history` reflect client's inbox history.
2. `test_mark_read_rejects_other_client_message_with_404` (**Review Focus #5**): Client A calling `POST /api/v1/messages/{client_b_msg_id}/read` returns `404 NOT_FOUND`.
3. `test_preferences_default_and_validation`: `GET` returns default `{inbox_enabled: True, email_enabled: False, email_address: None}`; `PUT` with `email_enabled=True` and empty/invalid email returns `422 INVALID_INPUT`; valid email persists and reads back.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_messages_api.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/engagement/messages_api.py`**

Implement Pydantic v2 strict models (`ConfigDict(extra="forbid")`), `check_session` dependency, and PostgreSQL upsert (`insert(...).on_conflict_do_update`) for `PUT /preferences`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_messages_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/messages_api.py backend/tests/test_engagement_messages_api.py
git commit -m "feat(engagement): add client inbox messages and delivery preferences API"
```

---

### Task 7: Staff Campaigns/Audience/Deliveries API & Wire `engagement/main.py` (Wave 3)

**Files:**
- Create: `backend/engagement/staff_api.py`
- Modify: `backend/engagement/main.py` (include `ingestion.router`, `messages_api.router`, `staff_api.router`)
- Test: `backend/tests/test_engagement_staff_api.py`

**Interfaces:**
- Consumes: `backend.auth_client.{StaffIdentity, check_staff_session, staff_client_ids}`, `backend.engagement.campaigns.preview_campaign_audience`, `backend.engagement.models.{Campaign, DeliveryAttempt, Message}`, `backend.engagement.ingestion.router`, `backend.engagement.messages_api.router`.
- Produces:
  - `backend/engagement/staff_api.py`: `router` with prefix `/api/v1/staff/engagement`:
    - `GET /campaigns`, `POST /campaigns` (201), `PATCH /campaigns/{campaign_id}` (status/threshold/channels/templates)
    - `GET /campaigns/{campaign_id}/audience` (scoped to `set(staff_client_ids(request))`, returns `items` with `client_id`, `days_absent`, `eligible`, `early_signal`, `reason_codes`)
    - `GET /deliveries` (optional filters `campaign_id`, `client_id`, `status`, `limit`, `offset`; strictly scoped to `staff_client_ids(request)`, includes `attempts`).
  - Complete `backend/engagement/main.py` mounting all three routers.

- [ ] **Step 1: Write the failing tests (including Review Focus #5 & A01)**

Create `backend/tests/test_engagement_staff_api.py`:
1. `test_client_role_cannot_access_staff_engagement_routes` (**Review Focus #5**): `role=client` gets `403 FORBIDDEN` on `GET /api/v1/staff/engagement/campaigns` and `/deliveries`.
2. `test_staff_campaign_crud_and_validation`: create 14-day campaign (`201`), reject `absence_days_threshold < 1` or empty `channels` (`422`), pause via `PATCH` (`200`); creating an active campaign or lowering its threshold resets future `ActivitySummary.next_check_at` via `LEAST(next_check_at, now)` so Beat evaluates eligible clients on the next tick without waiting for an older schedule.
3. `test_audience_and_deliveries_are_scoped_to_assigned_clients` (**Review Focus #5**): Staff A assigned only Client 1 sees Client 1 (with `early_signal` / `eligible` reasons) and NEVER sees unassigned Client 2 in `/audience` or `/deliveries`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_staff_api.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `backend/engagement/staff_api.py` and mount all routers in `backend/engagement/main.py`**

Wire `ingestion.router`, `messages_api.router`, and `staff_api.router` into `backend/engagement/main.py`. Validate channel values (`{"inbox", "email"}`) and non-empty templates via Pydantic v2. On creating an active campaign, resuming a paused campaign, or reducing `absence_days_threshold`, run `UPDATE activity_summaries SET next_check_at = LEAST(next_check_at, now)` in the same transaction so Beat picks up newly eligible clients on the next tick.

- [ ] **Step 4: Run all Engagement unit & API tests**

Run: `python -m pytest backend/tests/test_engagement_*.py backend/tests/test_outbox_relay.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/staff_api.py backend/engagement/main.py backend/tests/test_engagement_staff_api.py
git commit -m "feat(engagement): add staff campaigns/deliveries API and wire engagement app"
```

---

### Task 8: End-to-End Live Acceptance (`A09`–`A11`), Mailpit Verification & Docs Update (Wave 4)

**Files:**
- Create: `backend/tests/test_engagement_live.py`
- Create: `tests/browser/engagement-live.spec.js`
- Modify: `README.md` (add Engagement, Mailpit UI URL, and live test command)
- Modify: `docs/project/2026-12-11-project-status.md` (append Slice 3 status note or link)

**Interfaces:**
- Consumes: Running Docker Compose stack (`clients`, `catalog`, `training`, `engagement`, `redis`, `celery-worker`, `celery-beat`, `mailpit`, `gateway`) and Mailpit HTTP API (`http://127.0.0.1:${MAILPIT_PORT:-8025}/api/v1/messages`).
- Produces: Repeatable automated proof of `A09`, `A10`, and `A11` across real PostgreSQL, Redis, Celery, Nginx, Vue 3, and Mailpit.

- [ ] **Step 1: Write `backend/tests/test_engagement_live.py` covering `A09`, `A10`, `A11` end-to-end**

Test flow against isolated Compose project (`sportclubai-engagement-test`, port `5194`, Mailpit `8026`):
1. **A09:** Staff confirms a visit dated 15 days ago → `Training` outbox relay automatically delivers `visit.confirmed` to `Engagement` → duplicate/older visit does not overwrite `last_visited_at`.
2. **A10:** Client enables email (`demo@example.test`) in `/api/v1/messages/preferences`; staff creates active 14-day campaign (`inbox` + `email`); trigger `dispatch_due_campaigns` task via `docker compose exec celery-worker` → assert 1 inbox message appears in `GET /api/v1/messages` AND 1 email appears in Mailpit HTTP API; re-running `dispatch_due_campaigns` creates 0 duplicates.
3. **A11:** Queue a reminder for a second period, then staff confirms a fresh visit today → relay delivers `visit.confirmed` → queued reminder becomes `cancelled` in `/api/v1/staff/engagement/deliveries`, earlier sent message stays in history, and client with active plan receives the return-after-break inbox prompt linking to `/app/plans/current`.

- [ ] **Step 2: Write `tests/browser/engagement-live.spec.js`**

Playwright live browser test verifying: staff logs in → creates campaign on `/staff/engagement/campaigns` → confirms visit on `/staff/training/visits` → client logs in → enables email & reads message on `/app/messages` → follows «Пересмотреть план» link to `/app/plans/current` → staff verifies delivery statuses on `/staff/engagement/deliveries`.

- [ ] **Step 3: Run full live verification suite**

Run against isolated project `sportclubai-engagement-test`:
```bash
docker compose -p sportclubai-engagement-test up -d --build --wait
python -m pytest backend/tests -q -rs
npx playwright test
npm run build
docker compose -p sportclubai-engagement-test down
```
Expected: All `pytest`, Playwright, Mailpit, and Vue build checks PASS with 0 failures.

- [ ] **Step 4: Update `README.md` with Engagement & Mailpit run/test instructions**

Document `ENGAGEMENT_DB_PASSWORD`, Mailpit UI (`http://127.0.0.1:8025`), client `/app/messages`, staff `/staff/engagement/campaigns` & `/staff/engagement/deliveries`, and the live test command.

- [ ] **Step 5: Commit**

```bash
git add backend/tests/test_engagement_live.py tests/browser/engagement-live.spec.js README.md
git commit -m "test(engagement): add A09-A11 live integration, Mailpit and Playwright verification"
```
