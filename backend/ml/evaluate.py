"""Metrics and split validation for held-out synthetic demonstration data."""
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, average_precision_score, brier_score_loss, silhouette_score

METRIC_SCOPE = "educational_synthetic"


def validate_split(
    train_history,
    validation_history,
    train_replacements,
    validation_replacements,
    as_of: datetime,
    *,
    label_horizon_days: int = 30,
) -> None:
    """Reject client/request leakage, post-cutoff label horizons, or non-temporal splits."""
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone aware")
    cutoff = as_of.astimezone(timezone.utc)
    horizon = timedelta(days=label_horizon_days)

    train_clients = {row.client_id for row in train_history} | {row.client_id for row in train_replacements}
    val_clients = {row.client_id for row in validation_history} | {row.client_id for row in validation_replacements}
    if train_clients & val_clients:
        raise ValueError("Train/validation client_id leakage detected")

    train_requests = {row.request_id for row in train_replacements}
    val_requests = {row.request_id for row in validation_replacements}
    if train_requests & val_requests:
        raise ValueError("Train/validation request_id leakage detected")

    for row in (*train_history, *validation_history):
        if row.as_of.astimezone(timezone.utc) + horizon > cutoff:
            raise ValueError("History label horizon extends past as_of")
    for row in (*train_replacements, *validation_replacements):
        if row.as_of.astimezone(timezone.utc) > cutoff:
            raise ValueError("Replacement observation extends past as_of")

    if train_history and validation_history:
        if max(row.as_of.astimezone(timezone.utc) for row in train_history) >= min(
            row.as_of.astimezone(timezone.utc) for row in validation_history
        ):
            raise ValueError("Train history observations must precede validation history observations")
    if train_replacements and validation_replacements:
        if max(row.as_of.astimezone(timezone.utc) for row in train_replacements) >= min(
            row.as_of.astimezone(timezone.utc) for row in validation_replacements
        ):
            raise ValueError("Train replacement observations must precede validation replacement observations")


def reliability_bins(labels, scores, *, n_bins: int = 10) -> list[dict]:
    """Compute equal-width calibration bins over [0, 1] with exact counts."""
    pairs = [(int(y), float(p)) for y, p in zip(labels, scores, strict=True)]
    bins = []
    for index in range(n_bins):
        low = round(index / n_bins, 4)
        high = round((index + 1) / n_bins, 4)
        if index == n_bins - 1:
            bucket = [(y, p) for y, p in pairs if low <= p <= high]
        else:
            bucket = [(y, p) for y, p in pairs if low <= p < high]
        count = len(bucket)
        bins.append(
            {
                "bin_low": low,
                "bin_high": high,
                "count": count,
                "mean_pred": float(sum(p for _, p in bucket) / count) if count else None,
                "empirical_rate": float(sum(y for y, _ in bucket) / count) if count else None,
            }
        )
    return bins


def evaluate_behavior_k_candidates(
    train_matrix,
    validation_matrix,
    *,
    ks: tuple[int, ...] = (2, 3, 4, 5),
    seed: int = 42,
) -> list[dict]:
    """Evaluate KMeans silhouette and two-seed ARI stability across candidate k values."""
    candidates = []
    for k in ks:
        primary = KMeans(n_clusters=k, random_state=seed, n_init=10).fit(train_matrix)
        secondary = KMeans(n_clusters=k, random_state=seed + 100, n_init=10).fit(train_matrix)
        train_labels = primary.labels_
        val_labels_a = primary.predict(validation_matrix)
        val_labels_b = secondary.predict(validation_matrix)
        train_sil = (
            float(silhouette_score(train_matrix, train_labels))
            if 1 < len(set(train_labels)) < len(train_labels)
            else None
        )
        val_sil = (
            float(silhouette_score(validation_matrix, val_labels_a))
            if 1 < len(set(val_labels_a)) < len(val_labels_a)
            else None
        )
        ari = float(adjusted_rand_score(val_labels_a, val_labels_b))
        candidates.append(
            {
                "k": k,
                "train_silhouette": train_sil,
                "validation_silhouette": val_sil,
                "ari_stability": ari,
                "selected_for_demo": k == 3,
            }
        )
    return candidates


def metrics_for(
    history_matrix,
    clusters,
    risk_labels,
    risk_scores,
    replacements,
    scores,
    *,
    train_risk_labels=None,
    train_behavior_matrix=None,
    sample_sizes: dict | None = None,
    seed: int = 42,
):
    result = {"data_source": "synthetic_v1", "metric_scope": METRIC_SCOPE}
    result["behavior_silhouette"] = (
        float(silhouette_score(history_matrix, clusters))
        if 1 < len(set(clusters)) < len(clusters) else None
    )
    result["behavior_k_candidates"] = (
        evaluate_behavior_k_candidates(train_behavior_matrix, history_matrix, seed=seed)
        if train_behavior_matrix is not None
        else []
    )
    result["risk_positive_rate"] = float(sum(risk_labels) / len(risk_labels)) if risk_labels else None
    result["risk_train_positive_rate"] = (
        float(sum(train_risk_labels) / len(train_risk_labels)) if train_risk_labels else None
    )
    result["risk_brier"] = float(brier_score_loss(risk_labels, risk_scores)) if risk_labels else None
    baseline_rate = (
        result["risk_train_positive_rate"]
        if result["risk_train_positive_rate"] is not None
        else result["risk_positive_rate"]
    )
    result["risk_brier_baseline"] = (
        float(brier_score_loss(risk_labels, [baseline_rate] * len(risk_labels)))
        if risk_labels and baseline_rate is not None
        else None
    )
    result["risk_pr_auc"] = float(average_precision_score(risk_labels, risk_scores)) if len(set(risk_labels)) > 1 else None
    result["risk_reliability_bins"] = reliability_bins(risk_labels, risk_scores) if risk_labels else []

    groups = defaultdict(list)
    for row, score in zip(replacements, scores, strict=True):
        groups[row.request_id].append((row, score))

    evaluated_groups = [rows for rows in groups.values() if any(row.label for row, _ in rows)]

    def ranked_metrics(use_baseline):
        hits, ndcgs = [], []
        for rows in evaluated_groups:
            ordered = sorted(rows, key=lambda pair: pair[0].baseline_rank if use_baseline else (-pair[1], pair[0].baseline_rank))
            relevance = [row.label for row, _ in ordered[:3]]
            ideal = sorted((row.label for row, _ in rows), reverse=True)[:3]
            dcg = sum(label / math.log2(index + 2) for index, label in enumerate(relevance))
            idcg = sum(label / math.log2(index + 2) for index, label in enumerate(ideal))
            hits.append(float(any(relevance)))
            ndcgs.append(dcg / idcg)
        return (sum(hits) / len(hits), sum(ndcgs) / len(ndcgs)) if hits else (None, None)

    result["replacement_evaluated_requests"] = len(evaluated_groups)
    result["replacement_hit_at_3"], result["replacement_ndcg_at_3"] = ranked_metrics(False)
    result["baseline_hit_at_3"], result["baseline_ndcg_at_3"] = ranked_metrics(True)

    counts = dict(sample_sizes) if sample_sizes is not None else {}
    counts.setdefault("validation_history", len(risk_labels))
    counts.setdefault("validation_replacements", len(replacements))
    counts.setdefault("validation_replacement_requests", len(groups))
    counts["evaluated_replacement_requests"] = len(evaluated_groups)
    result["sample_sizes"] = counts
    return result
