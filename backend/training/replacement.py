from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.common import ApiError
from backend.plan_contract import (
    Calculation, CatalogEvaluation, Diagnostic, Explanation, PlanContext, PlanOption, PlanPosition,
    PlanSession, PlanTemplate, Slot, TemplateCatalog,
)
from backend.training.calculation import LEVELS, REASON_RANK, estimate_position_minutes, matching_templates, position_diagnostic
from backend.training.decision import attach_replacement_decision_notes
from backend.training.ml_replacement import load_replacement_model, rank_replacements
from backend.training.models import Plan, PlanItem, PlanSessionRow, PlanVersion
from backend.training.validation import validate_saved_plan


def require_replacement_base(db: Session, client_id: UUID, version_id: UUID, item_id: UUID) -> None:
    entry = db.execute(
        select(Plan.current_version_id, PlanVersion.status)
        .join(PlanVersion, PlanVersion.plan_id == Plan.id)
        .join(PlanSessionRow, PlanSessionRow.plan_version_id == PlanVersion.id)
        .join(PlanItem, PlanItem.plan_session_id == PlanSessionRow.id)
        .where(Plan.client_id == client_id, PlanVersion.id == version_id, PlanItem.id == item_id)
    ).one_or_none()
    if entry is None:
        raise ApiError(404, "NOT_FOUND", "Позиция плана не найдена")
    if entry.current_version_id != version_id or entry.status not in {"active", "paused"}:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")


def load_replacement_base(
    db: Session, client_id: UUID, version_id: UUID, item_id: UUID,
) -> tuple[list[PlanSession], int, int]:
    from backend.training.current_plan import snapshot

    require_replacement_base(db, client_id, version_id, item_id)
    current, _ = snapshot(db, client_id)
    if current is None or current.plan_version_id != version_id:
        raise ApiError(409, "STALE_OPTIONS", "Текущая версия плана изменилась")
    session_index, position_index = next(
        (session_index, position_index)
        for session_index, session in enumerate(current.sessions)
        for position_index, position in enumerate(session.positions)
        if position.item_id == item_id
    )
    return [PlanSession.model_validate(session.model_dump()) for session in current.sessions], session_index, position_index


def replacement_pool(
    context: PlanContext, templates: TemplateCatalog, position: PlanPosition,
) -> dict[str, PlanTemplate]:
    by_iri = {}
    ordered = sorted(
        matching_templates(context, templates),
        key=lambda template: (level_distance(context, template.template_level), template.template_key),
    )
    for template in ordered:
        for slot in template.session_template.slots:
            if slot.slot_focus == position.slot_focus:
                for iri in (*slot.exercise_pool_iris, *slot.replacement_pool_iris):
                    if iri != position.exercise_iri:
                        by_iri.setdefault(iri, template)
    return by_iri


def level_distance(context: PlanContext, level: str) -> int:
    return abs(LEVELS.index(level) - LEVELS.index(context.profile.training_level))


def diagnostic_order(code: str):
    return REASON_RANK.get(code, len(REASON_RANK)), code


def replacement_options(
    context: PlanContext, base_sessions: list[PlanSession], session_index: int, position_index: int,
    catalog: CatalogEvaluation, *, candidate_templates: dict[str, PlanTemplate] | None = None,
) -> Calculation:
    original_session = base_sessions[session_index]
    original = original_session.positions[position_index]
    candidates = {candidate.exercise_iri: candidate for candidate in catalog.candidates}
    # Callers evaluating saved positions alongside the template pool identify that pool explicitly.
    pool = (set(candidates) | set(catalog.unknown_iris)) if candidate_templates is None else candidate_templates.keys()
    alternatives = sorted(set(pool) - {original.exercise_iri})

    def diagnose(position: PlanPosition, iri: str):
        slot = Slot(slot_focus=position.slot_focus, prescription=position.prescription, exercise_pool_iris=[])
        return position_diagnostic(context, slot, candidates.get(iri), iri)

    unchanged = [
        diagnostic
        for i, session in enumerate(base_sessions)
        for j, position in enumerate(session.positions)
        if (i, j) != (session_index, position_index)
        if (diagnostic := diagnose(position, position.exercise_iri)) is not None
    ]
    diagnostics = {}
    source_diagnostic = diagnose(original, original.exercise_iri)
    if source_diagnostic and source_diagnostic.code == "KNOWN_CONTRAINDICATION":
        diagnostics[source_diagnostic.model_dump_json()] = source_diagnostic

    options = []
    pending_reasons = set()
    exclusion_reasons = set()
    for iri in alternatives:
        candidate = candidates.get(iri)
        positions = original_session.positions.copy()
        positions[position_index] = original.model_copy(update={
            "exercise_iri": iri, "display_name": candidate.display_name if candidate else None,
        })
        sessions = base_sessions.copy()
        sessions[session_index] = original_session.model_copy(update={"positions": positions})
        validation = validate_saved_plan(context, sessions, catalog)
        if validation.result != "passed":
            details = unchanged.copy()
            candidate_diagnostic = diagnose(original, iri)
            if candidate_diagnostic:
                details.append(candidate_diagnostic)
            details.extend(
                Diagnostic(exercise_iri=None, status="excluded", code=code)
                for code in set(validation.reason_codes) - {detail.code for detail in details}
            )
            diagnostics.update((detail.model_dump_json(), detail) for detail in details)
            excluded = {detail.code for detail in details if detail.status == "excluded"}
            if excluded:
                exclusion_reasons.update(excluded)
            else:
                pending_reasons.update(detail.code for detail in details)
            continue

        sessions = [
            session.model_copy(update={
                "estimated_total_minutes": minutes,
                "positions": [
                    position.model_copy(update={
                        "estimated_position_minutes": estimate_position_minutes(
                            position.prescription, candidates[position.exercise_iri].estimated_position_minutes,
                        ),
                    })
                    for position in session.positions
                ],
            })
            for session, minutes in zip(sessions, validation.estimated_session_minutes, strict=True)
        ]
        preferred = context.answers.preferred_session_minutes
        template = candidate_templates[iri] if candidate_templates is not None else None
        level = template.template_level if template else context.profile.training_level
        options.append(PlanOption(
            template_key=template.template_key if template else "replacement", template_level=level, sessions=sessions,
            replacement_candidate_minutes=candidate.estimated_position_minutes,
            explanation=Explanation(
                preferred_session_minutes=preferred,
                total_preference_distance=None if preferred is None else sum(
                    abs(session.estimated_total_minutes - preferred) for session in sessions
                ),
                template_level_distance=level_distance(context, level),
            ),
        ))

    if not alternatives:
        no_template = Diagnostic(exercise_iri=None, status="excluded", code="NO_TEMPLATE_FOR_GOAL")
        diagnostics[no_template.model_dump_json()] = no_template
        exclusion_reasons.add(no_template.code)
    return Calculation(
        status="options_ready" if options else "review_required" if pending_reasons else "no_options",
        options=options,
        diagnostics=sorted(
            diagnostics.values(), key=lambda d: (diagnostic_order(d.code), d.exercise_iri or "", d.limitation_iri or ""),
        ),
        reason_code=None if options else min(pending_reasons or exclusion_reasons, key=diagnostic_order),
    )


def calculate_replacement(
    context: PlanContext, base_sessions: list[PlanSession], session_index: int, position_index: int,
    catalog: CatalogEvaluation, *, candidate_templates: dict[str, PlanTemplate] | None = None,
) -> Calculation:
    result = replacement_options(context, base_sessions, session_index, position_index, catalog,
                                 candidate_templates=candidate_templates)
    model = load_replacement_model() if result.options else None
    ordered, ranking_source = rank_replacements(result.options, context, model)
    annotated = attach_replacement_decision_notes(ordered, context)
    result.options = annotated[:3]
    for option in result.options:
        option.explanation.ranking_source = ranking_source
        if ranking_source == "ml":
            option.explanation.ml_model_version = model["model_version"]
            option.explanation.ml_data_source = model["data_source"]
            if model.get("data_as_of") is not None:
                option.explanation.ml_data_as_of = datetime.fromisoformat(model["data_as_of"])
    return result
