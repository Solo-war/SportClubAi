from backend.plan_contract import RepeatedPrescription
from backend.tests.test_plan_calculation import inputs
from backend.training.calculation import calculate_plan
from backend.training.validation import validate_saved_plan


def test_saved_option_validation(fixtures):
    context, templates, catalog = inputs(fixtures)
    sessions = calculate_plan(context, templates, catalog).options[0].sessions
    assert validate_saved_plan(context, sessions, catalog).result == "passed"
    catalog.candidates[0].estimated_position_minutes = 24
    check = validate_saved_plan(context, sessions, catalog)
    assert check.estimated_session_minutes == [27, 27]
    assert sessions[0].estimated_total_minutes == 25

    context.answers.limitations_status = "declared"
    context.answers.limitation_iris = ["urn:limitation"]
    check = validate_saved_plan(context, sessions, catalog)
    assert check.result == "not_eligible"
    catalog.candidates[0].known_contraindication_iris = ["urn:limitation"]
    assert validate_saved_plan(context, sessions, catalog).result == "conflict"


def test_saved_option_does_not_depend_on_ranking(fixtures):
    context, templates, catalog = inputs(fixtures)
    sessions = calculate_plan(context, templates, catalog).options[0].sessions
    context.answers.preferred_session_minutes = 35
    assert validate_saved_plan(context, sessions, catalog).result == "passed"
    context.answers.available_weekdays = [1, 3]
    assert validate_saved_plan(context, sessions, catalog).result == "not_eligible"
    assert validate_saved_plan(context, [], catalog).result == "not_eligible"


def test_all_sessions_and_positions_are_checked(fixtures):
    context, templates, catalog = inputs(fixtures)
    options = calculate_plan(context, templates, catalog).options
    sessions = [options[0].sessions[0], options[1].sessions[1]]
    catalog.candidates[1].required_equipment_ids = ["rack"]
    check = validate_saved_plan(context, sessions, catalog)
    assert check.result == "not_eligible"
    assert "EQUIPMENT_UNAVAILABLE" in check.reason_codes


def test_missing_catalog_duration_cannot_hide_a_timed_session_over_budget(fixtures):
    context, templates, catalog = inputs(fixtures)
    sessions = calculate_plan(context, templates, catalog).options[0].sessions
    catalog.candidates[0].estimated_position_minutes = None
    context.answers.max_session_minutes = 24

    check = validate_saved_plan(context, sessions, catalog)

    assert check.result == "not_eligible"
    assert check.reason_codes == ["CATALOG_DATA_INCOMPLETE", "SESSION_TIME_LIMIT_EXCEEDED"]
    assert check.estimated_session_minutes == [None, None]


def test_reps_rest_exceeds_session_limit(fixtures):
    context, templates, catalog = inputs(fixtures)
    sessions = calculate_plan(context, templates, catalog).options[0].sessions
    for session in sessions:
        session.positions[0].prescription = RepeatedPrescription(kind="reps", sets=5, reps=10, rest_seconds=600)

    check = validate_saved_plan(context, sessions, catalog)

    assert check.result == "not_eligible"
    assert check.reason_codes == ["SESSION_TIME_LIMIT_EXCEEDED"]
    assert check.estimated_session_minutes == [43, 43]
