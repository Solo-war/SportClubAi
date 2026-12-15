# Engagement Service, Automatic Campaigns & Client Messaging — Design Spec

**Date:** 2026-12-14  
**Scope:** Slice 3 (`A09`, `A10`, `A11`, client/staff access in `A01`, screens from `UX_SCREEN_MAP.md` §§ 2–3)  
**Architectural Baseline:** `AI_Trainer_Implementation_Context_Consolidated/docs/project/ARCHITECTURE.md`, `ACCEPTANCE.md`, `UX_SCREEN_MAP.md`, `OPEN_DECISIONS.md` (D04, D05)

## 1. Intent & Goals

Close the retention loop in `SportClubAi`: when staff confirms a client visit in `Training`, `Training` reliably delivers `visit.confirmed` to the fourth FastAPI microservice (`Engagement`), which tracks client absence periods, automatically runs scheduled absence campaigns via Celery Beat/Worker + Redis into in-app Inbox and Email (Mailpit locally), and cancels pending reminders when the client returns (offering a plan review if they have an active plan).

### Goals
- Introduce the 4th FastAPI microservice (`backend/engagement/`) with its own PostgreSQL database and role (`engagement_db` / `engagement`) and Alembic migration chain.
- Deliver `Training` `outbox_events` (`visit.confirmed`) asynchronously from inside `Training` (no 5th microservice) with retries and `FOR UPDATE SKIP LOCKED`.
- Enforce idempotent event ingestion (`event_id`) and monotonic `last_visited_at` (late visits never roll back newer visit timestamps or reopen old periods).
- Run campaigns **automatically on schedule** via single Celery Beat + Celery Worker + Redis using indexed `next_check_at` scans (never scanning full visit history).
- Keep early OWL signal (`days >= 7` and `risk >= 0.50`) strictly separate from campaign dispatch threshold (e.g., `absence_days_threshold = 14`).
- Guarantee logical delivery uniqueness on `(client_id, campaign_id, channel, absence_period_key)` and pre-send re-verification of visit, period, campaign status, and channel preference.
- Cancel queued reminders on return visit without deleting sent history; create a return-after-break inbox prompt pointing to `/app/plans/current` when the returning client has a current plan (`A11`).
- Expose client UI (`/app/messages`) and staff UI (`/staff/engagement/campaigns`, `/staff/engagement/deliveries`) inside the existing Vue 3 SPA behind Nginx.

### Non-Goals & Anti-Goals
- **Non-goals:** Real production SMTP/DKIM setup, push notifications, SMS, two-way chat, LLM copy generation, churn ML training, Android WebView (Slice 4), filling production `supplement.json`/`templates.json` (separate data approval).
- **Anti-goals:** Cross-database SQL joins, adding an `email` column to `clients_db` when delivery settings belong to `engagement_db`, sending before campaign threshold because of an early OWL signal, re-enabling cancelled messages on event replay, or spinning up a 5th application microservice for outbox relay.

## 2. Constraints (Verbatim from Project Architecture)
- Exactly four application FastAPI microservices: `clients`, `training`, `catalog`, `engagement` (`ARCHITECTURE.md` § 1).
- One PostgreSQL instance, three logical databases with separate roles (`clients_db`, `training_db`, `engagement_db`), `REVOKE CONNECT ... FROM PUBLIC`.
- Single Nginx public origin; `/internal/` returns `404` publicly; internal calls authenticate via `X-Service-Key`.
- Background stack: Redis + single Celery Beat + Celery Worker + Mailpit (local SMTP on port 1025, UI on 8025).
- Python 3.12 stdlib `zoneinfo.ZoneInfo` for club timezone (`CLUB_TIMEZONE`, default `Asia/Novosibirsk`) and `smtplib` for SMTP (no deprecated `pytz`, no extra SMTP libraries).
- Time-aware `DateTime(timezone=True)` everywhere; UTC storage; `datetime.now(timezone.utc)` (never `utcnow()`).
- Strict role isolation: clients access only their own messages/preferences; staff access only campaigns and data for their assigned clients (`staff_client_ids` from `Clients`).

## 3. Approaches Considered

1. **Agreed Target Architecture (Selected):** Dedicated `backend/engagement/` FastAPI service + `engagement_db` + Redis/Celery Beat/Celery Worker/Mailpit + lightweight asyncio outbox relay inside `Training` lifespan + shared `backend/auth_client.py` to avoid duplicating session checks.
   - *Trade-off:* Adds 4 Compose infrastructure containers (`redis`, `celery-worker`, `celery-beat`, `mailpit`) plus `engagement`, but matches `ARCHITECTURE.md` 1:1, satisfies `A09`–`A11` without shortcuts, and keeps each service cleanly bounded.
2. **Polling `Training` directly from `Engagement` (Rejected):** Violates ownership and `ARCHITECTURE.md` § 3 (`Training` owns outbox delivery of `visit.confirmed`).
3. **In-process FastAPI `BackgroundTasks` instead of Celery/Redis (Rejected):** Violates `ARCHITECTURE.md` § 1 (explicitly requires Celery Beat, Celery Worker, Redis) and loses scheduled durability across restarts.

## 4. Locked Contracts & Decisions (D04 / D05 Resolved for Slice 3)

### D04 — Calendar Days, Timezone & First Visit
- Absence days are computed in `CLUB_TIMEZONE` (default `Asia/Novosibirsk`, configurable via env) as whole calendar days: `(now.astimezone(tz).date() - last_visited_at.astimezone(tz).date()).days`.
- Clients with no confirmed visit yet do not enter absence campaigns (only clients with at least one `visit.confirmed` summary).
- `absence_period_key` is deterministically `f"{last_visited_at.astimezone(timezone.utc).isoformat()}:{last_visit_id}"`. Any newer confirmed visit changes `absence_period_key` and cancels all `queued` messages with a different key.
- Early OWL signal (`days >= 7` and `risk_score >= 0.50` when `risk_score` is present) is exposed as `early_signal: bool` in audience preview and reason metadata, and **never** overrides `campaign.absence_days_threshold`.

### D05 — Automatic Campaigns, Channels & Delivery States
- Campaigns run automatically via Celery Beat (`ENGAGEMENT_BEAT_INTERVAL_SECONDS`, default `60`, plus manual/test trigger `dispatch_due_campaigns` task for deterministic testing).
- Campaign statuses: `active`, `paused`. Channels: `inbox`, `email` (subset of `["inbox", "email"]`).
- Client delivery preferences in `engagement_db` (`delivery_preferences`): `inbox_enabled` (default `True`), `email_enabled` (default `False`), `email_address` (nullable `str`, validated format when `email_enabled=True`).
- Message statuses: `queued` → `sent` | `cancelled` | `failed` | `uncertain`.
- `DeliveryAttempt` tracks each external attempt (`succeeded`, `failed`, `uncertain`, `error_message`, `attempted_at`). SMTP timeout/connection drop after `DATA` transitions attempt and message to `uncertain` (never falsely marked `sent` or blindly re-sent).
- Return-after-break (`A11`): when a newer visit arrives and calendar days since previous `last_visited_at` >= `RETURN_BREAK_DAYS` (default `7`), `Engagement` queries `Training` `GET /internal/v1/clients/{client_id}/active-plan-summary`. If `has_current_plan` is `true`, `Engagement` inserts one idempotent `inbox` message (`campaign_id=None`, `system_kind="return_plan_review"`, `action_path="/app/plans/current"`, status `sent`).

### Public & Internal HTTP Routes
- **Training Internal (new):** `GET /internal/v1/clients/{client_id}/active-plan-summary` → `{"has_current_plan": bool, "plan_version_id": UUID | null}` (`X-Service-Key`).
- **Engagement Internal:** `POST /internal/v1/events/visit-confirmed` (`X-Service-Key`) → `{"status": "processed" | "duplicate", "cancelled_count": int, "return_prompt_created": bool}`.
- **Engagement Client (`/api/v1/messages/...`, `role=client`):**
  - `GET /api/v1/messages` → `{"items": [...], "unread_count": int, "has_history": bool}`
  - `POST /api/v1/messages/{message_id}/read` → updated message
  - `GET /api/v1/messages/preferences` → `{"inbox_enabled": bool, "email_enabled": bool, "email_address": str | null}`
  - `PUT /api/v1/messages/preferences` → updated preferences
- **Engagement Staff (`/api/v1/staff/engagement/...`, `role=staff`):**
  - `GET /api/v1/staff/engagement/campaigns` / `POST /api/v1/staff/engagement/campaigns`
  - `PATCH /api/v1/staff/engagement/campaigns/{campaign_id}` (pause/resume/edit threshold/templates/channels)
  - `GET /api/v1/staff/engagement/campaigns/{campaign_id}/audience` (preview eligible assigned clients + reasons + `early_signal`)
  - `GET /api/v1/staff/engagement/deliveries` (filter by `campaign_id`, `client_id`, `status`; scoped to assigned clients; includes attempts & cancel/error reasons)

## 5. Verification Strategy
- Unit + DB tests (`pytest`) per task covering idempotency, late visits, `FOR UPDATE SKIP LOCKED` relay, `next_check_at` scheduling, early-signal vs 14-day threshold, pre-send re-verification, `uncertain` SMTP handling, and client/staff RBAC.
- Mocked Playwright browser tests for `/app/messages`, `/staff/engagement/campaigns`, and `/staff/engagement/deliveries` (loading, empty, error, action states per `UX_SCREEN_MAP.md`).
- Full live Docker Compose + Mailpit acceptance test (`A09`–`A11`) with controlled clock.
