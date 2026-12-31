"""Leak-Free ML Prediction Service.

Loads scikit-learn Pipelines (Imputer -> Optional Scaler -> Model) trained by
ml_service/train_models.py using shared features from ml_service/features.py.

Key guarantees:
- Never fabricates critical risk for students with insufficient/no assessment data.
- Supports vectorized batch inference (`predict_batch`).
- Returns explainable drivers, model metadata, and probabilistic disclaimers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from ml_service.features import CLUSTER_FEATURES, EARLY_WARNING_FEATURES, rows_to_dataframe

MODELS_DIR = Path(__file__).resolve().parent / "models"


class RiskPredictor:
    def __init__(self, models_dir: str | Path | None = None):
        self.models_dir = Path(models_dir) if models_dir else MODELS_DIR
        self.risk_pipe = None
        self.score_pipe = None
        self.cluster_bundle: dict[str, Any] | None = None
        self.manifest: dict[str, Any] = {}
        self.load_models()

    def load_models(self) -> None:
        manifest_path = self.models_dir / "model_manifest.json"
        if manifest_path.exists():
            try:
                self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                self.manifest = {}

        risk_path = self.models_dir / "risk_pipeline.pkl"
        if risk_path.exists():
            try:
                self.risk_pipe = joblib.load(risk_path)
            except Exception:
                self.risk_pipe = None

        reg_path = self.models_dir / "score_regressor.pkl"
        if reg_path.exists():
            try:
                self.score_pipe = joblib.load(reg_path)
            except Exception:
                self.score_pipe = None

        cluster_path = self.models_dir / "cluster_bundle.pkl"
        if cluster_path.exists():
            try:
                self.cluster_bundle = joblib.load(cluster_path)
            except Exception:
                self.cluster_bundle = None

    @property
    def model(self):
        """Backward-compatible property used by faculty overview checks."""
        return self.risk_pipe

    @property
    def feature_names(self) -> list[str]:
        return EARLY_WARNING_FEATURES

    @property
    def metadata(self) -> dict[str, Any]:
        rc = self.manifest.get("risk_classifier") or {}
        top = (rc.get("comparison") or [{}])[0]
        return {
            "model_name": rc.get("selected_model", "Heuristic Risk Engine"),
            "f1_score": float(top.get("cv_f1_mean", 0.0) or 0.0),
            "roc_auc": float(top.get("roc_auc", 0.0) or 0.0),
            "trained_at": self.manifest.get("trained_at", ""),
            "dataset_size": self.manifest.get("dataset_size", 0),
        }

    def explain_drivers(self, student_data: dict[str, Any]) -> list[dict[str, str]]:
        drivers: list[dict[str, str]] = []
        overall = student_data.get("overall_percentage")
        attendance = student_data.get("attendance_percentage")
        points = float(student_data.get("total_points") or 0.0)
        activities = int(student_data.get("activity_count") or 0)
        failing = int(student_data.get("failing_assessments") or 0)
        prev = student_data.get("prev_session_percentage")

        if overall is None:
            return [{"severity": "info", "factor": "Data Coverage", "detail": "No valid assessment records available yet."}]

        overall_f = float(overall)
        if overall_f < 45:
            drivers.append({"severity": "critical", "factor": "Academic Score", "detail": f"Critical current score ({overall_f:.1f}% < 45%)"})
        elif overall_f < 60:
            drivers.append({"severity": "high", "factor": "Academic Score", "detail": f"Below 60% benchmark ({overall_f:.1f}%)"})
        elif overall_f < 70:
            drivers.append({"severity": "moderate", "factor": "Academic Margin", "detail": f"Moderate margin above benchmark ({overall_f:.1f}%)"})

        if prev is not None and overall_f - float(prev) <= -5.0:
            drivers.append({"severity": "high", "factor": "Term Decline", "detail": f"Down {abs(overall_f - float(prev)):.1f} pts vs previous session ({float(prev):.1f}%)"})

        if attendance is not None:
            att_f = float(attendance)
            if att_f < 65:
                drivers.append({"severity": "critical", "factor": "Attendance", "detail": f"Severe low attendance ({att_f:.1f}% < 65%)"})
            elif att_f < 75:
                drivers.append({"severity": "high", "factor": "Attendance", "detail": f"Below 75% attendance requirement ({att_f:.1f}%)"})

        if failing >= 2:
            drivers.append({"severity": "high", "factor": "Low Assessments", "detail": f"{failing} assessments below 50%"})

        if activities < 3 or points < 100:
            drivers.append({"severity": "moderate", "factor": "Engagement", "detail": f"Light recorded activity ({activities} logs, {int(points)} pts)"})

        return drivers

    @staticmethod
    def _risk_tier(probability: float, overall_pct: float | None) -> str:
        if overall_pct is None:
            return "insufficient_data"
        if overall_pct < 45 or probability >= 0.8:
            return "critical"
        if overall_pct < 60 or probability >= 0.55:
            return "high"
        if overall_pct < 72 or probability >= 0.35:
            return "moderate"
        return "low"

    def _insufficient_result(self, student_data: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "insufficient_data",
            "at_risk": False,
            "has_sufficient_data": False,
            "risk_probability": None,
            "risk_tier": "insufficient_data",
            "confidence": 0.0,
            "method": "insufficient_data",
            "model_name": "Insufficient Data Guard",
            "drivers": self.explain_drivers(student_data),
        }

    def _heuristic_single(self, student_data: dict[str, Any]) -> dict[str, Any]:
        overall_raw = student_data.get("overall_percentage")
        if overall_raw is None:
            return self._insufficient_result(student_data)
        overall_pct = float(overall_raw)
        att_raw = student_data.get("attendance_percentage")
        attendance_pct = float(att_raw) if att_raw is not None else None

        if overall_pct < 60:
            risk_prob = min(0.95, 0.55 + (60 - overall_pct) / 100.0)
        else:
            risk_prob = max(0.05, 0.45 - (overall_pct - 60) / 90.0)
        if attendance_pct is not None and attendance_pct < 75:
            risk_prob = min(0.97, risk_prob + 0.14)

        return {
            "status": "ok",
            "at_risk": bool(overall_pct < 60 or (attendance_pct is not None and attendance_pct < 65)),
            "has_sufficient_data": True,
            "risk_probability": round(risk_prob, 3),
            "risk_tier": self._risk_tier(risk_prob, overall_pct),
            "confidence": round(abs(risk_prob - 0.5) * 2, 3),
            "method": "rule-based",
            "model_name": "Heuristic Risk Engine",
            "drivers": self.explain_drivers(student_data),
        }

    def predict_batch(self, students_data: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not students_data:
            return []

        results: list[dict[str, Any] | None] = [None] * len(students_data)
        valid_indices: list[int] = []
        valid_rows: list[dict[str, Any]] = []

        for idx, stu in enumerate(students_data):
            assmt_count = stu.get("assessment_count")
            overall_raw = stu.get("overall_percentage")
            if overall_raw is None or (assmt_count is not None and int(assmt_count) == 0):
                results[idx] = self._insufficient_result(stu)
            else:
                valid_indices.append(idx)
                valid_rows.append(stu)

        if not valid_rows:
            return results  # type: ignore[return-value]

        if self.risk_pipe is None:
            for idx, stu in zip(valid_indices, valid_rows):
                results[idx] = self._heuristic_single(stu)
            return results  # type: ignore[return-value]

        try:
            X = rows_to_dataframe(valid_rows, EARLY_WARNING_FEATURES)
            probs = self.risk_pipe.predict_proba(X)[:, 1]
            preds = self.risk_pipe.predict(X)
            model_name = self.metadata["model_name"]

            for local_i, (idx, stu) in enumerate(zip(valid_indices, valid_rows)):
                prob = float(probs[local_i])
                pred = int(preds[local_i])
                overall_f = float(stu["overall_percentage"])
                tier = self._risk_tier(prob, overall_f)
                ml_only_tier = (
                    "critical" if prob >= 0.8 else ("high" if prob >= 0.55 else ("moderate" if prob >= 0.35 else "low"))
                )
                rule_flags: list[str] = []
                if overall_f < 45:
                    rule_flags.append("score_below_45")
                elif overall_f < 60:
                    rule_flags.append("score_below_60")
                att_raw = stu.get("attendance_percentage")
                if att_raw is not None and float(att_raw) < 75:
                    rule_flags.append("attendance_below_75")
                results[idx] = {
                    "status": "ok",
                    "at_risk": bool(overall_f < 60 or pred == 1 or prob >= 0.55),
                    "has_sufficient_data": True,
                    "risk_probability": round(prob, 3),
                    "risk_tier": tier,
                    "ml_risk_tier": ml_only_tier,
                    "rule_flags": rule_flags,
                    "confidence": round(abs(prob - 0.5) * 2, 3),
                    "method": "ml",
                    "model_name": model_name,
                    "drivers": self.explain_drivers(stu),
                }
        except Exception:
            for idx, stu in zip(valid_indices, valid_rows):
                results[idx] = self._heuristic_single(stu)

        return results  # type: ignore[return-value]

    def predict_single(self, student_data: dict[str, Any]) -> dict[str, Any]:
        return self.predict_batch([student_data])[0]

    def predict_score(self, student_data: dict[str, Any]) -> dict[str, Any] | None:
        if self.score_pipe is None or student_data.get("overall_percentage") is None:
            return None
        try:
            X = rows_to_dataframe([student_data], EARLY_WARNING_FEATURES)
            pred = float(np.clip(self.score_pipe.predict(X)[0], 0.0, 100.0))
            reg_meta = self.manifest.get("score_predictor") or {}
            top = (reg_meta.get("comparison") or [{}])[0]
            mae = float(top.get("cv_mae_mean", 5.0) or 5.0)
            return {
                "predicted_score": round(pred, 1),
                "range_low": round(max(0.0, pred - mae), 1),
                "range_high": round(min(100.0, pred + mae), 1),
                "model_name": reg_meta.get("selected_model", "Regressor"),
                "cv_mae": round(mae, 2),
                "note": "Expected range (+/- CV MAE) from behavioral & prior-session features; not a guaranteed grade.",
            }
        except Exception:
            return None

    def predict_cluster(self, student_data: dict[str, Any]) -> dict[str, Any] | None:
        if not self.cluster_bundle or student_data.get("overall_percentage") is None:
            return None
        try:
            X = rows_to_dataframe([student_data], CLUSTER_FEATURES)
            imp = self.cluster_bundle["imputer"].transform(X)
            scaled = self.cluster_bundle["scaler"].transform(imp)
            cid = int(self.cluster_bundle["kmeans"].predict(scaled)[0])
            info = self.cluster_bundle["labels"].get(cid, {"name": f"Cluster {cid}", "description": ""})
            sil = float((self.manifest.get("clustering") or {}).get("silhouette_score") or 0.0)
            return {
                "cluster_id": cid,
                "label": info["name"],
                "description": info["description"],
                "silhouette_score": sil,
                "cluster_confidence": "low" if sil < 0.35 else ("moderate" if sil < 0.55 else "strong"),
            }
        except Exception:
            return None

    def explain_contributions(self, student_data: dict[str, Any]) -> list[dict[str, Any]]:
        """Compute interpretable per-student local feature contribution signals
        based on deviation from healthy reference benchmarks weighted by global model importances.
        """
        if student_data.get("overall_percentage") is None:
            return []

        top_feats = {
            item["feature"]: float(item["importance"])
            for item in (self.manifest.get("risk_classifier") or {}).get("top_features", [])
        }

        def _weight(feat: str, fallback: float) -> float:
            return top_feats.get(feat, fallback)

        signals: list[dict[str, Any]] = []

        prev = student_data.get("prev_session_percentage")
        if prev is not None:
            delta = (70.0 - float(prev)) / 30.0  # >0 increases risk
            signals.append({
                "feature": "Previous Session Avg",
                "value": f"{float(prev):.1f}%",
                "impact": round(max(-1.0, min(1.0, delta)) * _weight("prev_session_percentage", 0.3), 3),
                "direction": "increases_risk" if delta > 0.05 else ("reduces_risk" if delta < -0.05 else "neutral"),
            })

        att = student_data.get("attendance_percentage")
        if att is not None:
            delta = (78.0 - float(att)) / 25.0
            signals.append({
                "feature": "Attendance Rate",
                "value": f"{float(att):.1f}%",
                "impact": round(max(-1.0, min(1.0, delta)) * _weight("attendance_percentage", 0.15), 3),
                "direction": "increases_risk" if delta > 0.05 else ("reduces_risk" if delta < -0.05 else "neutral"),
            })

        missed = student_data.get("classes_missed")
        if missed is not None:
            delta = (float(missed) - 18.0) / 30.0
            signals.append({
                "feature": "Classes Missed",
                "value": str(int(missed)),
                "impact": round(max(-1.0, min(1.0, delta)) * _weight("classes_missed", 0.12), 3),
                "direction": "increases_risk" if delta > 0.05 else ("reduces_risk" if delta < -0.05 else "neutral"),
            })

        acts = float(student_data.get("activity_count") or 0)
        delta_a = (12.0 - acts) / 15.0
        signals.append({
            "feature": "Study Activity Logs",
            "value": str(int(acts)),
            "impact": round(max(-1.0, min(1.0, delta_a)) * _weight("activity_count", 0.1), 3),
            "direction": "increases_risk" if delta_a > 0.05 else ("reduces_risk" if delta_a < -0.05 else "neutral"),
        })

        pts = float(student_data.get("total_points") or 0)
        delta_p = (250.0 - pts) / 300.0
        signals.append({
            "feature": "Engagement XP",
            "value": str(int(pts)),
            "impact": round(max(-1.0, min(1.0, delta_p)) * _weight("total_points", 0.1), 3),
            "direction": "increases_risk" if delta_p > 0.05 else ("reduces_risk" if delta_p < -0.05 else "neutral"),
        })

        signals.sort(key=lambda x: abs(x["impact"]), reverse=True)
        return signals

    def predict_comprehensive(self, student_data: dict[str, Any]) -> dict[str, Any]:
        risk = self.predict_single(student_data)
        score = self.predict_score(student_data)
        cluster = self.predict_cluster(student_data)
        return {
            "status": risk.get("status", "ok"),
            "risk": risk,
            "score_prediction": score,
            "cluster": cluster,
            "local_contributions": self.explain_contributions(student_data),
            "top_features": (self.manifest.get("risk_classifier") or {}).get("top_features", [])[:5],
            "leakage_audit": self.manifest.get("leakage_audit"),
            "disclaimer": "ML outputs are probabilistic decision-support indicators, not guaranteed outcomes.",
        }


_predictor: RiskPredictor | None = None


def get_predictor(force_reload: bool = False) -> RiskPredictor:
    global _predictor
    if _predictor is None or force_reload:
        _predictor = RiskPredictor()
    return _predictor
