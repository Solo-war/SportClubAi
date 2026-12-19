# SportClubAI — Performance Lab (Option B) Full-Project Redesign & Cleanup Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Apply the **Option B — Performance Lab** dark telemetry design across the entire SportClubAI Vue 3 interface (client, staff, admin, auth), eliminate verified dead/inconsistent code across frontend/backend/scripts, verify end-to-end consistency (including live Docker Compose tests), and archive obsolete duplicate workspace folders.

**Architecture:** Retain the four FastAPI services (`clients`, `training`, `catalog`, `engagement`), three logical PostgreSQL databases, Redis/Celery, Nginx, Vue 3 SPA (plain JS/CSS, zero new dependencies), and Kotlin Android WebView shell. Introduce a shared **Performance Lab** CSS token sheet and role-aware top navigation shell in `src/App.vue`, then restyle all views in parallel disjoint batches while cleaning up the verified backend, UI, script, and Android minor defects.

**Tech Stack:** Vue 3 (plain JS/CSS, Vite), FastAPI, Pydantic, SQLAlchemy/Alembic, PostgreSQL, Redis/Celery, Playwright, scikit-learn, Owlready2/Pellet, Kotlin/AndroidX Health Connect, Docker Compose.

**Spec:** User-selected **Option B (Performance Lab)** mockup ([sportclubai_performance_lab_ui_1797692607570.jpg](file:///C:/Users/SoloWar/.gemini/antigravity/brain/57293e48-fc68-46d0-bac5-5f16eeb9e3b0/sportclubai_performance_lab_ui_1797692607570.jpg)), interactive reference ([sportclubai-ui-options.html](file:///C:/Users/SoloWar/.gemini/antigravity/brain/57293e48-fc68-46d0-bac5-5f16eeb9e3b0/sportclubai-ui-options.html)), architecture rules ([AGENTS.md](../../AI_Trainer_Implementation_Context_Consolidated/AGENTS.md)), and prior audit status ([2026-12-18-audit-completion-status.md](../project/2026-12-18-audit-completion-status.md)).

## Global Constraints

- **Design system — Option B (Performance Lab):**
  - Background: `#0f1211` (`--page-bg`)
  - Surface / card: `#171c1a` (`--surface`)
  - Elevated surface / row: `#202724` (`--surface-elevated`)
  - Border: `#2c3632` (`--border`)
  - Primary text: `#f1f5f3` (`--text-primary`)
  - Muted text: `#93a39b` (`--text-muted`)
  - Accent: `#b7eb5b` (`--accent`), soft accent surface `#26331a` (`--accent-soft`), dark text on accent `#11180b` (`--accent-contrast`)
  - Warning / amber: `#fbbf24` (`--warning`), soft `#33270d` (`--warning-soft`)
  - Danger: `#f87171` (`--danger`)
  - Radius: `10px` (`--radius`), pill chips `999px`
  - Numeric telemetry: `font-variant-numeric: tabular-nums` on minutes, sets/reps, scores, risk values, counts, and weights
  - Top bar: `#121614` (`--nav-bg`), brand dot `#b7eb5b` + `SportClubAI`, horizontal pill nav (scrollable on narrow mobile/Android viewports), role-aware links, right-aligned `Выйти` button
  - Container width: `min(100% - 2rem, 72rem)` for dashboard/table views (staff/admin/plan split), `min(100% - 2rem, 52rem)` for focused forms (login/questionnaire/profile)
- **Zero new dependencies:** Do not add Tailwind, icon libraries, component kits, or state management libraries. Use pure CSS custom properties and existing Vue 3 / Vite setup.
- **Model policy (`AGENTS.md`):** Never use Astra models. Subagent ceiling is `gpt-6.2-sol` (`reasoning_effort` ≤ `high`; use `low`/`medium` for routine tasks).
- **Architecture boundaries:** No new services, no cross-DB SQL, no Engagement imports in Training, keep `/internal/` blocked at Nginx, keep deferred production tasks (Tasks 8, 13–14, 15 CI, 20) deferred.
- **Accessibility & existing tests:** Preserve all existing Russian labels, semantic headings, `role="alert"` / `aria-label` / form `<label>` associations, and `data-*` hooks relied upon by Playwright specs. Minimum font size `12px`; WCAG AA contrast on dark surfaces; visible `:focus-visible` lime ring (`#b7eb5b`).
- **Safety:** Do not delete `SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, `.audit-worktrees`, or `../backup-2026-12-19/` until the user confirms deletion after verification.

## Review Focus

1. **Responsive Android WebView overflow (~360–390px):** Expanding desktop dashboards to `72rem` with horizontal top pills and wide retention tables must never cause horizontal page overflow on mobile — wrap tables in `overflow-x: auto` and make the top nav horizontally scrollable or cleanly stacked.
2. **Role-aware nav consistency & security:** Top navigation links must reflect `sessionStorage.getItem('sportclubai.role')` (`client` / `staff` / `admin`) and disappear on `/app/login` and `/`. Hiding links is UX only; server-side auth checks remain authoritative.
3. **Consistency between `CurrentPlanView` and saved `Explanation`:** Backend `CurrentPlan` currently omits `explanation`, so live `/app/plans/current` silently hides saved DSS/ML provenance. Exposing optional `explanation` cleanly (with `None` default for old rows) makes the card consistent with `PlanRequestView` without breaking legacy snapshots.
4. **Playwright selector & copy regressions:** Restyling all views must not break existing role/text/label selectors in `tests/browser/*.spec.js`. Run the full mocked Playwright suite after integration.
5. **No unintended behavior changes during cleanup:** Removing unreachable code (`synthetic.py:133`), aligning KMeans seed (`train.py:_fit`), and hardening `DecisionExplanation.vue` must preserve all deterministic metrics, legacy snapshot compatibility, and ML replacement ordering.

---

## Codebase Audit: Clutter, Ineffectiveness & Inconsistencies Found

| # | Location | Issue | Effectiveness / Impact | Action (Task) |
|---|---|---|---|---|
| 1 | `src/App.vue` | Single narrow `46rem` column on *all* pages; only a bare floating `Выйти` button, zero navigation shell | Poor UX on staff retention tables (26 KB), plan split view, and Android WebView | Task 0: Performance Lab shell, role-aware top pill nav, shared CSS design tokens & primitives |
| 2 | `src/PlanOptions.vue` + `src/router.js:21` | Early static mockup component wired to `/app` while real login/plan flows live at `/app/login` & `/app/plans/current` | Confusing dual entry point; stale visual style | Task 0/1: Restyle cleanly to Option B **and** clarify `/app` banner as «Учебный макет» (preserve route so `HomeView` link & existing tests keep working unless user opts to redirect) |
| 3 | `backend/plan_contract.py` + `backend/training/current_plan.py` + `src/CurrentPlanView.vue:112` | `CurrentPlanView` binds `:explanation="plan.explanation"`, which backend never returns | Inconsistent: DSS/ML explanation visible during selection but vanishes after confirming plan | Task 4 (Backend Consistency): Return optional `explanation` from saved confirmed option in `CurrentPlan` (nullable for legacy plans) |
| 4 | `src/DecisionExplanation.vue` | Shows «Доминируемый по Парето запасной вариант» on informational `ml`/`fallback` replacements; `percent.format(weight)` lacks finite guard; calls `formatDate` twice; unused `.synthetic-origin` class | Misleading badge copy on ML replacements; minor render duplication | Task 1 (Client UI): Fix badge copy for `ml`/`fallback`, guard `percent`, compute `formattedDataAsOf` once, style `.synthetic-origin` cleanly |
| 5 | `backend/ml/train.py:49` | Hardcodes `random_state=42` in `_fit()` while `evaluate_behavior_k_candidates()` uses `seed` | Inconsistency whenever `train_models(..., seed != 42)` is called | Task 4 (Backend Consistency): Pass `seed` into `_fit()` (default remains `42`, zero change to default run) |
| 6 | `backend/ml/synthetic.py:133` | Unreachable dead condition `if stop and days <= stop and days > 90: continue` (`stop` is in `10..65`) | Clutter / dead branch | Task 4 (Backend Consistency): Remove dead branch and verify deterministic dataset equality |
| 7 | `scripts/measure-retention.py:145` & `scripts/isolated_stack.py:76` | Hardcodes POSIX `.sh` invocation and `:` `COMPOSE_FILE` separator | Fails if run directly under native Windows Python | Task 5 (Scripts & Android Polish): Use `sys.executable` + `os.pathsep` |
| 8 | `android/.../MainActivity.kt` (`logout()`) | Unscoped coroutine capturing Activity ref for `Toast` | Minor leak risk if closed mid-logout | Task 5 (Scripts & Android Polish): Use `applicationContext` for `Toast` |
| 9 | `SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, `.audit-worktrees`, `../backup-2026-12-19/` | Obsolete duplicate folders from pre-consolidation Linux worktrees | Wastes gigabytes of disk and causes confusion | Task 7 (Handoff & Cleanup): Measure disk usage and remove only after explicit user confirmation |
| 10 | Live Docker Compose tests | Not yet re-run after consolidation because Docker daemon was stopped earlier (now running!) | Final runtime proof on `sportclubai-local` | Task 6 (Full Verification & Live Acceptance) |

---

## Execution Graph (Sequential + Safe Parallel Agents)

Each parallel agent owns **strictly disjoint files** to avoid merge conflicts. `src/App.vue` and `src/theme.css` are locked first in Task 0 before Tasks 1–3 fan out in parallel.

| Wave | Tasks | Owner | Model | Parallel? |
|---|---|---|---|---|
| **Wave 0** | Task 0: Design tokens (`src/theme.css`) + Performance Lab App Shell (`src/App.vue`) | **Native** (or Frontend Lead) | current session | Sequential prerequisite |
| **Wave 1** | Task 1: Client Views (`HomeView`, `LoginView`, `PlanOptions`, `ProfileView`, `QuestionnaireView`, `CurrentPlanView`, `PlanRequestView`, `DecisionExplanation`, `WorkoutJournalView`, `ImportedActivityPanel`, `MessagesView`) | Agent A (Client UI) | `gpt-6.2-sol medium` | **YES** (parallel with Tasks 2, 3, 4, 5) |
| **Wave 1** | Task 2: Staff & Admin Views (`StaffCampaignsView`, `StaffRetentionPanel`, `StaffReviewsView`, `StaffVisitsView`, `StaffDeliveriesView`, `AdminAccountsView`) | Agent B (Staff/Admin UI) | `gpt-6.2-sol medium` | **YES** (parallel with Tasks 1, 3, 4, 5) |
| **Wave 1** | Task 3: Backend Consistency & Dead-Code Cleanup (`current_plan.py`, `plan_contract.py`, `train.py`, `synthetic.py`) | Agent C (Backend) | `gpt-6.2-sol medium` | **YES** (parallel with Tasks 1, 2, 4, 5) |
| **Wave 1** | Task 4: Windows Script Portability & Android Minor Polish (`scripts/measure-retention.py`, `scripts/isolated_stack.py`, `MainActivity.kt`) | Agent D (Scripts/Android) | `gpt-6.2-sol low` | **YES** (parallel with Tasks 1, 2, 3, 5) |
| **Wave 2** | Task 5: Full Verification (mocked + live Compose on running Docker Desktop, Pellet verifier, `npm run build`, Android unit/APK, container rebuild for `sportclubai-local`) | **Native** + 1 Independent Reviewer | `gpt-6.2-sol high` (reviewer) | Sequential after Wave 1 |
| **Wave 3** | Task 6: Disk Cleanup Confirmation & Final Docs/Handoff | **Native** | current session | Sequential after Task 5 |

*(Note: Because all 4 Wave 1 agents touch completely disjoint file sets, they can run simultaneously in isolated workspaces or cleanly scoped paths on the consolidated repo — commit sequentially during integration.)*

---

### Task 0: Performance Lab Design Tokens & Role-Aware App Shell

**Owner:** Native  
**Files:**
- Create: `src/theme.css` (shared Option B tokens, cards, pills, badges, tabular-nums, responsive grid helpers, button hierarchy, tables)
- Modify: `src/main.js` (import `./theme.css`), `src/App.vue` (top navigation bar with `SportClubAI` brand dot, role-aware pill links, `Выйти` button, responsive container class)

**Interfaces:**
- Produces CSS classes reusable across all views in Tasks 1 & 2:
  - `.lab-shell`, `.lab-container` (`max-width: 72rem`), `.lab-container--narrow` (`max-width: 52rem`)
  - `.lab-card`, `.lab-row` (elevated inner surface), `.lab-kpi-grid`, `.lab-kpi`, `.lab-split` (3fr/2fr on `>= 900px`, stacked on mobile)
  - `.lab-btn-primary` (lime `#b7eb5b` fill, `#11180b` bold text), `.lab-btn-secondary` (outlined dark)
  - `.lab-badge`, `.lab-badge--accent`, `.lab-badge--warn`, `.lab-badge--danger`, `.lab-num` (`tabular-nums`)
  - `.lab-table-wrap` (`overflow-x: auto`), `.lab-table`

- [ ] **Step 1: Create `src/theme.css` with exact Option B tokens and primitives**
  Include `:root` tokens (`#0f1211`, `#171c1a`, `#202724`, `#2c3632`, `#f1f5f3`, `#93a39b`, `#b7eb5b`, `#26331a`, `#11180b`, `#fbbf24`, `#33270d`, `#f87171`), dark `color-scheme: dark`, focus-visible lime outline, responsive breakpoints at `900px` and `640px`, and backward-compatible aliases for `.cabinet`, `.form-panel`, `.metadata` so existing views never break mid-migration.
- [ ] **Step 2: Update `src/main.js` and `src/App.vue`**
  Render sticky top `.lab-nav` (`#121614`, `border-bottom: 1px solid var(--border)`) on `/app/*`, `/staff/*`, `/admin/*` (hidden on `/` and `/app/login`):
  - Brand mark: green dot `#b7eb5b` + `SportClubAI`
  - `client` links: `Мой план` (`/app/plans/current`), `Журнал` (`/app/workouts`), `Сообщения` (`/app/messages`), `Профиль` (`/app/profile`)
  - `staff` links: `Кампании` (`/staff/engagement/campaigns`), `Проверки` (`/staff/training/reviews`), `Посещения` (`/staff/training/visits`), `Доставки` (`/staff/engagement/deliveries`)
  - `admin` links: `Аккаунты` (`/admin/accounts`), `Кампании клуба` (`/admin/campaigns`), `Доставки` (`/admin/deliveries`)
  - Right action: `Выйти` button (reusing existing `logout()` logic verbatim).
- [ ] **Step 3: Verify build & smoke Playwright check**
  Run: `npm run build` and `npx playwright test tests/browser/account-admin.spec.js --workers=1`
  Expected: Build exit 0; mocked specs pass.
- [ ] **Step 4: Commit**
  `git add src/theme.css src/main.js src/App.vue && git commit -m "feat(ui): add Performance Lab design tokens and role-aware top nav"`

---

### Task 1: Restyle All Client, Auth & Public Views + Fix `DecisionExplanation.vue`

**Owner:** Agent A (`gpt-6.2-sol medium`)  
**Files (strictly disjoint from Tasks 2, 3, 4):**
- Modify: `src/HomeView.vue`, `src/LoginView.vue`, `src/PlanOptions.vue`, `src/ProfileView.vue`, `src/QuestionnaireView.vue`, `src/CurrentPlanView.vue`, `src/PlanRequestView.vue`, `src/DecisionExplanation.vue`, `src/WorkoutJournalView.vue`, `src/ImportedActivityPanel.vue`, `src/MessagesView.vue`
- Test: `tests/browser/plan-requests.spec.js`, `tests/browser/plan-replacement.spec.js`

- [ ] **Step 1: Upgrade `src/DecisionExplanation.vue`**
  - Add finite-number guard to `percent.format(weight)`.
  - Compute `formattedDataAsOf` once in a `computed` property.
  - Only show `Доминируемый по Парето запасной вариант` when `ranking_source === 'dss'`; for informational `ml`/`fallback` notes display neutral `Справочно: вне границы Парето` (still preserving the non-medical disclaimer).
  - Add lime horizontal progress bars for criterion weights/utility contributions matching Option B mockup.
  - Style `.synthetic-origin` explicitly with muted tabular typography.
- [ ] **Step 2: Restyle `CurrentPlanView.vue` and `PlanRequestView.vue` to match Option B mockup**
  - Header bar with secondary action (`Щадящий возврат`) + bright lime primary button (`Записать тренировку`).
  - 3-column `.lab-kpi-grid` (`Цель и частота`, `Длительность / лимит`, `Внешняя активность: Health Connect`).
  - 2-column `.lab-split` below: workout option card with `Парето-оптимальный` badge and `.lab-row` exercise items on the left; `СППР: МАИ + Парето` score panel with lime bars and amber `synthetic_v1` note on the right.
  - Keep `educational_fixture` banner visually distinct from `synthetic_v1`.
- [ ] **Step 3: Restyle remaining client/auth views using shared `.lab-*` classes**
  `HomeView.vue`, `LoginView.vue` (sharp centered card with lime primary submit), `PlanOptions.vue` (clearly marked «Учебный макет»), `ProfileView.vue`, `QuestionnaireView.vue`, `WorkoutJournalView.vue`, `ImportedActivityPanel.vue`, `MessagesView.vue`. Preserve all existing form labels, validation alerts, and routes.
- [ ] **Step 4: Run client Playwright specs**
  Run mocked specs for plans, replacement, questionnaire, profile, messages, workouts.
  Expected: All PASS; zero console/`pageerror` errors.
- [ ] **Step 5: Commit client UI slice**
  `git commit -m "feat(ui): apply Performance Lab design to client and auth views"`

---

### Task 2: Restyle All Staff & Admin Views

**Owner:** Agent B (`gpt-6.2-sol medium`)  
**Files (strictly disjoint from Tasks 1, 3, 4):**
- Modify: `src/StaffCampaignsView.vue`, `src/StaffRetentionPanel.vue`, `src/StaffReviewsView.vue`, `src/StaffVisitsView.vue`, `src/StaffDeliveriesView.vue`, `src/AdminAccountsView.vue`
- Test: `tests/browser/staff-engagement.spec.js`, `tests/browser/account-admin.spec.js`

- [ ] **Step 1: Upgrade `StaffCampaignsView.vue` and `StaffRetentionPanel.vue`**
  - Use `.lab-container` (`72rem`) so retention tables and campaign controls have comfortable desktop breathing room.
  - Add compact `.lab-kpi-grid` telemetry header (`Назначено`, `Ранний сигнал (7+ дн)`, `Спят (14+ дн)`, `Статус ML`) using real values already returned by the API (never invent placeholder numbers).
  - Wrap retention table in `.lab-table-wrap` with `.lab-table`, `tabular-nums` on risk/cluster/day counts, amber badges for `sleeping`/early signals, lime badges for `active`, and clean pagination bar.
- [ ] **Step 2: Restyle `StaffReviewsView.vue`, `StaffVisitsView.vue`, `StaffDeliveriesView.vue`, `AdminAccountsView.vue`**
  - Consistent dark cards, outlined inputs, pill role/status badges (`admin`, `staff`, `client`, `legacy paused`), clear destructive/disable button accents (`--danger`), and responsive table scrolling for narrow viewports.
  - Preserve all existing ARIA labels, form controls, and admin/staff authorization behavior.
- [ ] **Step 3: Run staff & admin Playwright specs**
  Run: `npx playwright test tests/browser/staff-engagement.spec.js tests/browser/account-admin.spec.js --workers=1`
  Expected: All mocked specs PASS.
- [ ] **Step 4: Commit staff/admin UI slice**
  `git commit -m "feat(ui): apply Performance Lab design to staff and admin views"`

---

### Task 3: Backend Consistency & Dead-Code Cleanup

**Owner:** Agent C (`gpt-6.2-sol medium`)  
**Files (strictly disjoint from Tasks 1, 2, 4):**
- Modify: `backend/plan_contract.py`, `backend/training/current_plan.py`, `backend/ml/train.py`, `backend/ml/synthetic.py`
- Test: `backend/tests/test_plan_contract.py`, `backend/tests/test_ml_models.py`, `backend/tests/test_ml_synthetic.py`

- [ ] **Step 1: Write failing tests**
  - `test_current_plan_contract_accepts_optional_explanation` in `backend/tests/test_plan_contract.py` (accepts both `explanation=None` for legacy snapshots and populated `Explanation` with `decision`).
  - `test_non_default_seed_aligns_behavior_silhouette_with_candidates` in `backend/tests/test_ml_models.py` (with `seed=77`, `metrics["behavior_silhouette"]` matches `k=3` candidate validation silhouette).
- [ ] **Step 2: Run tests to confirm failure**
  Run: `.venv\Scripts\python.exe -m pytest backend/tests/test_plan_contract.py backend/tests/test_ml_models.py -q`
- [ ] **Step 3: Implement minimal fixes**
  - Add `explanation: Explanation | None = None` to `CurrentPlan` in `backend/plan_contract.py`, and populate it in `backend/training/current_plan.py` from the confirmed `PlanOption.explanation` snapshot if present (leaving `None` for legacy plans or missing snapshots).
  - Pass `seed` to `_fit(..., seed=seed)` in `backend/ml/train.py` so `KMeans` and `LogisticRegression` use `random_state=seed` (default stays `42`).
  - Remove unreachable dead guard `if stop and days <= stop and days > 90: continue` in `backend/ml/synthetic.py:133`.
- [ ] **Step 4: Run targeted backend tests**
  Run: `.venv\Scripts\python.exe -m pytest backend/tests/test_plan_contract.py backend/tests/test_ml_models.py backend/tests/test_ml_synthetic.py -q -rs`
  Expected: All PASS (1 expected Windows symlink skip).
- [ ] **Step 5: Commit backend cleanup slice**
  `git commit -m "fix: align CurrentPlan explanation, ML seed, and remove dead guard"`

---

### Task 4: Windows Script Portability & Android Minor Polish

**Owner:** Agent D (`gpt-6.2-sol low`)  
**Files (strictly disjoint from Tasks 1, 2, 3):**
- Modify: `scripts/measure-retention.py`, `scripts/isolated_stack.py`, `android/app/src/main/java/com/sportclubai/app/MainActivity.kt`

- [ ] **Step 1: Fix POSIX assumptions in scripts**
  - In `scripts/isolated_stack.py`: replace hardcoded `:` join for `COMPOSE_FILE` with `os.pathsep`.
  - In `scripts/measure-retention.py`: invoke `[sys.executable, str(ROOT / "scripts" / "isolated_stack.py"), "--verify"]` instead of hardcoded bash script path so it works cross-platform.
- [ ] **Step 2: Fix Activity ref in `MainActivity.kt:logout()`**
  Use `applicationContext` for `Toast.makeText(...)` inside the logout coroutine so closing the activity mid-request does not retain the activity context.
- [ ] **Step 3: Verify Python syntax & Android unit tests**
  Run:
  - `.venv\Scripts\python.exe -m py_compile scripts/measure-retention.py scripts/isolated_stack.py`
  - `cd android && .\gradlew.bat --no-daemon testDebugUnitTest` (with `JAVA_HOME` pointing to Android Studio JBR)
  Expected: Both exit 0.
- [ ] **Step 4: Commit polish slice**
  `git commit -m "fix: improve Windows script portability and Android logout toast"`

---

### Task 5: Full Integration Verification, Live Stack Rebuild & Independent Review

**Owner:** Native + 1 Independent Reviewer (`gpt-6.2-sol high`, read-only)  

- [ ] **Step 1: Integrate and rebuild running `sportclubai-local` Docker Compose stack**
  Run: `docker compose -p sportclubai-local up -d --build --wait`
  So the user immediately sees the new **Option B — Performance Lab** UI live at `http://127.0.0.1:5186/app/login` with existing `admin`/`demo`/`coach` accounts preserved.
- [ ] **Step 2: Run verification matrix**
  1. `npm run build` (exit 0)
  2. Full Playwright mocked suite + live smoke checks (`http://127.0.0.1:5186/app/login`, `/app/plans/current`, `/staff/engagement/campaigns`, `/admin/accounts`)
  3. Non-live backend unit suite (`pytest`)
  4. Key live checks against Docker Desktop (isolated project `sportclubai-audit-test-*` or Pellet verifier build) — report exact counts & durations
  5. Android `testDebugUnitTest assembleDebug` (already verified if unchanged; re-run for `MainActivity.kt` edit)
- [ ] **Step 3: Dispatch 1 independent read-only reviewer (`gpt-6.2-sol high`)**
  Inspect the full diff (`8b4b335..HEAD`), confirm zero Critical/Important issues, consistent Option B design across every view, responsive mobile layout, and preserved security/architecture boundaries.
- [ ] **Step 4: Fix any Critical/Important findings and verify green**

---

### Task 6: Final Docs & Obsolete Folder Cleanup Confirmation

**Owner:** Native  

- [ ] **Step 1: Update `docs/project/2026-12-18-audit-completion-status.md` and `README.md`** with the new UI completion SHA and live test results.
- [ ] **Step 2: Measure disk usage of duplicate folders** (`SportClubAI-ml`, `SportClubAI-plan-generation`, `SportClubAI-questionnaire`, `.audit-worktrees`, `../backup-2026-12-19/`) and ask the user for final approval before deleting them.
- [ ] **Step 3: Present concise visual summary + live URLs** so the user can test the redesigned **Performance Lab** app right away.
