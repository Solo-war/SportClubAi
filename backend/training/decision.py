from collections.abc import Sequence
from dataclasses import dataclass
import math

from backend.plan_contract import DecisionSummary, PlanContext, PlanOption

DECISION_POLICY_VERSION = "training-dss-ahp-v1"

DURATION_CRITERION = "duration_distance"
LEVEL_CRITERION = "level_distance"

PRIMARY_AHP_MATRIX: list[list[float]] = [
    [1.0, 2.0],
    [0.5, 1.0],
]
ALTERNATE_AHP_MATRIX: list[list[float]] = [
    [1.0, 0.5],
    [2.0, 1.0],
]

_SAATY_RI: dict[int, float] = {
    3: 0.58,
    4: 0.90,
    5: 1.12,
    6: 1.24,
    7: 1.32,
    8: 1.41,
    9: 1.45,
    10: 1.49,
}
_MAX_CR = 0.10
_MATRIX_TOL = 1e-6
_DOMINANCE_TOL = 1e-12


def option_rank_key(option: PlanOption):
    return (
        option.explanation.total_preference_distance or 0,
        option.explanation.template_level_distance,
        option.template_key,
        tuple(position.exercise_iri for position in option.sessions[0].positions),
    )


def ahp_weights(matrix: list[list[float]]) -> tuple[float, ...]:
    """Compute normalized AHP priority weights from a positive reciprocal pairwise matrix."""
    if not isinstance(matrix, Sequence) or isinstance(matrix, (str, bytes)) or len(matrix) == 0:
        raise ValueError("AHP matrix must be a non-empty square matrix")

    n = len(matrix)
    parsed: list[list[float]] = []
    for row in matrix:
        if not isinstance(row, Sequence) or isinstance(row, (str, bytes)) or len(row) != n:
            raise ValueError("AHP matrix must be square")
        parsed_row: list[float] = []
        for value in row:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("AHP matrix entries must be finite positive numbers")
            num = float(value)
            if not math.isfinite(num) or num <= 0.0:
                raise ValueError("AHP matrix entries must be finite positive numbers")
            parsed_row.append(num)
        parsed.append(parsed_row)

    for i in range(n):
        if abs(parsed[i][i] - 1.0) > _MATRIX_TOL:
            raise ValueError("AHP matrix diagonal entries must equal 1")
        for j in range(i + 1, n):
            if abs(parsed[i][j] * parsed[j][i] - 1.0) > _MATRIX_TOL:
                raise ValueError("AHP matrix must be reciprocal (a_ij * a_ji == 1)")

    if n == 1:
        return (1.0,)

    geo = [math.prod(row) ** (1.0 / n) for row in parsed]
    total = sum(geo)
    weights = [val / total for val in geo]
    if n == 2:
        return (weights[0], weights[1])

    if n not in _SAATY_RI:
        raise ValueError(f"AHP consistency check is unsupported for matrix size {n}")

    for _ in range(200):
        nxt = [sum(parsed[i][j] * weights[j] for j in range(n)) for i in range(n)]
        nxt_sum = sum(nxt)
        nxt_norm = [val / nxt_sum for val in nxt]
        if max(abs(a - b) for a, b in zip(nxt_norm, weights, strict=True)) < 1e-12:
            weights = nxt_norm
            break
        weights = nxt_norm

    aw = [sum(parsed[i][j] * weights[j] for j in range(n)) for i in range(n)]
    lambda_max = sum(aw[i] / weights[i] for i in range(n)) / n
    ci = max(0.0, (lambda_max - n) / (n - 1))
    cr = ci / _SAATY_RI[n]
    if cr > _MAX_CR + 1e-9:
        raise ValueError(f"AHP consistency ratio {cr:.4f} exceeds {_MAX_CR:.2f}")

    return tuple(weights)


@dataclass(frozen=True)
class _EvaluatedOption:
    index: int
    option: PlanOption
    costs: dict[str, float]
    contributions: dict[str, float]
    score: float
    alternate_score: float
    pareto: bool


def _dominates(costs_a: dict[str, float], costs_b: dict[str, float], keys: tuple[str, ...]) -> bool:
    return (
        all(costs_a[k] <= costs_b[k] + _DOMINANCE_TOL for k in keys)
        and any(costs_a[k] < costs_b[k] - _DOMINANCE_TOL for k in keys)
    )


def _evaluate(
    options: list[PlanOption], context: PlanContext,
) -> tuple[list[_EvaluatedOption], dict[str, float], list[int], bool]:
    preferred = context.answers.preferred_session_minutes
    max_minutes = context.answers.max_session_minutes

    if preferred is None:
        keys = (LEVEL_CRITERION,)
        w_primary = ahp_weights([[1.0]])
        w_alt = w_primary
    else:
        keys = (DURATION_CRITERION, LEVEL_CRITERION)
        w_primary = ahp_weights(PRIMARY_AHP_MATRIX)
        w_alt = ahp_weights(ALTERNATE_AHP_MATRIX)

    primary_weights = dict(zip(keys, w_primary, strict=True))
    alt_weights = dict(zip(keys, w_alt, strict=True))
    rounded_weights = {k: round(primary_weights[k], 6) for k in keys}

    raw_costs: list[dict[str, float]] = []
    for option in options:
        costs: dict[str, float] = {}
        if preferred is not None:
            avg_abs_dev = sum(
                abs(session.estimated_total_minutes - preferred) for session in option.sessions
            ) / len(option.sessions)
            costs[DURATION_CRITERION] = min(1.0, avg_abs_dev / max_minutes)
        costs[LEVEL_CRITERION] = min(1.0, option.explanation.template_level_distance / 2.0)
        raw_costs.append(costs)

    evaluated: list[_EvaluatedOption] = []
    for i, option in enumerate(options):
        costs = raw_costs[i]
        is_pareto = not any(
            _dominates(raw_costs[j], costs, keys)
            for j in range(len(options))
            if j != i
        )
        primary_score = round(
            max(0.0, min(1.0, 1.0 - sum(primary_weights[k] * costs[k] for k in keys))),
            6,
        )
        alternate_score = round(
            max(0.0, min(1.0, 1.0 - sum(alt_weights[k] * costs[k] for k in keys))),
            6,
        )
        contributions = {
            k: round(primary_weights[k] * (1.0 - costs[k]), 6)
            for k in keys
        }
        evaluated.append(
            _EvaluatedOption(
                index=i,
                option=option,
                costs={k: round(costs[k], 6) for k in keys},
                contributions=contributions,
                score=primary_score,
                alternate_score=alternate_score,
                pareto=is_pareto,
            )
        )

    primary_order = sorted(
        range(len(evaluated)),
        key=lambda idx: (
            0 if evaluated[idx].pareto else 1,
            -evaluated[idx].score,
            option_rank_key(evaluated[idx].option),
        ),
    )
    alt_order = sorted(
        range(len(evaluated)),
        key=lambda idx: (
            0 if evaluated[idx].pareto else 1,
            -evaluated[idx].alternate_score,
            option_rank_key(evaluated[idx].option),
        ),
    )
    leader_changes = primary_order[0] != alt_order[0]
    return evaluated, rounded_weights, primary_order, leader_changes


def _build_summary(
    item: _EvaluatedOption,
    weights: dict[str, float],
    leader_changes: bool,
    pareto_excluded_count: int,
) -> DecisionSummary:
    return DecisionSummary(
        policy_version=DECISION_POLICY_VERSION,
        criteria=dict(item.costs),
        weights=dict(weights),
        contributions=dict(item.contributions),
        score=item.score,
        pareto=item.pareto,
        alternate_score=item.alternate_score,
        leader_changes=leader_changes,
        pareto_excluded_count=pareto_excluded_count,
    )


def rank_plan_options(options: list[PlanOption], context: PlanContext) -> list[PlanOption]:
    """Rank eligible new-plan options Pareto-first by AHP weighted score and return up to 3."""
    if not options:
        return []
    evaluated, rounded_weights, primary_order, leader_changes = _evaluate(options, context)
    selected_indices = primary_order[:3]
    dropped_indices = primary_order[3:]
    pareto_excluded_count = sum(1 for idx in dropped_indices if not evaluated[idx].pareto)
    return [
        evaluated[idx].option.model_copy(
            update={
                "explanation": evaluated[idx].option.explanation.model_copy(
                    update={
                        "ranking_source": "dss",
                        "decision": _build_summary(
                            evaluated[idx],
                            rounded_weights,
                            leader_changes,
                            pareto_excluded_count,
                        ),
                    }
                )
            }
        )
        for idx in selected_indices
    ]


def attach_replacement_decision_notes(options: list[PlanOption], context: PlanContext) -> list[PlanOption]:
    """Attach informational AHP/Pareto decision notes without reordering or dropping replacement options."""
    if not options:
        return []
    evaluated, rounded_weights, _, leader_changes = _evaluate(options, context)
    return [
        item.option.model_copy(
            update={
                "explanation": item.option.explanation.model_copy(
                    update={
                        "decision": _build_summary(
                            item,
                            rounded_weights,
                            leader_changes,
                            pareto_excluded_count=0,
                        )
                    }
                )
            }
        )
        for item in evaluated
    ]
