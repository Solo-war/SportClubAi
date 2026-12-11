from backend.plan_contract import Evidence, Slot
from backend.tests.test_plan_calculation import inputs
from backend.training.calculation import position_diagnostic


LIMITATION = "http://www.example.org/sports-club-ai#KneeInjury"


def candidate_for(context, catalog):
    candidate = catalog.candidates[0].model_copy(deep=True)
    candidate.exercise_iri = "urn:exercise"
    return candidate


def matching_slot(candidate):
    return Slot(
        slot_focus=candidate.exercise_focus,
        exercise_pool_iris=[candidate.exercise_iri],
        prescription={"kind": "reps", "sets": 1, "reps": 1},
    )


def test_known_conflict_precedes_positive_scope_evidence(fixtures):
    context, _, catalog = inputs(fixtures, limitations_status="declared", limitation_iris=[LIMITATION])
    candidate = candidate_for(context, catalog)
    candidate.known_contraindication_iris = [LIMITATION]
    candidate.evidence = Evidence(
        state="confirmed_for_scope", covered_limitation_iris=[LIMITATION], context_version=context.context_version
    )

    result = position_diagnostic(context, matching_slot(candidate), candidate, candidate.exercise_iri)

    assert result.status == "excluded"
    assert result.code == "KNOWN_CONTRAINDICATION"
    assert result.limitation_iri == LIMITATION


def test_catalog_missing_equipment_stays_unknown(fixtures):
    context, _, catalog = inputs(fixtures)
    candidate = candidate_for(context, catalog)
    candidate.required_equipment_ids = None

    result = position_diagnostic(context, matching_slot(candidate), candidate, candidate.exercise_iri)

    assert result.status == "needs_review"
    assert result.code == "CATALOG_DATA_INCOMPLETE"


def test_declared_limitation_without_scope_evidence_needs_review(fixtures):
    context, _, catalog = inputs(fixtures, limitations_status="declared", limitation_iris=[LIMITATION])
    candidate = candidate_for(context, catalog)
    candidate.evidence = Evidence(
        state="confirmed_for_scope", covered_limitation_iris=[], context_version=context.context_version
    )

    result = position_diagnostic(context, matching_slot(candidate), candidate, candidate.exercise_iri)

    assert result.status == "needs_review"
    assert result.code == "LIMITATION_EVIDENCE_MISSING"


def test_none_confirmed_self_report_does_not_verify_exercise_safety(fixtures):
    context, _, catalog = inputs(fixtures, limitations_status="none_confirmed", limitation_iris=[])
    candidate = candidate_for(context, catalog)
    candidate.is_catalog_verified = False
    candidate.evidence = Evidence(
        state="confirmed_for_scope", profile_scope="none_confirmed", context_version=context.context_version
    )

    result = position_diagnostic(context, matching_slot(candidate), candidate, candidate.exercise_iri)

    assert result.status == "needs_review"
    assert result.code == "CATALOG_NOT_VERIFIED"


def test_exclusion_explanation_identifies_limitation_iri(fixtures):
    context, _, catalog = inputs(fixtures, limitations_status="declared", limitation_iris=[LIMITATION])
    candidate = candidate_for(context, catalog)
    candidate.known_contraindication_iris = [LIMITATION]

    result = position_diagnostic(context, matching_slot(candidate), candidate, candidate.exercise_iri)

    assert result.status == "excluded"
    assert result.code == "KNOWN_CONTRAINDICATION"
    assert result.limitation_iri == LIMITATION
