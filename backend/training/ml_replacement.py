import logging
import math
import os
from pathlib import Path
from typing import Literal

from backend.ml.contracts import ReplacementFeatures
from backend.ml.inference import Model, load_model, score_replacement
from backend.plan_contract import PlanContext, PlanOption
from backend.training.calculation import rank

logger = logging.getLogger(__name__)


def load_replacement_model() -> Model | None:
    path = Path(os.getenv("ML_MODEL_DIR", "/ml-models")) / "replacement.json"
    try:
        model = load_model(path, "replacement")
    except RecursionError:
        return None
    if model is not None and model["schema_version"] == 2 and model["feature_names"] == list(ReplacementFeatures.model_fields):
        return model
    return None


def rank_replacements(
    options: list[PlanOption], context: PlanContext, model: Model | None,
) -> tuple[list[PlanOption], Literal["ml", "fallback"]]:
    if not options:
        return [], "fallback"
    if model is None:
        logger.warning("Replacement ranking fallback (%s)", "model_unavailable")
        return sorted(options, key=rank), "fallback"

    def ordering(option: PlanOption):
        candidate_minutes = option.replacement_candidate_minutes
        if candidate_minutes is None and len(option.sessions) == 1 and len(option.sessions[0].positions) == 1:
            candidate_minutes = option.sessions[0].positions[0].estimated_position_minutes
        features = ReplacementFeatures(
            duration_distance=option.explanation.total_preference_distance or 0,
            level_distance=option.explanation.template_level_distance,
            candidate_minutes=candidate_minutes,
            max_minutes=context.answers.max_session_minutes,
            is_cardio=int(context.answers.goal_code == "cardio_endurance"),
        )
        score = score_replacement(model, features)
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
            raise ValueError("Invalid replacement score")
        return -score, rank(option)

    try:
        return sorted(options, key=ordering), "ml"
    except Exception as error:
        logger.warning("Replacement ranking fallback (%s)", type(error).__name__)
        return sorted(options, key=rank), "fallback"
