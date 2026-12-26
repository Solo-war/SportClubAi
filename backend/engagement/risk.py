from datetime import datetime
import math
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.common import ApiError
from backend.engagement.clock import ensure_utc, utc_now
from backend.engagement.db import upsert_insert
from backend.engagement.models import ActivitySummary, RiskUpdate

RISK_MODEL_VERSION = "bayes_v1_reference"
MANUAL_PRIOR_VERSION = "manual_prior_v1"

RISK_EVIDENCE_PRESETS: dict[str, dict[str, float | str]] = {
    "return_visit_confirmed": {
        "p_e_given_h": 0.15,
        "p_e_given_not_h": 0.70,
        "evidence_source": "return_visit_confirmed",
    },
    "contraindication_complaint": {
        "p_e_given_h": 0.65,
        "p_e_given_not_h": 0.20,
        "evidence_source": "contraindication_complaint",
    },
}


class RiskUpdateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    update_id: UUID
    client_id: UUID
    operation: Literal["set_prior", "bayesian_update"]
    evidence_key: str
    prior_score: float | None
    posterior_score: float
    p_e_given_h: float | None
    p_e_given_not_h: float | None
    risk_score: float
    risk_source: str
    risk_model_version: str
    risk_updated_at: datetime
    current_status: str
    previous_status: str | None
    returning_since: datetime | None


def _validate_probability(value: float, *, name: str, strict_open: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Поле «{name}» должно быть числом")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"Поле «{name}» должно быть конечным числом")
    if strict_open:
        if not (0.0 < num < 1.0):
            raise ValueError(f"Поле «{name}» должно быть строго в диапазоне (0, 1)")
    elif not (0.0 <= num <= 1.0):
        raise ValueError(f"Поле «{name}» должно быть в диапазоне [0, 1]")
    return num


def bayesian_update(prior: float, p_e_given_h: float, p_e_given_not_h: float) -> float:
    """Compute posterior P(H|E) via Bayes' theorem with strict bound validation."""
    p_h = _validate_probability(prior, name="prior", strict_open=True)
    p_eh = _validate_probability(p_e_given_h, name="p_e_given_h")
    p_enh = _validate_probability(p_e_given_not_h, name="p_e_given_not_h")
    numerator = p_eh * p_h
    denominator = numerator + p_enh * (1.0 - p_h)
    if denominator <= 0.0:
        raise ValueError("Знаменатель формулы Байеса должен быть больше нуля")
    return numerator / denominator


def _lock_activity_summary(db: Session, client_id: UUID) -> ActivitySummary:
    summary = db.scalar(
        select(ActivitySummary)
        .where(ActivitySummary.client_id == client_id)
        .with_for_update()
    )
    if summary is None:
        db.rollback()
        raise ApiError(
            409,
            "NO_CONFIRMED_VISIT",
            "У клиента ещё нет подтверждённых визитов для оценки риска",
        )
    return summary


def _build_result(
    summary: ActivitySummary,
    *,
    update_id: UUID,
    operation: Literal["set_prior", "bayesian_update"],
    evidence_key: str,
    prior_score: float | None,
    posterior_score: float,
    p_e_given_h: float | None,
    p_e_given_not_h: float | None,
) -> RiskUpdateResult:
    return RiskUpdateResult(
        update_id=update_id,
        client_id=summary.client_id,
        operation=operation,
        evidence_key=evidence_key,
        prior_score=prior_score,
        posterior_score=posterior_score,
        p_e_given_h=p_e_given_h,
        p_e_given_not_h=p_e_given_not_h,
        risk_score=summary.risk_score if summary.risk_score is not None else posterior_score,
        risk_source=summary.risk_source or "",
        risk_model_version=summary.risk_model_version or "",
        risk_updated_at=ensure_utc(summary.risk_updated_at),
        current_status=summary.current_status,
        previous_status=summary.previous_status,
        returning_since=ensure_utc(summary.returning_since) if summary.returning_since is not None else None,
    )


def set_client_risk_prior(
    db: Session,
    *,
    client_id: UUID,
    staff_id: UUID,
    prior: float,
    risk_source: str,
    now: datetime | None = None,
) -> RiskUpdateResult:
    """Persist an explicit baseline risk prior without modifying attendance status."""
    try:
        validated_prior = _validate_probability(prior, name="prior")
    except ValueError as exc:
        raise ApiError(
            422,
            "INVALID_INPUT",
            str(exc),
            fields=[{"field": "prior", "code": "INVALID_RANGE"}],
        ) from exc

    cleaned_source = (risk_source or "").strip()
    if not cleaned_source:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Укажите источник оценки риска",
            fields=[{"field": "risk_source", "code": "REQUIRED"}],
        )
    if len(cleaned_source) > 40:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Источник оценки риска не должен превышать 40 символов",
            fields=[{"field": "risk_source", "code": "MAX_LENGTH"}],
        )

    now_utc = utc_now(now)
    summary = _lock_activity_summary(db, client_id)

    update_id = uuid4()
    evidence_key = f"prior:{update_id}"
    db.add(
        RiskUpdate(
            id=update_id,
            client_id=client_id,
            staff_id=staff_id,
            operation="set_prior",
            evidence_key=evidence_key,
            prior_score=None,
            posterior_score=validated_prior,
            p_e_given_h=None,
            p_e_given_not_h=None,
            evidence_source=cleaned_source,
            model_version=MANUAL_PRIOR_VERSION,
            created_at=now_utc,
        )
    )
    summary.risk_score = validated_prior
    summary.risk_source = cleaned_source
    summary.risk_model_version = MANUAL_PRIOR_VERSION
    summary.risk_updated_at = now_utc
    db.commit()

    return _build_result(
        summary,
        update_id=update_id,
        operation="set_prior",
        evidence_key=evidence_key,
        prior_score=None,
        posterior_score=validated_prior,
        p_e_given_h=None,
        p_e_given_not_h=None,
    )


def apply_bayesian_risk_update(
    db: Session,
    *,
    client_id: UUID,
    staff_id: UUID,
    preset: str,
    evidence_ref: str | None = None,
    prior: float | None = None,
    p_e_given_h: float | None = None,
    p_e_given_not_h: float | None = None,
    evidence_source: str | None = None,
    now: datetime | None = None,
) -> RiskUpdateResult:
    """Apply a duplicate-safe Bayesian risk update without mutating attendance status."""
    cleaned_ref = (evidence_ref or "").strip()

    if preset in RISK_EVIDENCE_PRESETS:
        if p_e_given_h is not None or p_e_given_not_h is not None:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "Не передавайте пользовательские вероятности для выбранного пресета",
                fields=[{"field": "preset", "code": "CONFLICT"}],
            )
        preset_cfg = RISK_EVIDENCE_PRESETS[preset]
        likelihood_h = float(preset_cfg["p_e_given_h"])
        likelihood_not_h = float(preset_cfg["p_e_given_not_h"])
        resolved_source = (evidence_source or "").strip() or str(preset_cfg["evidence_source"])
        if preset != "return_visit_confirmed" and not cleaned_ref:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "Укажите идентификатор сигнала (evidence_ref)",
                fields=[{"field": "evidence_ref", "code": "REQUIRED"}],
            )
    elif preset == "custom":
        if not cleaned_ref:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "Укажите идентификатор сигнала (evidence_ref)",
                fields=[{"field": "evidence_ref", "code": "REQUIRED"}],
            )
        if p_e_given_h is None or p_e_given_not_h is None:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "Укажите обе вероятности свидетельства P(E|H) и P(E|~H)",
                fields=[{"field": "p_e_given_h", "code": "REQUIRED"}],
            )
        try:
            likelihood_h = _validate_probability(p_e_given_h, name="p_e_given_h")
            likelihood_not_h = _validate_probability(p_e_given_not_h, name="p_e_given_not_h")
        except ValueError as exc:
            raise ApiError(
                422,
                "INVALID_INPUT",
                str(exc),
                fields=[{"field": "p_e_given_h", "code": "INVALID_RANGE"}],
            ) from exc
        resolved_source = (evidence_source or "").strip()
        if not resolved_source:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "Укажите источник свидетельства для пользовательского обновления",
                fields=[{"field": "evidence_source", "code": "REQUIRED"}],
            )
    else:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Неизвестный тип сигнала риска",
            fields=[{"field": "preset", "code": "INVALID_VALUE"}],
        )

    if len(resolved_source) > 160:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Источник свидетельства не должен превышать 160 символов",
            fields=[{"field": "evidence_source", "code": "MAX_LENGTH"}],
        )

    if prior is not None:
        try:
            _validate_probability(prior, name="prior", strict_open=True)
        except ValueError as exc:
            raise ApiError(
                422,
                "INVALID_INPUT",
                str(exc),
                fields=[{"field": "prior", "code": "INVALID_RANGE"}],
            ) from exc

    now_utc = utc_now(now)
    summary = _lock_activity_summary(db, client_id)

    if preset == "return_visit_confirmed":
        evidence_key = f"return_visit:{cleaned_ref or summary.absence_period_key}"
    else:
        evidence_key = f"{preset}:{cleaned_ref}"

    if len(evidence_key) > 160:
        db.rollback()
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Ключ сигнала (evidence_ref) слишком длинный",
            fields=[{"field": "evidence_ref", "code": "MAX_LENGTH"}],
        )

    effective_prior = float(prior) if prior is not None else summary.risk_score
    if effective_prior is None:
        db.rollback()
        raise ApiError(
            422,
            "INVALID_INPUT",
            "Сначала задайте исходную вероятность риска (prior)",
            fields=[{"field": "prior", "code": "REQUIRED"}],
        )

    try:
        posterior = bayesian_update(effective_prior, likelihood_h, likelihood_not_h)
    except ValueError as exc:
        db.rollback()
        raise ApiError(
            422,
            "INVALID_INPUT",
            str(exc),
            fields=[{"field": "prior", "code": "INVALID_RANGE"}],
        ) from exc

    update_id = uuid4()
    inserted_id = db.scalar(
        upsert_insert(db, RiskUpdate)
        .values(
            id=update_id,
            client_id=client_id,
            staff_id=staff_id,
            operation="bayesian_update",
            evidence_key=evidence_key,
            prior_score=effective_prior,
            posterior_score=posterior,
            p_e_given_h=likelihood_h,
            p_e_given_not_h=likelihood_not_h,
            evidence_source=resolved_source,
            model_version=RISK_MODEL_VERSION,
            created_at=now_utc,
        )
        .on_conflict_do_nothing(index_elements=[RiskUpdate.client_id, RiskUpdate.evidence_key])
        .returning(RiskUpdate.id)
    )
    if inserted_id is None:
        db.rollback()
        raise ApiError(409, "DUPLICATE_RISK_SIGNAL", "Этот сигнал уже учтён в оценке риска")

    summary.risk_score = posterior
    summary.risk_source = resolved_source[:40]
    summary.risk_model_version = RISK_MODEL_VERSION
    summary.risk_updated_at = now_utc
    db.commit()

    return _build_result(
        summary,
        update_id=update_id,
        operation="bayesian_update",
        evidence_key=evidence_key,
        prior_score=effective_prior,
        posterior_score=posterior,
        p_e_given_h=likelihood_h,
        p_e_given_not_h=likelihood_not_h,
    )
