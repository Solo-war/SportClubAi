"""Metrics for held-out synthetic demonstration data."""
import math
from collections import defaultdict

from sklearn.metrics import average_precision_score, brier_score_loss, silhouette_score


def metrics_for(history_matrix, clusters, risk_labels, risk_scores, replacements, scores):
    result = {"data_source": "synthetic_v1"}
    result["behavior_silhouette"] = (
        float(silhouette_score(history_matrix, clusters))
        if 1 < len(set(clusters)) < len(clusters) else None
    )
    result["risk_brier"] = float(brier_score_loss(risk_labels, risk_scores)) if risk_labels else None
    result["risk_pr_auc"] = float(average_precision_score(risk_labels, risk_scores)) if len(set(risk_labels)) > 1 else None
    groups = defaultdict(list)
    for row, score in zip(replacements, scores, strict=True):
        groups[row.request_id].append((row, score))

    def ranked_metrics(use_baseline):
        hits, ndcgs = [], []
        for rows in groups.values():
            if not any(row.label for row, _ in rows):
                continue
            ordered = sorted(rows, key=lambda pair: pair[0].baseline_rank if use_baseline else (-pair[1], pair[0].baseline_rank))
            relevance = [row.label for row, _ in ordered[:3]]
            ideal = sorted((row.label for row, _ in rows), reverse=True)[:3]
            dcg = sum(label / math.log2(index + 2) for index, label in enumerate(relevance))
            idcg = sum(label / math.log2(index + 2) for index, label in enumerate(ideal))
            hits.append(float(any(relevance)))
            ndcgs.append(dcg / idcg)
        return (sum(hits) / len(hits), sum(ndcgs) / len(ndcgs)) if hits else (None, None)

    result["replacement_hit_at_3"], result["replacement_ndcg_at_3"] = ranked_metrics(False)
    result["baseline_hit_at_3"], result["baseline_ndcg_at_3"] = ranked_metrics(True)
    return result
