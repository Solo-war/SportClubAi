"""Pure Python Mamdani fuzzy inference engine for soft-return load scaling (SPII v2.2 § 7.3.1)."""

from dataclasses import dataclass

MAMDANI_MODEL_VERSION = "mamdani_v1_rule_based"

RPE_TERMS: dict[str, tuple[float, float, float, float]] = {
    "low": (1.0, 1.0, 3.0, 5.0),
    "medium": (4.0, 6.0, 6.0, 8.0),
    "high": (6.0, 8.0, 10.0, 10.0),
}

BREAK_TERMS: dict[str, tuple[float, float, float, float]] = {
    "regular": (0.0, 0.0, 4.0, 8.0),
    "moderate": (5.0, 10.0, 10.0, 16.0),
    "long": (12.0, 18.0, 30.0, 30.0),
}

OUTPUT_TERMS: dict[str, tuple[float, float, float]] = {
    "strong_reduction": (0.50, 0.60, 0.75),
    "moderate_reduction": (0.65, 0.80, 0.95),
    "maintain": (0.90, 1.00, 1.05),
    "light_progression": (1.00, 1.08, 1.10),
}

MAMDANI_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("R1", "low", "regular", "light_progression"),
    ("R2", "low", "moderate", "maintain"),
    ("R3", "low", "long", "moderate_reduction"),
    ("R4", "medium", "regular", "maintain"),
    ("R5", "medium", "moderate", "moderate_reduction"),
    ("R6", "medium", "long", "strong_reduction"),
    ("R7", "high", "regular", "moderate_reduction"),
    ("R8", "high", "moderate", "strong_reduction"),
    ("R9", "high", "long", "strong_reduction"),
)

GRID_MIN = 0.50
GRID_STEP = 0.001
GRID_COUNT = 601
OUTPUT_GRID: tuple[float, ...] = tuple(round(GRID_MIN + index * GRID_STEP, 3) for index in range(GRID_COUNT))


@dataclass(frozen=True)
class MamdaniResult:
    """Outputs and fuzzy trace of a single Mamdani load-factor evaluation."""

    k_load: float
    rpe: int
    break_days: int
    effective_break_days: int
    rpe_memberships: dict[str, float]
    break_memberships: dict[str, float]
    activated_rules: list[dict[str, object]]
    model_version: str = MAMDANI_MODEL_VERSION


def _trapmf(x: float, a: float, b: float, c: float, d: float) -> float:
    if b <= x <= c:
        return 1.0
    if x <= a or x >= d:
        return 0.0
    if x < b:
        return (x - a) / (b - a)
    return (d - x) / (d - c)


def _trimf(x: float, a: float, b: float, c: float) -> float:
    return _trapmf(x, a, b, b, c)


def evaluate_mamdani(rpe: int, break_days: int) -> MamdaniResult:
    """Evaluate the Mamdani fuzzy load factor `k_load` for integer RPE (1..10) and break days (>= 0)."""
    if isinstance(rpe, bool) or not isinstance(rpe, int) or not 1 <= rpe <= 10:
        raise ValueError("rpe must be an integer in 1..10")
    if isinstance(break_days, bool) or not isinstance(break_days, int) or break_days < 0:
        raise ValueError("break_days must be a non-negative integer")

    effective_break_days = min(break_days, 30)
    rpe_raw = {term: _trapmf(float(rpe), *params) for term, params in RPE_TERMS.items()}
    break_raw = {term: _trapmf(float(effective_break_days), *params) for term, params in BREAK_TERMS.items()}

    activated_rules: list[dict[str, object]] = []
    activated_raw: list[tuple[str, float]] = []
    for rule_id, rpe_term, break_term, output_term in MAMDANI_RULES:
        strength = min(rpe_raw[rpe_term], break_raw[break_term])
        if strength > 0.0:
            activated_raw.append((output_term, strength))
            activated_rules.append(
                {
                    "rule": rule_id,
                    "rpe_term": rpe_term,
                    "break_term": break_term,
                    "output_term": output_term,
                    "strength": round(strength, 6),
                }
            )

    numerator = 0.0
    denominator = 0.0
    for x in OUTPUT_GRID:
        mu_agg = 0.0
        for output_term, strength in activated_raw:
            mu_out = min(strength, _trimf(x, *OUTPUT_TERMS[output_term]))
            if mu_out > mu_agg:
                mu_agg = mu_out
        numerator += x * mu_agg
        denominator += mu_agg

    if denominator <= 0.0:
        raise ValueError("Mamdani rule aggregation produced zero area")

    return MamdaniResult(
        k_load=round(numerator / denominator, 6),
        rpe=rpe,
        break_days=break_days,
        effective_break_days=effective_break_days,
        rpe_memberships={term: round(val, 6) for term, val in rpe_raw.items()},
        break_memberships={term: round(val, 6) for term, val in break_raw.items()},
        activated_rules=activated_rules,
        model_version=MAMDANI_MODEL_VERSION,
    )
