"""Shared leak-free feature builder used identically by ML training and inference.

Eliminates training-serving skew and explicitly separates:
- EARLY_WARNING_FEATURES (zero leakage: excludes current-session marks, min/max, failing counts)
- CLUSTER_FEATURES (unsupervised academic pattern profiling)
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

EARLY_WARNING_FEATURES: list[str] = [
    "semester",
    "department_id",
    "attendance_percentage",
    "total_classes",
    "classes_missed",
    "activity_count",
    "completed_goals",
    "active_goals",
    "goal_completion_rate",
    "total_points",
    "engagement_index",
    "prev_session_percentage",
    "has_prev_session",
]

CLUSTER_FEATURES: list[str] = [
    "overall_percentage",
    "attendance_percentage",
    "performance_std",
    "engagement_index",
]


def compute_engagement_index(activity_count: float, total_points: float, completed_goals: float) -> float:
    """Normalized 0..1 engagement score shared by training and inference."""
    return float(
        min(1.0, (activity_count / 30.0) * 0.45 + (total_points / 500.0) * 0.35 + (completed_goals / 5.0) * 0.20)
    )


def build_feature_dict(student_data: dict[str, Any]) -> dict[str, float]:
    """Build a single canonical feature dict. Uses NaN for genuinely missing inputs so
    sklearn SimpleImputer handles them consistently without fabricating zeros.
    """
    att_raw = student_data.get("attendance_percentage")
    attendance = float(att_raw) if att_raw is not None else np.nan
    total_classes = float(student_data.get("total_classes") or 0.0)
    if np.isnan(attendance) or total_classes <= 0:
        classes_missed = float(student_data.get("classes_missed", np.nan)) if student_data.get("classes_missed") is not None else np.nan
    else:
        classes_missed = max(0.0, total_classes * (1.0 - attendance / 100.0))

    activities = float(student_data.get("activity_count") or 0.0)
    completed_goals = float(student_data.get("completed_goals") or 0.0)
    active_goals = float(student_data.get("active_goals") or 0.0)
    total_goals = float(student_data.get("total_goals", completed_goals + active_goals) or 0.0)
    points = float(student_data.get("total_points") or 0.0)
    goal_rate = (completed_goals / total_goals) if total_goals > 0 else 0.0
    eng_idx = compute_engagement_index(activities, points, completed_goals)

    prev_raw = student_data.get("prev_session_percentage")
    has_prev = 1.0 if prev_raw is not None else 0.0
    prev_pct = float(prev_raw) if prev_raw is not None else np.nan

    overall_raw = student_data.get("overall_percentage")
    overall = float(overall_raw) if overall_raw is not None else np.nan
    std_raw = student_data.get("performance_std")
    perf_std = float(std_raw) if std_raw is not None else np.nan

    return {
        "semester": float(student_data.get("semester") or 1),
        "department_id": float(student_data.get("department_id") or 1),
        "attendance_percentage": attendance,
        "total_classes": total_classes if total_classes > 0 else np.nan,
        "classes_missed": classes_missed,
        "activity_count": activities,
        "completed_goals": completed_goals,
        "active_goals": active_goals,
        "goal_completion_rate": goal_rate,
        "total_points": points,
        "engagement_index": eng_idx,
        "prev_session_percentage": prev_pct,
        "has_prev_session": has_prev,
        # Used ONLY for unsupervised clustering and target construction during training
        "overall_percentage": overall,
        "performance_std": perf_std,
    }


def rows_to_dataframe(rows: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    dicts = [build_feature_dict(r) for r in rows]
    return pd.DataFrame([{c: d.get(c, np.nan) for c in columns} for d in dicts], columns=columns)
