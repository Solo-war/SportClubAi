"""Inference on locally generated, data-only model artifacts."""
import hashlib
import json
import math
import os
import re
import stat
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.ml.contracts import (
    DATA_SOURCE, HISTORY_FEATURE_NAMES, MODEL_KINDS, REPLACEMENT_SCHEMA_VERSION, ReplacementFeatures, model_version,
)

Model = dict[str, Any]
MODEL_FEATURES = {
    "behavior": list(HISTORY_FEATURE_NAMES),
    "risk": list(HISTORY_FEATURE_NAMES),
    "replacement": list(ReplacementFeatures.model_fields),
}
ARTIFACT_FILES = tuple(f"{kind}.json" for kind in MODEL_KINDS) + ("metrics.json",)
MAX_ARTIFACT_BYTES = 256 * 1024


def _vector(value: object, size: int) -> bool:
    return isinstance(value, list) and len(value) == size and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in value
    )


def _timestamp(value: object) -> bool:
    return isinstance(value, str) and datetime.fromisoformat(value).utcoffset() is not None


def _parse_model(data: object, expected_kind: str, *, generation: bool) -> Model | None:
    if (not isinstance(data, dict) or data.get("kind") != expected_kind or expected_kind not in MODEL_KINDS
            or type(data.get("schema_version")) is not int
            or data["schema_version"] not in ((1, 2, REPLACEMENT_SCHEMA_VERSION) if expected_kind == "replacement" else (1,))):
        return None
    required = {"kind", "schema_version", "feature_names", "impute", "mean", "scale", "model_version", "trained_at", "data_source"}
    required |= {"centers"} if expected_kind == "behavior" else {"coef", "intercept"}
    metadata = {"data_as_of", "seed", "generator_version"}
    label = {"synthetic_features", "synthetic_label"} if expected_kind == "replacement" else set()
    if not required <= data.keys() or data.keys() - (required | metadata | label):
        return None
    names = data.get("feature_names")
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names) or len(set(names)) != len(names):
        return None
    size = len(names)
    if not all(_vector(data.get(key), size) for key in ("impute", "mean", "scale")) or any(s <= 0 for s in data["scale"]):
        return None
    if not isinstance(data.get("model_version"), str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", data["model_version"]):
        return None
    if data["data_source"] != DATA_SOURCE or not _timestamp(data["trained_at"]):
        return None
    if ("data_as_of" in data and not _timestamp(data["data_as_of"])
            or "seed" in data and type(data["seed"]) is not int
            or "generator_version" in data and (not isinstance(data["generator_version"], str) or not data["generator_version"])):
        return None
    if expected_kind == "behavior":
        centers = data.get("centers")
        if not isinstance(centers, list) or len(centers) != 3 or not all(_vector(row, size) for row in centers):
            return None
    elif not _vector(data.get("coef"), size) or not _vector([data.get("intercept")], 1):
        return None
    if generation and (
        not metadata <= data.keys() or data["model_version"] != model_version(data)
        or (expected_kind == "replacement" and (
            data["schema_version"] != REPLACEMENT_SCHEMA_VERSION or data.get("synthetic_features") != names
            or data.get("synthetic_label") != "duration_distance + 8 * level_distance <= 18"
        ))
    ):
        return None
    return data


def _read_bytes(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    if not hasattr(os, "O_NOFOLLOW") and path.is_symlink():
        raise OSError("Symlink artifacts are not permitted")
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Invalid artifact file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Artifact size exceeds limit")
    return data


def load_model(path: Path, expected_kind: str) -> Model | None:
    """Read an individual artifact for inspection, including legacy schemas."""
    try:
        data = json.loads(_read_bytes(path, MAX_ARTIFACT_BYTES))
        return _parse_model(data, expected_kind, generation=False)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return None


def active_pointer(directory: Path) -> dict:
    """Read and validate the pointer. A missing file raises FileNotFoundError."""
    data = json.loads(_read_bytes(directory / "active.json", 4096))
    if (not isinstance(data, dict) or set(data) != {"schema_version", "generation_id", "sha256"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["generation_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", data["generation_id"])
            or not isinstance(data["sha256"], dict) or set(data["sha256"]) != set(ARTIFACT_FILES)
            or not all(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)
                       for digest in data["sha256"].values())):
        raise ValueError("Invalid generation pointer")
    return data


@lru_cache(maxsize=12)
def _cached_model(path: Path, kind: str, digest: str | None, fingerprint: tuple) -> Model | None:
    try:
        raw = _read_bytes(path, MAX_ARTIFACT_BYTES)
        if digest is not None and hashlib.sha256(raw).hexdigest() != digest:
            return None
        model = _parse_model(json.loads(raw), kind, generation=digest is not None)
        if model is not None and model["feature_names"] == MODEL_FEATURES[kind] and (
                kind != "replacement" or model["schema_version"] == REPLACEMENT_SCHEMA_VERSION):
            return model
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return None


def load_active_models(directory: Path, kinds: tuple[str, ...]) -> dict[str, Model | None]:
    """Read a single active pointer per batch; file failure affects only its own model."""
    models = dict.fromkeys(kinds)
    try:
        directory = directory.resolve()
        try:
            pointer = active_pointer(directory)
        except FileNotFoundError:
            pointer = None
        base = directory
        if pointer is not None:
            base = directory / "generations" / pointer["generation_id"]
            if base.resolve() != base:
                return models
        for kind in kinds:
            if kind not in MODEL_KINDS:
                continue
            filename = f"{kind}.json"
            path = base / filename
            try:
                info = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARTIFACT_BYTES:
                    continue
                fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                digest = pointer["sha256"][filename] if pointer is not None else None
                models[kind] = _cached_model(path, kind, digest, fingerprint)
            except OSError:
                continue
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, RuntimeError):
        pass
    return models


def load_active_model(directory: Path, kind: str) -> Model | None:
    return load_active_models(directory, (kind,))[kind]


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
