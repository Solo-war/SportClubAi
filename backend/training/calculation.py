from itertools import product

from backend.plan_contract import (
    Calculation, Candidate, CatalogEvaluation, Diagnostic, Explanation, PlanAnswers,
    PlanContext, PlanOption, PlanPosition, PlanSession, PlanTemplate, Prescription, Slot, TemplateCatalog,
)

LEVELS = ("beginner", "intermediate", "experienced")
REASONS = (
    "KNOWN_CONTRAINDICATION", "GOAL_MISMATCH", "EQUIPMENT_UNAVAILABLE",
    "SESSION_TIME_LIMIT_EXCEEDED", "NO_TEMPLATE_FOR_GOAL",
    "LIMITATION_EVIDENCE_MISSING", "CATALOG_NOT_VERIFIED", "CATALOG_DATA_INCOMPLETE",
)
REASON_RANK = {code: rank for rank, code in enumerate(REASONS)}


def matching_templates(context: PlanContext, templates: TemplateCatalog) -> list[PlanTemplate]:
    answers = context.answers
    return [
        template for template in templates.entries
        if template.goal_code == answers.goal_code and template.sessions_per_week == answers.sessions_per_week
    ]


def position_diagnostic(context: PlanContext, slot: Slot, candidate: Candidate | None, iri: str):
    return candidate_diagnostic(context, slot.slot_focus, candidate, iri)


def minimum_position_seconds(prescription: Prescription, estimated_minutes: int | None) -> int:
    catalog_seconds = (estimated_minutes or 1) * 60
    if prescription.kind == "timed":
        work_seconds = prescription.sets * prescription.duration_seconds
        rest_seconds = (prescription.sets - 1) * (prescription.rest_seconds or 0)
        return max(catalog_seconds, work_seconds + rest_seconds)
    return catalog_seconds


def estimate_position_minutes(prescription: Prescription, estimated_minutes: int | None) -> int:
    return (minimum_position_seconds(prescription, estimated_minutes) + 59) // 60


def candidate_diagnostic(context: PlanContext, slot_focus: str, candidate: Candidate | None, iri: str):
    answers = context.answers

    def diagnostic(status, code, limitation_iri=None):
        return Diagnostic(exercise_iri=iri, status=status, code=code, limitation_iri=limitation_iri)

    if candidate is None:
        return diagnostic("needs_review", "CATALOG_DATA_INCOMPLETE")
    conflicts = sorted(set(answers.limitation_iris) & set(candidate.known_contraindication_iris or []))
    if conflicts:
        return diagnostic("excluded", "KNOWN_CONTRAINDICATION", conflicts[0])
    if candidate.exercise_focus is not None and candidate.exercise_focus != slot_focus:
        return diagnostic("excluded", "GOAL_MISMATCH")
    if set(candidate.required_equipment_ids or []) - set(answers.available_equipment_ids):
        return diagnostic("excluded", "EQUIPMENT_UNAVAILABLE")
    if any(field is None for field in (
        candidate.exercise_focus, candidate.estimated_position_minutes,
        candidate.required_equipment_ids, candidate.known_contraindication_iris,
    )):
        return diagnostic("needs_review", "CATALOG_DATA_INCOMPLETE")
    if not candidate.is_catalog_verified:
        return diagnostic("needs_review", "CATALOG_NOT_VERIFIED")
    evidence = candidate.evidence
    if evidence and evidence.state == "confirmed_for_scope":
        if answers.limitations_status == "none_confirmed" and evidence.profile_scope == "none_confirmed":
            return None
        if (answers.limitations_status == "declared" and evidence.context_version == context.context_version
                and set(answers.limitation_iris) <= set(evidence.covered_limitation_iris or [])):
            return None
    return diagnostic("needs_review", "LIMITATION_EVIDENCE_MISSING")


def rank(option: PlanOption):
    return (
        option.explanation.total_preference_distance or 0,
        option.explanation.template_level_distance,
        option.template_key,
        tuple(position.exercise_iri for position in option.sessions[0].positions),
    )


def option_for(context: PlanContext, template: PlanTemplate, positions: list[PlanPosition], total: int):
    answers: PlanAnswers = context.answers
    preferred = answers.preferred_session_minutes
    return PlanOption(
        template_key=template.template_key,
        template_level=template.template_level,
        sessions=[
            PlanSession(weekday=day, estimated_total_minutes=total,
                        overhead_minutes=template.session_template.overhead_minutes, positions=positions)
            for day in sorted(answers.available_weekdays)[:template.sessions_per_week]
        ],
        explanation=Explanation(
            preferred_session_minutes=preferred,
            total_preference_distance=None if preferred is None else abs(total - preferred) * template.sessions_per_week,
            template_level_distance=abs(LEVELS.index(template.template_level) - LEVELS.index(context.profile.training_level)),
        ),
    )


def calculate_plan(context: PlanContext, templates: TemplateCatalog, catalog: CatalogEvaluation) -> Calculation:
    candidates = {candidate.exercise_iri: candidate for candidate in catalog.candidates}
    options = []
    diagnostics = {}
    pending_reasons = set()
    for template in matching_templates(context, templates):
        slots = template.session_template.slots
        if not slots or any(not slot.exercise_pool_iris for slot in slots):
            continue
        pools = []
        for slot in slots:
            pool = []
            for iri in dict.fromkeys(slot.exercise_pool_iris):
                candidate = candidates.get(iri)
                diagnostic = position_diagnostic(context, slot, candidate, iri)
                if diagnostic:
                    diagnostics[diagnostic.model_dump_json()] = diagnostic
                pool.append((iri, candidate, diagnostic))
            pools.append(pool)

        for combination in product(*pools):
            if any(diagnostic and diagnostic.status == "excluded" for _, _, diagnostic in combination):
                continue
            total_seconds = template.session_template.overhead_minutes * 60 + sum(
                minimum_position_seconds(slot.prescription, candidate.estimated_position_minutes if candidate else None)
                for slot, (_, candidate, _) in zip(slots, combination, strict=True)
            )
            if total_seconds > context.answers.max_session_minutes * 60:
                diagnostic = Diagnostic(exercise_iri=None, status="excluded", code="SESSION_TIME_LIMIT_EXCEEDED")
                diagnostics[diagnostic.model_dump_json()] = diagnostic
                continue
            reasons = {diagnostic.code for _, _, diagnostic in combination if diagnostic}
            if reasons:
                pending_reasons.update(reasons)
                continue
            positions = [
                PlanPosition(
                    exercise_iri=iri, display_name=candidate.display_name, slot_focus=slot.slot_focus,
                    estimated_position_minutes=estimate_position_minutes(
                        slot.prescription, candidate.estimated_position_minutes,
                    ),
                    prescription=slot.prescription,
                )
                for slot, (iri, candidate, _) in zip(slots, combination, strict=True)
            ]
            options.append(option_for(context, template, positions, (total_seconds + 59) // 60))

    unique = {}
    for option in sorted(options, key=rank):
        fingerprint = tuple(session.model_dump_json() for session in option.sessions)
        unique.setdefault(fingerprint, option)
    ordered = list(unique.values())[:3]
    if not ordered and not diagnostics:
        diagnostic = Diagnostic(exercise_iri=None, status="excluded", code="NO_TEMPLATE_FOR_GOAL")
        diagnostics[diagnostic.model_dump_json()] = diagnostic
    reasons = pending_reasons or {diagnostic.code for diagnostic in diagnostics.values() if diagnostic.status == "excluded"}
    return Calculation(
        status="options_ready" if ordered else "review_required" if pending_reasons else "no_options",
        options=ordered,
        diagnostics=sorted(diagnostics.values(), key=lambda d: (REASON_RANK[d.code], d.exercise_iri or "", d.limitation_iri or "")),
        reason_code=None if ordered else min(reasons, key=REASON_RANK.__getitem__),
    )
