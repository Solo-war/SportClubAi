from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
import math
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.engagement.clock import ensure_utc, utc_now
from backend.engagement.models import DeliveryPreference, RetentionDecision

DSS_MODEL_VERSION = "retention_dss_v1"
CLOSE_CALL_THRESHOLD = 0.01
CRITERIA_KEYS = (
    "c1_effect",
    "c2_profile_fit",
    "c3_cost_efficiency",
    "c4_low_annoyance",
)

WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "balanced": {
        "c1_effect": 0.40,
        "c2_profile_fit": 0.25,
        "c3_cost_efficiency": 0.20,
        "c4_low_annoyance": 0.15,
    },
    "retention_priority": {
        "c1_effect": 0.75,
        "c2_profile_fit": 0.15,
        "c3_cost_efficiency": 0.05,
        "c4_low_annoyance": 0.05,
    },
}


@dataclass(frozen=True)
class StrategyDefinition:
    strategy_id: str
    title: str
    description: str
    scores: dict[str, float]
    supported_channels: tuple[str, ...]
    draft_name: str
    subject_template: str
    body_template: str
    action_path: str


RETENTION_STRATEGIES: tuple[StrategyDefinition, ...] = (
    StrategyDefinition(
        strategy_id="Strat_SoftReturnLightPlan",
        title="Щадящий возврат к тренировкам",
        description="Персональное приглашение вернуться на облегчённый план тренировок с адаптацией нагрузки.",
        scores={
            "c1_effect": 0.70,
            "c2_profile_fit": 0.90,
            "c3_cost_efficiency": 0.85,
            "c4_low_annoyance": 0.90,
        },
        supported_channels=("inbox", "email"),
        draft_name="Щадящий возврат после перерыва",
        subject_template="Вернёмся к тренировкам в комфортном ритме",
        body_template=(
            "Мы подготовили для вас щадящий план возврата после перерыва — без резких нагрузок и с учётом "
            "самочувствия. Откройте текущий план и выберите мягкое снижение нагрузки."
        ),
        action_path="/app/plans/current",
    ),
    StrategyDefinition(
        strategy_id="Strat_PersonalCheckIn",
        title="Персональный контакт тренера",
        description="Тёплое индивидуальное сообщение от тренера для уточнения самочувствия и возможных ограничений.",
        scores={
            "c1_effect": 0.75,
            "c2_profile_fit": 0.85,
            "c3_cost_efficiency": 0.40,
            "c4_low_annoyance": 0.80,
        },
        supported_channels=("inbox", "email"),
        draft_name="Персональный чек-ин тренера",
        subject_template="Как ваше самочувствие? Мы на связи",
        body_template=(
            "Заметили перерыв в тренировках и хотим уточнить, всё ли в порядке. Откройте текущий план или "
            "свяжитесь с тренером — поможем скорректировать нагрузку под текущее состояние."
        ),
        action_path="/app/plans/current",
    ),
    StrategyDefinition(
        strategy_id="Strat_MiniChallengeBonus",
        title="Мини-челлендж и бонус",
        description="Игровой возврат через короткий недельный челлендж и клубный бонус за посещение.",
        scores={
            "c1_effect": 0.65,
            "c2_profile_fit": 0.75,
            "c3_cost_efficiency": 0.70,
            "c4_low_annoyance": 0.75,
        },
        supported_channels=("inbox", "email"),
        draft_name="Мини-челлендж для возврата",
        subject_template="Короткий челлендж на этой неделе",
        body_template=(
            "Присоединяйтесь к лёгкому мини-челленджу на 2 тренировки за 7 дней и получите клубный бонус "
            "после подтверждённого визита."
        ),
        action_path="/app/plans/current",
    ),
    StrategyDefinition(
        strategy_id="MassPromoPush",
        title="Массовая промо-рассылка (push)",
        description="Универсальное промо-уведомление в push-канале (исключается при недоступности push).",
        scores={
            "c1_effect": 0.25,
            "c2_profile_fit": 0.30,
            "c3_cost_efficiency": 0.95,
            "c4_low_annoyance": 0.40,
        },
        supported_channels=("push",),
        draft_name="Промо-напоминание о тренировках",
        subject_template="Возвращайтесь к тренировкам на этой неделе",
        body_template="Не откладывайте занятие — загляните в ваш план и возобновите тренировки в удобный день.",
        action_path="/app/plans/current",
    ),
)

_STRATEGY_BY_ID: dict[str, StrategyDefinition] = {item.strategy_id: item for item in RETENTION_STRATEGIES}


class CampaignDraft(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    subject_template: str
    body_template: str
    channels: list[str]
    action_path: str


class StrategyEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategy_id: str
    title: str
    description: str
    supported_channels: tuple[str, ...]
    usable_channels: tuple[str, ...]
    scores: dict[str, float]
    contributions: dict[str, float] = {}
    score: float | None = None
    rank: int | None = None
    pareto: bool = False
    dominated_by: list[str] = []
    excluded: bool = False
    reason_code: str | None = None


class DecisionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    weight_profile: str
    weights: dict[str, float]
    available_channels: list[str]
    candidates: list[StrategyEvaluation]
    excluded: list[StrategyEvaluation]
    dominated: list[StrategyEvaluation]
    pareto_ids: list[str]
    ranked: list[StrategyEvaluation]
    recommended_strategy: str | None
    close_call: bool
    leader_changes_under_alt_weights: bool
    alt_weight_profile: str
    alt_recommended_strategy: str | None
    suggested_campaign_draft: CampaignDraft | None
    model_version: str = DSS_MODEL_VERSION


def _resolve_weights(
    weight_profile: str,
    custom_weights: tuple[float, float, float, float] | None,
) -> dict[str, float]:
    if weight_profile == "custom":
        if custom_weights is None or len(custom_weights) != len(CRITERIA_KEYS):
            raise ValueError("custom_weights must contain exactly 4 values when weight_profile='custom'")
        parsed = [float(value) for value in custom_weights]
        if any(not math.isfinite(value) or value < 0.0 for value in parsed):
            raise ValueError("custom_weights must be finite non-negative numbers")
        if abs(sum(parsed) - 1.0) > 1e-6:
            raise ValueError("custom_weights must sum to 1.0 ± 1e-6")
        return dict(zip(CRITERIA_KEYS, parsed, strict=True))

    if weight_profile not in WEIGHT_PROFILES:
        raise ValueError(f"Unsupported weight_profile: {weight_profile}")
    if custom_weights is not None:
        raise ValueError("custom_weights can only be provided when weight_profile='custom'")
    return dict(WEIGHT_PROFILES[weight_profile])


def _dominates(scores_a: dict[str, float], scores_b: dict[str, float]) -> bool:
    """Return True when scores_a Pareto-dominates scores_b (all >= and at least one >)."""
    all_ge = all(scores_a[key] >= scores_b[key] for key in CRITERIA_KEYS)
    any_gt = any(scores_a[key] > scores_b[key] for key in CRITERIA_KEYS)
    return all_ge and any_gt


def _score_pareto_candidates(
    pareto_candidates: list[StrategyDefinition],
    usable_map: dict[str, tuple[str, ...]],
    weights: dict[str, float],
) -> list[StrategyEvaluation]:
    scored: list[StrategyEvaluation] = []
    for strategy in pareto_candidates:
        contributions = {
            key: round(weights[key] * strategy.scores[key], 6)
            for key in CRITERIA_KEYS
        }
        total = round(sum(weights[key] * strategy.scores[key] for key in CRITERIA_KEYS), 6)
        scored.append(
            StrategyEvaluation(
                strategy_id=strategy.strategy_id,
                title=strategy.title,
                description=strategy.description,
                supported_channels=strategy.supported_channels,
                usable_channels=usable_map[strategy.strategy_id],
                scores=dict(strategy.scores),
                contributions=contributions,
                score=total,
                pareto=True,
            )
        )

    ordered = sorted(
        scored,
        key=lambda item: (round(item.score or 0.0, 6), item.strategy_id),
        reverse=True,
    )
    return [item.model_copy(update={"rank": idx}) for idx, item in enumerate(ordered, start=1)]


def _build_campaign_draft(strategy: StrategyDefinition, usable_channels: tuple[str, ...]) -> CampaignDraft:
    return CampaignDraft(
        name=strategy.draft_name,
        subject_template=strategy.subject_template,
        body_template=strategy.body_template,
        channels=list(usable_channels),
        action_path=strategy.action_path,
    )


def client_enabled_channels(db: Session, client_id: UUID) -> list[str]:
    """Return enabled delivery channels for a client (defaults to ['inbox'] when no preference row exists)."""
    pref = db.get(DeliveryPreference, client_id)
    return channels_for_preference(pref)


def channels_for_preference(pref: DeliveryPreference | None) -> list[str]:
    if pref is None:
        return ["inbox"]
    channels: list[str] = []
    if pref.inbox_enabled:
        channels.append("inbox")
    if pref.email_enabled and bool((pref.email_address or "").strip()):
        channels.append("email")
    return channels


def evaluate_retention_strategies(
    *,
    available_channels: Iterable[str],
    weight_profile: str = "balanced",
    custom_weights: tuple[float, float, float, float] | None = None,
) -> DecisionResult:
    """Evaluate retention strategies: channel pre-filter -> Pareto dominance -> weighted score -> sensitivity."""
    weights = _resolve_weights(weight_profile, custom_weights)
    normalized_channels = list(
        dict.fromkeys(ch.strip().lower() for ch in available_channels if ch and ch.strip())
    )
    available_set = set(normalized_channels)

    excluded: list[StrategyEvaluation] = []
    admissible: list[StrategyDefinition] = []
    usable_map: dict[str, tuple[str, ...]] = {}

    for strategy in RETENTION_STRATEGIES:
        usable = tuple(ch for ch in strategy.supported_channels if ch in available_set)
        if not usable:
            excluded.append(
                StrategyEvaluation(
                    strategy_id=strategy.strategy_id,
                    title=strategy.title,
                    description=strategy.description,
                    supported_channels=strategy.supported_channels,
                    usable_channels=(),
                    scores=dict(strategy.scores),
                    pareto=False,
                    excluded=True,
                    reason_code="CHANNEL_UNAVAILABLE",
                )
            )
            continue
        admissible.append(strategy)
        usable_map[strategy.strategy_id] = usable

    dominated: list[StrategyEvaluation] = []
    pareto_candidates: list[StrategyDefinition] = []

    for strategy in admissible:
        dominators = [
            other.strategy_id
            for other in admissible
            if other.strategy_id != strategy.strategy_id and _dominates(other.scores, strategy.scores)
        ]
        if dominators:
            dominated.append(
                StrategyEvaluation(
                    strategy_id=strategy.strategy_id,
                    title=strategy.title,
                    description=strategy.description,
                    supported_channels=strategy.supported_channels,
                    usable_channels=usable_map[strategy.strategy_id],
                    scores=dict(strategy.scores),
                    pareto=False,
                    dominated_by=dominators,
                )
            )
        else:
            pareto_candidates.append(strategy)

    ranked = _score_pareto_candidates(pareto_candidates, usable_map, weights)
    pareto_ids = [item.strategy_id for item in ranked]
    recommended_strategy = ranked[0].strategy_id if ranked else None
    close_call = (
        len(ranked) >= 2
        and round((ranked[0].score or 0.0) - (ranked[1].score or 0.0), 6) < CLOSE_CALL_THRESHOLD
    )

    alt_weight_profile = "retention_priority" if weight_profile == "balanced" else "balanced"
    if pareto_candidates:
        alt_ranked = _score_pareto_candidates(pareto_candidates, usable_map, WEIGHT_PROFILES[alt_weight_profile])
        alt_recommended_strategy = alt_ranked[0].strategy_id
        leader_changes = alt_recommended_strategy != recommended_strategy
    else:
        alt_recommended_strategy = None
        leader_changes = False

    suggested_draft = (
        _build_campaign_draft(_STRATEGY_BY_ID[recommended_strategy], ranked[0].usable_channels)
        if recommended_strategy is not None
        else None
    )

    eval_by_id = {item.strategy_id: item for item in (*excluded, *dominated, *ranked)}
    candidates = [eval_by_id[strategy.strategy_id] for strategy in RETENTION_STRATEGIES]

    return DecisionResult(
        weight_profile=weight_profile,
        weights=weights,
        available_channels=normalized_channels,
        candidates=candidates,
        excluded=excluded,
        dominated=dominated,
        pareto_ids=pareto_ids,
        ranked=ranked,
        recommended_strategy=recommended_strategy,
        close_call=close_call,
        leader_changes_under_alt_weights=leader_changes,
        alt_weight_profile=alt_weight_profile,
        alt_recommended_strategy=alt_recommended_strategy,
        suggested_campaign_draft=suggested_draft,
        model_version=DSS_MODEL_VERSION,
    )


def recommend_and_save_strategy(
    db: Session,
    *,
    client_id: UUID,
    staff_id: UUID,
    weight_profile: str = "balanced",
    custom_weights: tuple[float, float, float, float] | None = None,
    include_unavailable_demo_channels: bool = False,
    now: datetime | None = None,
) -> tuple[RetentionDecision, DecisionResult]:
    """Evaluate retention strategies for a client's enabled channels and persist a reproducible snapshot."""
    channels = client_enabled_channels(db, client_id)
    if include_unavailable_demo_channels and "push" not in channels:
        channels = [*channels, "push"]

    result = evaluate_retention_strategies(
        available_channels=channels,
        weight_profile=weight_profile,
        custom_weights=custom_weights,
    )
    decision = RetentionDecision(
        id=uuid4(),
        client_id=client_id,
        staff_id=staff_id,
        weight_profile=result.weight_profile,
        weights=dict(result.weights),
        available_channels=list(result.available_channels),
        candidates_snapshot=[item.model_dump(mode="json") for item in result.candidates],
        pareto_ids=list(result.pareto_ids),
        ranked_results=[item.model_dump(mode="json") for item in result.ranked],
        recommended_strategy=result.recommended_strategy,
        close_call=result.close_call,
        model_version=result.model_version,
        created_at=ensure_utc(now) if now is not None else utc_now(),
    )
    db.add(decision)
    db.commit()
    db.refresh(decision)
    return decision, result
