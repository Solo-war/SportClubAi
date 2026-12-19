# SportClubAI — Synthetic ML Evaluation & Mamdani/Bayes Boundaries

> **Scope disclaimer (`metric_scope = "educational_synthetic"`):** All ML metrics below are measured strictly on offline, independently generated synthetic demonstration data (`data_source = "synthetic_v1"`, `generator_version = "synthetic-generator-2"`). They are **not** clinical or production validation on real club members. The churn target is an operational **30-day absence proxy** (`absence_label`: zero confirmed visits in `(as_of, as_of + 30d]`), not confirmed contract cancellation.

## 1. Reproducible Evaluation Run

Command (run twice in separate temporary directories to verify identical model parameters and metrics):

```powershell
.venv\Scripts\python.exe -c "from datetime import datetime, timezone; from pathlib import Path; import json, tempfile; from backend.ml.train import train_models; d = Path(tempfile.mkdtemp()); m = train_models(d, seed=42, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc), n_clients=500); print(json.dumps(m, indent=2, sort_keys=True))"
```

- **Reference cutoff (`data_as_of`):** `2026-12-18T00:00:00+00:00`
- **Seed:** `42` (validation population generated with `seed + 1 = 43` under separate namespace `"validation"`)
- **Reproducibility check:** Two independent runs produced identical `model_versions`, artifact parameters (excluding `trained_at`), and evaluation metrics (excluding `generation_id`):
  - `behavior`: `behavior-synthetic-b6bfe1a26556b32c`
  - `risk`: `risk-synthetic-8171da3516097de3`
  - `replacement`: `replacement-synthetic-916adb492d958562`

## 2. Leak-Free Split & Sample Sizes

Split validation (`backend.ml.evaluate.validate_split`) enforces:
1. **Zero `client_id` overlap** between training and validation across both history and replacement rows.
2. **Zero `request_id` overlap** between training and validation replacement rows.
3. **Strict temporal ordering:** training observations (`as_of <= cutoff - 60d`) strictly precede validation observations (`cutoff - 60d < as_of <= cutoff - 30d`).
4. **No post-cutoff labels:** every history row satisfies `row.as_of + 30d <= cutoff`, and every replacement row satisfies `row.as_of <= cutoff`.

| Split | Clients | History Rows | Replacement Rows | Replacement Requests (Evaluated) |
|---|---:|---:|---:|---:|
| Training (`namespace="training"`) | 500 | 989 | 608 | — |
| Validation (`namespace="validation"`) | 125 | 123 | 44 | 12 (9 with ≥1 positive label) |

## 3. Churn-Risk Proxy Model (`risk`)

| Metric | Measured Value | Notes |
|---|---:|---|
| `risk_train_positive_rate` | `0.1335` | Training 30-day absence prevalence (`n = 989`) |
| `risk_positive_rate` | `0.3415` | Held-out validation 30-day absence prevalence (`n = 123`) |
| `risk_brier` | `0.2428` | Held-out logistic regression Brier score |
| `risk_brier_baseline` | `0.2681` | Constant predictor set to `risk_train_positive_rate` on held-out validation |
| `risk_pr_auc` | `0.5227` | Held-out Average Precision (vs. `0.3415` validation prevalence) |

### Reliability Bins (10 Equal-Width Bins, Total Count = 123)

| Bin | Count | Mean Predicted Probability | Empirical Absence Rate |
|---|---:|---:|---:|
| `[0.0, 0.1)` | 54 | `0.0405` | `0.1296` |
| `[0.1, 0.2)` | 30 | `0.1452` | `0.4000` |
| `[0.2, 0.3)` | 30 | `0.2380` | `0.6000` |
| `[0.3, 0.4)` | 7 | `0.3258` | `0.7143` |
| `[0.4, 0.5)` | 2 | `0.4361` | `0.0000` |
| `[0.5, 1.0]` | 0 | `null` | `null` |

**Interpretation & Caveat:** The logistic model improves Brier score modestly over the train-rate constant baseline (`0.2428` vs. `0.2681`), but systematically under-predicts probabilities in `[0.0, 0.4)` because the synthetic generator exhibits a temporal prevalence shift between the training snapshots (`-90d`, `-60d`, rate `0.1335`) and the validation snapshot (`-30d`, rate `0.3415`). No artificial post-hoc calibration is forced on the validation split.

## 4. Behavior Clustering (`behavior`)

`KMeans` was evaluated across `k ∈ {2, 3, 4, 5}` using training/validation silhouette scores and two-seed ARI stability (`seed=42` vs. `seed=142` on validation assignments). The demo contract remains fixed at `k = 3`.

| `k` | Train Silhouette | Validation Silhouette | Two-Seed ARI Stability | Selected for Demo |
|---:|---:|---:|---:|:---:|
| 2 | `0.4487` | `0.4858` | `1.0000` | No |
| 3 | `0.3053` | `0.3783` | `0.9752` | **Yes** |
| 4 | `0.3738` | `0.4146` | `1.0000` | No |
| 5 | `0.3745` | `0.4156` | `0.9874` | No |

**Interpretation:** `k = 2` has the highest silhouette on this synthetic feature distribution, while `k = 3` is retained for compatibility with the 3-cluster educational demo UI and shows high two-seed stability (`ARI = 0.9752`).

## 5. Replacement Ranker (`replacement`)

Evaluated strictly on the **exact same 9 held-out request groups** that contain at least one positive synthetic label (`duration_distance + 8 * level_distance <= 18`). ML only ranks candidates that have already passed OWL/eligibility filtering.

| Ranker | Evaluated Requests | Hit@3 | NDCG@3 |
|---|---:|---:|---:|
| ML (`replacement-synthetic-916adb492d958562`) | 9 | `1.0000` | `1.0000` |
| Deterministic Baseline (`rank(option)`) | 9 | `1.0000` | `1.0000` |

**Interpretation:** On the small educational synthetic catalog, the deterministic baseline already achieves `1.0000` Hit@3 and `1.0000` NDCG@3. The ML ranker matches the baseline on these 9 requests and does not claim superiority over rule-based ranking; real-world uplift can only be assessed once real replacement logs are collected (deferred Task 8).

## 6. Mamdani & Bayes Educational Parameter Boundaries

Both modules use explicit, versioned educational rule/reference parameters from the academic specification (SPII v2.2) rather than fitted clinical parameters:

### Mamdani Soft-Return Load Scaling (`backend/training/mamdani.py`, `backend/training/soft_return.py`)
- **Version:** `MAMDANI_MODEL_VERSION = "mamdani_v1_rule_based"` (SPII v2.2 § 7.3.1).
- **Input domains & clamping:**
  - `rpe`: integer in `1..10` (`low: (1, 1, 3, 5)`, `medium: (4, 6, 6, 8)`, `high: (6, 8, 10, 10)`). Non-integer, boolean, or out-of-range values raise `ValueError`.
  - `break_days`: non-negative integer (`regular: (0, 0, 4, 8)`, `moderate: (5, 10, 10, 16)`, `long: (12, 18, 30, 30)`), clamped at `effective_break_days = min(break_days, 30)`.
- **Output domain:** 9 rules (`R1`–`R9`), centroid defuzzification over `[0.50, 1.10]` (step `0.001`), bounded strictly in `[0.50, 1.10]`.
- **Missing RPE fallback:** When `explicit_rpe` is omitted and no recent workout within 14 days has a recorded RPE (including workouts with `rpe=None`), `resolve_rpe` falls back to `DEFAULT_NEUTRAL_RPE = 5` (`rpe_source = "default_neutral"`).

### Bayesian Churn-Risk Updating (`backend/engagement/risk.py`)
- **Versions:** `RISK_MODEL_VERSION = "bayes_v1_reference"`, `MANUAL_PRIOR_VERSION = "manual_prior_v1"` (SPII v2.2 § 7.3.2).
- **Educational reference presets (`RISK_EVIDENCE_PRESETS`):**
  - `return_visit_confirmed`: `P(E|H) = 0.15`, `P(E|~H) = 0.70`
  - `contraindication_complaint`: `P(E|H) = 0.65`, `P(E|~H) = 0.20`
- **Guardrails:**
  - `prior` must lie strictly in `(0, 1)`; likelihoods in `[0, 1]` with positive denominator.
  - Passing custom likelihoods alongside a named preset is rejected (`422 INVALID_INPUT`).
  - Replaying the same `(client_id, evidence_key)` is rejected (`409 DUPLICATE_RISK_SIGNAL`) and leaves `risk_score` unchanged.
  - Risk updates never mutate attendance status (`active` / `sleeping` / `returning_since`).
