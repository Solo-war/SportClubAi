import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.ml.inference import load_active_model, load_model, predict_cluster, predict_risk, score_replacement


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
        a = load_active_model(first, kind)
        b = load_active_model(second, kind)
        assert a is not None and b is not None
        assert {k: v for k, v in a.items() if k != "trained_at"} == {k: v for k, v in b.items() if k != "trained_at"}
        assert a["schema_version"] == (3 if kind == "replacement" else 1)
        assert a["generator_version"] == "synthetic-generator-2"
        assert a["model_version"].startswith(f"{kind}-synthetic-")
        assert metrics["model_versions"][kind] == a["model_version"]
        assert datetime.fromisoformat(a["data_as_of"]) == as_of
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
    pointer = json.loads((first / "active.json").read_text())
    assert pointer["generation_id"] == metrics["generation_id"]
    generation = first / "generations" / pointer["generation_id"]
    assert json.loads((generation / "metrics.json").read_text()) == metrics
    assert pointer["sha256"] == {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                  for path in generation.iterdir()}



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


def test_retrain_changes_model_version_when_coefficients_change(tmp_path):
    from backend.ml.inference import load_active_model
    from backend.ml.train import train_models

    as_of = datetime(2026, 12, 15, tzinfo=timezone.utc)
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    first = load_active_model(tmp_path, 'risk')
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    repeat = load_active_model(tmp_path, 'risk')
    assert repeat['model_version'] == first['model_version']
    assert repeat['trained_at'] != first['trained_at']
    assert repeat['data_as_of'] == first['data_as_of'] == as_of.isoformat()
    train_models(tmp_path, seed=43, as_of=as_of, n_clients=100)
    changed = load_active_model(tmp_path, 'risk')
    assert changed['coef'] != first['coef']
    assert changed['model_version'] != first['model_version']


@pytest.mark.parametrize("failed_file", ["metrics.json", "active.json"])
def test_atomic_generation_publish_keeps_previous_on_error(tmp_path, monkeypatch, failed_file):
    from backend.ml import train
    from backend.ml.inference import load_active_model

    as_of = datetime(2026, 12, 15, tzinfo=timezone.utc)
    train.train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    pointer = (tmp_path / 'active.json').read_bytes()
    before = load_active_model(tmp_path, 'risk')
    atomic_json = train._atomic_json

    def fail_metrics(path, content, **kwargs):
        if path.name == failed_file:
            raise OSError('injected write failure')
        return atomic_json(path, content, **kwargs)

    monkeypatch.setattr(train, '_atomic_json', fail_metrics)
    with pytest.raises(OSError, match='injected write failure'):
        train.train_models(tmp_path, seed=43, as_of=as_of, n_clients=100)
    assert (tmp_path / 'active.json').read_bytes() == pointer
    assert load_active_model(tmp_path, 'risk') == before


def test_model_reload_after_pointer_change(tmp_path):
    from backend.ml.inference import load_active_model
    from backend.ml.train import train_models

    as_of = datetime(2026, 12, 15, tzinfo=timezone.utc)
    train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)
    first = load_active_model(tmp_path, 'replacement')
    first_pointer = (tmp_path / 'active.json').read_bytes()
    train_models(tmp_path, seed=43, as_of=as_of, n_clients=100)
    assert load_active_model(tmp_path, 'replacement')['model_version'] != first['model_version']
    rollback = tmp_path / 'rollback.json'
    rollback.write_bytes(first_pointer)
    rollback.replace(tmp_path / 'active.json')
    assert load_active_model(tmp_path, 'replacement') == first
    generation = tmp_path / 'generations' / json.loads(first_pointer)['generation_id']
    (generation / 'replacement.json').unlink()
    assert load_active_model(tmp_path, 'replacement') is None
    assert load_active_model(tmp_path, 'risk') is not None


@pytest.mark.parametrize('schema_version', [1, 2])
def test_legacy_replacement_fallback(tmp_path, schema_version):
    from backend.ml.contracts import ReplacementFeatures
    from backend.ml.inference import load_active_model

    names = list(ReplacementFeatures.model_fields)
    if schema_version == 1:
        names = names[:-1]
    path = tmp_path / 'replacement.json'
    path.write_text(json.dumps({
        **artifact('replacement'), 'schema_version': schema_version, 'feature_names': names,
        **{field: [1] * len(names) for field in ('impute', 'mean', 'scale', 'coef')},
    }))
    assert load_model(path, 'replacement') is not None
    assert load_active_model(tmp_path, 'replacement') is None


@pytest.mark.parametrize("problem", ["traversal", "symlink", "oversized", "unexpected-field", "wrong-digest"])
def test_active_loader_rejects_invalid_generation_artifacts(tmp_path, problem):
    from backend.ml.contracts import model_version
    from backend.ml.inference import MAX_ARTIFACT_BYTES
    from backend.ml.train import train_models

    train_models(tmp_path, seed=42, as_of=datetime(2026, 12, 15, tzinfo=timezone.utc), n_clients=100)
    pointer_path = tmp_path / 'active.json'
    pointer = json.loads(pointer_path.read_text())
    generation = tmp_path / 'generations' / pointer['generation_id']
    risk = generation / 'risk.json'
    assert load_active_model(tmp_path, 'risk') is not None
    if problem == 'traversal':
        pointer['generation_id'] = '../' + pointer['generation_id']
        generation.rename(tmp_path / generation.name)
    elif problem == 'symlink':
        destination = tmp_path / generation.name
        generation.rename(destination)
        try:
            generation.symlink_to(destination, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("Windows host lacks symlink privilege; verified in Linux container")
            raise
    elif problem == 'oversized':
        risk.write_bytes(b' ' * (MAX_ARTIFACT_BYTES + 1))
    elif problem == 'unexpected-field':
        data = json.loads(risk.read_text()) | {'unexpected': 'extra'}
        data['model_version'] = model_version(data)
        risk.write_text(json.dumps(data))
        pointer['sha256']['risk.json'] = hashlib.sha256(risk.read_bytes()).hexdigest()
    else:
        data = json.loads(risk.read_text())
        data['trained_at'] = '2026-12-17T00:00:00+00:00'
        risk.write_text(json.dumps(data))
    pointer_path.write_text(json.dumps(pointer))
    assert load_active_model(tmp_path, 'risk') is None
    if problem not in ('traversal', 'symlink'):
        assert load_active_model(tmp_path, 'behavior') is not None
        assert load_active_model(tmp_path, 'replacement') is not None


def test_split_never_leaks_client_or_request_or_future_label():
    from datetime import timedelta
    from backend.ml.evaluate import validate_split
    from backend.ml.synthetic import make_dataset
    from backend.ml.train import split_datasets

    as_of = datetime(2026, 12, 18, tzinfo=timezone.utc)
    training = make_dataset(42, 100, as_of, namespace="training")
    testing = make_dataset(43, 50, as_of, namespace="validation")
    train_history, test_history, train_replacements, test_replacements = split_datasets(training, testing, as_of)

    assert train_history and test_history
    assert train_replacements and test_replacements

    train_clients = {row.client_id for row in train_history} | {row.client_id for row in train_replacements}
    test_clients = {row.client_id for row in test_history} | {row.client_id for row in test_replacements}
    assert train_clients.isdisjoint(test_clients)

    train_requests = {row.request_id for row in train_replacements}
    test_requests = {row.request_id for row in test_replacements}
    assert train_requests.isdisjoint(test_requests)

    assert all(row.as_of + timedelta(days=30) <= as_of for row in train_history + test_history)
    assert all(row.as_of <= as_of for row in train_replacements + test_replacements)
    assert max(row.as_of for row in train_history) < min(row.as_of for row in test_history)
    assert max(row.as_of for row in train_replacements) < min(row.as_of for row in test_replacements)

    # Overlapping client_id is rejected
    leaked_client = test_history[0].model_copy(update={"client_id": train_history[0].client_id})
    with pytest.raises(ValueError, match="client_id"):
        validate_split(train_history, [leaked_client, *test_history[1:]], train_replacements, test_replacements, as_of)

    # Overlapping request_id is rejected
    leaked_request = test_replacements[0].model_copy(update={"request_id": train_replacements[0].request_id})
    with pytest.raises(ValueError, match="request_id"):
        validate_split(train_history, test_history, train_replacements, [leaked_request, *test_replacements[1:]], as_of)

    # Future label horizon (> as_of) is rejected
    future_history = test_history[0].model_copy(update={"as_of": as_of - timedelta(days=10)})
    with pytest.raises(ValueError, match="horizon"):
        validate_split(train_history, [future_history, *test_history[1:]], train_replacements, test_replacements, as_of)


def test_metrics_include_baseline_and_counts(tmp_path):
    from backend.ml.train import train_models

    as_of = datetime(2026, 12, 18, tzinfo=timezone.utc)
    metrics = train_models(tmp_path, seed=42, as_of=as_of, n_clients=100)

    assert metrics["metric_scope"] == "educational_synthetic"
    assert metrics["seed"] == 42
    assert datetime.fromisoformat(metrics["data_as_of"]) == as_of

    sizes = metrics["sample_sizes"]
    assert sizes["train_clients"] == 100
    assert sizes["validation_clients"] == 50
    assert sizes["train_history"] > 0
    assert sizes["validation_history"] > 0
    assert sizes["train_replacements"] > 0
    assert sizes["validation_replacements"] > 0
    assert sizes["validation_replacement_requests"] > 0

    assert 0.0 <= metrics["risk_positive_rate"] <= 1.0
    assert 0.0 <= metrics["risk_train_positive_rate"] <= 1.0
    assert 0.0 <= metrics["risk_brier_baseline"] <= 1.0

    bins = metrics["risk_reliability_bins"]
    assert len(bins) == 10
    assert sum(b["count"] for b in bins) == sizes["validation_history"]
    for b in bins:
        assert {"bin_low", "bin_high", "count", "mean_pred", "empirical_rate"} <= set(b)
        if b["count"] > 0:
            assert b["bin_low"] <= b["mean_pred"] <= b["bin_high"]
            assert 0.0 <= b["empirical_rate"] <= 1.0
        else:
            assert b["mean_pred"] is None and b["empirical_rate"] is None

    candidates = metrics["behavior_k_candidates"]
    assert [c["k"] for c in candidates] == [2, 3, 4, 5]
    for c in candidates:
        assert -1.0 <= c["train_silhouette"] <= 1.0
        assert -1.0 <= c["validation_silhouette"] <= 1.0
        assert -1.0 <= c["ari_stability"] <= 1.0
        assert c["selected_for_demo"] is (c["k"] == 3)
    k3 = next(c for c in candidates if c["k"] == 3)
    assert k3["validation_silhouette"] == pytest.approx(metrics["behavior_silhouette"])
    assert len(load_active_model(tmp_path, "behavior")["centers"]) == 3

    assert metrics["replacement_evaluated_requests"] > 0
    assert metrics["replacement_evaluated_requests"] <= sizes["validation_replacement_requests"]
    assert 0.0 <= metrics["replacement_hit_at_3"] <= 1.0
    assert 0.0 <= metrics["replacement_ndcg_at_3"] <= 1.0
    assert 0.0 <= metrics["baseline_hit_at_3"] <= 1.0
    assert 0.0 <= metrics["baseline_ndcg_at_3"] <= 1.0


def test_non_default_seed_aligns_behavior_silhouette_with_candidates(tmp_path):
    from backend.ml.synthetic import make_dataset
    from backend.ml.train import HISTORY_FEATURES, _fit, train_models

    as_of = datetime(2026, 12, 18, tzinfo=timezone.utc)
    dataset = make_dataset(77, 40, as_of)
    _, _, kmeans = _fit("behavior", dataset.history, HISTORY_FEATURES, as_of, seed=77)
    _, _, logreg = _fit("risk", dataset.history, HISTORY_FEATURES, as_of, seed=77)
    assert kmeans.random_state == 77
    assert logreg.random_state == 77

    metrics = train_models(tmp_path, seed=77, as_of=as_of, n_clients=100)
    k3 = next(c for c in metrics["behavior_k_candidates"] if c["k"] == 3)
    assert k3["validation_silhouette"] == pytest.approx(metrics["behavior_silhouette"])


