from uuid import UUID

import pytest

from backend.plan_contract import CatalogEvaluation, PlanContext, RepeatedPrescription, TemplateCatalog
from backend.training.calculation import calculate_plan, matching_templates


def inputs(fixtures, **patch):
    context = PlanContext(
        client_id=UUID(int=1), readiness="ready", context_version=UUID(int=2),
        revision_id=UUID(int=3), profile_version=UUID(int=4), profile={"training_level": "beginner"},
        answers=fixtures["clients"]["demo_client"]["answers"] | patch,
    )
    templates = TemplateCatalog.model_validate(fixtures["templates"])
    iris = {
        iri for template in matching_templates(context, templates)
        for slot in template.session_template.slots for iri in slot.exercise_pool_iris
    }
    source = fixtures["synthetic_catalog"]
    catalog = CatalogEvaluation(
        catalog_version=source["catalog_version"], source=source["source"],
        candidates=[entry for entry in source["entries"] if entry["exercise_iri"] in iris], unknown_iris=[],
    )
    return context, templates, catalog


def test_s01_s02_rank_by_preference(fixtures):
    for preferred, expected in ((25, [25, 35]), (35, [35, 25])):
        result = calculate_plan(*inputs(fixtures, preferred_session_minutes=preferred))
        assert result.status == "options_ready"
        assert [option.sessions[0].estimated_total_minutes for option in result.options] == expected
        assert all([session.weekday for session in option.sessions] == [2, 5] for option in result.options)
    result = calculate_plan(*inputs(fixtures, preferred_session_minutes=None))
    assert [option.template_key for option in result.options] == ["template_long", "template_short"]


def test_s04_and_s19_diagnostics(fixtures):
    result = calculate_plan(*inputs(fixtures, max_session_minutes=20, preferred_session_minutes=None))
    assert result.status == "no_options"
    assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"
    context, templates, catalog = inputs(fixtures, sessions_per_week=1)
    templates.entries = [t for t in templates.entries if t.sessions_per_week != 1]
    result = calculate_plan(context, templates, catalog)
    assert result.status == "no_options"
    assert result.reason_code == "NO_TEMPLATE_FOR_GOAL"
    assert result.diagnostics[0].exercise_iri is None


def test_hard_exclusion_precedes_missing_evidence(fixtures):
    iri = "http://www.example.org/sports-club-ai#KneeInjury"
    context, templates, catalog = inputs(fixtures, limitations_status="declared", limitation_iris=[iri])
    catalog.candidates[0].known_contraindication_iris = [iri]
    result = calculate_plan(context, templates, catalog)
    assert result.status == "review_required"
    assert any(d.code == "KNOWN_CONTRAINDICATION" and d.status == "excluded" for d in result.diagnostics)

    context.answers.max_session_minutes = 20
    result = calculate_plan(context, templates, catalog)
    assert result.status == "no_options"
    assert any(d.code == "SESSION_TIME_LIMIT_EXCEEDED" for d in result.diagnostics)


def test_combination_limits_and_deduplication(fixtures):
    context, templates, catalog = inputs(fixtures, max_session_minutes=60)
    short = templates.entries[0]
    slot = short.session_template.slots[0]
    slot.exercise_pool_iris = [row.exercise_iri for row in catalog.candidates]
    short.session_template.slots.append(slot.model_copy(deep=True))
    duplicate = short.model_copy(deep=True, update={"template_key": "zzz_duplicate"})
    templates.entries = [short, duplicate]
    result = calculate_plan(context, templates, catalog)
    assert [o.sessions[0].estimated_total_minutes for o in result.options] == [47, 56, 56]
    assert all(o.template_key == "template_short" for o in result.options)
    short.session_template.slots = []
    assert calculate_plan(context, templates.model_copy(update={"entries": [short]}), catalog).status == "no_options"


def test_missing_facts_remain_distinct_from_known_exclusions(fixtures):
    context, templates, catalog = inputs(fixtures)
    short, long = catalog.candidates
    long.required_equipment_ids = None
    catalog.candidates = [long]
    catalog.unknown_iris = [short.exercise_iri]
    result = calculate_plan(context, templates, catalog)
    assert result.status == "review_required"
    assert result.reason_code == "CATALOG_DATA_INCOMPLETE"
    assert {d.exercise_iri for d in result.diagnostics} == {short.exercise_iri, long.exercise_iri}

    short.exercise_focus = "cardio_endurance"
    long.required_equipment_ids = ["rack"]
    catalog.candidates = [short, long]
    catalog.unknown_iris = []
    result = calculate_plan(context, templates, catalog)
    assert result.status == "no_options"
    assert {d.code for d in result.diagnostics} == {"GOAL_MISMATCH", "EQUIPMENT_UNAVAILABLE"}


def test_unknown_mandatory_position_still_requires_time(fixtures):
    context, templates, catalog = inputs(fixtures, max_session_minutes=25)
    short = templates.entries[0]
    extra = short.session_template.slots[0].model_copy(update={"exercise_pool_iris": ["urn:unknown"]})
    short.session_template.slots.append(extra)
    result = calculate_plan(context, templates.model_copy(update={"entries": [short]}), catalog)
    assert result.status == "no_options"
    assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"


@pytest.mark.parametrize("rest_seconds", [120, 121])
def test_timed_sets_and_rest_count_toward_the_session_limit(fixtures, rest_seconds):
    context, templates, catalog = inputs(fixtures, max_session_minutes=25)
    short = templates.entries[0]
    templates.entries = [short]
    prescription = short.session_template.slots[0].prescription
    prescription.sets = 2
    prescription.duration_seconds = 600
    prescription.rest_seconds = rest_seconds
    catalog.candidates[0].estimated_position_minutes = 2

    result = calculate_plan(context, templates, catalog)

    if rest_seconds == 120:
        assert result.options[0].sessions[0].estimated_total_minutes == 25
        assert result.options[0].sessions[0].positions[0].estimated_position_minutes == 22
    else:
        assert result.status == "no_options"
        assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"


def test_fractional_position_times_are_rounded_at_session_level(fixtures):
    context, templates, catalog = inputs(fixtures, max_session_minutes=24)
    short = templates.entries[0]
    templates.entries = [short]
    slot = short.session_template.slots[0]
    slot.prescription.duration_seconds = 601
    slot.prescription.rest_seconds = None
    short.session_template.slots.append(slot.model_copy(deep=True))
    short.session_template.slots[1].prescription.rest_seconds = 120
    catalog.candidates[0].estimated_position_minutes = 2

    result = calculate_plan(context, templates, catalog)

    assert result.status == "options_ready"
    assert result.options[0].sessions[0].estimated_total_minutes == 24
    assert [position.estimated_position_minutes for position in result.options[0].sessions[0].positions] == [11, 11]


def test_reps_rest_exceeds_session_limit(fixtures):
    context, templates, catalog = inputs(fixtures)
    templates.entries = templates.entries[:1]
    templates.entries[0].session_template.slots[0].prescription = RepeatedPrescription(
        kind="reps", sets=5, reps=10, rest_seconds=600,
    )

    result = calculate_plan(context, templates, catalog)

    assert result.status == "no_options"
    assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"


@pytest.mark.parametrize("rest_seconds,expected", [(1920, "options_ready"), (1921, "no_options")])
def test_rest_inclusive_boundary(fixtures, rest_seconds, expected):
    context, templates, catalog = inputs(fixtures)
    templates.entries = templates.entries[:1]
    templates.entries[0].session_template.slots[0].prescription = RepeatedPrescription(
        kind="reps", sets=2, reps=10, rest_seconds=rest_seconds,
    )

    result = calculate_plan(context, templates, catalog)

    assert result.status == expected
    if result.options:
        assert result.options[0].sessions[0].estimated_total_minutes == 35
    else:
        assert result.reason_code == "SESSION_TIME_LIMIT_EXCEEDED"
