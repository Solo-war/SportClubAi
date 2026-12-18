"""Inference on locally generated, data-only model artifacts."""
import json
import math
import re
from pathlib import Path
from typing import Any

from backend.ml.contracts import REPLACEMENT_SCHEMA_VERSION

Model = dict[str, Any]


def _vector(value: object, size: int) -> bool:
    return isinstance(value, list) and len(value) == size and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in value
    )


def load_model(path: Path, expected_kind: str) -> Model | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("kind") != expected_kind
                or data.get("schema_version") not in ((1, 2, REPLACEMENT_SCHEMA_VERSION) if expected_kind == "replacement" else (1,))):
            return None
        names = data.get("feature_names")
        if not isinstance(names, list) or not names or len(set(names)) != len(names) or not all(isinstance(n, str) and n for n in names):
            return None
        size = len(names)
        if not all(_vector(data.get(key), size) for key in ("impute", "mean", "scale")):
            return None
        if any(s <= 0 for s in data["scale"]):
            return None
        if not all(isinstance(data.get(key), str) and data[key] for key in ("model_version", "trained_at")):
            return None
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", data["model_version"]):
            return None
        if data.get("data_source") != "synthetic_v1":
            return None
        if expected_kind == "behavior":
            centers = data.get("centers")
            if not isinstance(centers, list) or len(centers) != 3 or not all(_vector(row, size) for row in centers):
                return None
        elif expected_kind in ("risk", "replacement"):
            if not _vector(data.get("coef"), size) or not _vector([data.get("intercept")], 1):
                return None
        else:
            return None
        return data
    except (OSError, ValueError, TypeError, OverflowError):
        return None


def _scaled(model: Model, features: Any) -> list[float]:
    result = []
    for i, name in enumerate(model["feature_names"]):
        if name.endswith("_missing"):
            value = float(getattr(features, name[:-8]) is None)
        else:
            value = getattr(features, name)
        if value is None:
            value = model["impute"][i]
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Invalid model feature: {name}")
        result.append((value - model["mean"][i]) / model["scale"][i])
    return result


def predict_cluster(model: Model, features: Any) -> int:
    values = _scaled(model, features)
    return min(range(len(model["centers"])), key=lambda i: sum(
        (a - b) ** 2 for a, b in zip(values, model["centers"][i], strict=True)
    ))


def _probability(model: Model, features: Any) -> float:
    score = sum(a * b for a, b in zip(_scaled(model, features), model["coef"], strict=True)) + model["intercept"]
    if not math.isfinite(score):
        raise ValueError("Non-finite model score")
    return 1.0 / (1.0 + math.exp(-score)) if score >= 0 else math.exp(score) / (1.0 + math.exp(score))


def predict_risk(model: Model, features: Any) -> float:
    return _probability(model, features)


def score_replacement(model: Model, features: Any) -> float:
    return _probability(model, features)
