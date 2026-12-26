# Retention Intelligence, Strategy DSS & Soft-Return Plan Mode (Slice 3.5) — Design Spec

**Date:** 2026-12-15  
**Scope:** Slice 3.5 — Intelligent Client Retention & Soft Return (`SPII v2.2` §§ 6–8, `PRODUCT.md` §§ 4–6, `ACCEPTANCE.md` `A09`–`A11` extensions)  
**Architectural Baseline:** `AI_Trainer_Implementation_Context_Consolidated/AGENTS.md`, `ARCHITECTURE.md`, `PRODUCT.md`, `docs/superpowers/specs/2026-12-14-engagement-and-campaigns-design.md`

---

## 1. Intent & Why

Slice 3 (`Engagement`) closed the operational retention loop: `visit.confirmed` delivery, scheduled 14-day campaigns into Inbox + Mailpit, and cancellation on return. However, four core intelligent capabilities from the project concept (`PRODUCT.md` §§ 4–6, report v2.2 §§ 7–8) remain unimplemented in runtime code:
1. Explicit attendance lifecycle states (`ActiveStatus`, `SleepingStatus`, `ReturningClient`) plus explicit handling of assigned clients who have **no confirmed visits yet** (`PRODUCT.md:52`).
2. Auditable `risk_score` management and Bayesian risk updating on new evidence (report § 7.3.2), decoupled from attendance status transitions (`PRODUCT.md:56`).
3. Multi-criteria Retention Strategy DSS (channel pre-filtering → Pareto dominance → weighted additive scoring with sensitivity analysis and close-call warning, report § 8.3) with reproducible persisted decision snapshots (§ 8.4).
4. Mamdani fuzzy load-factor model (`RPE`, break days $D \to k_{\mathrm{load}}$, report § 7.3.1) wired into a real, safe **`mode="soft_return"`** plan revision flow in `Training` so returning clients can preview and confirm an easier plan version.

### Goals
- Keep strictly within the 4 agreed FastAPI microservices (`clients`, `catalog`, `training`, `engagement`) and 3 PostgreSQL databases (`clients_db`, `training_db`, `engagement_db`).
- Implement explicit attendance status transitions (`active`, `sleeping`, `ReturningClient`) and `no_visits_yet` reporting in `Engagement`.
- Implement deterministic, auditable Bayesian risk update in `Engagement` (`risk_score`, `risk_source`, `risk_model_version`, `risk_updated_at`) without ever mutating attendance status on risk change.
- Implement Retention Strategy DSS (Pareto + weighted sum + sensitivity check + persisted `retention_decisions` snapshots) in `Engagement`, usable by staff to inspect trade-offs and prefill campaigns.
- Implement Mamdani fuzzy load inference (`mamdani_v1_rule_based`, verifying centroid `0.720 ± 0.002` at `RPE=7, D=10`) and **`mode="soft_return"` enabled by default** in `Training`, passing through the exact existing `validate_with_review` and `publication.py` safety gates (0 unsafe publications).
- Expose staff retention intelligence UI inside `/staff/engagement/campaigns` (client retention table with statuses/risk/no-visits, Bayesian risk update form, DSS strategy comparison with weight profile switcher and campaign prefill) and client soft-return UI (`/app/messages` return prompt → `/app/plans/new?mode=soft_return` and `/app/plans/current` button).

### Non-Goals & Anti-Goals
- **Non-goals:** Training ML churn/clustering models (no real historical dataset yet), adding a 5th microservice, adding Android WebView (Slice 4), filling production `supplement.json`/`templates.json`, or adding push/SMS delivery channels.
- **Anti-goals:** Letting Bayesian risk updates alter `current_status`/`previous_status`; bypassing `validate_with_review` or medical contraindication checks during `soft_return`; hiding missing RPE/break data as silent `0`; allowing unavailable channels (`push`) to enter Pareto ranking when filtered out by prototype capabilities; breaking existing `new_plan`, `replace_item`, or `adjust_load` contracts.

---

## 2. Constraints (Verbatim from Project Architecture)

- Four application FastAPI microservices (`clients`, `catalog`, `training`, `engagement`); no 5th analytics service (`AGENTS.md`).
- Three isolated PostgreSQL databases with separate roles (`clients_db`, `training_db`, `engagement_db`); zero cross-DB SQL joins (`ARCHITECTURE.md` § 2).
- `Engagement` owns attendance segmentation, risk snapshots, retention strategy DSS, and decision snapshots; `Training` owns Mamdani load calculation, `soft_return` plan generation, validation, and version publication (`ARCHITECTURE.md` § 4, invariant 5).
- `mode="soft_return"` is **enabled by default** (not gated behind `LOAD_ADJUSTMENT_POLICY=demo` or `PLAN_CATALOG_SOURCE=synthetic`), explicitly tagged `model_source="mamdani_v1_rule_based"`, and requires a valid current `active` plan version plus passing `validate_with_review`.
- Single Nginx public origin; `/internal/` returns `404` publicly; strict client/staff RBAC and `staff_client_ids` scoping (`A01`).
- Python 3.12 stdlib only for Mamdani/Bayes/Pareto math (zero heavy scientific dependencies like `numpy`/`scipy`/`scikit-fuzzy` — pure Python keeps container images lean and deterministic).
- Timezone-aware UTC storage (`datetime.now(timezone.utc)`) and `zoneinfo.ZoneInfo(CLUB_TIMEZONE)` calendar-day math in both `Engagement` and `Training` (`CLUB_TIMEZONE` passed to `training` in `compose.yaml`, `tzdata>=2024.1` in base `backend/pyproject.toml` dependencies).

---

## 3. Approaches Considered

1. **Approach A — Full Modular Slice 3.5 Within Existing Service Boundaries (Selected by User):**
   - `Engagement` adds migration `0002_retention_intelligence.py` (`activity_summaries` status/risk metadata + `retention_decisions` table), `risk.py` (Bayesian updater), `dss.py` (Pareto + weighted scoring + sensitivity), and staff endpoints under `/api/v1/staff/engagement/...`.
   - `Training` adds migration `0009_soft_return.py` (`plan_requests.soft_return_snapshot` + updated mode/status CHECK constraints), `mamdani.py` (pure Python Mamdani engine), `soft_return.py`, and extends `PlanMode` / `plan_requests.py` / `publication.py` with `mode="soft_return"` enabled by default.
   - `Vue 3` adds staff retention/DSS controls in `StaffCampaignsView.vue` (or dedicated sub-component) and client `soft_return` flow in `MessagesView.vue`, `CurrentPlanView.vue`, and `PlanRequestView.vue`.
   - *Trade-off:* Two small reversible migrations (`engagement 0002`, `training 0009`), but delivers every intelligent retention feature from the academic report with full reproducibility and zero architectural drift.
2. **Approach B — Read-Only Analytics Without `soft_return` or Snapshots (Rejected):** Faster, but omits Mamdani runtime integration, safe eased plan versions, and auditable `retention_decisions` snapshots.
3. **Approach C — Separate 5th `analytics` Microservice (Rejected):** Violates the 4-service boundary in `AGENTS.md`.

---

## 4. Detailed Component & Interface Design

### 4.1 Engagement — Attendance Lifecycle & Zero-Visit Visibility (`backend/engagement/`)
- **Migration `0002_retention_intelligence.py` (`down_revision = "0001"`):**
  - Add columns to `activity_summaries`:
    - `current_status: String(20)`, `nullable=False`, `server_default="active"` (`CHECK IN ('active', 'sleeping')`)
    - `previous_status: String(20)`, `nullable=True` (`CHECK IS NULL OR IN ('active', 'sleeping')`)
    - `returning_since: DateTime(timezone=True)`, `nullable=True`
    - `risk_source: String(40)`, `nullable=True`
    - `risk_model_version: String(64)`, `nullable=True`
    - `risk_updated_at: DateTime(timezone=True)`, `nullable=True`
  - Add table `risk_updates` (audit & duplicate-signal protection per `PRODUCT.md:83` and report § 7.3.2):
    - `id: UUID PK`, `client_id: UUID (indexed)`, `staff_id: UUID`, `operation: String(32)` (`set_prior` | `bayesian_update`), `evidence_key: String(160)`, `prior_score: Float nullable`, `posterior_score: Float`, `p_e_given_h: Float nullable`, `p_e_given_not_h: Float nullable`, `evidence_source: String(160)`, `model_version: String(64)`, `created_at: DateTime(timezone=True)`.
    - Unique constraint `uq_risk_updates_client_evidence` on `(client_id, evidence_key)`.
  - Add table `retention_decisions`:
    - `id: UUID PK`, `client_id: UUID (indexed)`, `staff_id: UUID`, `weight_profile: String(40)`, `weights: JSON/JSONB`, `available_channels: JSON/JSONB`, `candidates_snapshot: JSON/JSONB`, `pareto_ids: JSON/JSONB`, `ranked_results: JSON/JSONB`, `recommended_strategy: String(64) nullable`, `close_call: Boolean default False`, `model_version: String(64)`, `created_at: DateTime(timezone=True)`.
- **Status transition rules (matching OWL 2.2):**
  - Effective status for a client with `ActivitySummary` at `now`:
    - If `absence_days(last_visited_at, now) >= 14` (`SLEEPING_DAYS_THRESHOLD`, default `14`): effective `current_status = "sleeping"`.
    - When `queue_due_campaign_messages` runs on a due summary with `days >= 14` and `current_status == "active"`, it persists `previous_status = "active"`, `current_status = "sleeping"`, `returning_since = None`.
    - When `ingest_visit_confirmed` receives a strictly newer visit (`occurred_utc > previous_last_visited_at`):
      - If `summary.current_status == "sleeping"` OR `absence_days(previous_last_visited_at, occurred_utc) >= 14`: set `previous_status = "sleeping"`, `current_status = "active"`, `returning_since = occurred_utc` (this is the exact `ReturningClient` state!).
      - Otherwise (regular visit without long break): set `previous_status = summary.current_status`, `current_status = "active"`, `returning_since = None`.
    - Late/out-of-order visits (`occurred_utc <= previous_last_visited_at`) never change status or `returning_since`.
  - **Zero-visit assigned clients:** In `GET /api/v1/staff/engagement/clients`, `Engagement` fetches `staff_client_ids(request)` from `Clients` and joins in memory with `ActivitySummary` rows. Assigned clients without an `ActivitySummary` row are returned explicitly with `visit_status = "no_visits_yet"`, `days_absent = None`, `current_status = None`, `is_returning = False`, `risk_score = None`.
  - **Return prompt link update:** When `ingestion.py` creates `return_plan_review` (`A11`), keep `action_path = "/app/plans/current"` (or if `has_current_plan` returns `plan_version_id`, set `action_path = f"/app/plans/new?mode=soft_return&base_plan_version_id={plan_version_id}"` — wait: let's keep `action_path = "/app/plans/current"` so existing `A11` tests (`test_engagement_live.py`, `engagement-live.spec.js`, `test_engagement_ingestion.py`) stay 100% green without breaking contracts, AND expose a prominent **«Щадящий возврат»** button directly on `/app/plans/current` AND a secondary link on `/app/messages` when `reason_code == "RETURN_AFTER_BREAK"`!).

### 4.2 Engagement — Bayesian Risk Updating (`backend/engagement/risk.py`)
- Pure function `bayesian_update(prior: float, p_e_given_h: float, p_e_given_not_h: float) -> float`:
  - Validates `0.0 < prior < 1.0`, `0.0 <= p_e_given_h <= 1.0`, `0.0 <= p_e_given_not_h <= 1.0`, and denominator `> 0`.
  - Returns `(p_e_given_h * prior) / (p_e_given_h * prior + p_e_given_not_h * (1.0 - prior))`.
- Preset named evidence signals (`RISK_EVIDENCE_PRESETS`, `MODEL_VERSION = "bayes_v1_reference"`):
  - `return_visit_confirmed`: `p_e_given_h = 0.15`, `p_e_given_not_h = 0.70` (Sidorov `0.85 -> 0.5484`).
  - `contraindication_complaint`: `p_e_given_h = 0.65`, `p_e_given_not_h = 0.20` (Petrov `0.58 -> 0.8178`).
  - `custom`: explicit `p_e_given_h`, `p_e_given_not_h`, and non-empty `evidence_source`.
- Staff endpoint `POST /api/v1/staff/engagement/clients/{client_id}/risk` (`role=staff`, `require_staff_client`):
  - Modes:
    - `operation = "set_prior"`: sets `risk_score` (`0.0..1.0`), `risk_source`, `risk_model_version = "manual_prior_v1"`, `risk_updated_at = utc_now()`, and records a `risk_updates` audit row (`evidence_key = f"prior:{uuid4()}"`).
    - `operation = "bayesian_update"`: requires existing `risk_score` (or explicit `prior` in payload), computes posterior via preset or custom likelihoods, enforces **no duplicate signal reuse** (`PRODUCT.md:83`, report § 7.3.2) via `UNIQUE(client_id, evidence_key)`:
      - For `preset = "return_visit_confirmed"`: default `evidence_key = f"return_visit:{summary.absence_period_key}"` (optional explicit `evidence_ref` overrides).
      - For `preset = "contraindication_complaint"` or `"custom"`: requires non-empty `evidence_ref` (`evidence_key = f"{preset}:{evidence_ref}"`).
      - If `(client_id, evidence_key)` already exists in `risk_updates`, returns `409 DUPLICATE_RISK_SIGNAL` (`"Этот сигнал уже учтён в оценке риска"`) without re-applying Bayes.
      - Otherwise inserts `risk_updates` and updates `activity_summaries` (`risk_score`, `risk_source`, `risk_model_version = "bayes_v1_reference"`, `risk_updated_at = utc_now()`).
  - **Strict invariant:** never modifies `current_status`, `previous_status`, or `returning_since`. Requires existing `ActivitySummary` (if client has `no_visits_yet`, returns `409 NO_CONFIRMED_VISIT`).

### 4.3 Engagement — Retention Strategy DSS (`backend/engagement/dss.py`)
- Strategy catalog (`RETENTION_STRATEGIES`, `DSS_MODEL_VERSION = "retention_dss_v1"`):
  - `Strat_SoftReturnLightPlan`: `scores = {c1_effect: 0.70, c2_profile_fit: 0.90, c3_cost_efficiency: 0.85, c4_low_annoyance: 0.90}`, `supported_channels = ("inbox", "email")`, suggested template subject/body & `action_path = "/app/plans/current"`.
  - `Strat_PersonalCheckIn`: `scores = {c1_effect: 0.75, c2_profile_fit: 0.85, c3_cost_efficiency: 0.40, c4_low_annoyance: 0.80}`, `supported_channels = ("inbox", "email")`.
  - `Strat_MiniChallengeBonus`: `scores = {c1_effect: 0.65, c2_profile_fit: 0.75, c3_cost_efficiency: 0.70, c4_low_annoyance: 0.75}`, `supported_channels = ("inbox", "email")`.
  - `MassPromoPush`: `scores = {c1_effect: 0.25, c2_profile_fit: 0.30, c3_cost_efficiency: 0.95, c4_low_annoyance: 0.40}`, `supported_channels = ("push",)` (external conditional alternative — automatically filtered out BEFORE Pareto when `"push"` is not in available channels, matching report § 8.3!).
- Weight profiles (`WEIGHT_PROFILES`):
  - `balanced`: `(0.40, 0.25, 0.20, 0.15)`
  - `retention_priority`: `(0.75, 0.15, 0.05, 0.05)`
  - `custom`: explicit 4 non-negative weights summing to `1.0 ± 1e-6`.
- Pipeline in `evaluate_retention_strategies(available_channels, weight_profile="balanced", custom_weights=None)`:
  1. **Channel filter:** keep strategies with `set(supported_channels) & set(available_channels)`; record excluded strategies with reason `CHANNEL_UNAVAILABLE`.
  2. **Pareto filter:** drop any strategy dominated by another admissible strategy (`all >=` and `any >` across C1..C4); mark dominated strategies with `pareto = False, dominated_by = [...]`.
  3. **Weighted additive scoring:** compute `score = sum(w_j * c_j)` and per-criterion contributions for every Pareto-optimal strategy; sort descending by `(round(score, 6), strategy_id)`.
  4. **Sensitivity check:** also evaluate alternative profile (`retention_priority` when `balanced` is selected, and vice versa) and flag `close_call = True` whenever `len(ranked) >= 2 and (ranked[0].score - ranked[1].score) < 0.01`, plus `leader_changes_under_alt_weights: bool`.
- Staff endpoints under `/api/v1/staff/engagement`:
  - `GET /clients` → list assigned clients with `client_id`, `visit_status` (`has_visits` | `no_visits_yet`), `last_visited_at`, `days_absent`, `current_status`, `previous_status`, `is_returning`, `returning_since`, `early_signal`, `risk_score`, `risk_source`, `risk_model_version`, `risk_updated_at`, `enabled_channels`.
  - `POST /clients/{client_id}/recommend-strategy` (`require_staff_client`) → runs DSS using client's actually enabled channels from `delivery_preferences` (default `["inbox"]`, plus optional `include_unavailable_demo_channels: bool = False` for academic comparison of `MassPromoPush`), persists a `RetentionDecision` snapshot, and returns full explanation (`decision_id`, `recommended_strategy`, `close_call`, `leader_changes_under_alt_weights`, `pareto_ids`, `ranked`, `excluded`, `suggested_campaign_draft`).
  - `GET /clients/{client_id}/decisions` (`require_staff_client`) → newest persisted `RetentionDecision` snapshots for audit/reproducibility.

### 4.4 Training — Mamdani Fuzzy Model & `mode="soft_return"` (`backend/training/`)
- **Pure Python Mamdani engine (`backend/training/mamdani.py`):**
  - `MAMDANI_MODEL_VERSION = "mamdani_v1_rule_based"`.
  - `evaluate_mamdani(rpe: int, break_days: int) -> MamdaniResult`:
    - Validates `1 <= rpe <= 10`, `break_days >= 0` (clamps `d_eff = min(break_days, 30)` for membership evaluation while preserving raw `break_days` in metadata).
    - Exact membership functions & 9 rules from report v2.2 § 7.3.1 (lines 372–380).
    - `min` implication, `max` aggregation, numerical centroid over 601 evenly spaced points on `[0.50, 1.10]` (`step = 0.001`).
    - Returns `MamdaniResult(k_load: float, rpe: int, break_days: int, effective_break_days: int, rpe_memberships: dict, break_memberships: dict, activated_rules: list[dict], model_version: str)`.
    - Exact anchor: `evaluate_mamdani(rpe=7, break_days=10).k_load` is `0.720 ± 0.002`.
- **Contract & Migration (`backend/plan_contract.py`, `backend/training/migrations/versions/0009_soft_return.py`):**
  - `PlanMode = Literal["new_plan", "replace_item", "adjust_load", "soft_return"]`.
  - `GenerateRequest` accepts `mode="soft_return"`, `base_plan_version_id: UUID`, optional `break_days: int | None = Field(default=None, ge=1, le=365)`, optional `rpe: int | None = Field(default=None, ge=1, le=10)` (and requires `item_id is None`, `workout_id is None`).
  - `SoftReturnDetails` model: `model_version`, `base_version_no`, `break_days`, `break_days_source` (`"explicit" | "confirmed_visits"`), `rpe`, `rpe_source` (`"explicit" | "latest_workout" | "default_neutral"`), `k_load`, `activated_rules`, `reason_codes`, `changes: list[LoadChange]`.
  - `PlanRequestResult` adds `soft_return: SoftReturnDetails | None = None`.
  - Migration `0009_soft_return.py` (`down_revision = "0008"`): adds `soft_return_snapshot: JSONB nullable` to `plan_requests`, updates `ck_plan_request_mode_fields` (allowing `mode = 'soft_return' AND base_plan_version_id IS NOT NULL AND item_id IS NULL AND workout_id IS NULL AND load_adjustment_snapshot IS NULL AND soft_return_snapshot IS NOT NULL`) and `plan_requests_result_status_check` (mirroring `adjust_load`: `mode IN ('adjust_load', 'soft_return') AND result_status IN ('options_ready', 'no_options', 'needs_info')`), with safe downgrade check if `soft_return` rows exist. `PlanRequestResult.check_outcome` in `backend/plan_contract.py` mirrors `adjust_load` for `soft_return` (`review=None`, allows `options_ready | no_options | needs_info`).
- **Soft-return calculation & publication (`backend/training/soft_return.py`, `plan_requests.py`, `publication.py`):**
  - Enabled by default (no `LOAD_ADJUSTMENT_POLICY=demo` gate and no synthetic-only restriction!).
  - `require_soft_return_base(db, actor, base_plan_version_id)`: requires current active `PlanVersion` owned by `actor` (else `404` or `409 STALE_OPTIONS`).
  - Resolves `break_days` using `CLUB_TIMEZONE` calendar days (identical to `Engagement`):
    - If explicitly provided in request → `break_days_source = "explicit"`.
    - Otherwise inspects client's latest 2 confirmed visits in `Training.visits` (`ORDER BY visited_at DESC, id DESC LIMIT 2`):
      - 0 visits → `result_status = "needs_info"`, `reason_codes = ["BREAK_DAYS_REQUIRED"]`.
      - Let `since_latest = calendar_days(latest.visited_at, now)` and `prior_gap = calendar_days(prior.visited_at, latest.visited_at)` (if 2nd visit exists).
      - If `since_latest >= 1`: use `break_days = since_latest` (`break_days_source = "confirmed_visits"`, pre-return or ongoing break).
      - Else (`since_latest == 0`, return visit confirmed today) and `prior_gap >= 1`: use `break_days = prior_gap` (`break_days_source = "confirmed_visits"`, exact break just returned from in `A11`).
      - Else → `result_status = "needs_info"`, `reason_codes = ["BREAK_DAYS_REQUIRED"]` (never silently assumes `0`).
  - Resolves `rpe`:
    - Explicit `rpe` → `"explicit"`; else latest `WorkoutSession.rpe` on `base_plan_version_id` (within 14 days) if non-null → `"latest_workout"`; else neutral `rpe = 5` → `"default_neutral"` (explicitly shown in UI!).
  - Scales ONLY `duration_seconds` (for `kind="timed"`) or `reps` (for `kind="reps"`) across ALL positions of the current plan when `k_load < 1.0`: `reduced = max(1, int(val * k_load))` (floor, min 1; `sets` remains unchanged, matching `reduce_prescription` in `load_adjustment.py` so `k_load` is never squared).
    - If `k_load >= 1.0`: returns `result_status = "no_options"`, `reason_codes = ["NO_SOFT_RETURN_REDUCTION_NEEDED"]`.
    - If `k_load < 1.0` yields `changes == []` (e.g. all positions already at `1`): returns `result_status = "no_options"`, `reason_codes = ["NO_ADJUSTABLE_LOAD"]` (never publishes an unchanged version).
  - Runs `validate_with_review(db, inputs, sessions)` — if `validation.result != "passed"` (`"conflict"` or `"not_eligible"`), returns `result_status = "no_options"`, `review = None`, and appends `validation.reason_codes` into `soft_return.reason_codes` (matching `adjust_load`, 0 unsafe publications!).
  - Publication (`publication.py`): `check_publication_base` verifies `base_plan_version_id` is still the current `active` plan version (else `409 STALE_OPTIONS`), then reuses `persist_version` identically to `adjust_load` / `replace_item`!

### 4.5 Frontend Vue 3 (`src/`)
- **Staff Retention & DSS panel (inside `/staff/engagement/campaigns` via focused child component `src/StaffRetentionPanel.vue` so `StaffCampaignsView.vue` stays compact and maintainable!):**
  - Displays assigned clients from `GET /api/v1/staff/engagement/clients` with status badges (`Активен`, `Спящий`, `Вернулся после перерыва`, `Нет подтверждённых визитов`), days absent, `risk_score` (or «Не задан»), and early OWL signal.
  - Inline Bayesian risk update controls (`set_prior` / `return_visit_confirmed` / `contraindication_complaint`).
  - «Подобрать стратегию (СППР)» button → calls `POST /api/v1/staff/engagement/clients/{id}/recommend-strategy`, shows Pareto-optimal ranked strategies with C1–C4 contributions, weight profile toggle (`Базовые` vs `Приоритет возврата`), close-call warning banner when top-2 delta `< 0.01`, and «Подставить в форму кампании» button that prefills campaign subject/body!
- **Client Soft-Return flow (`src/CurrentPlanView.vue`, `src/PlanRequestView.vue`, `src/MessagesView.vue`):**
  - On `/app/plans/current` (when current plan is `active`): adds button **«Щадящий возврат после перерыва»** navigating to `/app/plans/new?mode=soft_return&base_plan_version_id=<id>`.
  - On `/app/plan-requests` (`PlanRequestView.vue`): handles `mode=soft_return` query param — lets client enter/confirm `break_days` and optional `rpe` (1–10), calls `POST /api/v1/plans/requests` (`mode="soft_return"`), renders Mamdani explanation (`k_load`, `model_version`, `rpe_source`, before/after `changes`), and lets client confirm via existing «Подтвердить план» button!

---

## 5. What's Left to the Builder

- Exact CSS spacing/badge styling matching existing `.cabinet` / `.form-panel` tokens in `src/App.vue`.
- Internal helper decomposition inside `mamdani.py`, `dss.py`, `risk.py`, and `soft_return.py`.
- Exact SQLite/PostgreSQL test fixtures mirroring existing `backend/tests/test_engagement_*.py` and `test_load_adjustment_*.py`.

---

## 6. Verification Strategy

- Pure unit tests for Mamdani (`RPE=7, D=10 → 0.720 ± 0.002`, boundary/monotonicity), Bayesian update (`0.85 → 0.548`, `0.58 → 0.818`, invalid bounds), and Retention DSS (Pareto dominance removing `Strat_MiniChallengeBonus`, channel filter removing `MassPromoPush`, `0.8100` balanced leader, `0.7500 vs 0.7475` leader swap + `close_call=True`).
- API & DB tests for `engagement` `0002` + `training` `0009` migrations, attendance status transitions (`active → sleeping → ReturningClient`, `no_visits_yet`), RBAC scoping, `soft_return` generation + `validate_with_review` rejection on conflict + idempotent publication.
- Mocked Playwright tests for `StaffRetentionPanel` and client `soft_return` flow, plus live Docker Compose verification once Docker Desktop is running.
