# Health Inputs and Provenance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking.

**Goal:** Accept client and authorized human trainer declarations and, later, consented Android activity imports with traceable provenance; never treat imported activity as medical clearance.

**Architecture:** Clients service owns declarations and imported observations in clients_db. The training service reads only the resulting versioned plan context through its existing internal API. The Android Kotlin WebView shell, when built, reads Health Connect through its native layer and sends the selected observations to the clients API; web browsers keep manual input.

**Tech Stack:** FastAPI, Pydantic, PostgreSQL, Alembic, Kotlin Android, Jetpack Health Connect, Vue 3, pytest.

**Spec:** AI_Trainer_Implementation_Context_Consolidated/docs/project/ARCHITECTURE.md, FEATURE_SPEC_PLAN_MVP.md, PLAN_MVP_API_AND_DATA.md and OPEN_DECISIONS.md. Health platform feasibility is based on current official Android/Google/Xiaomi documentation; check it again at execution time.

## Global Constraints

- Imported steps, workouts, heart rate or sleep are observations, not proof of absence of a limitation or fitness for an exercise.
- User-declared limitations are known restrictions for exclusion. A blank answer is unknown; explicit none_confirmed is a declaration with source client.
- Questionnaire has exactly three limitation states: `declared`, `none_confirmed`, `unknown`. `unknown` blocks plan confirmation and prompts the client to clarify.
- The client is a positive source for their own self-reported limitations and explicit absence of known limitations. Preserve the declaration as self-report, not clinical clearance. An authorized trainer may add a separately attributed assessment; an automated online trainer may propose a flag or review task only.
- Client consent is specific to imported data types and revocable. Keep original source, source record ID, observed_at, imported_at and revision; never silently replace the client's declaration.
- Do not use deprecated Google Fit APIs or unofficial Zepp/Mi Fitness private endpoints.
- Wearable/app sessions contribute to activity history only. They are not confirmed club attendance; attendance requires the existing staff-confirmed visit flow. They cannot establish exercise suitability.

## Review Focus

1. Revoked permission or missing Health Connect must leave questionnaire and existing plans usable; Task 3 test_permission_revoked.
2. The same imported record on a second sync must not create duplicates; Task 3 test_duplicate_source_record.
3. Wearable heart rate or exercise activity must not set limitations_status=none_confirmed or evidence.state=confirmed_for_scope; Task 2 test_activity_not_clearance.
4. A client cannot submit a trainer attestation under their own session; Task 2 test_attestation_role.
5. A changed declaration must change context_version and block stale plan confirmation; Task 2 test_declaration_changes_context.

---

## Scope decisions

| Source | Supported initial route | Meaning |
|---|---|---|
| Client | Existing questionnaire and an explicit amendment | Positive source for their own restriction facts or explicit `none_confirmed` self-report; `unknown` requires clarification before plan confirmation |
| Human trainer/authorized reviewer | Authenticated staff decision with audit trail | Separately attributed assessment and confirmation of club visit within granted scope, never overriding known OWL conflict |
| Automated online trainer | Advisory proposal only | Review request or explanation |
| Mi Fitness | Health Connect if that installation writes the requested record type; alternatively user-initiated official data export | Activity observation |
| Zepp Life | Health Connect only if that installation writes data there; otherwise user export after a format sample is inspected | Activity observation |
| Google | Health Connect on Android; Google Health cloud API is a separate future integration | Activity observation |

The current repository has no Kotlin/Android project and no approved export samples. Initial deliverable therefore ends after Tasks 1–2. Tasks 3–4 are a second deployable slice and start when the Android shell and user-provided sample/permissions exist. This sequencing avoids inventing a vendor parser or credentials.

## File map

| Unit | Files |
|---|---|
| Provenance model | Create backend/clients/input_provenance.py and clients migration 0003; modify questionnaire_models.py |
| Declaration/attestation API | Modify backend/clients/questionnaire.py and clients/main.py; create backend/tests/test_input_provenance.py |
| Android import | Create Android Kotlin module when the shell is approved, including HealthConnectReader.kt and WebView bridge; add clients import route and tests |
| Export adapter | Create parser only for a supplied, versioned official export sample, with separate parser tests |

For each task, run its tests after writing them (expected FAIL for missing behavior), implement the smallest change, run them again (expected PASS), then commit only that task's files. Tasks 1–2: python -m pytest backend/tests/test_input_provenance.py -q. Task 3: python -m pytest backend/tests/test_health_import.py -q plus the Android module's Gradle test task once its project exists. Task 4: python -m pytest backend/tests/test_vendor_export.py -q. After Task 2 and Task 4, run python -m pytest backend/tests -q and npm run build. A missing Android module or vendor sample is a prerequisite, not a passing test.

### Task 1: Versioned declaration provenance

**Interfaces:** ProvenanceRecord stores client_id, fact_kind, fact_value, actor_id, actor_role, source_type, source_record_id, observed_at, recorded_at and revision. Existing PlanContext keeps its response shape; context_version changes when an effective declaration changes.

- [ ] Write test_client_declaration_provenance and test_declaration_changes_context in backend/tests/test_input_provenance.py; run for RED.
- [ ] Add clients_db migration and immutable provenance rows. Keep effective questionnaire answer separately from source history. Run tests for GREEN; commit.

### Task 2: Client self-report, optional human attestation and advisory online trainer

**Interfaces:** Existing authenticated questionnaire records client self-report. A new staff API is needed only for a separately attributed trainer assessment. Training continues using its current internal plan-context route.

- [ ] Write test_client_none_confirmed_is_self_report, test_client_limitation_is_restriction, test_activity_not_clearance, test_owl_conflict_cannot_be_overridden, test_stale_review_decision and test_no_cross_client_write; run for RED.
- [ ] Ensure questionnaire provenance records actor=client and source=self_report. The three states are `declared`, `none_confirmed`, `unknown`; `unknown` blocks plan confirmation and asks for clarification. A client `none_confirmed` answer supplies `profile_scope=none_confirmed` for the client's own plan context, while a declared limitation becomes an active restriction and requires scope evidence before a candidate can pass. Automated online trainer outputs can create review proposals only. Preserve known OWL conflict priority. Run tests for GREEN; commit.

### Task 3: Android Health Connect activity import

**Interfaces:** Native Android reader asks only for approved record permissions; clients import API accepts source type, source record ID, data type, measurement/time and data origin. No medical approval fields are accepted.

- [ ] Before implementation, create the Android shell per the architecture and choose exact data types from a consent screen specification. Start with ExerciseSession and Steps; add HeartRate only if a concrete product use is approved.
- [ ] Write native tests for denied/revoked permission, unavailable provider and duplicate sync; API tests for test_permission_revoked, test_duplicate_source_record, rejection of clearance fields, and proof that imported activity cannot create a club visit. Run for RED.
- [ ] Implement Health Connect native access and bounded import; deduplicate by client/source/type/source record ID. Surface source and sync status to the client. Run for GREEN; commit.

### Task 4: Vendor export import only with real samples

**Interfaces:** One parser per official export format, each returning the same imported observation DTO as Task 3.

- [ ] Obtain a user-authorized export sample and document exact vendor app/version, file format, timestamp units and data fields. If unavailable, keep this task unstarted.
- [ ] Write parser tests for valid file, malformed file, duplicate IDs, timezone and missing fields; run for RED.
- [ ] Add parser and preview-before-import. Never scrape private APIs or infer medical limitations from activity. Run for GREEN; commit.

## Parallelism and handoff

| Wave | Work | Executor / model | Dependency and file boundary |
|---|---|---|---|
| 1 | Task 1 provenance migration and questionnaire provenance | Native owns clients_db and contract; Luna/Medium agent can implement tests in separate worktree after interface freeze | Must finish before self-report logic or imports |
| 2 | Task 2 three-state self-report and current context behavior | Native integrates; Luna/Medium agent may implement backend clients tests/logic on assigned files | Sequential after Task 1; keep actor/source as client self-report |
| 3a | Health Connect native reader | Kotlin agent, GPT-6 Luna / Medium | Starts only after Android shell and import DTO are fixed; owns Android module only |
| 3b | Import API, persistence and deduplication | Separate Python agent, GPT-6 Luna / Medium | Can run in parallel with 3a once DTO is frozen; owns clients import files/migration only, not Android |
| 3c | Current platform permission and policy audit | Read-only agent, GPT-6.2 Sol / High | Parallel with 3a/3b; report only, no code |
| 4 | Vendor export parser for supplied sample | Luna/Medium agent | Sequential after real sample is provided; one parser per approved format |
| Final | Privacy, schema, permission and cross-service review | Fresh GPT-6.2 Sol / High reviewer; docs result updates GPT-6 Luna / Low | Reviewer read-only after merged integration; Native fixes and runs final acceptance |

Native owns privacy consent, client/training context semantics, merge order and end-to-end acceptance. All agents receive exact model/reasoning, task brief, exclusive files and a required test/output report. No two agents write the same file. If no Android shell or export sample exists, the corresponding wave stays unstarted rather than being represented by a placeholder implementation.

## Self-review

This plan does not make wearable data a clinical source, does not assume Zepp Life or Mi Fitness exposes a stable public API, and does not change OWL catalog ownership. It adds provenance and staff decisions before optional device integration. It requires a separate product decision for exact imported data types and a real vendor sample before implementing parsers.
