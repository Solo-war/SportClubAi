# Ontology Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking.

**Goal:** Replace the synthetic runtime catalog with OWL 2.2 facts and versioned, reviewed supplemental metadata while preserving plan generation, publication and revalidation.

**Architecture:** The catalog service owns a read-only Owlready2 World and a small versioned metadata file. Training owns schedule, OWA admission policy, publication and manual review. Pellet checks ontology consistency and all three SWRL rules in an isolated verification command; it does not run for every HTTP request.

**Tech Stack:** Python, FastAPI, Pydantic, Owlready2, Java/Pellet, PostgreSQL, Alembic, Vue 3, Docker Compose, pytest.

**Spec:** AI_Trainer_Implementation_Context_Consolidated/docs/project/FEATURE_SPEC_PLAN_MVP.md, PLAN_MVP_API_AND_DATA.md, ACCEPTANCE.md, PLAN_MVP_TEST_FIXTURES.json, ARCHITECTURE.md and ontology/sports_club_ai_v2_2.owl. The chosen design is OWL facts plus versioned reviewed supplemental metadata.

## Global Constraints

- Keep the four-service target topology and existing public plan API response fields/status codes.
- Source of exercise IRI, focus, duration and known contraindications: OWL 2.2; do not copy them into the supplement.
- Missing facts remain unknown under OWA. A matching known contraindication always excludes, even after manual review.
- Research mappings in docs/ontology/external-catalog-candidates.json are unapproved; do not load them into production.
- Client and wearable statements are observations or declarations, never confirmation of medical suitability.
- The client is an allowed positive source for self-reported restriction facts and an explicit "no known restrictions" declaration. This declaration is scoped to the client's own report and is not clinical clearance; it never overrides known OWL contraindications.
- Questionnaire limitation state is exactly one of `declared`, `none_confirmed`, or `unknown`. `unknown` blocks plan confirmation until the client clarifies. A client declaration is not replaced by wearable activity.
- Wearable/app activity is history only; it is not a club visit and cannot establish exercise suitability. A club visit requires staff confirmation in its owning feature.
- Make the effective catalog version a digest of OWL bytes, approved supplement revision and evaluation policy revision. Published snapshots keep their historical version.
- A dependency failure returns 503; it must not become no_options or create a review task.

## Review Focus

1. Unknown equipment metadata must yield needs_review rather than treating null as an empty list; Task 3 test_catalog_missing_equipment.
2. A known contraindication must outrank a stale or positive manual decision; Task 4 test_known_conflict_precedes_evidence.
3. An OWL update between generation and confirmation must reject stale publication; Task 5 test_owl_change_blocks_confirmation.
4. An invalid or inconsistent OWL must fail catalog readiness with 503 on dependent calls; Task 1 test_invalid_ontology_fails_closed.
5. A changed supplement or revoked approval must block current execution until revalidation; Task 5 test_revoked_evidence_blocks_current.

---

## File map and dependency chain

| Unit | Files | Owner |
|---|---|---|
| OWL load and snapshot | Create backend/catalog/ontology.py; modify backend/catalog/main.py, backend/Dockerfile, backend/pyproject.toml, compose.yaml | Catalog |
| Pellet verification | Create backend/catalog/verify_ontology.py and backend/tests/test_ontology_reasoning.py | Catalog |
| Approved supplement | Create backend/catalog/supplement.py and backend/catalog/data/supplement.json; create backend/tests/test_catalog_ontology.py | Catalog |
| OWA admission | Modify backend/training/calculation.py and backend/training/validation.py; create backend/tests/test_ontology_admission.py | Training |
| End-to-end consistency | Modify backend/training/plan_requests.py, backend/training/publication.py, backend/training/current_plan.py and relevant tests | Training |
| Client references and UI | Modify backend/clients/questionnaire.py, src/QuestionnaireView.vue, src/PlanRequestView.vue only where a current field/code requires it | Clients/Vue |

Dependency order: OWL loader → Pellet and supplement → catalog API → admission → generation/publication/current → acceptance.

For each task, run the named test command immediately after writing the test (expected FAIL for the missing behavior), then after implementation (expected PASS), then commit only that task's files. Commands: Task 1 and 3: python -m pytest backend/tests/test_catalog_ontology.py -q; Task 2: python -m pytest backend/tests/test_ontology_reasoning.py -q; Task 4: python -m pytest backend/tests/test_ontology_admission.py -q; Task 5: python -m pytest backend/tests/test_plan_requests.py backend/tests/test_plan_publication.py backend/tests/test_current_plan.py -q; Task 6: python -m pytest backend/tests/test_plan_requests.py backend/tests/test_plan_validation.py -q. Task 7: python -m pytest backend/tests -q, npx playwright test, npm run build, docker compose config --quiet. Expected GREEN means exit code 0 and all named assertions pass.

### Task 1: Load a real, immutable OWL snapshot

**Interfaces:** load_snapshot(path: Path) -> OntologySnapshot with ontology_version, exercise_by_iri and limitation_by_iri; invalid files raise CatalogLoadError. Catalog service reads one snapshot per process and exposes explicit health failure.

- [ ] Write test_owl_seven_exercises_and_known_conflicts and test_invalid_ontology_fails_closed in backend/tests/test_catalog_ontology.py. Assert seven Exercise descendants/instances, squats contraindicatedFor KneeInjury and burpees_hiit for KneeInjury and Hypertension; missing isCatalogVerified remains null; snapshot maps cannot be mutated; invalid path/content raises CatalogLoadError. Add readiness tests proving explicit synthetic mode does not require OWL and real mode reports 503 on invalid OWL.
- [ ] Run those tests and record RED.
- [ ] Add Owlready2 0.51 as a catalog-only optional dependency and an OWL file mount/copy. Do not install Owlready2 in clients or training images, and lazy-import it only in the catalog process. Implement loader with a fresh World and file URI; validate required properties, unique IRI, positive duration and focus. Do not query or mutate demo individuals as application clients.
- [ ] Run `python -m pytest backend/tests/test_catalog_ontology.py backend/tests/test_catalog_readiness.py -q` for GREEN; run the full backend suite with its Compose test services; commit loader and packaging.

### Task 2: Reproduce Pellet consequences

**Interfaces:** verify_ontology(path: Path) -> ReasoningReport; nonzero exit for inconsistent ontology, unsatisfiable named classes or missing expected inferences. Use the complete v2.2 OWL in an isolated World.

- [ ] Write test_pellet_v22_consequences in backend/tests/test_ontology_reasoning.py for three rules, Petrov→squats, Petrov→Strat_SafeExerciseSwap, Volkova→NeedsLoadAdjustment, Sidorov/Smirnov→NeedsRetentionIntervention, and negative Petrov cases. Add boundary fixture 7 days/0.50 and negative controls 6/0.50, 7/0.49, absent risk.
- [ ] Run test to record RED.
- [ ] Package a supported Java runtime and implement Owlready2 sync_reasoner_pellet(infer_property_values=True). Emit machine-readable report with ontology digest and assertion results. Keep this command outside request handling.
- [ ] Run test for GREEN and verify the command in Compose; commit.

### Task 3: Supplement and current catalog API

**Interfaces:** load_supplement(path: Path, snapshot: OntologySnapshot) -> Supplement; evaluate(request: EvaluateCandidatesRequest, snapshot, supplement) -> CatalogEvaluation. Keep /internal/v1/catalog/form-references and /evaluate-candidates shapes. The client's explicit `none_confirmed` is the provenance-backed source for profile scope `none_confirmed`; declared restrictions still require per-limitation scope evidence to avoid `LIMITATION_EVIDENCE_MISSING`.

- [ ] Write test_catalog_missing_equipment, test_unknown_iri, test_catalog_version_changes, test_form_references_from_owl, test_unapproved_research_data_rejected. A supplement record needs IRI, equipment IDs or null, source URI/revision, reviewed_by, reviewed_at and record_version. Evidence records also need covered limitation IRIs, context/profile scope, decision basis and revision.
- [ ] Run those tests for RED.
- [ ] Implement strict schema and loader. Reject supplement facts that duplicate OWL focus, duration or contraindications, unknown IRI, duplicate IRI or unverifiable source fields. Start with an empty approved supplement, not the research file. Use OWL limitations for form references and only approved equipment IDs for equipment references. Keep client declaration provenance in clients_db; do not copy it into global catalog records.
- [ ] Replace synthetic catalog reads in backend/catalog/main.py with the snapshot and supplement. Preserve Candidate/Evidence shape and return unknowns/nulls explicitly. Digest OWL+supplement+policy for catalog_version; source identifies owl_v2_2. Run tests for GREEN; commit.

### Task 4: OWA and explanations in training

**Interfaces:** position_diagnostic(context, slot, candidate, iri) -> Diagnostic | None remains shared by generation and validate_saved_plan. Reuse existing stable reason codes.

- [ ] Write test_known_conflict_precedes_evidence, test_catalog_missing_equipment, test_declared_limitation_without_scope_evidence_needs_review, test_self_reported_none_not_medical_approval, test_exclusion_explanation_contains_limitation_iri in backend/tests/test_ontology_admission.py.
- [ ] Include test_unknown_limitations_blocks_generation_and_confirmation and assert the user must clarify `unknown` before a plan can be confirmed.
- [ ] Run tests for RED. Review existing tests for assumptions that synthetic catalog is the default.
- [ ] Adjust only the admission policy required by real OWL facts. In particular, null contraindication/equipment metadata stays unknown; a known IRI intersection is excluded before considering scope evidence. An authenticated client's explicit `none_confirmed` declaration supplies profile-scope evidence for their own context. A declared limitation is accepted as a restriction immediately; allowing exercises despite it requires explicit coverage evidence. Neither declaration is medical clearance.
- [ ] Run tests for GREEN; commit.

### Task 5: Preserve generation, publication and current plans

**Interfaces:** Existing POST /api/v1/plans/requests, POST /{request_id}/confirm, GET /api/v1/plans/current and POST /current/revalidate remain unchanged. InputVersions.catalog_version uses the effective digest.

- [ ] Add test_owl_change_blocks_confirmation, test_revoked_evidence_blocks_current, test_no_eligible_creates_one_review, test_catalog_failure_creates_no_review and test_existing_synthetic_fixture_mode_only_when_explicit in backend/tests.
- [ ] Run tests for RED.
- [ ] Remove direct runtime imports of demo_data from training plan_requests.py and validation.py. Load production templates from a separate versioned approved file; keep prior synthetic templates solely for explicit test/demo mode. Map all template pool IRIs to OWL and reject unknown IRIs at startup. Preserve replay, client locks, historical snapshots and existing 409/503 behavior.
- [ ] Run tests for GREEN; commit.

### Task 6: Explain uncertainty and manual review state

**Interfaces:** Existing PlanRequestResult.diagnostics and review fields remain; no new public route is required for this stage. Existing ReviewRequest deduplication remains in training_db.

- [ ] Add API tests for exclusion reason KNOWN_CONTRAINDICATION with limitation IRI, review_required for missing scope evidence, one deduplicated review task, no task on 503, and unchanged published plan while revalidation is blocked.
- [ ] Run tests for RED.
- [ ] Adjust catalog-to-training diagnostic provenance and Vue copy only where existing reason fields cannot explain the result. Do not expose private medical notes. Confirm old GET request snapshots remain readable; run tests for GREEN; commit.

### Task 7: Acceptance and compatibility

**Interfaces:** No new public contract.

- [ ] Run OWL/Pellet checks separately from catalog/fixture tests and separately from API/DB/Vue tests, as AGENTS.md requires.
- [ ] Assert imported activity cannot change limitations_status, pass a candidate, or create a confirmed club visit; visit confirmation remains a staff-owned action.
- [ ] Run S03/S04/S07/S08/S09/S16/S17 plus existing S01/S02 under explicit synthetic fixture mode; add an OWL-backed end-to-end case for real known conflict, unknown evidence, manual task, and current-plan revalidation. Assert zero known-conflict or unverified publications.
- [ ] Run full backend suite, Playwright, Vue build and Compose config. Record versions of Java, Owlready2 and OWL digest in the results; commit documentation and any compatibility fixes.

## Parallelism and handoff

### Model assignment

| Work | Executor | Model / reasoning | Boundary |
|---|---|---|---|
| Cross-service contracts, OWA policy, versioning, merge decisions | Native lead | Current session model; model switching is unavailable | Owns shared interfaces and final integration |
| Ontology/domain review, source/license assessment, architecture conflicts | Independent agent | GPT-6.2 Sol / High | Read-only report; no product edits |
| Python implementation, API logic and automated tests | Implementation agent when parallel; otherwise Native | GPT-6 Luna / Medium | One task and its exclusive file set |
| Vue implementation or browser tests | UI agent when present | GPT-6 Luna / Medium | Vue/client files only, after contract is fixed |
| Documentation updates | Documentation agent | GPT-6 Luna / Low | Docs only; must not change contracts silently |
| Final whole-branch review | Fresh reviewer agent | GPT-6.2 Sol / High | Read-only; review package + spec + ledger |

### Ordered waves

| Wave | Work | Agent schedule and dependency |
|---|---|---|
| 0. Baseline | Native checks branch, migrations, tests and interfaces; records baseline | Sequential, Native only |
| 1. OWL loader | Task 1 implementation | One Luna/Medium implementation agent or Native. No parallel writer because this creates the snapshot interface. |
| 2. Independent verification | Task 2 Pellet test/command and Task 3 supplement/API | After Task 1 interface is fixed, two Luna/Medium agents may work in separate worktrees in parallel. Task 2 owns verify_ontology.py/reasoning tests; Task 3 owns supplement.py/catalog tests/main.py. Native reviews each integration sequentially and resolves shared dependency/config changes. |
| 3. Admission policy | Task 4 | Sequential after Task 3, Luna/Medium or Native; it consumes Candidate semantics and is a safety-critical shared rule. |
| 4. Existing plan flows | Task 5 | Sequential, Native owns plan_requests.py, publication.py, current_plan.py and cross-service context/version choices. A Luna/Medium agent may prepare isolated tests only after Native freezes exact interfaces. |
| 5. Explanations/UI | Task 6 | Backend diagnostics first, then Vue. Luna/Medium UI agent may work after error codes and response shape are frozen; do not overlap Task 5 files. |
| 6. Acceptance/docs/review | Task 7 | A Luna/Low agent may update result documentation after evidence exists. Then one fresh GPT-6.2 Sol/High reviewer checks the whole branch. Native handles any fix pass and final suite. |

Do not let two agents edit the same file or shared contract at once. Every agent receives a task brief, exact allowed files, the model/reasoning from this table, required RED→GREEN evidence, and a return format listing changed files and command output. Agent work is sequential at integration gates even when isolated tasks in one wave run concurrently. Existing synthetic fixtures remain explicit test/demo inputs; never silently promote them to the production catalog.

## Scope boundary

Importing wearable data and allowing staff/online trainer to assert restrictions are separate from the catalog's knowledge facts. They require identity, consent, provenance and revocation rules in clients_db. Follow the companion plan 2026-12-10-health-inputs.md after the ontology core contract is agreed. No wearable measurement is evidence that an exercise is medically safe.

## Self-review

Coverage: OWL load, real references, contraindications, OWA, explanations, review deduplication, Pellet, generation/publication/revalidation, version drift and old synthetic tests all have owner tasks. No catalog database, per-request Pellet, automatic clinical approval, new public API or new service is introduced. Existing client/training DB ownership and internal HTTP boundaries are preserved. Unknown client limitation status blocks confirmation; the client may clarify only their own declaration. Activity imports cannot alter this state or mark a club visit.
