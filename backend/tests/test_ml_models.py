import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.ml.inference import load_model, predict_cluster, predict_risk, score_replacement


def artifact(kind):
    result = {
        "schema_version": 1, "kind": kind, "feature_names": ["x"],
        "impute": [0.0], "mean": [2.0], "scale": [2.0],
        "model_version": "test-1", "data_source": "synthetic_v1", "trained_at": "2026-01-01T00:00:00Z",
    }
    if kind == "behavior":
        result["centers"] = [[0.0], [1.0], [2.0]]
    else:
        result.update(coef=[2.0], intercept=-1.0)
    return result


def test_json_models_calculate_scores_and_clusters(tmp_path):
    path = tmp_path / 'model.json'
    path.write_text(json.dumps(artifact('risk')))
    model = load_model(path, 'risk')
    assert predict_risk(model, SimpleNamespace(x=4.0)) == pytest.approx(0.7310585786)
    path.write_text(json.dumps(artifact('behavior')))
    model = load_model(path, 'behavior')
    assert predict_cluster(model, SimpleNamespace(x=4.0)) == 1
    path.write_text(json.dumps(artifact('replacement')))
    assert score_replacement(load_model(path, 'replacement'), SimpleNamespace(x=4.0)) == pytest.approx(0.7310585786)


@pytest.mark.parametrize('bad', ['{', '{"schema_version": 999}', 'null'])
def test_missing_or_invalid_artifact_returns_none(tmp_path, bad):
    path = tmp_path / 'model.json'
    assert load_model(path, 'risk') is None
    path.write_text(bad)
    assert load_model(path, 'risk') is None


def test_model_rejects_non_finite_zero_scale_and_wrong_kind(tmp_path):
    path = tmp_path / 'model.json'
    payload = artifact('risk')
    for update in ({'scale': [0]}, {'coef': [float('nan')]}, {'kind': 'behavior'}, {'mean': []}, {'model_version': 'bad\nforged-log'}):
        path.write_text(json.dumps({**payload, **update}))
        assert load_model(path, 'risk') is None


def test_training_exports_reproducible_models_and_metrics(tmp_path):
    from backend.ml.train import train_models

    first = tmp_path / 'first'
    second = tmp_path / 'second'
    as_of = datetime(2026, 12, 15, tzinfo=timezone.utc)
    metrics = train_models(first, seed=42, as_of=as_of, n_clients=100)
    train_models(second, seed=42, as_of=as_of, n_clients=100)
    for kind in ('behavior', 'risk', 'replacement'):
        a = load_model(first / f'{kind}.json', kind)
        b = load_model(second / f'{kind}.json', kind)
        assert a is not None and a == b
        assert a["schema_version"] == (3 if kind == "replacement" else 1)
        assert a["generator_version"] == "synthetic-generator-2"
        assert a["model_version"] == f"{kind}-synthetic-v{a['schema_version']}"
        if kind == "replacement":
            assert a["feature_names"] == [
                "duration_distance", "level_distance", "candidate_minutes", "max_minutes", "is_cardio",
            ]
            assert a["synthetic_features"] == a["feature_names"]
            assert a["synthetic_label"] == "duration_distance + 8 * level_distance <= 18"
    assert 0 <= metrics['risk_brier'] <= 1
    assert 0 <= metrics['replacement_hit_at_3'] <= 1
    assert 0 <= metrics['replacement_ndcg_at_3'] <= 1
    assert metrics['data_source'] == 'synthetic_v1'
    assert metrics['generator_version'] == 'synthetic-generator-2'


def test_exported_predictions_match_training_estimators(tmp_path):
    import numpy as np
    from backend.ml.synthetic import make_dataset
    from backend.ml.train import _fit, _prepare, HISTORY_FEATURES, REPLACEMENT_FEATURES

    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    dataset = make_dataset(42, 100, now)
    for kind, rows, names, predict in (
        ('behavior', dataset.history, HISTORY_FEATURES, predict_cluster),
        ('risk', dataset.history, HISTORY_FEATURES, predict_risk),
        ('replacement', dataset.replacements, REPLACEMENT_FEATURES, score_replacement),
    ):
        artifact, scaler, estimator = _fit(kind, rows, names, now)
        if kind == "replacement":
            sample = [row for row in rows if row.features.is_cardio == 0][:30]
            sample += [row for row in rows if row.features.is_cardio == 1][:30]
            assert {row.features.is_cardio for row in sample} == {0, 1}
        else:
            sample = rows[:30]
        path = tmp_path / f"{kind}.json"
        path.write_text(json.dumps(artifact))
        loaded = load_model(path, kind)
        assert loaded is not None
        values, _ = _prepare(sample, names, artifact['impute'])
        scaled = scaler.transform(values)
        expected = estimator.predict(scaled) if kind == 'behavior' else estimator.predict_proba(scaled)[:, 1]
        actual = [predict(loaded, row.features) for row in sample]
        assert np.allclose(expected, actual, atol=1e-6)
