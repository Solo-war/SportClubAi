# SportClubAI — Consolidation & Local Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consolidate the four broken Linux-linked repository copies into one working Windows Git repository without losing any work, then finish all non-deferred local audit tasks (Tasks 6, 7, 9, 11, 12 tail, 17 Kotlin, 18, and 19) to a verified release-candidate SHA.

**Architecture:** Retain the existing four FastAPI services (`clients`, `training`, `catalog`, `engagement`), one PostgreSQL instance with three logical databases, Redis/Celery, Nginx, Vue 3, and the Kotlin Android WebView shell. Keep `SportClubAI/.git` as the single Git database, rescue all unmerged commits and uncommitted Android files onto `feature/audit-completion-2026-12-18`, prune stale Linux worktrees, and run remaining local slices sequentially on shared files.

**Tech Stack:** Git (Windows), Python 3.12, FastAPI, SQLAlchemy/Alembic, PostgreSQL, Redis/Celery, Vue 3, Playwright, Owlready2/Pellet, scikit-learn, Kotlin/AndroidX Health Connect, Docker Compose.

**Spec:** [2026-12-18-audit-completion-design.md](../specs/2026-12-18-audit-completion-design.md), [2026-12-18-audit-completion.md](2026-12-18-audit-completion.md), [progress.md](../../../.superpowers/sdd/2026-12-18-audit-completion/progress.md), and [Аудит_SportClubAI_2026-12-18.md](../../../../Аудит_SportClubAI_2026-12-18.md).

## Global Constraints

- **Explicitly deferred (out of scope for this plan):** Task 8 (real ML data import), Task 13 (Ubuntu 24 HTTPS/production DB roles), Task 14 (TLS SMTP, production backup/restore), Task 15 CI workflow (`.github/workflows/ci.yml`), and Task 20 (real server, real data, physical Android device acceptance). Do not implement or mark these done.
- **Model policy (`AGENTS.md`):** Never use Astra models. Subagent ceiling is `gpt-6.2-sol` with `reasoning_effort` ≤ `high` (`low`/`medium` for routine tasks). Native handles Git consolidation, shared contracts, integration, and final sign-off.
- **Architecture boundaries:** No new ML or auth service; no cross-DB SQL. `clients` owns accounts/roles/consent, `training` owns plans/history/imported activity, `catalog` owns OWL, `engagement` owns campaigns/risk/retention DSS.
- **Data safety:** Never delete old volumes or folders until rescued commits/files are verified on `feature/audit-completion-2026-12-18`. Never push to `origin` or rewrite `main`/`14_12`/`feature/ontology-core` without explicit user approval.
- **Test isolation:** Use `./scripts/check-isolated-stack.sh` with unique `sportclubai-audit-test-*` projects and random secrets. Do not touch existing working volumes or print secrets.
- **Backward compatibility:** Old plan snapshots, legacy replacement v1/v2 artifacts, and `synthetic_v1` manifests remain readable without mutation. ML remains a ranker over already-eligible options; educational data/metrics are explicitly labeled and never presented as clinical validation.

## Review Focus

1. **Windows worktree path repair vs. data loss:** `SportClubAI-ml` and `.audit-worktrees/*` contain uncommitted files created on Linux; running `git worktree prune` or deleting folders before copying/patching destroys the 7 Android Kotlin files and any uncommitted edits in `SportClubAI-ml`. Pin with explicit backup archive + file hash check before pruning (Task 0).
2. **Duplicate/diverged cherry-pick commits:** `audit18/ml-models` (`de20b66`) and `audit18/retention` (`0aa466c`) share parent commits whose equivalents are already on `feature/audit-completion-2026-12-18`. Cherry-picking the whole branch would conflict; cherry-pick only the exact missing commit SHAs (Task 1).
3. **Train/validation leakage and misleading synthetic metrics:** Task 7 evaluation must reject overlapping `client_id` / `request_id` or post-cutoff labels, and must report train-baseline Brier and identical-set Hit@3/NDCG@3 alongside model numbers (Task 3).
4. **AHP/Pareto altering ML replacement order or breaking old snapshots:** Task 9's `rank_plan_options` applies only to `new_plan`; for `replace_item`, ML/fallback order stays untouched and decision fields are informational and optional so old snapshots without `decision` still replay cleanly (Task 4).
5. **Unauthenticated or cross-account Health Connect sync:** Rescued Kotlin files must keep exact-origin HTTPS checks, re-verify `getGrantedPermissions` before read/upload, and never send cookies to foreign hosts or create club visits/workouts on the backend (Task 2).

---

## Execution Ownership Summary

| Task | Owner | Recommended Model | Parallelizable? |
|---|---|---|---|
| Task 0: Backup & Consolidate 4 Copies into 1 Repo | **Native** | current session | No (prerequisite) |
| Task 1: Integrate Rescued Task 6 & Task 11 Benchmark | **Native** | current session | No (shared repo state) |
| Task 2: Integrate & Verify Rescued Task 17 Kotlin Files | Android Agent (or Native) | `gpt-6.2-sol medium` | Yes, after Task 0 |
| Task 3: Task 7 — ML Evaluation & Mamdani/Bayes Bounds | ML Agent | `gpt-6.2-sol medium` | Yes, after Task 1 (separate files from Task 4) |
| Task 4: Task 9 — AHP & Pareto Training Plan Ranking | Training/DSS Agent | `gpt-6.2-sol high` | Sequential after Task 3 if touching `plan_contract.py` |
| Task 5: Task 12 Tail — Render DSS Decision Explanation | Frontend Agent | `gpt-6.2-sol medium` | No (depends on Task 4 API fields) |
| Task 6: Task 18 — Full Local Acceptance & Independent Review | **Native** + 1 Reviewer | `gpt-6.2-sol high` (reviewer) | No (final gate) |
| Task 7: Task 19 — Local Docs & Release Branch Handoff | **Native** | current session | No (after Task 6) |

---

### Task 0: Rescue Unmerged Work & Consolidate into One Windows Git Repo

**Owner:** Native  
**Files:**
- Modify: Git metadata in `c:\Users\SoloWar\vscodeworkspace\SportClubAI3\SportClubAI\SportClubAI\.git`
- Backup target: `c:\Users\SoloWar\vscodeworkspace\SportClubAI3\backup-2026-12-19\` (outside the repo, temporary safety net)

**Interfaces:**
- Produces: Single working Windows Git repository at `c:\Users\SoloWar\vscodeworkspace\SportClubAI3\SportClubAI\SportClubAI` checked out on `feature/audit-completion-2026-12-18` (with `de20b66` and `0aa466c` reachable as local refs, and the 7 Android files + uncommitted `SportClubAI-ml` edits preserved).

- [ ] **Step 1: Verify exact unmerged state before touching anything**

Run in PowerShell from `c:\Users\SoloWar\vscodeworkspace\SportClubAI3\SportClubAI`:
```powershell
git -C SportClubAI branch -vv
git -C SportClubAI cherry -v feature/audit-completion-2026-12-18 audit18/ml-models
git -C SportClubAI cherry -v feature/audit-completion-2026-12-18 audit18/retention
git -C SportClubAI show --stat de20b66 0aa466c
```
Expected: `audit18/ml-models` has unique `+ de20b66`, `audit18/retention` has unique `+ 0aa466c`.

- [ ] **Step 2: Back up uncommitted files from `SportClubAI-ml`, `SportClubAI` (`master`), and `.audit-worktrees/android`**

Copy to `..\backup-2026-12-19\`:
1. The 7 modified Kotlin/Gradle/Manifest files from `.audit-worktrees\android\android\`:
   - `app\build.gradle.kts`
   - `app\src\main\AndroidManifest.xml`
   - `app\src\main\java\com\sportclubai\app\ActivityImportActivity.kt`
   - `app\src\main\java\com\sportclubai\app\ActivityImportApi.kt`
   - `app\src\main\java\com\sportclubai\app\HealthConnectManager.kt`
   - `app\src\main\java\com\sportclubai\app\MainActivity.kt`
   - `app\src\test\java\com\sportclubai\app\HealthConnectManagerTest.kt`
2. The uncommitted files currently in `SportClubAI-ml\`:
   - `backend\auth_client.py`
   - `backend\clients\auth.py`
   - `backend\engagement\staff_api.py`
   - `backend\tests\test_ml_staff.py`
   - `backend\tests\test_staff_origin_batch.py`
   - `backend\tests\test_staff_access.py`
   - `backend\tests\test_retention_intelligence_live.py`
   - `backend\tests\test_engagement_retention_api.py`
   - `.superpowers\sdd\2026-12-18-audit-completion\progress.md`
   - `docs\superpowers\plans\2026-12-19-consolidation-and-local-completion.md`
3. Untracked reference/helper items from `SportClubAI\` (`master`): `AGENTS.md`, `.agents/`, `.codex/`, and any docs not present on `feature/audit-completion-2026-12-18`.

Verify file counts and SHA-256 hashes match between source and backup.

- [ ] **Step 3: Export diffs of `SportClubAI-ml` uncommitted edits**

Wait: before pruning worktrees, compare the backed-up `SportClubAI-ml` files against `git -C SportClubAI show d515615:<path>` using `git diff --no-index` (or Python `difflib`) so we know whether those 8 backend/test files are already identical to `d515615` or hold newer Task 11 work. Save any non-empty patch as `..\backup-2026-12-19\ml-uncommitted.patch`.

- [ ] **Step 4: Repair worktree metadata and switch the single repo to `feature/audit-completion-2026-12-18`**

Run:
```powershell
git -C SportClubAI worktree prune --dry-run
git -C SportClubAI worktree prune
git -C SportClubAI status -s
git -C SportClubAI stash push -u -m "pre-consolidation-master-backup"
git -C SportClubAI checkout feature/audit-completion-2026-12-18
```
Expected: `git -C SportClubAI status -s` is clean on `feature/audit-completion-2026-12-18` at `d515615`, and `git -C SportClubAI worktree list` shows only the single Windows path.

- [ ] **Step 5: Restore `progress.md`, this plan, and any non-empty `ml-uncommitted.patch` into the single repo**

Copy `progress.md` and `2026-12-19-consolidation-and-local-completion.md` into `SportClubAI\`, inspect any diff from Step 3, and apply it if newer than `d515615`. Verify with `git status` and commit this plan:
```powershell
git -C SportClubAI add -- docs/superpowers/plans/2026-12-19-consolidation-and-local-completion.md
git -C SportClubAI commit -m "docs: add consolidation and local completion plan"
```

- [ ] **Step 6: Archive or delete obsolete duplicate folders (with user confirmation)**

Once Steps 1–5 pass and Task 1/Task 2 confirm zero missing files, present disk usage of `SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, and `.audit-worktrees`, and ask the user before deleting them. Keep `..\backup-2026-12-19\` until Task 6 passes.

---

### Task 1: Integrate Rescued Task 6 (Atomic ML Generations) & Task 11 Benchmark

**Owner:** Native  
**Files:**
- Cherry-pick target: `de20b66` (`feat(ml): atomically publish versioned model generations`)
- Cherry-pick target: `0aa466c` (`Measure retention page on 100 and 1000 synthetic clients`)
- Test: `backend/tests/test_ml_models.py`, `backend/tests/test_ml_staff.py`, `backend/tests/test_ml_replacement.py`, `backend/tests/test_demo_start.py`, `backend/tests/test_engagement_retention_api.py`

**Interfaces:**
- Produces (from `de20b66`): `ML_MODEL_DIR/generations/<generation_id>/{behavior,risk,replacement,metrics}.json`, atomic pointer `ML_MODEL_DIR/active.json`, content-based `model_version = <kind>-synthetic-<digest16>`, `load_active_model(directory: Path, kind: str)`.
- Produces (from `0aa466c`): `scripts/measure-retention.py`, `docs/project/performance.md`.

- [ ] **Step 1: Cherry-pick `de20b66` (Task 6) and resolve any conflict cleanly**

Run:
```powershell
git cherry-pick de20b66
```
If conflicts occur, resolve in favor of keeping both Task 5 diversity metadata (`generator_version`) and Task 6 atomic generation pointer/content-hash versioning.

- [ ] **Step 2: Run Task 6 unit tests**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_ml_models.py backend/tests/test_ml_staff.py backend/tests/test_ml_replacement.py backend/tests/test_demo_start.py -q
```
Expected: All PASS (verifying version change on coefficient change, atomic publish preserving previous generation on error, single-model corruption fallback, pointer reload, legacy replacement v1/v2 fallback, replay keeping existing models).

- [ ] **Step 3: Cherry-pick `0aa466c` (Task 11 benchmark)**

Run:
```powershell
git cherry-pick 0aa466c
```
Expected: Cleanly adds `scripts/measure-retention.py` and `docs/project/performance.md`.

- [ ] **Step 4: Run Task 11 retention unit tests**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_staff_origin_batch.py backend/tests/test_ml_staff.py backend/tests/test_engagement_retention_api.py -q
```
Expected: All PASS.

- [ ] **Step 5: Verify `git status` and update `progress.md`**

Record exact integrated SHAs for Task 6 and Task 11 benchmark in `.superpowers/sdd/2026-12-18-audit-completion/progress.md`.

---

### Task 2: Integrate & Verify Rescued Task 17 Kotlin Health Connect Files

**Owner:** Android Agent (`gpt-6.2-sol medium`, or Native if running inline)  
**Files:**
- Modify: `android/app/build.gradle.kts`, `android/app/src/main/AndroidManifest.xml`, `android/app/src/main/java/com/sportclubai/app/MainActivity.kt`
- Create: `android/app/src/main/java/com/sportclubai/app/HealthConnectManager.kt`, `android/app/src/main/java/com/sportclubai/app/ActivityImportActivity.kt`, `android/app/src/main/java/com/sportclubai/app/ActivityImportApi.kt`, `android/app/src/test/java/com/sportclubai/app/HealthConnectManagerTest.kt`
- Update: `docs/deploy/android.md`

**Interfaces:**
- Consumes: Existing backend consent & import endpoints (`GET/POST/DELETE /api/v1/clients/me/activity-import/consent`, `GET/POST/DELETE /api/v1/workouts/imported-activity`) already integrated at `2c9a454`.
- Produces: Compiled debug APK and passing JVM unit tests for Health Connect availability, permission revocation, idempotent batching, exact-origin cookie safety, and account-change abort.

- [ ] **Step 1: Copy the 7 backed-up Kotlin/Gradle/Manifest files from `..\backup-2026-12-19\android\` into `android\`**

Verify no unrelated files or secrets are introduced.

- [ ] **Step 2: Run unit tests and debug APK build**

Run (with the project's JDK/SDK environment):
```powershell
cd android
.\gradlew.bat testDebugUnitTest assembleDebug
```
Expected: `BUILD SUCCESSFUL`; all `NavigationPolicyTest` and `HealthConnectManagerTest` cases pass. (If Android SDK/JDK is absent on Windows, report the exact blocker in `docs/deploy/android.md` and run unit tests inside WSL/Docker or note `device_acceptance_pending` — never fake a pass.)

- [ ] **Step 3: Verify security invariants in the diff**

Confirm: no `HeartRate`/`GPS` permissions requested, no arbitrary JS bridge exposed to WebView, exact-origin HTTPS check enforced before attaching session cookies, and `getGrantedPermissions()` re-checked before reading/uploading.

- [ ] **Step 4: Commit Android Task 17 files and update `docs/deploy/android.md`**

```powershell
git add android/ docs/deploy/android.md
git commit -m "feat(android): integrate Health Connect consent-bound activity import"
```

---

### Task 3: Objective Synthetic ML Evaluation, Mamdani & Bayes Boundaries (Audit Task 7)

**Owner:** ML Agent (`gpt-6.2-sol medium`)  
**Files:**
- Modify: `backend/ml/evaluate.py`, `backend/ml/train.py`
- Test: `backend/tests/test_ml_models.py`, `backend/tests/test_ml_features.py`, `backend/tests/test_mamdani_and_soft_return.py`, `backend/tests/test_engagement_risk_and_status.py`
- Create: `docs/project/ml-evaluation.md`

**Interfaces:**
- Consumes: `train_models(output: Path, *, seed: int = 42, as_of: datetime | None = None, n_clients: int = 500) -> dict` and `metrics_for(...)` from Task 1 (`de20b66`).
- Produces: Extended `metrics.json` containing `sample_sizes`, `seed`, `data_as_of`, `risk_positive_rate`, `risk_brier_baseline`, `risk_reliability_bins` (with counts), `behavior_k_candidates` (`k=2,3,4,5` silhouette + two-seed ARI stability; demo stays `k=3`), and `replacement_hit_at_3` / `replacement_ndcg_at_3` compared against baseline on the exact same request groups.

- [ ] **Step 1: Write failing tests**

Add to `backend/tests/test_ml_models.py`:
- `test_split_never_leaks_client_or_request_or_future_label`: asserts zero overlap between train and validation `client_id`/`request_id`, and all label horizons end at or before `as_of`.
- `test_metrics_include_baseline_and_counts`: asserts `metrics` includes `sample_sizes`, `risk_positive_rate`, `risk_brier_baseline`, non-empty `risk_reliability_bins` summing to validation count, `behavior_k_candidates` covering `k in {2,3,4,5}`, and identical-set `baseline_hit_at_3`/`baseline_ndcg_at_3`.

Add/verify boundary tests in `backend/tests/test_mamdani_and_soft_return.py` and `backend/tests/test_engagement_risk_and_status.py`:
- `test_mamdani_boundaries_and_missing_rpe`
- `test_bayes_preset_repeated_evidence`

- [ ] **Step 2: Run tests to verify new assertions fail**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_ml_models.py backend/tests/test_ml_features.py backend/tests/test_mamdani_and_soft_return.py backend/tests/test_engagement_risk_and_status.py -q
```
Expected: New metric/leakage tests FAIL before implementation.

- [ ] **Step 3: Implement extended evaluation in `backend/ml/evaluate.py` and `backend/ml/train.py`**

- Compute train-set positive rate baseline Brier on held-out validation labels.
- Compute reliability bins (10 equal-width bins, recording `bin_low`, `bin_high`, `count`, `mean_pred`, `empirical_rate`).
- Evaluate `KMeans` for `k in (2, 3, 4, 5)` on training/validation without touching the final demo `k=3` contract; compute two-seed ARI stability.
- Record `sample_sizes`, `seed`, `data_as_of`, and explicit `"metric_scope": "educational_synthetic"`.
- Keep calibration strictly optional/evaluated on a separate validation split — do not force fake metric improvements.

- [ ] **Step 4: Run tests and reproducible training run in a temporary directory**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_ml_models.py backend/tests/test_ml_features.py backend/tests/test_mamdani_and_soft_return.py backend/tests/test_engagement_risk_and_status.py -q
.venv\Scripts\python.exe -c "from datetime import datetime, timezone; from pathlib import Path; import json, tempfile; from backend.ml.train import train_models; d=Path(tempfile.mkdtemp()); m=train_models(d, seed=42, as_of=datetime(2026,12,18,tzinfo=timezone.utc), n_clients=500); print(json.dumps(m, indent=2, sort_keys=True))"
```
Expected: PASS; two identical calls with the same `as_of` produce identical parameters and metrics.

- [ ] **Step 5: Write `docs/project/ml-evaluation.md` and commit**

Document the exact measured synthetic numbers, caveats (not validated on real clients; churn = 30-day absence proxy), and Mamdani/Bayes educational parameter versions.
```powershell
git add backend/ml/evaluate.py backend/ml/train.py backend/tests/ docs/project/ml-evaluation.md
git commit -m "feat(ml): add leak-free evaluation baselines and Mamdani/Bayes report"
```

---

### Task 4: Multi-Criteria AHP & Pareto Ranking for New Plans (Audit Task 9)

**Owner:** Training/DSS Agent (`gpt-6.2-sol high`)  
**Files:**
- Create: `backend/training/decision.py`
- Modify: `backend/plan_contract.py`, `backend/training/calculation.py`, `backend/training/replacement.py`
- Test: `backend/tests/test_training_decision.py` (new), `backend/tests/test_plan_calculation.py`, `backend/tests/test_ml_replacement.py`, `backend/tests/test_plan_contract.py`

**Interfaces:**
- Produces in `backend/training/decision.py`:
  - `DECISION_POLICY_VERSION = "training-dss-ahp-v1"`
  - `ahp_weights(matrix: list[list[float]]) -> tuple[float, ...]` (for `[[1, 2], [0.5, 1]]` returns `(2/3, 1/3)`; rejects zero/negative/non-reciprocal entries; checks `CR <= 0.10` for `n >= 3`)
  - `rank_plan_options(options: list[PlanOption], context: PlanContext) -> list[PlanOption]` (eligible options only; normalizes cost criteria `duration_deviation = min(1.0, avg_abs_dev / max_session_minutes)` and `level_distance = template_level_distance / 2.0`; omits duration criterion when `preferred_session_minutes is None` and renormalizes; computes Pareto non-dominated set, weighted score `1 - sum(w * cost)`, alternate profile `(1/3, 2/3)`, and `leader_changes`; deterministic tie-break via existing `rank()`; returns up to 3 non-dominated options for `new_plan`)
  - `attach_replacement_decision_notes(options: list[PlanOption], context: PlanContext) -> list[PlanOption]` (informational only; **never** reorders or removes ML/fallback options)
- Extends `Explanation` in `backend/plan_contract.py`:
  - `ranking_source: Literal["ml", "fallback", "dss"] | None = Field(default=None, exclude_if=lambda s: s is None)`
  - `decision: DecisionSummary | None = Field(default=None, exclude_if=lambda d: d is None)` with fields `{policy_version, criteria, weights, contributions, score, pareto, alternate_score, leader_changes}`
  - Note: reuse pure patterns from `backend/engagement/dss.py` without importing Engagement DB into Training.

- [ ] **Step 1: Write failing tests in `backend/tests/test_training_decision.py`**

Include:
- `test_ahp_weights_and_valid_matrix` (`[[1, 2], [0.5, 1]]` → `(2/3, 1/3)`, sum = 1.0; invalid zero/non-reciprocal raises `ValueError`)
- `test_pareto_dominated_and_tie` (dominated option excluded from top-3 primary plan; ties break deterministically via `rank`)
- `test_missing_preferred_uses_level_only` (`preferred_session_minutes=None` drops duration criterion and assigns weight 1.0 to level)
- `test_weight_change_can_change_leader_without_changing_pareto` (`leader_changes=True` when alternate profile flips winner)
- `test_ml_order_unchanged_by_decision_explanation` (ML replacement order identical before and after attaching `decision`)
- `test_old_snapshot_without_dss_fields_replays` (legacy `Explanation` JSON without `decision`/`dss` validates unchanged)

- [ ] **Step 2: Run tests to verify failure**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_training_decision.py backend/tests/test_plan_calculation.py backend/tests/test_plan_contract.py -q
```
Expected: FAIL with missing `backend.training.decision` and `DecisionSummary`.

- [ ] **Step 3: Implement `backend/training/decision.py` and wire into `plan_contract.py`, `calculation.py`, and `replacement.py`**

- Keep `new_plan` using `rank_plan_options` with `ranking_source="dss"`.
- Keep `replace_item` keeping ML primary / fallback order and attaching informational `decision` metadata only.
- Do not modify saved historical plan snapshots or bypass eligibility/OWL checks before publication.

- [ ] **Step 4: Run targeted tests**

Run:
```powershell
.venv\Scripts\python.exe -m pytest backend/tests/test_training_decision.py backend/tests/test_plan_calculation.py backend/tests/test_ml_replacement.py backend/tests/test_plan_contract.py backend/tests/test_plan_storage.py -q
```
Expected: All PASS.

- [ ] **Step 5: Commit**

```powershell
git add backend/training/decision.py backend/plan_contract.py backend/training/calculation.py backend/training/replacement.py backend/tests/
git commit -m "feat(training): add AHP and Pareto multi-criteria ranking for new plans"
```

---

### Task 5: Render DSS Decision Explanations in Vue UI (Audit Task 12 Tail)

**Owner:** Frontend Agent (`gpt-6.2-sol medium`)  
**Files:**
- Modify: `src/DecisionExplanation.vue`, `src/PlanRequestView.vue`, `src/CurrentPlanView.vue` (if showing saved explanation)
- Test: `tests/browser/plan-requests.spec.js`, `tests/browser/plan-replacement.spec.js`

**Interfaces:**
- Consumes: Optional `option.explanation.ranking_source` (`"ml" | "fallback" | "dss" | null`) and `option.explanation.decision` from Task 4.
- Produces: Clear Russian UI labels showing ranking method (`СППР (МАИ + Парето)` / `ML-ранжирование` / `Резервная сортировка`), weights/criteria/score, alternate-profile `leader_changes` note when true, and graceful fallback rendering when `decision` is absent (old snapshots).

- [ ] **Step 1: Add failing Playwright assertions**

Update `tests/browser/plan-requests.spec.js` and `tests/browser/plan-replacement.spec.js` to assert:
- New plan displays DSS method label, criteria weights, and alternate-profile leader-change notice when present.
- Replacement displays ML or fallback label alongside informational criteria without claiming medical authority.
- Legacy snapshot without `decision` renders cleanly with no errors or blank labels.

- [ ] **Step 2: Run Playwright specs to verify failure**

Run:
```powershell
npx playwright test tests/browser/plan-requests.spec.js tests/browser/plan-replacement.spec.js --workers=1
```
Expected: New DSS explanation assertions FAIL.

- [ ] **Step 3: Update `src/DecisionExplanation.vue` and callers**

Reuse existing styling/components. Keep `educational_fixture` label distinct from `synthetic_v1`. Do not add state-management libraries.

- [ ] **Step 4: Run Playwright specs and production frontend build**

Run:
```powershell
npx playwright test tests/browser/plan-requests.spec.js tests/browser/plan-replacement.spec.js tests/browser/account-admin.spec.js tests/browser/staff-engagement.spec.js --workers=1
npm run build
```
Expected: All PASS and clean Vite build.

- [ ] **Step 5: Commit**

```powershell
git add src/ tests/browser/
git commit -m "feat(ui): display AHP/Pareto decision explanations and legacy fallback"
```

---

### Task 6: Full Local Acceptance Matrix & Independent Review (Audit Task 18)

**Owner:** Native + 1 Independent Reviewer (`gpt-6.2-sol high`, read-only)  
**Files:**
- Create: `docs/project/2026-12-18-audit-completion-status.md`
- Update: `.superpowers/sdd/2026-12-18-audit-completion/progress.md`

**Interfaces:**
- Consumes: Integrated HEAD containing Tasks 0–5.
- Produces: Verified test matrix on a single final SHA, Audit 1–15 table (`fixed_verified` / `deferred_external` / `failed` / `not_verified`), and reviewer sign-off with any Critical/Important findings resolved.

- [ ] **Step 1: Run full local verification suite on isolated stacks**

Record exit codes, durations, and skip reasons for each:
1. `./scripts/check-isolated-stack.sh .venv/bin/python -m pytest backend/tests -q -rs`
2. `./scripts/check-isolated-stack.sh npx playwright test --workers=1`
3. `npm run build`
4. `RUN_ML_SEED_TEST=1 .venv/bin/python -m pytest backend/tests/test_ml_demo_seed.py -q -rs` (in a unique project)
5. Pellet verifier Docker build & test (`--build-arg INSTALL_ONTOLOGY=true --target ontology-verifier`)
6. `scripts/measure-retention.py` benchmark on 100 and 1000 synthetic clients (verify `docs/project/performance.md` numbers)
7. Android unit/APK build status from Task 2 (noting device acceptance as deferred/external if no device attached).

- [ ] **Step 2: Dispatch 1 independent read-only reviewer (`gpt-6.2-sol high`)**

Provide the diff `1e187c8..HEAD`, this plan, Review Focus, and `progress.md`. Check: architecture boundaries, migrations, campaign/consent/admin scopes, ML leakage, backward compatibility of old snapshots/artifacts, CSRF/origin handling, and Android navigation/permission safety.

- [ ] **Step 3: Fix any Critical/Important findings (RED → GREEN)**

Re-run affected tests (and full backend if shared code changed) after any fix. Log Minor findings without scope creep.

- [ ] **Step 4: Write `docs/project/2026-12-18-audit-completion-status.md` and commit**

Include all 15 audit items with exact status, test command, result, and deferred external dependencies.
```powershell
git add docs/project/2026-12-18-audit-completion-status.md .superpowers/sdd/2026-12-18-audit-completion/progress.md
git commit -m "docs: record local audit completion acceptance and review"
```

---

### Task 7: Local Documentation & Release Branch Handoff (Audit Task 19)

**Owner:** Native  
**Files:**
- Modify: `README.md`, `docs/project/release-checklist.md`
- Preserve: `СПИИ_отчет_итоговый.docx` (never overwrite the original; note any academic update as a separate handoff item)

**Interfaces:**
- Produces: Clean single-repo handoff with updated instructions, exact verified SHA, remote branch comparison (`main`, `14_12`, `feature/ontology-core`), and explicit list of deferred tasks (8, 13, 14, 15 CI, 20).

- [ ] **Step 1: Inspect git refs and ensure clean working tree**

Run:
```powershell
git status
git log --oneline -n 20
git ls-remote --heads origin main 14_12 feature/ontology-core
```
Record divergence table without pushing or resetting any remote/main branch.

- [ ] **Step 2: Update `README.md` and `docs/project/release-checklist.md`**

Update branch instructions (single consolidated Windows repo), exact verified demo/test commands, synthetic vs. educational OWL vs. production disclaimers, and deferred tasks list (8, 13, 14, 15 CI, 20).

- [ ] **Step 3: Commit docs and present final handoff summary**

```powershell
git add README.md docs/project/release-checklist.md
git commit -m "docs: update local handoff readme and release checklist"
```
Confirm whether the user now wants to delete the archived duplicate folders (`SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, `.audit-worktrees`) and `..\backup-2026-12-19\`.
