from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.plan_contract import Candidate, CatalogEvaluation, Evidence, PlanContext
from backend.training.models import ReviewDecision, ReviewRequest


def apply_review_evidence(db: Session, context: PlanContext, catalog: CatalogEvaluation) -> CatalogEvaluation:
    if not catalog.candidates or not context.answers or context.answers.limitations_status != "declared":
        return catalog
    limitation_iris = set(context.answers.limitation_iris)
    if not limitation_iris or not context.context_version:
        return catalog

    evidence_rows = db.execute(
        select(ReviewDecision.exercise_iri, ReviewDecision.coverage)
        .join(ReviewRequest, ReviewRequest.id == ReviewDecision.review_request_id)
        .where(
            ReviewRequest.client_id == context.client_id,
            ReviewDecision.outcome == "candidate_evidence_confirmed",
            ReviewDecision.context_version == context.context_version,
            ReviewDecision.catalog_version == catalog.catalog_version,
            ReviewDecision.exercise_iri.in_([candidate.exercise_iri for candidate in catalog.candidates]),
        )
    )
    by_iri = defaultdict(set)
    for exercise_iri, coverage in evidence_rows:
        by_iri[exercise_iri].update(coverage)
    if not by_iri:
        return catalog

    def apply_to_candidate(candidate: Candidate) -> Candidate:
        coverage = by_iri.get(candidate.exercise_iri, set()) & limitation_iris
        if not coverage or limitation_iris.intersection(candidate.known_contraindication_iris or []):
            return candidate
        existing = candidate.evidence
        if existing and existing.state == "confirmed_for_scope" and existing.context_version == context.context_version:
            coverage.update(existing.covered_limitation_iris or [])
        return candidate.model_copy(update={
            "evidence": Evidence(
                state="confirmed_for_scope", context_version=context.context_version,
                covered_limitation_iris=sorted(coverage),
            ),
        })

    return catalog.model_copy(update={"candidates": [apply_to_candidate(candidate) for candidate in catalog.candidates]})
