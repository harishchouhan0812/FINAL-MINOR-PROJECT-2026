# STUDENT OS — AI, ML & Scoring Methodology

## 1. Transparent Academic Scoring Formulas

Every metric returned by `app/intelligence/engine.py` is deterministic and verifiable:

- **Overall Academic Score:**
  $$\text{Overall Score} = \frac{\sum \text{marks\_obtained}}{\sum \text{max\_marks}} \times 100$$
  Returns `null` (`insufficient_data`) when zero valid assessments exist.
- **Academic Consistency Index (0–100, requires ≥ 3 assessments):**
  $$\text{Consistency Index} = \text{clamp}(0, 100,\; 100 - 2.0 \times \sigma)$$
  - `85–100`: Very consistent
  - `70–84`: Consistent
  - `55–69`: Moderate variance
  - `0–54`: Highly variable
- **Subject Classification:**
  - `strong`: average ≥ 85%, OR (average ≥ 75% AND ≥ student mean + 4 pts)
  - `weak`: average < 60%, OR (≥ 2 assessments AND ≤ student mean − 10 pts)
  - `solid`: ≥ 75% within normal band
  - `developing`: 60–74.9%
- **Attendance–Performance Correlation:** Pearson correlation coefficient ($r$) computed across subjects with BOTH attendance and assessment records (requires ≥ 3 paired subjects). Correlation is explicitly documented as non-causal.
- **Trend Slope:** Ordinary least-squares linear slope over chronological assessments (pts/assessment, requires ≥ 3 records).

## 2. Leak-Free ML Architecture (`backend/ml_service/`)

### Leakage Audit
Earlier training code defined `at_risk = overall_percentage < 60` while keeping `overall_percentage`, `failing_assessments`, and `risk_flag_count` as inputs—producing an artificial `1.000` F1 score.

The rebuilt pipeline (`ml_service/features.py` + `ml_service/train_models.py`) strictly excludes all current-session target-defining features. Only behavioral, attendance, and prior-session features (`EARLY_WARNING_FEATURES`) are used:
`semester`, `department_id`, `attendance_percentage`, `total_classes`, `classes_missed`, `activity_count`, `completed_goals`, `active_goals`, `goal_completion_rate`, `total_points`, `engagement_index`, `prev_session_percentage`, `has_prev_session`.

### Verified Real Metrics (500 Assessed Students, 80/20 Split, 5-Fold CV)
Source: `backend/ml_service/models/model_manifest.json`

#### Early-Warning Risk Classification
| Model | Holdout Accuracy | Holdout F1 | ROC-AUC | 5-Fold CV F1 |
|---|---:|---:|---:|---:|
| **Random Forest (Selected)** | **0.960** | **0.895** | **0.970** | **0.849 ± 0.057** |
| Gradient Boosting | 0.950 | 0.865 | 0.979 | 0.845 ± 0.072 |
| Logistic Regression | 0.830 | 0.667 | 0.929 | 0.705 ± 0.033 |

#### Score Prediction Regression
| Model | Holdout MAE | RMSE | R² | 5-Fold CV MAE |
|---|---:|---:|---:|---:|
| **Random Forest Regressor (Selected)** | **2.956** | **4.360** | **0.879** | **3.636 ± 0.228** |
| Gradient Boosting Regressor | 3.235 | 4.559 | 0.867 | 3.993 ± 0.243 |
| Ridge Regression | 4.789 | 7.005 | 0.686 | 5.276 ± 0.528 |

#### Academic Pattern Clustering (`KMeans, k=4`, Silhouette = `0.270`)
- **High-Achieving & Consistent:** 141 students (avg 83.2%, attendance 79.1%)
- **Steady Performers:** 119 students (avg 68.3%, attendance 87.8%)
- **Developing / Inconsistent:** 95 students (avg 68.0%, attendance 77.6%)
- **Priority Support Cohort:** 145 students (avg 62.0%, attendance 66.0%)

## 3. Known Limitations
- Current models are trained on enriched synthetic/demo institutional data (`2024-25-even` + `2025-26-odd`). Retrain on real historical institutional cohorts before high-stakes decisions.
- ML outputs are probabilistic decision-support indicators—never guaranteed academic outcomes.
- Students with zero recorded assessments receive `insufficient_data` and are excluded from prediction.

## 4. Agentic AI & Voice Pipeline
```
Voice/Text Input → STT (Web Speech API / Replaceable Adapter)
                 → AgentOrchestrator (External Tool-Calling LLM OR Built-in Deterministic Router)
                 → Typed Permission-Scoped Tool Execution (9 tools)
                 → Confirmation Gate (for mutating actions like create_academic_task)
                 → Backend Services + Database + PDF Generator
                 → Grounded Response + Tool Trace UI + Optional TTS Speech Output
```
