"""Read-only predictions for the staff retention list."""
import logging
import os
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
from pydantic import AwareDatetime, BaseModel, Field

from backend.common import internal_headers
from backend.ml.contracts import DATA_SOURCE, HISTORY_FEATURE_NAMES, HistoryFeatures
from backend.ml.inference import Model, load_model, predict_cluster, predict_risk

logger = logging.getLogger(__name__)
BATCH_SIZE = 100


class PredictionResult(BaseModel):
    status: Literal["ready", "insufficient_history", "model_unavailable", "history_unavailable"]
    value: int | float | None
    model_version: str | None
    as_of: AwareDatetime
    data_source: Literal["synthetic_v1"]


class Prediction(BaseModel):
    cluster: PredictionResult
    risk: PredictionResult


class _HistoryItem(BaseModel):
    client_id: UUID
    status: Literal["ready", "insufficient_history"]
    features: HistoryFeatures | None


class _HistoryBatch(BaseModel):
    as_of: AwareDatetime
    items: list[_HistoryItem] = Field(max_length=BATCH_SIZE)


@lru_cache(maxsize=2)
def _load(directory: Path, kind: str) -> Model | None:
    try:
        model = load_model(directory / f"{kind}.json", kind)
    except RecursionError:
        model = None
    if model is not None and model["feature_names"] != list(HISTORY_FEATURE_NAMES):
        model = None
    if model is None:
        logger.warning("model_unavailable kind=%s version=unknown", kind)
    return model


def _history(url: str, ids: list[UUID], as_of: datetime) -> dict[UUID, HistoryFeatures | None]:
    response = httpx.post(
        f"{url}/internal/v1/ml/history-features", headers=internal_headers(), timeout=2,
        json={"client_ids": [str(cid) for cid in ids], "as_of": as_of.isoformat()},
    )
    response.raise_for_status()
    batch = _HistoryBatch.model_validate_json(response.content)
    if batch.as_of != as_of or len(batch.items) != len(ids) or {i.client_id for i in batch.items} != set(ids):
        raise ValueError("Unexpected history snapshot")
    if any((item.status == "ready") != (item.features is not None) for item in batch.items):
        raise ValueError("Inconsistent history status")
    return {item.client_id: item.features for item in batch.items}


def _predict(model: Model | None, features: HistoryFeatures, as_of: datetime) -> PredictionResult:
    if model is None:
        return PredictionResult(
            status="model_unavailable", value=None, model_version=None, as_of=as_of, data_source=DATA_SOURCE,
        )
    version = model["model_version"]
    try:
        if model["kind"] == "behavior":
            value = predict_cluster(model, features)
            if type(value) is not int or value not in range(3):
                raise ValueError("Invalid cluster")
        else:
            value = predict_risk(model, features)
            if isinstance(value, bool) or not 0 <= value <= 1:
                raise ValueError("Invalid probability")
        return PredictionResult(
            status="ready", value=value, model_version=version, as_of=as_of, data_source=DATA_SOURCE,
        )
    except Exception as exc:
        # Never log exception messages, request bodies or feature values.
        logger.warning("model_unavailable kind=%s version=%s error=%s", model["kind"], version, type(exc).__name__)
        return PredictionResult(
            status="model_unavailable", value=None, model_version=version, as_of=as_of, data_source=DATA_SOURCE,
        )


def predict_staff_batch(client_ids: list[UUID], as_of: datetime) -> dict[UUID, Prediction]:
    url = os.environ.get("TRAINING_URL", "").rstrip("/")
    if not client_ids or not url:
        return {}
    directory = Path(os.environ.get("ML_MODEL_DIR", "/ml-models"))
    behavior = _load(directory, "behavior")
    risk = _load(directory, "risk")
    predictions = {}
    for start in range(0, len(client_ids), BATCH_SIZE):
        ids = client_ids[start:start + BATCH_SIZE]
        try:
            histories = _history(url, ids, as_of)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError) as exc:
            logger.warning(
                "history_unavailable error=%s behavior_version=%s risk_version=%s", type(exc).__name__,
                behavior and behavior["model_version"], risk and risk["model_version"],
            )
            histories = {}
        for cid in ids:
            features = histories.get(cid)
            if features is None:
                result = PredictionResult(
                    status="insufficient_history" if cid in histories else "history_unavailable",
                    value=None, model_version=None, as_of=as_of, data_source=DATA_SOURCE,
                )
                predictions[cid] = Prediction(cluster=result, risk=result)
            else:
                predictions[cid] = Prediction(
                    cluster=_predict(behavior, features, as_of), risk=_predict(risk, features, as_of),
                )
    return predictions
