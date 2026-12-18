"""Train demonstration models on independently generated synthetic observations."""
import argparse
import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from backend.ml.evaluate import metrics_for
from backend.ml.contracts import HISTORY_FEATURE_NAMES, REPLACEMENT_SCHEMA_VERSION, ReplacementFeatures
from backend.ml.synthetic import make_dataset

HISTORY_FEATURES = list(HISTORY_FEATURE_NAMES)
REPLACEMENT_FEATURES = list(ReplacementFeatures.model_fields)


def _raw(features, names):
    result = []
    for name in names:
        value = float(getattr(features, name[:-8]) is None) if name.endswith("_missing") else getattr(features, name)
        result.append(float(value) if value is not None else float("nan"))
    return result


def _prepare(rows, names, impute=None):
    matrix = np.asarray([_raw(row.features, names) for row in rows], dtype=float)
    if not len(matrix):
        raise ValueError("No eligible synthetic training rows")
    if impute is None:
        impute = [float(np.nanmedian(col)) if not np.isnan(col).all() else 0.0 for col in matrix.T]
    matrix = np.where(np.isnan(matrix), np.asarray(impute), matrix)
    if not np.isfinite(matrix).all():
        raise ValueError("Non-finite training features")
    return matrix, impute


def _fit(kind, rows, names, as_of):
    matrix, impute = _prepare(rows, names)
    scaler = StandardScaler().fit(matrix)
    scaled = scaler.transform(matrix)
    if kind == "behavior":
        fitted = KMeans(n_clusters=3, random_state=42, n_init=10).fit(scaled)
    else:
        labels = [r.label for r in rows]
        if set(labels) != {0, 1}:
            raise ValueError(f"{kind} requires both synthetic labels")
        fitted = LogisticRegression(random_state=42, max_iter=500).fit(scaled, labels)
    schema_version = REPLACEMENT_SCHEMA_VERSION if kind == "replacement" else 1
    artifact = {
        "schema_version": schema_version, "kind": kind, "feature_names": names, "impute": impute,
        "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "model_version": f"{kind}-synthetic-v{schema_version}", "data_source": "synthetic_v1",
        "trained_at": as_of.isoformat(),
    }
    if kind == "behavior":
        artifact["centers"] = fitted.cluster_centers_.tolist()
    else:
        artifact["coef"] = fitted.coef_[0].tolist()
        artifact["intercept"] = float(fitted.intercept_[0])
        if kind == "replacement":
            artifact["synthetic_features"] = names
            artifact["synthetic_label"] = "duration_distance + 8 * level_distance <= 18"
    return artifact, scaler, fitted


def _atomic_json(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            json.dump(content, stream, ensure_ascii=False, allow_nan=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def train_models(output: Path, *, seed: int = 42, as_of: datetime | None = None, n_clients: int = 500) -> dict:
    as_of = as_of or datetime.now(timezone.utc)
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone aware")
    training = make_dataset(seed, n_clients, as_of, namespace="training")
    testing = make_dataset(seed + 1, max(50, n_clients // 4), as_of, namespace="validation")
    train_history = [r for r in training.history if r.as_of <= as_of - timedelta(days=60)]
    test_history = [r for r in testing.history if as_of - timedelta(days=60) < r.as_of <= as_of - timedelta(days=30)]
    train_replacements = [r for r in training.replacements if r.as_of <= as_of - timedelta(days=60)]
    test_replacements = [r for r in testing.replacements if as_of - timedelta(days=60) < r.as_of <= as_of - timedelta(days=30)]
    artifacts = {}
    fitted = {}
    for kind, rows, names in (("behavior", train_history, HISTORY_FEATURES), ("risk", train_history, HISTORY_FEATURES), ("replacement", train_replacements, REPLACEMENT_FEATURES)):
        artifacts[kind], scaler, model = _fit(kind, rows, names, as_of)
        artifacts[kind]["generator_version"] = training.generator_version
        fitted[kind] = (scaler, model)
    history_x, _ = _prepare(test_history, HISTORY_FEATURES, artifacts["risk"]["impute"])
    behavior_x, _ = _prepare(test_history, HISTORY_FEATURES, artifacts["behavior"]["impute"])
    replacement_x, _ = _prepare(test_replacements, REPLACEMENT_FEATURES, artifacts["replacement"]["impute"])
    behavior_scaled = fitted["behavior"][0].transform(behavior_x)
    risk_scores = fitted["risk"][1].predict_proba(fitted["risk"][0].transform(history_x))[:, 1]
    replacement_scores = fitted["replacement"][1].predict_proba(fitted["replacement"][0].transform(replacement_x))[:, 1]
    metrics = metrics_for(behavior_scaled, fitted["behavior"][1].predict(behavior_scaled), [r.label for r in test_history], risk_scores, test_replacements, replacement_scores)
    metrics["generator_version"] = training.generator_version
    for kind, artifact in artifacts.items():
        _atomic_json(output / f"{kind}.json", artifact)
    _atomic_json(output / "metrics.json", metrics)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--clients", type=int, default=500)
    args = parser.parse_args()
    print(json.dumps(train_models(args.output, seed=args.seed, n_clients=args.clients), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
