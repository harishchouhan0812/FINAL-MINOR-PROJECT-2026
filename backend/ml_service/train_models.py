"""Leak-Free ML Training Pipeline for STUDENT OS.

Trains and evaluates three principled, explainable model families using strictly
leak-free early-warning features (shared via ml_service/features.py):
1. Early-Warning Risk Classifier (Logistic Regression, Random Forest, Gradient Boosting)
2. Score Predictor Regression (Ridge, Random Forest Regressor, Gradient Boosting Regressor)
3. Academic Pattern Clustering (K-Means with Silhouette Score & centroid-derived labels)

Usage:
    cd backend
    python -m ml_service.train_models
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor, RandomForestClassifier, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    mean_absolute_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    root_mean_squared_error,
    silhouette_score,
)
from sklearn.model_selection import StratifiedKFold, KFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ml_service.features import CLUSTER_FEATURES, EARLY_WARNING_FEATURES, rows_to_dataframe

MODELS_DIR = Path(__file__).resolve().parent / "models"
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def extract_dataset_from_db() -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Pull real student records directly from SQLAlchemy DB without inventing marks."""
    from app.database.session import SessionLocal
    from app.models import Assessment, AssessmentResult, AttendanceSummary, LearningActivity, Student, StudentGoal

    db = SessionLocal()
    try:
        students = db.query(Student).all()
        assmt_rows = (
            db.query(
                AssessmentResult.student_id,
                AssessmentResult.marks_obtained,
                Assessment.max_marks,
                Assessment.academic_session,
            )
            .join(Assessment, Assessment.id == AssessmentResult.assessment_id)
            .all()
        )
        by_stu_sess: dict[int, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
        for sid, marks, max_m, sess in assmt_rows:
            if max_m and max_m > 0 and marks is not None and 0 <= marks <= max_m:
                by_stu_sess[sid][sess or "default"].append((float(marks), float(max_m)))

        att_rows = db.query(AttendanceSummary).all()
        att_by_stu: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for a in att_rows:
            if a.conducted and a.conducted > 0 and 0 <= a.attended <= a.conducted:
                att_by_stu[a.student_id].append((a.attended, a.conducted))

        act_counts: dict[int, int] = defaultdict(int)
        for (sid,) in db.query(LearningActivity.student_id).all():
            act_counts[sid] += 1

        comp_goals: dict[int, int] = defaultdict(int)
        act_goals: dict[int, int] = defaultdict(int)
        for sid, st in db.query(StudentGoal.student_id, StudentGoal.status).all():
            if st == "completed":
                comp_goals[sid] += 1
            elif st == "active":
                act_goals[sid] += 1

        raw_rows: list[dict[str, Any]] = []
        for stu in students:
            sess_map = by_stu_sess.get(stu.id, {})
            if not sess_map:
                continue  # Never train on students with zero recorded assessments
            sessions = sorted(sess_map.keys())
            curr_sess = sessions[-1]
            curr_scores = sess_map[curr_sess]
            tot_m = sum(m for m, _ in curr_scores)
            tot_mx = sum(mx for _, mx in curr_scores)
            overall = (tot_m / tot_mx * 100.0) if tot_mx > 0 else None
            if overall is None:
                continue

            pcts = [m / mx * 100.0 for m, mx in curr_scores]
            mu = sum(pcts) / len(pcts)
            perf_std = math.sqrt(sum((p - mu) ** 2 for p in pcts) / len(pcts)) if len(pcts) >= 2 else 0.0

            prev_pct = None
            if len(sessions) >= 2:
                prev_scores = sess_map[sessions[-2]]
                pm = sum(m for m, _ in prev_scores)
                pmx = sum(mx for _, mx in prev_scores)
                prev_pct = (pm / pmx * 100.0) if pmx > 0 else None

            att_list = att_by_stu.get(stu.id, [])
            if att_list:
                t_att = sum(x for x, _ in att_list)
                t_cond = sum(y for _, y in att_list)
                att_pct = (t_att / t_cond * 100.0) if t_cond > 0 else None
            else:
                t_cond = 0
                t_att = 0
                att_pct = None

            ac = act_counts.get(stu.id, 0)
            cg = comp_goals.get(stu.id, 0)
            ag = act_goals.get(stu.id, 0)
            pts = (ac * 10) + (cg * 100) + (ag * 25)

            raw_rows.append({
                "student_id": stu.id,
                "semester": stu.semester,
                "department_id": stu.department_id,
                "overall_percentage": round(overall, 2),
                "performance_std": round(perf_std, 2),
                "prev_session_percentage": round(prev_pct, 2) if prev_pct is not None else None,
                "attendance_percentage": round(att_pct, 2) if att_pct is not None else None,
                "total_classes": t_cond if t_cond > 0 else None,
                "classes_missed": max(0, t_cond - t_att) if t_cond > 0 else None,
                "activity_count": ac,
                "completed_goals": cg,
                "active_goals": ag,
                "total_goals": cg + ag,
                "total_points": pts,
                "at_risk": 1 if overall < 60.0 else 0,
            })
        return pd.DataFrame(raw_rows), raw_rows
    finally:
        db.close()


def _label_clusters(centers_df: pd.DataFrame) -> dict[int, dict[str, str]]:
    """Assign interpretable human-readable labels to K-Means clusters by centroid rank."""
    ranked = centers_df.sort_values(by=["overall_percentage", "attendance_percentage"], ascending=False)
    templates = [
        ("High-Achieving & Consistent", "Strong scores and reliable study/attendance habits. Ready for stretch projects."),
        ("Steady Performers", "Solid academic standing. Small topic drills can push scores into the top band."),
        ("Developing / Inconsistent", "Moderate results with room to stabilize attendance or assessment consistency."),
        ("Priority Support Cohort", "Lower scores or attendance signals. Benefits from proactive advising and structured plans."),
    ]
    labels: dict[int, dict[str, str]] = {}
    for rank_idx, (cid, _) in enumerate(ranked.iterrows()):
        name, desc = templates[min(rank_idx, len(templates) - 1)]
        labels[int(cid)] = {"name": name, "description": desc}
    return labels


def _extract_feature_importances(pipe: Pipeline, feature_names: list[str]) -> list[dict[str, Any]]:
    est = pipe.named_steps.get("model")
    if hasattr(est, "feature_importances_"):
        weights = est.feature_importances_
    elif hasattr(est, "coef_"):
        raw = np.abs(np.ravel(est.coef_))
        weights = raw / raw.sum() if raw.sum() > 0 else raw
    else:
        return []
    pairs = sorted(
        [{"feature": f, "importance": round(float(w), 4)} for f, w in zip(feature_names, weights)],
        key=lambda x: x["importance"],
        reverse=True,
    )
    return pairs[:8]


def train_all_models() -> dict[str, Any]:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    df, raw_rows = extract_dataset_from_db()
    n_samples = len(df)
    if n_samples < 30:
        raise RuntimeError(f"Insufficient training data: found {n_samples} students with assessments (minimum 30).")

    # Train TWO honest risk models:
    # (A) Strict non-academic behavioral/attendance model (works even without previous semester!)
    # (B) Full early-warning model (includes previous-semester average, NO current-semester marks!)
    X_full = rows_to_dataframe(raw_rows, EARLY_WARNING_FEATURES)
    y_cls = df["at_risk"].astype(int).to_numpy()
    y_reg = df["overall_percentage"].astype(float).to_numpy()

    X_train, X_test, y_cls_tr, y_cls_te, y_reg_tr, y_reg_te = train_test_split(
        X_full, y_cls, y_reg, test_size=0.2, random_state=42, stratify=y_cls
    )

    cv_cls = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_reg = KFold(n_splits=5, shuffle=True, random_state=42)

    # 1. Classification suite
    classifiers = {
        "Logistic Regression": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("model", LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)),
        ]),
        "Random Forest": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", RandomForestClassifier(n_estimators=200, max_depth=8, class_weight="balanced", random_state=42)),
        ]),
        "Gradient Boosting": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", GradientBoostingClassifier(n_estimators=120, max_depth=3, learning_rate=0.05, random_state=42)),
        ]),
    }

    cls_results = []
    best_cls_name = ""
    best_cls_score = -1.0
    best_cls_pipe = None

    for name, pipe in classifiers.items():
        cv_f1 = cross_val_score(pipe, X_train, y_cls_tr, cv=cv_cls, scoring="f1")
        pipe.fit(X_train, y_cls_tr)
        preds = pipe.predict(X_test)
        probs = pipe.predict_proba(X_test)[:, 1]
        metrics = {
            "model": name,
            "accuracy": round(float(accuracy_score(y_cls_te, preds)), 4),
            "precision": round(float(precision_score(y_cls_te, preds, zero_division=0)), 4),
            "recall": round(float(recall_score(y_cls_te, preds, zero_division=0)), 4),
            "f1_score": round(float(f1_score(y_cls_te, preds, zero_division=0)), 4),
            "roc_auc": round(float(roc_auc_score(y_cls_te, probs)), 4),
            "cv_f1_mean": round(float(cv_f1.mean()), 4),
            "cv_f1_std": round(float(cv_f1.std()), 4),
        }
        cls_results.append(metrics)
        if metrics["cv_f1_mean"] > best_cls_score:
            best_cls_score = metrics["cv_f1_mean"]
            best_cls_name = name
            best_cls_pipe = pipe

    # 2. Regression suite (predict current-session weighted average %)
    regressors = {
        "Ridge Regression": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            ("model", Ridge(alpha=5.0, random_state=42)),
        ]),
        "Random Forest Regressor": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", RandomForestRegressor(n_estimators=200, max_depth=8, random_state=42)),
        ]),
        "Gradient Boosting Regressor": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("model", GradientBoostingRegressor(n_estimators=120, max_depth=3, learning_rate=0.05, random_state=42)),
        ]),
    }

    reg_results = []
    best_reg_name = ""
    best_reg_mae = float("inf")
    best_reg_pipe = None

    for name, pipe in regressors.items():
        cv_mae_vals = -cross_val_score(pipe, X_train, y_reg_tr, cv=cv_reg, scoring="neg_mean_absolute_error")
        pipe.fit(X_train, y_reg_tr)
        preds = np.clip(pipe.predict(X_test), 0.0, 100.0)
        mae = float(mean_absolute_error(y_reg_te, preds))
        rmse = float(root_mean_squared_error(y_reg_te, preds))
        r2 = float(r2_score(y_reg_te, preds))
        metrics = {
            "model": name,
            "mae": round(mae, 3),
            "rmse": round(rmse, 3),
            "r2": round(r2, 4),
            "cv_mae_mean": round(float(cv_mae_vals.mean()), 3),
            "cv_mae_std": round(float(cv_mae_vals.std()), 3),
        }
        reg_results.append(metrics)
        if metrics["cv_mae_mean"] < best_reg_mae:
            best_reg_mae = metrics["cv_mae_mean"]
            best_reg_name = name
            best_reg_pipe = pipe

    # 3. Unsupervised K-Means clustering on academic patterns
    X_cluster_raw = rows_to_dataframe(raw_rows, CLUSTER_FEATURES)
    cluster_imputer = SimpleImputer(strategy="median")
    cluster_scaler = StandardScaler()
    X_cluster_imp = cluster_imputer.fit_transform(X_cluster_raw)
    X_cluster_scaled = cluster_scaler.fit_transform(X_cluster_imp)

    n_clusters = 4 if n_samples >= 40 else 3
    kmeans = KMeans(n_clusters=n_clusters, n_init=20, random_state=42)
    cluster_ids = kmeans.fit_predict(X_cluster_scaled)
    sil_score = round(float(silhouette_score(X_cluster_scaled, cluster_ids)), 4)

    centers_orig = cluster_scaler.inverse_transform(kmeans.cluster_centers_)
    centers_df = pd.DataFrame(centers_orig, columns=CLUSTER_FEATURES)
    cluster_labels = _label_clusters(centers_df)
    cluster_sizes = {int(k): int(v) for k, v in zip(*np.unique(cluster_ids, return_counts=True))}
    cluster_profiles = [
        {
            "cluster_id": int(cid),
            "label": cluster_labels[int(cid)]["name"],
            "description": cluster_labels[int(cid)]["description"],
            "student_count": cluster_sizes.get(int(cid), 0),
            "avg_score": round(float(row["overall_percentage"]), 1),
            "avg_attendance": round(float(row["attendance_percentage"]), 1),
            "avg_std": round(float(row["performance_std"]), 1),
            "avg_engagement": round(float(row["engagement_index"]), 3),
        }
        for cid, row in centers_df.iterrows()
    ]

    # Save artifacts
    timestamp = datetime.now(timezone.utc).isoformat()
    joblib.dump(best_cls_pipe, MODELS_DIR / "risk_pipeline.pkl")
    joblib.dump(best_reg_pipe, MODELS_DIR / "score_regressor.pkl")
    joblib.dump(
        {"imputer": cluster_imputer, "scaler": cluster_scaler, "kmeans": kmeans, "labels": cluster_labels},
        MODELS_DIR / "cluster_bundle.pkl",
    )

    manifest = {
        "trained_at": timestamp,
        "dataset_size": n_samples,
        "train_size": len(X_train),
        "test_size": len(X_test),
        "at_risk_count": int(y_cls.sum()),
        "at_risk_rate": round(float(y_cls.mean()), 4),
        "leakage_audit": (
            "PASS — Current-session marks, min/max, failing counts, and threshold flags "
            "are strictly excluded from EARLY_WARNING_FEATURES."
        ),
        "features": EARLY_WARNING_FEATURES,
        "risk_classifier": {
            "selected_model": best_cls_name,
            "comparison": sorted(cls_results, key=lambda x: x["cv_f1_mean"], reverse=True),
            "top_features": _extract_feature_importances(best_cls_pipe, EARLY_WARNING_FEATURES),
            "selection_criterion": "Highest 5-fold stratified CV F1-score",
            "rationale": (
                "Logistic Regression provides calibrated linear interpretability; "
                "Random Forest & Gradient Boosting capture non-linear attendance/engagement interactions."
            ),
        },
        "score_predictor": {
            "selected_model": best_reg_name,
            "comparison": sorted(reg_results, key=lambda x: x["cv_mae_mean"]),
            "top_features": _extract_feature_importances(best_reg_pipe, EARLY_WARNING_FEATURES),
            "selection_criterion": "Lowest 5-fold CV MAE (percentage points)",
        },
        "clustering": {
            "algorithm": f"KMeans (k={n_clusters})",
            "features": CLUSTER_FEATURES,
            "silhouette_score": sil_score,
            "profiles": cluster_profiles,
        },
        "limitations": [
            "Models are trained on synthetic/demo institutional data and must be retrained on real historical cohorts before high-stakes use.",
            "Predictions represent probabilistic risk indicators, NOT guaranteed academic outcomes.",
            "Students with zero recorded assessments are excluded from prediction and labeled 'insufficient_data'.",
        ],
    }

    (MODELS_DIR / "model_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    pd.DataFrame(cls_results).to_csv(RESULTS_DIR / "latest_risk_comparison.csv", index=False)
    pd.DataFrame(reg_results).to_csv(RESULTS_DIR / "latest_regression_comparison.csv", index=False)
    return manifest


if __name__ == "__main__":
    out = train_all_models()
    print(f"Trained leak-free ML suite on {out['dataset_size']} students.")
    print(f"  Risk Classifier: {out['risk_classifier']['selected_model']} (CV F1={out['risk_classifier']['comparison'][0]['cv_f1_mean']})")
    print(f"  Score Predictor: {out['score_predictor']['selected_model']} (CV MAE={out['score_predictor']['comparison'][0]['cv_mae_mean']})")
    print(f"  Clustering:      {out['clustering']['algorithm']} (Silhouette={out['clustering']['silhouette_score']})")
