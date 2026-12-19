"""Train demonstration models on independently generated synthetic observations."""
import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np
from sklearn.cluster import KMeans
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from backend.ml.evaluate import metrics_for, validate_split
from backend.ml.contracts import HISTORY_FEATURE_NAMES, REPLACEMENT_SCHEMA_VERSION, ReplacementFeatures, model_version
from backend.ml.synthetic import GENERATOR_VERSION, make_dataset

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


def _fit(kind, rows, names, as_of, *, seed=42, generator_version=GENERATOR_VERSION):
    matrix, impute = _prepare(rows, names)
    scaler = StandardScaler().fit(matrix)
    scaled = scaler.transform(matrix)
    if kind == "behavior":
        fitted = KMeans(n_clusters=3, random_state=seed, n_init=10).fit(scaled)
    else:
        labels = [r.label for r in rows]
        if set(labels) != {0, 1}:
            raise ValueError(f"{kind} requires both synthetic labels")
        fitted = LogisticRegression(random_state=seed, max_iter=500).fit(scaled, labels)
    schema_version = REPLACEMENT_SCHEMA_VERSION if kind == "replacement" else 1
    artifact = {
        "schema_version": schema_version, "kind": kind, "feature_names": names, "impute": impute,
        "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "data_source": "synthetic_v1", "trained_at": datetime.now(timezone.utc).isoformat(),
        "data_as_of": as_of.astimezone(timezone.utc).isoformat(), "seed": seed, "generator_version": generator_version,
    }
    if kind == "behavior":
        artifact["centers"] = fitted.cluster_centers_.tolist()
    else:
        artifact["coef"] = fitted.coef_[0].tolist()
        artifact["intercept"] = float(fitted.intercept_[0])
        if kind == "replacement":
            artifact["synthetic_features"] = names
            artifact["synthetic_label"] = "duration_distance + 8 * level_distance <= 18"
    artifact["model_version"] = model_version(artifact)
    return artifact, scaler, fitted


def _sync_directory(path):
    if not hasattr(os, "O_DIRECTORY"):
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _atomic_json(path, content, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            json.dump(content, stream, ensure_ascii=False, allow_nan=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def split_datasets(training, testing, as_of: datetime):
    train_history = [r for r in training.history if r.as_of <= as_of - timedelta(days=60)]
    test_history = [r for r in testing.history if as_of - timedelta(days=60) < r.as_of <= as_of - timedelta(days=30)]
    train_replacements = [r for r in training.replacements if r.as_of <= as_of - timedelta(days=60)]
    test_replacements = [r for r in testing.replacements if as_of - timedelta(days=60) < r.as_of <= as_of - timedelta(days=30)]
    validate_split(train_history, test_history, train_replacements, test_replacements, as_of)
    return train_history, test_history, train_replacements, test_replacements


def train_models(output: Path, *, seed: int = 42, as_of: datetime | None = None, n_clients: int = 500,
                 initialize: bool = False) -> dict:
    as_of = as_of or datetime.now(timezone.utc)
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone aware")
    training = make_dataset(seed, n_clients, as_of, namespace="training")
    testing = make_dataset(seed + 1, max(50, n_clients // 4), as_of, namespace="validation")
    train_history, test_history, train_replacements, test_replacements = split_datasets(training, testing, as_of)
    artifacts = {}
    fitted = {}
    for kind, rows, names in (("behavior", train_history, HISTORY_FEATURES), ("risk", train_history, HISTORY_FEATURES), ("replacement", train_replacements, REPLACEMENT_FEATURES)):
        artifacts[kind], scaler, model = _fit(kind, rows, names, as_of, seed=seed, generator_version=training.generator_version)
        fitted[kind] = (scaler, model)
    train_behavior_x, _ = _prepare(train_history, HISTORY_FEATURES, artifacts["behavior"]["impute"])
    train_behavior_scaled = fitted["behavior"][0].transform(train_behavior_x)
    history_x, _ = _prepare(test_history, HISTORY_FEATURES, artifacts["risk"]["impute"])
    behavior_x, _ = _prepare(test_history, HISTORY_FEATURES, artifacts["behavior"]["impute"])
    replacement_x, _ = _prepare(test_replacements, REPLACEMENT_FEATURES, artifacts["replacement"]["impute"])
    behavior_scaled = fitted["behavior"][0].transform(behavior_x)
    risk_scores = fitted["risk"][1].predict_proba(fitted["risk"][0].transform(history_x))[:, 1]
    replacement_scores = fitted["replacement"][1].predict_proba(fitted["replacement"][0].transform(replacement_x))[:, 1]
    sample_sizes = {
        "train_clients": len(training.clients),
        "validation_clients": len(testing.clients),
        "train_history": len(train_history),
        "validation_history": len(test_history),
        "train_replacements": len(train_replacements),
        "validation_replacements": len(test_replacements),
        "validation_replacement_requests": len({r.request_id for r in test_replacements}),
    }
    metrics = metrics_for(
        behavior_scaled,
        fitted["behavior"][1].predict(behavior_scaled),
        [r.label for r in test_history],
        risk_scores,
        test_replacements,
        replacement_scores,
        train_risk_labels=[r.label for r in train_history],
        train_behavior_matrix=train_behavior_scaled,
        sample_sizes=sample_sizes,
        seed=seed,
    )
    metrics["generator_version"] = training.generator_version
    generation_id = uuid4().hex
    generation = output / "generations" / generation_id
    generation.mkdir(parents=True, exist_ok=False)
    metrics.update(generation_id=generation_id, data_as_of=as_of.astimezone(timezone.utc).isoformat(), seed=seed,
                   model_versions={kind: artifact["model_version"] for kind, artifact in artifacts.items()})
    files = {f"{kind}.json": artifact for kind, artifact in artifacts.items()}
    files["metrics.json"] = metrics
    digests = {}
    for name, content in files.items():
        path = generation / name
        _atomic_json(path, content)
        digests[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    _sync_directory(generation.parent)
    _atomic_json(output / "active.json", {"schema_version": 1, "generation_id": generation_id, "sha256": digests},
                 exclusive=initialize)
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
