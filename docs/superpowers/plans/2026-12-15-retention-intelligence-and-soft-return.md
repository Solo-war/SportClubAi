# Retention Intelligence, Strategy DSS & Soft-Return Plan Mode (Slice 3.5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add intelligent retention capabilities across `Engagement` (attendance lifecycle `Active`/`Sleeping`/`ReturningClient` + zero-visit visibility, duplicate-safe Bayesian `risk_score` updating, Pareto/weighted-sum Strategy DSS with persisted snapshots) and `Training` (Mamdani fuzzy load model + default-enabled safe `mode="soft_return"`), with Vue 3 staff and client interfaces.

**Architecture:** Extract shared stdlib calendar-day clock into `backend/clock.py`, keep all retention intelligence inside `backend/engagement/` (`engagement_db`, migration `0002`) and all Mamdani/soft-return plan generation inside `backend/training/` (`training_db`, migration `0009`) reusing the existing `validate_with_review` and `publication.py` safety gates. Zero 5th services, zero cross-DB SQL joins, zero heavy ML/scientific libraries.

**Tech Stack:** Python 3.12 (stdlib `zoneinfo`, `math`), FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, PostgreSQL 16, Vue 3 + Vue Router, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-15-retention-intelligence-and-soft-return-design.md`

## Global Constraints

- Exactly four application FastAPI microservices (`clients`, `catalog`, `training`, `engagement`); no 5th analytics service (`AGENTS.md`).
- Three isolated PostgreSQL databases with separate roles (`clients_db`, `training_db`, `engagement_db`); zero cross-DB SQL joins (`ARCHITECTURE.md` § 2).
- `Engagement` owns attendance statuses, risk snapshots/updates, retention strategy DSS, and `retention_decisions`; `Training` owns Mamdani fuzzy math and `soft_return` plan generation/publication (`ARCHITECTURE.md` § 4, invariant 5).
- `mode="soft_return"` is enabled by default (not gated by `LOAD_ADJUSTMENT_POLICY` or `PLAN_CATALOG_SOURCE`), tagged `model_source="mamdani_v1_rule_based"`, scales only `duration_seconds` or `reps` (never `sets`), and requires passing `validate_with_review` before publication.
- Pure Python 3.12 stdlib math for Mamdani, Bayes, and Pareto/AHP (no `numpy`/`scipy`/`scikit-fuzzy`); `tzdata>=2024.1` in base `backend/pyproject.toml` and `CLUB_TIMEZONE` passed to both `engagement` and `training` in `compose.yaml`.
- Timezone-aware UTC storage (`datetime.now(timezone.utc)`) and `zoneinfo.ZoneInfo(CLUB_TIMEZONE)` calendar-day math.
- Strict role & assignment isolation: staff endpoints require `role="staff"` and `staff_client_ids` scoping (`404` on unassigned clients); client endpoints enforce `actor_id` ownership.

## Review Focus

1. **Duplicate Bayesian signal replay (`PRODUCT.md:83`):** Re-submitting `bayesian_update` with the same `evidence_key` (e.g., `return_visit_confirmed` twice in the same `absence_period_key` or duplicate `evidence_ref`) must return `409 DUPLICATE_RISK_SIGNAL` without double-applying Bayes, and risk updates must never mutate `current_status`, `previous_status`, or `returning_since` (pinned in Tasks 2 and 5).
2. **Unavailable channel (`push`) leaking into DSS Pareto ranking:** `MassPromoPush` must be filtered out with `CHANNEL_UNAVAILABLE` before Pareto/scoring when `"push"` is absent from enabled channels; and when top-2 scores differ by `< 0.01` (`0.7500` vs `0.7475`), `close_call=True` is set and UI displays both strategies (pinned in Tasks 3 and 6).
3. **Unsafe `soft_return` publication or paused-plan bypass:** When `validate_with_review != "passed"` (`conflict` or `not_eligible`), `mode="soft_return"` returns `status="no_options"` (`review=None`, 0 options); if base plan version is paused or superseded before `confirm`, publication fails with `409 STALE_OPTIONS` (pinned in Task 4).
4. **Missing `break_days` or no-op scaling in `soft_return`:** Omitted `break_days` with 0 visits (or single visit today with `since_latest == 0`) returns `status="needs_info"` (`BREAK_DAYS_REQUIRED`), never `0`; `k_load >= 1.0` returns `NO_SOFT_RETURN_REDUCTION_NEEDED`; `k_load < 1.0` yielding empty `changes` returns `NO_ADJUSTABLE_LOAD` (pinned in Task 4).
5. **Cross-tenant & staff-assignment isolation on new endpoints (`A01`):** `GET /staff/engagement/clients`, `POST .../risk`, `POST .../recommend-strategy`, `GET .../decisions` reject `role="client"` with `403`, reject unassigned `client_id` with `404`, and include assigned `no_visits_yet` clients without leaking unassigned clients (pinned in Task 5).

## Parallel Execution Waves (1 or Multiple Agents)

| Wave | Tasks | Agents | File Ownership / Isolation | Gate to Start Next Wave |
|---|---|---|---|---|
| **Wave 0** | **Task 1** | 1 agent (Native / sequential) | `backend/clock.py`, `backend/engagement/clock.py`, `backend/pyproject.toml`, `compose.yaml`, `backend/plan_contract.py`, `backend/engagement/models.py`, `backend/engagement/migrations/versions/0002_retention_intelligence.py`, `backend/training/models.py`, `backend/training/migrations/versions/0009_soft_return.py`, `backend/tests/test_slice35_contracts.py` | Both Alembic migrations (`0002`, `0009`) upgrade/downgrade clean, `compose config` exit 0, contract tests green |
| **Wave 1** | **Task 2**, **Task 3**, **Task 4** | Up to 3 agents in parallel (or 1 sequentially) | **T2:** `backend/engagement/{risk.py,ingestion.py,campaigns.py}` + `test_engagement_risk_and_status.py` · **T3:** `backend/engagement/dss.py` + `test_engagement_dss.py` · **T4:** `backend/training/{mamdani.py,soft_return.py,plan_requests.py,publication.py}` + `test_mamdani_and_soft_return.py` (zero overlap!) | T2 & T3 green unlock Task 5; T4 green unlocks final live check |
| **Wave 2** | **Task 5**, **Task 6** | Up to 2 agents in parallel (or 1 sequentially) | **T5:** `backend/engagement/staff_api.py` + `test_engagement_retention_api.py` · **T6:** `src/{StaffRetentionPanel.vue,StaffCampaignsView.vue,CurrentPlanView.vue,PlanRequestView.vue}` + `tests/browser/{retention-dss,soft-return}.spec.js` (zero overlap!) | T5 pytest & T6 Playwright + `vite build` green |
| **Wave 3** | **Task 7** | 1 agent (Native / sequential) | `backend/tests/test_retention_intelligence_live.py`, `README.md`, `docs/project/2026-12-11-project-status.md` | Full pytest, Playwright, `vite build`, and live Compose (when Docker running) green |

---

### Task 1: Shared Calendar Clock, Contracts, Dependencies & Both DB Migrations (Wave 0)

**Files:**
- Create: `backend/clock.py`
- Modify: `backend/engagement/clock.py:1-45`
- Modify: `backend/pyproject.toml:1-12`
- Modify: `compose.yaml:125-150`
- Modify: `backend/plan_contract.py:1-20,203-309`
- Modify: `backend/engagement/models.py:38-160`
- Create: `backend/engagement/migrations/versions/0002_retention_intelligence.py`
- Modify: `backend/training/models.py:13-48`
- Create: `backend/training/migrations/versions/0009_soft_return.py`
- Test: `backend/tests/test_slice35_contracts.py`

**Interfaces:**
- Consumes: `backend.engagement.db.Base`, `backend.training.models.Base`.
- Produces:
  - `backend.clock`: `club_tz() -> ZoneInfo`, `ensure_utc(dt: datetime) -> datetime`, `utc_now(override_now: datetime | None = None) -> datetime`, `calendar_days(earlier: datetime, later: datetime) -> int`, `next_midnight_utc(after_days: int, from_dt: datetime) -> datetime` (re-exported by `backend.engagement.clock` as `absence_days = calendar_days`).
  - `backend.plan_contract`: `PlanMode = Literal["new_plan", "replace_item", "adjust_load", "soft_return"]`, `GenerateRequest` with optional `break_days: int | None = Field(default=None, ge=1, le=365)` and `rpe: int | None = Field(default=None, ge=1, le=10)`, `SoftReturnDetails`, and `PlanRequestResult.soft_return: SoftReturnDetails | None` with updated `check_outcome`.
  - `backend.engagement.models`: updated `ActivitySummary` (`current_status`, `previous_status`, `returning_since`, `risk_source`, `risk_model_version`, `risk_updated_at`), new `RiskUpdate` (`uq_risk_updates_client_evidence`), new `RetentionDecision`.
  - `backend.training.models`: `PlanRequest.soft_return_snapshot` + updated `ck_plan_request_mode_fields` and `plan_requests_result_status_check`.
  - Migrations: `engagement` `0002` (`down_revision = "0001"`), `training` `0009` (`down_revision = "0008"`).

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_slice35_contracts.py` testing:
1. `backend.clock.calendar_days` and `backend.engagement.clock.absence_days` identity & `CLUB_TIMEZONE` day math.
2. `PlanRequestResult` accepts `mode="soft_return"` with `status in ("options_ready", "no_options", "needs_info")`, `review=None`, `soft_return=SoftReturnDetails(...)`, and rejects `review != None` or `options_ready` with empty `changes`.
3. Alembic `engagement` `upgrade head` (`0002`) / `downgrade 0001` / `upgrade head` creates `risk_updates` (`uq_risk_updates_client_evidence`), `retention_decisions`, and new `activity_summaries` columns cleanly.
4. Alembic `training` `upgrade head` (`0009`) / `downgrade 0008` / `upgrade head` adds `soft_return_snapshot`, enforces `ck_plan_request_mode_fields` & `plan_requests_result_status_check`, and blocks downgrade to `0008` if a `soft_return` row exists.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest backend/tests/test_slice35_contracts.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.clock'`.

- [ ] **Step 3: Implement `backend/clock.py`, re-export in `backend/engagement/clock.py`, update `pyproject.toml` and `compose.yaml`**

Move `club_tz`, `ensure_utc`, `utc_now`, `calendar_days`, `next_midnight_utc` into `backend/clock.py`; re-export in `backend/engagement/clock.py` with `absence_days = calendar_days` + `make_period_key`. Move `"tzdata>=2024.1"` into base `dependencies` in `backend/pyproject.toml`. Pass `CLUB_TIMEZONE: ${CLUB_TIMEZONE:-Asia/Novosibirsk}` into `training` in `compose.yaml`.

- [ ] **Step 4: Update `backend/plan_contract.py`, `engagement` `models.py` + `0002`, and `training` `models.py` + `0009`**

- In `backend/plan_contract.py`: extend `PlanMode`, add `break_days` and `rpe` to `GenerateRequest`, define `SoftReturnDetails` (`model_version`, `base_version_no`, `break_days: int | None`, `break_days_source: Literal["explicit", "confirmed_visits"] | None`, `rpe: int | None`, `rpe_source: Literal["explicit", "latest_workout", "default_neutral"] | None`, `k_load: float | None`, `activated_rules: list[dict]`, `reason_codes: list[str]`, `changes: list[LoadChange]`), add `soft_return: SoftReturnDetails | None = Field(default=None, exclude_if=lambda details: details is None)` to `PlanRequestResult` (preserving existing JSON responses verbatim), and update `PlanRequestResult.check_outcome` so `soft_return` mirrors `adjust_load` (`review=None`, `soft_return` required, `load_adjustment=None`, `ready == bool(changes) and len(options) == int(ready)`).
- In `backend/engagement/models.py` + `0002_retention_intelligence.py`: add `ActivitySummary` columns (`current_status`, `previous_status`, `returning_since`, `risk_source`, `risk_model_version`, `risk_updated_at` using `op.batch_alter_table("activity_summaries")` so `upgrade`/`downgrade` work on both SQLite and PostgreSQL), `RiskUpdate`, and `RetentionDecision` (use `JSON().with_variant(JSONB(), "postgresql")`).
- In `backend/training/models.py` + `0009_soft_return.py`: add `soft_return_snapshot` (`JSON().with_variant(JSONB(none_as_null=True), "postgresql")` in ORM, `JSONB()` in PG migration) and update `ck_plan_request_mode_fields` & `plan_requests_result_status_check` (mirroring `0007_load_adjustment.py`, using `op.batch_alter_table("plan_requests")` when dialect is SQLite or verifying PG DDL compilation + ORM constraints cleanly).

- [ ] **Step 5: Run tests and validate Compose config**

Run: `python -m pytest backend/tests/test_slice35_contracts.py backend/tests/test_plan_contract.py backend/tests/test_engagement_ingestion.py -v` and `docker compose -f compose.yaml config -q`
Expected: PASS and exit code 0.

- [ ] **Step 6: Commit**

```bash
git add backend/clock.py backend/engagement/clock.py backend/pyproject.toml compose.yaml backend/plan_contract.py backend/engagement/models.py backend/engagement/migrations/versions/0002_retention_intelligence.py backend/training/models.py backend/training/migrations/versions/0009_soft_return.py backend/tests/test_slice35_contracts.py
git commit -m "feat(retention): add shared clock, soft_return contract, and engagement/training migrations"
```

---

### Task 2: Engagement Attendance Lifecycle & Duplicate-Safe Bayesian Risk (Wave 1 — Agent A)

**Files:**
- Create: `backend/engagement/risk.py`
- Modify: `backend/engagement/ingestion.py:160-235`
- Modify: `backend/engagement/campaigns.py:155-238`
- Test: `backend/tests/test_engagement_risk_and_status.py`

**Interfaces:**
- Consumes: `backend.engagement.models.{ActivitySummary, RiskUpdate}`, `backend.engagement.db.upsert_insert`, `backend.engagement.clock.{absence_days, ensure_utc, utc_now}`.
- Produces:
  - `backend/engagement/risk.py`: `RISK_MODEL_VERSION = "bayes_v1_reference"`, `MANUAL_PRIOR_VERSION = "manual_prior_v1"`, `RISK_EVIDENCE_PRESETS`, `bayesian_update(prior: float, p_e_given_h: float, p_e_given_not_h: float) -> float`, `set_client_risk_prior(db: Session, *, client_id: UUID, staff_id: UUID, prior: float, risk_source: str, now: datetime | None = None) -> RiskUpdateResult`, `apply_bayesian_risk_update(db: Session, *, client_id: UUID, staff_id: UUID, preset: str, evidence_ref: str | None = None, prior: float | None = None, p_e_given_h: float | None = None, p_e_given_not_h: float | None = None, evidence_source: str | None = None, now: datetime | None = None) -> RiskUpdateResult`.
  - `backend/engagement/campaigns.py`: `effective_attendance_status(summary: ActivitySummary, now: datetime) -> tuple[str, bool]` returning `(effective_current_status, is_returning)`.
  - Updated `ingest_visit_confirmed` in `backend/engagement/ingestion.py` transitioning `sleeping -> active` + setting `returning_since` when `summary.current_status == "sleeping"` or `absence_days(previous_last_visited_at, occurred_utc) >= SLEEPING_DAYS_THRESHOLD` (default `14`).

- [ ] **Step 1: Write the failing tests (including Review Focus #1)**

Create `backend/tests/test_engagement_risk_and_status.py` covering:
1. `test_bayesian_update_matches_report_v22_examples`: `bayesian_update(0.85, 0.15, 0.70) == pytest.approx(0.5484, abs=1e-3)` (Sidorov) and `bayesian_update(0.58, 0.65, 0.20) == pytest.approx(0.8178, abs=1e-3)` (Petrov); rejects invalid bounds (`prior <= 0`, `prior >= 1`, zero denominator).
2. `test_duplicate_bayesian_signal_raises_409_and_never_mutates_status` (**Review Focus #1**): set prior `0.85`, apply `return_visit_confirmed` → `0.5484` while `current_status`/`previous_status`/`returning_since` remain unchanged; re-applying `return_visit_confirmed` in the same `absence_period_key` raises `ApiError(409, "DUPLICATE_RISK_SIGNAL", ...)` and leaves `risk_score` at `0.5484`.
3. `test_risk_update_requires_confirmed_visit_baseline`: calling `set_client_risk_prior` or `apply_bayesian_risk_update` for a client without `ActivitySummary` raises `ApiError(409, "NO_CONFIRMED_VISIT", ...)`.
4. `test_attendance_lifecycle_active_sleeping_returning_and_late_visit`: visit 1 (`active`), Beat tick after 14+ days marks `current_status="sleeping", previous_status="active"`; fresh return visit sets `previous_status="sleeping", current_status="active", returning_since=occurred_utc` (`is_returning=True`); late older visit does NOT alter status or `returning_since`; subsequent regular visit 2 days later clears `returning_since` (`is_returning=False`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_risk_and_status.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.engagement.risk'`.

- [ ] **Step 3: Implement `backend/engagement/risk.py` and status transitions in `ingestion.py` & `campaigns.py`**

- `risk.py`: lock `ActivitySummary` row (`with_for_update()`), return `409 NO_CONFIRMED_VISIT` if missing; insert `RiskUpdate` via `upsert_insert(db, RiskUpdate).on_conflict_do_nothing(index_elements=[RiskUpdate.client_id, RiskUpdate.evidence_key]).returning(RiskUpdate.id)` — if `None`, raise `ApiError(409, "DUPLICATE_RISK_SIGNAL", "Этот сигнал уже учтён в оценке риска")`; update ONLY `risk_score`, `risk_source`, `risk_model_version`, `risk_updated_at` on `ActivitySummary`.
- `ingestion.py`: on strictly newer visit (`occurred_utc > previous_last_visited_at`), compute `was_sleeping = summary.current_status == "sleeping" or absence_days(previous_last_visited_at, occurred_utc) >= sleeping_threshold` (default `14`); if `was_sleeping`: `previous_status="sleeping", current_status="active", returning_since=occurred_utc`; else: `previous_status=summary.current_status, current_status="active", returning_since=None`.
- `campaigns.py`: add `effective_attendance_status(summary, now)` (`sleeping` if `days >= 14`, `is_returning = effective_current == "active" and summary.previous_status == "sleeping" and summary.returning_since is not None`); during `queue_due_campaign_messages`, persist `previous_status="active", current_status="sleeping", returning_since=None` when `days >= 14 and summary.current_status == "active"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_risk_and_status.py backend/tests/test_engagement_ingestion.py backend/tests/test_engagement_campaigns.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/risk.py backend/engagement/ingestion.py backend/engagement/campaigns.py backend/tests/test_engagement_risk_and_status.py
git commit -m "feat(engagement): add attendance lifecycle statuses and duplicate-safe Bayesian risk updates"
```

---

### Task 3: Engagement Retention Strategy DSS & Persisted Snapshots (Wave 1 — Agent B)

**Files:**
- Create: `backend/engagement/dss.py`
- Test: `backend/tests/test_engagement_dss.py`

**Interfaces:**
- Consumes: `backend.engagement.models.{DeliveryPreference, RetentionDecision}`, `backend.engagement.clock.utc_now`.
- Produces:
  - `backend/engagement/dss.py`: `DSS_MODEL_VERSION = "retention_dss_v1"`, `WEIGHT_PROFILES`, `RETENTION_STRATEGIES`, `StrategyEvaluation`, `DecisionResult`, `client_enabled_channels(db: Session, client_id: UUID) -> list[str]`, `evaluate_retention_strategies(*, available_channels: Iterable[str], weight_profile: str = "balanced", custom_weights: tuple[float, float, float, float] | None = None) -> DecisionResult`, `recommend_and_save_strategy(db: Session, *, client_id: UUID, staff_id: UUID, weight_profile: str = "balanced", custom_weights: tuple[float, float, float, float] | None = None, include_unavailable_demo_channels: bool = False, now: datetime | None = None) -> tuple[RetentionDecision, DecisionResult]`.

- [ ] **Step 1: Write the failing tests (including Review Focus #2)**

Create `backend/tests/test_engagement_dss.py` covering:
1. `test_unavailable_push_channel_excluded_before_pareto` (**Review Focus #2**): with `available_channels=["inbox", "email"]`, `MassPromoPush` is in `excluded` with `reason_code="CHANNEL_UNAVAILABLE"` and absent from `pareto_ids` and `ranked`.
2. `test_balanced_weights_match_report_v22_sidorov_scores`: `Strat_MiniChallengeBonus` is dominated by `Strat_SoftReturnLightPlan` (`pareto=False`); `Strat_SoftReturnLightPlan` scores `0.8100` (rank 1) and `Strat_PersonalCheckIn` scores `0.7125` (rank 2); `close_call=False`, `leader_changes_under_alt_weights=True`.
3. `test_retention_priority_weights_swap_leader_and_flag_close_call` (**Review Focus #2**): with `weight_profile="retention_priority"` (`0.75, 0.15, 0.05, 0.05`) and `available_channels=["inbox", "email", "push"]`, `Strat_PersonalCheckIn` = `0.7500`, `Strat_SoftReturnLightPlan` = `0.7475`, `MassPromoPush` = `0.3000`, `close_call=True` (delta `0.0025 < 0.01`).
4. `test_no_enabled_channels_returns_empty_ranked_and_none_recommended`: when `available_channels=[]`, all strategies are excluded (`CHANNEL_UNAVAILABLE`), `recommended_strategy=None`, `close_call=False`.
5. `test_recommend_and_save_strategy_persists_reproducible_snapshot`: reads client's `DeliveryPreference` channels (default `["inbox"]`), persists `RetentionDecision` with weights, `pareto_ids`, `ranked_results`, `recommended_strategy`, `close_call`, and `model_version="retention_dss_v1"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_dss.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.engagement.dss'`.

- [ ] **Step 3: Implement `backend/engagement/dss.py`**

Implement pure Python channel pre-filter → Pareto dominance check (`all >=` and `any >`) → weighted additive score + per-criterion contribution breakdown → alternative-profile sensitivity & `close_call` (`< 0.01`) → suggested campaign draft (`name`, `subject_template`, `body_template`, `channels`, `action_path`) → DB persistence into `RetentionDecision`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_dss.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/dss.py backend/tests/test_engagement_dss.py
git commit -m "feat(engagement): add Pareto/weighted-sum retention strategy DSS with persisted snapshots"
```

---

### Task 4: Training Mamdani Fuzzy Engine & Default-Enabled `mode="soft_return"` (Wave 1 — Agent C)

**Files:**
- Create: `backend/training/mamdani.py`
- Create: `backend/training/soft_return.py`
- Modify: `backend/training/plan_requests.py:1-288`
- Modify: `backend/training/publication.py:111-183`
- Test: `backend/tests/test_mamdani_and_soft_return.py`

**Interfaces:**
- Consumes: `backend.clock.{calendar_days, ensure_utc, utc_now}`, `backend.plan_contract.{GenerateRequest, LoadChange, PlanOption, PlanRequestResult, PlanSession, Prescription, SoftReturnDetails, ValidationInputs}`, `backend.training.models.{Plan, PlanOption, PlanRequest, PlanVersion}`, `backend.training.visit_models.Visit`, `backend.training.workout_models.WorkoutSession`, `backend.training.validation.{load_validation_inputs, require_current_context, validate_with_review}`.
- Produces:
  - `backend/training/mamdani.py`: `MAMDANI_MODEL_VERSION = "mamdani_v1_rule_based"`, `MamdaniResult`, `evaluate_mamdani(rpe: int, break_days: int) -> MamdaniResult`.
  - `backend/training/soft_return.py`: `require_soft_return_base(db: Session, actor: UUID, version_id: UUID) -> PlanVersion`, `confirm_soft_return_basis(db: Session, actor: UUID, version_id: UUID) -> None`, `resolve_break_days(db: Session, actor: UUID, explicit_break_days: int | None, now: datetime) -> tuple[int | None, str | None]`, `resolve_rpe(db: Session, actor: UUID, version_id: UUID, explicit_rpe: int | None, now: datetime) -> tuple[int, str]`, `scale_prescription_by_k(prescription: Prescription, k_load: float) -> Prescription`, `calculate_soft_return(...) -> tuple[str, SoftReturnDetails, PlanOption | None]`.
  - `POST /api/v1/plans/requests` supporting `mode="soft_return"` enabled by default and `POST /api/v1/plans/requests/{id}/confirm` publishing a new `PlanVersion` cleanly.

- [ ] **Step 1: Write the failing tests (including Review Focus #3 and #4)**

Create `backend/tests/test_mamdani_and_soft_return.py` covering:
1. `test_mamdani_exact_anchor_rpe7_d10_and_monotonicity`: `evaluate_mamdani(rpe=7, break_days=10).k_load == pytest.approx(0.720, abs=0.002)`; increasing RPE or break_days never increases `k_load`; `break_days=45` clamps cleanly to `effective_break_days=30`; invalid `rpe=0` or `rpe=11` raises `ValueError`.
2. `test_soft_return_enabled_by_default_and_scales_only_reps_or_duration`: with `LOAD_ADJUSTMENT_POLICY` unset and real/synthetic catalog, `mode="soft_return"` (`rpe=7, break_days=10`, `k_load≈0.720`) scales `reps` / `duration_seconds` by `max(1, int(val * k_load))` across ALL plan positions while keeping `sets` unchanged, returning `status="options_ready"` with `soft_return.model_version == "mamdani_v1_rule_based"`.
3. `test_soft_return_resolves_break_days_from_visits_and_returns_needs_info_when_missing` (**Review Focus #4**):
   - 0 visits & omitted `break_days` → `status="needs_info"`, `reason_codes=["BREAK_DAYS_REQUIRED"]`.
   - 2 visits (`-15d` and `today`, `since_latest == 0`, `prior_gap == 15`) → resolves `break_days=15, break_days_source="confirmed_visits"`.
   - 1 visit (`-10d`, `since_latest == 10`) → resolves `break_days=10, break_days_source="confirmed_visits"`.
   - `rpe=2, break_days=2` (`k_load >= 1.0`) → `status="no_options"`, `reason_codes=["NO_SOFT_RETURN_REDUCTION_NEEDED"]`.
   - All positions at `reps=1` with `k_load < 1.0` → `status="no_options"`, `reason_codes=["NO_ADJUSTABLE_LOAD"]`.
4. `test_soft_return_blocks_unsafe_validation_and_paused_confirm` (**Review Focus #3**):
   - When `validate_with_review` returns `conflict` (`KNOWN_CONTRAINDICATION`), `soft_return` returns `status="no_options"`, `review=None`, `options=[]`, `KNOWN_CONTRAINDICATION` in `soft_return.reason_codes`.
   - Confirming a valid `soft_return` option publishes `version_no + 1` and marks old version `superseded`; if base version was paused or superseded before `confirm`, returns `409 STALE_OPTIONS`.
5. `test_mode_fields_invalid_rejects_break_days_or_rpe_on_other_modes`: sending `break_days` or `rpe` on `mode="new_plan"` / `"replace_item"` / `"adjust_load"` returns `422 MODE_FIELDS_INVALID`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_mamdani_and_soft_return.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.training.mamdani'`.

- [ ] **Step 3: Implement `mamdani.py`, `soft_return.py`, and wire `plan_requests.py` + `publication.py`**

- `mamdani.py`: exact trapezoidal/triangular membership functions and 9 rules from report v2.2 § 7.3.1, `min` implication, `max` aggregation, numerical centroid over 601 grid points `[0.50, 1.10]` (`step=0.001`).
- `soft_return.py`: implement `require_soft_return_base`, `confirm_soft_return_basis`, `resolve_break_days` (`CLUB_TIMEZONE` calendar days), `resolve_rpe` (explicit → latest workout within 14d → default `5`), `scale_prescription_by_k` (`duration_seconds` or `reps` only, floor, min 1), and `calculate_soft_return` calling `validate_with_review`.
- `plan_requests.py`: render `soft_return=request.soft_return_snapshot`; reject `break_days`/`rpe` on non-`soft_return` modes; handle `mode="soft_return"` via `generate_soft_return` (same `OperationKey` idempotency + `lock_client` pattern as `generate_adjustment`, without `require_demo_policy()`).
- `publication.py`: add `if request.mode == "soft_return": confirm_soft_return_basis(db, actor, request.base_plan_version_id); return` in `check_publication_base`, and in `confirm_plan` check `require_current_context(inputs)` without synthetic-only restriction.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_mamdani_and_soft_return.py backend/tests/test_plan_requests.py backend/tests/test_plan_publication.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/training/mamdani.py backend/training/soft_return.py backend/training/plan_requests.py backend/training/publication.py backend/tests/test_mamdani_and_soft_return.py
git commit -m "feat(training): add Mamdani fuzzy load model and default-enabled soft_return plan mode"
```

---

### Task 5: Engagement Staff Retention, Risk & Strategy DSS Endpoints (Wave 2 — Agent B1)

**Files:**
- Modify: `backend/engagement/staff_api.py:1-365`
- Test: `backend/tests/test_engagement_retention_api.py`

**Interfaces:**
- Consumes: `backend.auth_client.{check_staff_session, require_staff_client, staff_client_ids}`, `backend.engagement.campaigns.{effective_attendance_status, is_early_owl_signal}`, `backend.engagement.risk.{apply_bayesian_risk_update, set_client_risk_prior}`, `backend.engagement.dss.{client_enabled_channels, recommend_and_save_strategy}`, `backend.engagement.models.{ActivitySummary, RetentionDecision}`.
- Produces (under `/api/v1/staff/engagement`):
  - `GET /clients` → `{"items": [RetentionClientItem, ...]}` (all assigned clients from `staff_client_ids(request)`, including those with `visit_status="no_visits_yet"`).
  - `POST /clients/{client_id}/risk` → `RiskUpdateResponse` (`409 NO_CONFIRMED_VISIT`, `409 DUPLICATE_RISK_SIGNAL`, `404` on unassigned client).
  - `POST /clients/{client_id}/recommend-strategy` → `StrategyRecommendationResponse` (persists `RetentionDecision`, returns `decision_id`, `recommended_strategy`, `close_call`, `leader_changes_under_alt_weights`, `pareto_ids`, `ranked`, `excluded`, `suggested_campaign_draft`).
  - `GET /clients/{client_id}/decisions` → `{"items": [DecisionHistoryItem, ...]}` (newest first, max 20).

- [ ] **Step 1: Write the failing tests (including Review Focus #1 and #5)**

Create `backend/tests/test_engagement_retention_api.py` covering:
1. `test_retention_endpoints_enforce_staff_role_and_assignment_scoping` (**Review Focus #5**): `role="client"` receives `403` on all 4 endpoints; staff receives `404` for an unassigned `client_id` on `/risk`, `/recommend-strategy`, and `/decisions`; `GET /clients` returns assigned clients ONLY (both `has_visits` and `no_visits_yet`).
2. `test_staff_risk_prior_and_bayesian_update_endpoint_blocks_duplicate_signal` (**Review Focus #1**): `set_prior` `0.85` → `200`; `bayesian_update` (`return_visit_confirmed`) → `200` with `0.5484` and unchanged `current_status`; second identical call → `409 DUPLICATE_RISK_SIGNAL`; calling on `no_visits_yet` client → `409 NO_CONFIRMED_VISIT`.
3. `test_recommend_strategy_and_decision_history_endpoints`: runs `balanced` (`Strat_SoftReturnLightPlan`, `0.8100`, `close_call=False`) and `retention_priority` (`Strat_PersonalCheckIn`, `0.7500`, `close_call=True`), excludes `MassPromoPush` unless demo push channel included, and `GET /decisions` returns both persisted snapshots newest first.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest backend/tests/test_engagement_retention_api.py -v`
Expected: FAIL with 404 on new routes.

- [ ] **Step 3: Add the 4 staff retention/risk/DSS endpoints to `backend/engagement/staff_api.py`**

Implement strict Pydantic v2 request/response schemas (`ConfigDict(extra="forbid")`), `require_staff_client(request, client_id)` checks on every single-client route, and clean delegation to `risk.py` & `dss.py`. (Zero Nginx edits needed because `location /api/v1/staff/engagement/` already proxies all paths under `/api/v1/staff/engagement/` to `engagement:8000`!)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest backend/tests/test_engagement_retention_api.py backend/tests/test_engagement_staff_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/engagement/staff_api.py backend/tests/test_engagement_retention_api.py
git commit -m "feat(engagement): add staff retention overview, Bayesian risk, and strategy DSS API"
```

---

### Task 6: Frontend Vue 3 Staff Retention/DSS Panel & Client Soft-Return Flow (Wave 2 — Agent C1)

**Files:**
- Create: `src/StaffRetentionPanel.vue`
- Modify: `src/StaffCampaignsView.vue` (mount `StaffRetentionPanel`, handle `@apply-draft` to prefill campaign form)
- Modify: `src/CurrentPlanView.vue` (add «Щадящий возврат после перерыва» button when `version_status === 'active'`)
- Modify: `src/PlanRequestView.vue` (handle `mode=soft_return` query params, optional `break_days` & `rpe` form, render Mamdani `k_load`/`rpe_source`/`changes`, reuse existing confirm flow)
- Test: `tests/browser/retention-dss.spec.js`
- Test: `tests/browser/soft-return.spec.js`

**Interfaces:**
- Consumes:
  - `GET /api/v1/staff/engagement/clients`, `POST /api/v1/staff/engagement/clients/:id/risk`, `POST /api/v1/staff/engagement/clients/:id/recommend-strategy`
  - `POST /api/v1/plans/requests` (`mode: "soft_return"`), `POST /api/v1/plans/requests/:id/confirm`
- Produces:
  - Staff retention/DSS panel inside `/staff/engagement/campaigns` with one-click campaign draft prefill.
  - Client soft-return flow from `/app/plans/current` → `/app/plans/new?mode=soft_return&base_plan_version_id=:id` → confirm → `/app/plans/current`.

- [ ] **Step 1: Write the failing mocked Playwright tests (including Review Focus #2)**

Create `tests/browser/retention-dss.spec.js`:
- Renders assigned clients with distinct status badges (`Активен`, `Спящий`, `Вернулся после перерыва`, `Нет подтверждённых визитов`), risk score / «Не задан», and early OWL signal.
- Applies Bayesian update (`return_visit_confirmed`) and shows `409 DUPLICATE_RISK_SIGNAL` alert on duplicate attempt.
- Runs «Подобрать стратегию (СППР)» under `balanced` (`Strat_SoftReturnLightPlan`, `0.8100`) and switches to `retention_priority` showing close-call warning banner (`close_call: true`) with both top strategies, then clicks «Подставить в форму кампании» and verifies campaign form subject/body are filled.

Create `tests/browser/soft-return.spec.js`:
- From `/app/plans/current`, clicks «Щадящий возврат после перерыва» → `/app/plans/new?mode=soft_return&base_plan_version_id=...`.
- Submits `break_days=10, rpe=7` → renders Mamdani `k_load: 0.72` (`mamdani_v1_rule_based`), before/after prescription changes, and confirms plan → redirects to `/app/plans/current`.
- Handles `needs_info` (`BREAK_DAYS_REQUIRED`) and `no_options` (`KNOWN_CONTRAINDICATION`) cleanly with Russian explanations and no confirm button.

- [ ] **Step 2: Run Playwright tests to verify they fail**

Run: `npx.cmd playwright test tests/browser/retention-dss.spec.js tests/browser/soft-return.spec.js --workers=1` (against `vite preview`)
Expected: FAIL (UI elements not present).

- [ ] **Step 3: Implement `StaffRetentionPanel.vue` and update `StaffCampaignsView.vue`, `CurrentPlanView.vue`, `PlanRequestView.vue`**

Keep styling 100% consistent with `src/App.vue` (`.cabinet`, `.form-panel`, `.form-actions`, `[role="alert"]`, `[role="status"]`). Add human-readable Russian reason labels for `BREAK_DAYS_REQUIRED`, `NO_SOFT_RETURN_REDUCTION_NEEDED`, `NO_ADJUSTABLE_LOAD`, `DUPLICATE_RISK_SIGNAL`, `NO_CONFIRMED_VISIT`.

- [ ] **Step 4: Run Playwright tests and Vite build**

Run: `npm.cmd run build` and `npx.cmd playwright test tests/browser/retention-dss.spec.js tests/browser/soft-return.spec.js tests/browser/staff-engagement.spec.js tests/browser/engagement-messages.spec.js --workers=1 --reporter=line`
Expected: PASS and clean build.

- [ ] **Step 5: Commit**

```bash
git add src/StaffRetentionPanel.vue src/StaffCampaignsView.vue src/CurrentPlanView.vue src/PlanRequestView.vue tests/browser/retention-dss.spec.js tests/browser/soft-return.spec.js
git commit -m "feat(ui): add staff retention DSS panel and client soft_return plan flow"
```

---

### Task 7: Live Integration Tests & Documentation Sync (Wave 3)

**Files:**
- Create: `backend/tests/test_retention_intelligence_live.py`
- Modify: `README.md` (document Slice 3.5 retention/risk/DSS endpoints and default-enabled `soft_return`)
- Modify: `docs/project/2026-12-11-project-status.md` (append Slice 3.5 status section)

**Interfaces:**
- Consumes: Running Docker Compose stack (`clients`, `catalog`, `training`, `engagement`, `redis`, `celery-worker`, `celery-beat`, `mailpit`, `gateway`) when `MAILPIT_ORIGIN` is set; skips cleanly when offline.
- Produces: Repeatable live proof of Slice 3.5 (`no_visits_yet` → confirmed 15d visit → `sleeping` → Bayesian risk + `409 DUPLICATE_RISK_SIGNAL` → DSS recommendation snapshot → return visit `ReturningClient` → client `soft_return` Mamdani plan published as `version_no = 2`).

- [ ] **Step 1: Write `backend/tests/test_retention_intelligence_live.py`**

Guarded by `pytestmark = pytest.mark.skipif(not os.environ.get("MAILPIT_ORIGIN"), ...)` (matching `test_engagement_live.py`):
- End-to-end live test verifying:
  1. Newly assigned client appears in `GET /api/v1/staff/engagement/clients` as `no_visits_yet`.
  2. Staff confirms 15-day-old visit → relay delivers to `Engagement` → client transitions to `sleeping`; staff sets prior `0.85` → `bayesian_update` (`return_visit_confirmed`) produces `0.5484` without changing status → duplicate call returns `409 DUPLICATE_RISK_SIGNAL`.
  3. Staff runs `POST .../recommend-strategy` under `balanced` and `retention_priority` → persisted in `GET .../decisions`, `close_call=True` on `retention_priority`.
  4. Client publishes v1 plan; staff confirms fresh return visit today → `Engagement` marks `is_returning=True`; client requests `POST /api/v1/plans/requests` (`mode="soft_return"`, omitted `break_days` auto-resolved from confirmed visits `= 15`, `rpe=7`) → confirms option → `GET /api/v1/plans/current` shows `version_no == 2, version_status == "active"` with reduced prescriptions!

- [ ] **Step 2: Update `README.md` and `docs/project/2026-12-11-project-status.md`**

Document Slice 3.5 (`mode="soft_return"` enabled by default, Mamdani `mamdani_v1_rule_based`, Bayesian risk update with duplicate protection, Retention DSS in `/staff/engagement/campaigns`, `engagement` `0002` and `training` `0009` migrations).

- [ ] **Step 3: Run full verification suite**

Run offline unit + Pellet + Playwright + Vite build (and live Compose if Docker Engine is running):
```powershell
$env:PYTHONUTF8 = "1"
python -m pytest backend/tests/test_slice35_contracts.py backend/tests/test_engagement_*.py backend/tests/test_mamdani_and_soft_return.py backend/tests/test_outbox_relay.py backend/tests/test_staff_access.py backend/tests/test_ontology_reasoning.py -v -rs
npm.cmd run build
npx.cmd playwright test tests/browser/retention-dss.spec.js tests/browser/soft-return.spec.js tests/browser/staff-engagement.spec.js tests/browser/engagement-messages.spec.js --workers=1 --reporter=line
```
*(If Docker Desktop is running, also run `docker compose -p sportclubai-engagement-test up -d --build --wait`, `test_retention_intelligence_live.py`, `test_engagement_live.py`, and `down -v`.)*

- [ ] **Step 4: Commit**

```bash
git add backend/tests/test_retention_intelligence_live.py README.md docs/project/2026-12-11-project-status.md
git commit -m "test(retention): add Slice 3.5 live E2E test and update documentation"
```
