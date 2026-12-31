"""Centralized Student Intelligence Engine.

Single source of truth for academic performance scoring, subject diagnostics,
session-over-session trends, consistency index, attendance correlation,
decline detection, and transparent personalized improvement plans.

Principles:
1. Never fabricate scores, attendance, or predictions when data is missing.
2. Every composite score publishes its exact formula and interpretation.
3. Preserve student privacy and label confidence from evidence volume.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean
from typing import Any

from sqlalchemy.orm import Session

from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    DiagnosticAttempt,
    LearningActivity,
    Student,
    StudentGoal,
    Subject,
    Topic,
    TopicScore,
)
from app.services.academic import (
    load_assessment_records,
    load_attendance_records,
    load_skill_context,
    load_topic_records,
)
from app.services.insights import refresh_student_insights, serialize_insight

METHODOLOGY: dict[str, Any] = {
    "overall_score": {
        "formula": "(SUM(marks_obtained) / SUM(max_marks)) * 100",
        "range": "0-100%",
        "minimum_records": 1,
        "interpretation": "Weighted academic average across all valid recorded assessments.",
    },
    "consistency_index": {
        "formula": "clamp(0, 100, 100 - 2.0 * std_dev(assessment_percentages))",
        "range": "0-100",
        "minimum_records": 3,
        "bands": {
            "85-100": "Very consistent performance across assessments",
            "70-84": "Consistent with minor fluctuations",
            "55-69": "Moderate variance across subjects or assessments",
            "0-54": "Highly variable; targeted stabilization recommended",
        },
    },
    "subject_classification": {
        "strong": "Subject average >= 75% AND >= (overall_mean + 4 pts), OR >= 85%",
        "weak": "Subject average < 60% OR <= (overall_mean - 10 pts) with >= 2 assessments",
        "developing": "Between 60% and 74.9% without a major relative gap",
        "solid": "Above 75% within normal range of student mean",
    },
    "trend_slope": {
        "formula": "Ordinary least-squares slope of chronological score % vs assessment order",
        "minimum_records": 3,
        "interpretation": "Positive = upward trajectory; negative = declining trajectory (pts/assessment).",
    },
    "attendance_correlation": {
        "formula": "Pearson correlation coefficient (r) across subjects with both attendance & marks",
        "minimum_records": 3,
        "note": "Correlation indicates association only, never causation.",
    },
}


def _safe_pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3 or len(ys) != n:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return round(num / (dx * dy), 3)


def _linear_slope(ys: list[float]) -> float | None:
    n = len(ys)
    if n < 3:
        return None
    xs = list(range(n))
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    if denom == 0:
        return None
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return round(num / denom, 2)


def _consistency_band(score: float | None) -> str:
    if score is None:
        return "insufficient_data"
    if score >= 85:
        return "very_consistent"
    if score >= 70:
        return "consistent"
    if score >= 55:
        return "moderate_variance"
    return "highly_variable"


def _performance_grade(score: float | None) -> str:
    if score is None:
        return "N/A"
    if score >= 90:
        return "A+"
    if score >= 80:
        return "A"
    if score >= 70:
        return "B"
    if score >= 60:
        return "C"
    if score >= 50:
        return "D"
    return "F"


def _confidence_label(n: int) -> str:
    if n >= 8:
        return "high"
    if n >= 4:
        return "medium"
    if n >= 1:
        return "low"
    return "insufficient"


def _load_session_records(db: Session, student_id: int) -> list[dict[str, Any]]:
    rows = (
        db.query(AssessmentResult, Assessment, Subject)
        .join(Assessment, Assessment.id == AssessmentResult.assessment_id)
        .join(Subject, Subject.id == Assessment.subject_id)
        .filter(AssessmentResult.student_id == student_id)
        .all()
    )
    out = []
    for res, assmt, subj in rows:
        if not assmt.max_marks or assmt.max_marks <= 0:
            continue
        if res.marks_obtained is None or res.marks_obtained < 0 or res.marks_obtained > assmt.max_marks:
            continue
        pct = round((res.marks_obtained / assmt.max_marks) * 100.0, 1)
        out.append({
            "assessment_id": assmt.id,
            "subject_id": subj.id,
            "subject_code": subj.code,
            "subject_name": subj.name,
            "semester": subj.semester,
            "name": assmt.name,
            "assessment_type": assmt.assessment_type,
            "max_marks": float(assmt.max_marks),
            "marks_obtained": float(res.marks_obtained),
            "percent": pct,
            "scheduled_at": assmt.scheduled_at.isoformat() if assmt.scheduled_at else None,
            "academic_session": assmt.academic_session,
        })
    return out


def build_student_intelligence_profile(
    db: Session,
    student: Student,
    *,
    include_ml: bool = True,
    include_insights: bool = True,
) -> dict[str, Any]:
    """Compute the complete, transparent academic intelligence profile for a student."""
    session_records = _load_session_records(db, student.id)
    attendance_records = load_attendance_records(db, student.id)
    topic_records = load_topic_records(db, student.id)
    skills, required_skills, career_name = load_skill_context(db, student)

    # Current session (most recent session lexicographically, e.g., 2025-26-odd > 2024-25-even)
    sessions_present = sorted({r["academic_session"] for r in session_records if r["academic_session"]})
    current_session = sessions_present[-1] if sessions_present else None
    previous_session = sessions_present[-2] if len(sessions_present) >= 2 else None

    # Use current session for primary subject averages if multiple sessions exist,
    # while keeping full history for semester trends.
    active_records = (
        [r for r in session_records if r["academic_session"] == current_session]
        if current_session
        else session_records
    )

    # A. Overall Academic Performance Score (weighted)
    if active_records:
        total_obtained = sum(r["marks_obtained"] for r in active_records)
        total_max = sum(r["max_marks"] for r in active_records)
        overall_score = round((total_obtained / total_max) * 100.0, 1) if total_max > 0 else None
    else:
        overall_score = None

    all_pcts = [r["percent"] for r in active_records]
    all_history_pcts = [r["percent"] for r in session_records]

    # E. Academic Consistency Analysis
    if len(all_pcts) >= 3:
        mu = mean(all_pcts)
        std_dev = round(math.sqrt(sum((p - mu) ** 2 for p in all_pcts) / len(all_pcts)), 2)
        consistency_index = round(max(0.0, min(100.0, 100.0 - 2.0 * std_dev)), 1)
    elif len(all_pcts) == 2:
        mu = mean(all_pcts)
        std_dev = round(math.sqrt(sum((p - mu) ** 2 for p in all_pcts) / len(all_pcts)), 2)
        consistency_index = None  # Need >= 3 for reliable index
    else:
        std_dev = None
        consistency_index = None

    # Attendance aggregation by subject
    att_by_subject: dict[int, dict[str, Any]] = {}
    total_attended = 0
    total_conducted = 0
    for a in attendance_records:
        if a.conducted and a.conducted > 0 and 0 <= a.attended <= a.conducted:
            total_attended += a.attended
            total_conducted += a.conducted
            entry = att_by_subject.setdefault(
                a.subject_id,
                {"subject_id": a.subject_id, "subject": a.subject_name, "attended": 0, "conducted": 0},
            )
            entry["attended"] += a.attended
            entry["conducted"] += a.conducted

    overall_attendance = (
        round((total_attended / total_conducted) * 100.0, 1) if total_conducted > 0 else None
    )
    attendance_breakdown = [
        {
            "subject_id": v["subject_id"],
            "subject": v["subject"],
            "attended": v["attended"],
            "conducted": v["conducted"],
            "percent": round((v["attended"] / v["conducted"]) * 100.0, 1) if v["conducted"] > 0 else None,
            "below_threshold": (v["attended"] / v["conducted"] * 100.0) < 75.0 if v["conducted"] > 0 else False,
        }
        for v in att_by_subject.values()
    ]
    attendance_by_subj_pct = {item["subject_id"]: item["percent"] for item in attendance_breakdown if item["percent"] is not None}

    # B. Subject-wise Performance Analysis
    subj_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in active_records:
        subj_groups[r["subject_id"]].append(r)

    subject_averages_raw = [
        (sum(r["marks_obtained"] for r in rs) / sum(r["max_marks"] for r in rs)) * 100.0
        for rs in subj_groups.values()
        if sum(r["max_marks"] for r in rs) > 0
    ]
    subj_mean = mean(subject_averages_raw) if subject_averages_raw else None

    subjects_analysis: list[dict[str, Any]] = []
    for sid, rs in subj_groups.items():
        tot_m = sum(r["marks_obtained"] for r in rs)
        tot_mx = sum(r["max_marks"] for r in rs)
        avg = round((tot_m / tot_mx) * 100.0, 1) if tot_mx > 0 else 0.0
        pcts = [r["percent"] for r in rs]
        ordered = sorted(rs, key=lambda x: (x["scheduled_at"] or "", x["assessment_id"]))
        slope = _linear_slope([x["percent"] for x in ordered])
        theory_p = [r["percent"] for r in rs if r["assessment_type"] == "theory"]
        prac_p = [r["percent"] for r in rs if r["assessment_type"] == "practical"]
        assign_p = [r["percent"] for r in rs if r["assessment_type"] == "assignment"]

        if avg >= 85 or (subj_mean is not None and avg >= 75 and avg >= subj_mean + 4):
            classification = "strong"
        elif avg < 60 or (subj_mean is not None and len(rs) >= 2 and avg <= subj_mean - 10):
            classification = "weak"
        elif avg >= 75:
            classification = "solid"
        else:
            classification = "developing"

        gap_vs_mean = round(avg - subj_mean, 1) if subj_mean is not None else 0.0
        s_std = (
            round(math.sqrt(sum((p - mean(pcts)) ** 2 for p in pcts) / len(pcts)), 1)
            if len(pcts) >= 2
            else None
        )
        subjects_analysis.append({
            "subject_id": sid,
            "subject_code": rs[0]["subject_code"],
            "subject": rs[0]["subject_name"],
            "average": avg,
            "grade": _performance_grade(avg),
            "classification": classification,
            "gap_vs_mean": gap_vs_mean,
            "assessment_count": len(rs),
            "min_score": min(pcts),
            "max_score": max(pcts),
            "std_dev": s_std,
            "trend_slope": slope,
            "theory_average": round(mean(theory_p), 1) if theory_p else None,
            "practical_average": round(mean(prac_p), 1) if prac_p else None,
            "assignment_average": round(mean(assign_p), 1) if assign_p else None,
            "attendance_percent": attendance_by_subj_pct.get(sid),
        })

    subjects_analysis.sort(key=lambda s: s["average"])

    # D. Strong and Weak Subject Identification
    strong_subjects = [s for s in reversed(subjects_analysis) if s["classification"] in {"strong", "solid"}][:3]
    weak_subjects = [s for s in subjects_analysis if s["classification"] == "weak"]

    # Weak topics
    topic_by_name: dict[int, dict[str, Any]] = {}
    for t in topic_records:
        bucket = topic_by_name.setdefault(
            t.topic_id,
            {
                "topic_id": t.topic_id,
                "topic": t.topic_name,
                "subject_id": t.subject_id,
                "subject": t.subject_name,
                "scores": [],
                "sources": set(),
            },
        )
        bucket["scores"].append(t.score_percent)
        bucket["sources"].add(t.source)

    topics_summary = sorted(
        [
            {
                "topic_id": v["topic_id"],
                "topic": v["topic"],
                "subject_id": v["subject_id"],
                "subject": v["subject"],
                "average": round(mean(v["scores"]), 1),
                "attempts": len(v["scores"]),
                "sources": sorted(v["sources"]),
            }
            for v in topic_by_name.values()
        ],
        key=lambda x: x["average"],
    )
    weak_topics = [t for t in topics_summary if t["average"] < 60.0][:6]

    # C. Semester / Session-wise Performance Trends
    session_trends: list[dict[str, Any]] = []
    for sess in sessions_present:
        rs = [r for r in session_records if r["academic_session"] == sess]
        tot_m = sum(r["marks_obtained"] for r in rs)
        tot_mx = sum(r["max_marks"] for r in rs)
        avg = round((tot_m / tot_mx) * 100.0, 1) if tot_mx > 0 else None
        session_trends.append({
            "session": sess,
            "average": avg,
            "grade": _performance_grade(avg),
            "assessment_count": len(rs),
            "subject_count": len({r["subject_id"] for r in rs}),
        })

    semester_comparison: dict[str, Any]
    if len(session_trends) >= 2:
        prev = session_trends[-2]
        curr = session_trends[-1]
        delta = round((curr["average"] or 0) - (prev["average"] or 0), 1)
        direction = "improving" if delta >= 3.0 else ("declining" if delta <= -3.0 else "stable")
        semester_comparison = {
            "available": True,
            "previous_session": prev["session"],
            "previous_average": prev["average"],
            "current_session": curr["session"],
            "current_average": curr["average"],
            "delta_points": delta,
            "direction": direction,
        }
    else:
        semester_comparison = {
            "available": False,
            "reason": "At least two academic sessions with recorded marks are required for semester comparison.",
        }

    # F. Assessment-Type Performance Analysis
    type_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in active_records:
        type_buckets[r["assessment_type"] or "other"].append(r)

    assessment_breakdown = [
        {
            "type": atype,
            "average": round(
                (sum(x["marks_obtained"] for x in xs) / sum(x["max_marks"] for x in xs)) * 100.0,
                1,
            )
            if sum(x["max_marks"] for x in xs) > 0
            else None,
            "count": len(xs),
        }
        for atype, xs in sorted(type_buckets.items())
    ]

    # G. Attendance & Performance Correlation (subject-level paired Pearson r)
    paired_att: list[float] = []
    paired_score: list[float] = []
    for s in subjects_analysis:
        if s["attendance_percent"] is not None:
            paired_att.append(s["attendance_percent"])
            paired_score.append(s["average"])

    corr_r = _safe_pearson(paired_att, paired_score)
    if corr_r is None:
        corr_interpretation = "Insufficient paired subject records (need at least 3 subjects with both marks and attendance)."
    elif corr_r >= 0.5:
        corr_interpretation = f"Moderate-to-strong positive association (r={corr_r}): higher-attended subjects tend to have higher scores."
    elif corr_r >= 0.2:
        corr_interpretation = f"Weak positive association (r={corr_r}): attendance shows slight alignment with subject scores."
    elif corr_r <= -0.2:
        corr_interpretation = f"Inverse association observed (r={corr_r}): check workload or assessment difficulty in high-attendance subjects."
    else:
        corr_interpretation = f"Minimal linear association across subjects (r={corr_r})."

    attendance_analysis = {
        "overall_percent": overall_attendance,
        "total_attended": total_attended,
        "total_conducted": total_conducted,
        "status": (
            "insufficient_data"
            if overall_attendance is None
            else ("critical" if overall_attendance < 65 else ("warning" if overall_attendance < 75 else "healthy"))
        ),
        "subjects": attendance_breakdown,
        "below_75_subjects": [a["subject"] for a in attendance_breakdown if a["below_threshold"]],
        "correlation": {
            "pearson_r": corr_r,
            "paired_subjects": len(paired_att),
            "interpretation": corr_interpretation,
            "disclaimer": "Correlation measures association only and does not prove causation.",
        },
    }

    # I. Performance Decline Detection & Chronological Trend
    chronological = sorted(active_records, key=lambda x: (x["scheduled_at"] or "", x["assessment_id"]))
    overall_slope = _linear_slope([r["percent"] for r in chronological])
    declining_subjects = [
        {
            "subject": s["subject"],
            "trend_slope": s["trend_slope"],
            "average": s["average"],
        }
        for s in subjects_analysis
        if s["trend_slope"] is not None and s["trend_slope"] <= -3.0
    ]

    # Activity & Goal Progress
    activity_count = db.query(LearningActivity).filter(LearningActivity.student_id == student.id).count()
    week_ago = date.today() - timedelta(days=6)
    weekly_activities = (
        db.query(LearningActivity)
        .filter(LearningActivity.student_id == student.id, LearningActivity.occurred_on >= week_ago)
        .count()
    )
    goals = db.query(StudentGoal).filter(StudentGoal.student_id == student.id).all()
    active_goals = [g for g in goals if g.status == "active"]
    completed_goals = [g for g in goals if g.status == "completed"]
    diagnostics_completed = (
        db.query(DiagnosticAttempt)
        .filter(DiagnosticAttempt.student_id == student.id, DiagnosticAttempt.submitted_at.is_not(None))
        .count()
    )

    # Insights from existing principled GreyAreaEngine
    insights_out = []
    if include_insights:
        insights_rows = refresh_student_insights(db, student)
        insights_out = [serialize_insight(i) for i in insights_rows]

    # ML Early-Warning Risk & Clustering (optional, never fabricates when insufficient data)
    ml_summary: dict[str, Any] = {"status": "not_requested"}
    if include_ml:
        if overall_score is None:
            ml_summary = {
                "status": "insufficient_data",
                "at_risk": None,
                "risk_tier": "insufficient_data",
                "risk_probability": None,
                "cluster": None,
                "predicted_score": None,
                "note": "No valid assessment records exist yet. Predictions are withheld until baseline data is recorded.",
            }
        else:
            from ml_service.predict import get_predictor

            predictor = get_predictor()
            failing_cnt = sum(1 for p in all_pcts if p < 50.0)
            goal_rate = (len(completed_goals) / len(goals)) if goals else 0.0
            payload = {
                "student_id": student.id,
                "semester": student.semester or 1,
                "department_id": student.department_id or 1,
                "overall_percentage": overall_score,
                "performance_std": std_dev if std_dev is not None else 0.0,
                "performance_min": min(all_pcts) if all_pcts else 0.0,
                "performance_max": max(all_pcts) if all_pcts else 0.0,
                "assessment_count": len(all_pcts),
                "failing_assessments": failing_cnt,
                "performance_trend": overall_slope if overall_slope is not None else 0.0,
                "attendance_percentage": overall_attendance,
                "total_classes": total_conducted,
                "classes_missed": max(0, total_conducted - total_attended),
                "activity_count": activity_count,
                "completed_goals": len(completed_goals),
                "active_goals": len(active_goals),
                "total_goals": len(goals),
                "goal_completion_rate": goal_rate,
                "total_points": (activity_count * 10) + (len(completed_goals) * 100) + (len(active_goals) * 25),
            }
            ml_summary = predictor.predict_comprehensive(payload)

    # Data completeness transparency
    completeness_checks = {
        "has_assessments": bool(active_records),
        "has_multiple_assessments": len(active_records) >= 3,
        "has_attendance": overall_attendance is not None,
        "has_topic_scores": bool(topics_summary),
        "has_previous_session": previous_session is not None,
        "has_career_goal": bool(career_name),
    }
    completeness_pct = round(sum(completeness_checks.values()) / len(completeness_checks) * 100)

    # Personalized recommendations
    recommendations = build_recommendations_from_profile(
        overall_score=overall_score,
        weak_subjects=weak_subjects,
        weak_topics=weak_topics,
        attendance_analysis=attendance_analysis,
        declining_subjects=declining_subjects,
        consistency_index=consistency_index,
        semester_comparison=semester_comparison,
        career_name=career_name,
    )

    return {
        "student": {
            "id": student.id,
            "student_code": student.student_code,
            "name": student.user.full_name if student.user else "Unknown",
            "email": student.user.email if student.user else None,
            "department": student.department.name if student.department else None,
            "department_id": student.department_id,
            "semester": student.semester,
            "career_path": career_name,
            "skills_count": len(skills),
        },
        "summary": {
            "status": "ok" if overall_score is not None else "insufficient_data",
            "overall_score": overall_score,
            "grade": _performance_grade(overall_score),
            "consistency_index": consistency_index,
            "consistency_band": _consistency_band(consistency_index),
            "score_std_dev": std_dev,
            "trend_slope": overall_slope,
            "attendance_percent": overall_attendance,
            "assessment_count": len(active_records),
            "total_history_assessments": len(session_records),
            "current_session": current_session,
            "confidence": _confidence_label(len(active_records)),
            "data_completeness_percent": completeness_pct,
        },
        "subjects": subjects_analysis,
        "strong_subjects": strong_subjects,
        "weak_subjects": weak_subjects,
        "topics": topics_summary,
        "weak_topics": weak_topics,
        "semester_trends": session_trends,
        "semester_comparison": semester_comparison,
        "assessment_breakdown": assessment_breakdown,
        "attendance": attendance_analysis,
        "decline_alerts": declining_subjects,
        "chronological_trend": [
            {
                "assessment": r["name"],
                "subject": r["subject_name"],
                "percent": r["percent"],
                "type": r["assessment_type"],
                "date": r["scheduled_at"],
                "session": r["academic_session"],
            }
            for r in chronological
        ],
        "engagement": {
            "total_activities": activity_count,
            "weekly_activities": weekly_activities,
            "active_goals": len(active_goals),
            "completed_goals": len(completed_goals),
            "diagnostics_completed": diagnostics_completed,
        },
        "insights": insights_out,
        "recommendations": recommendations,
        "ml_analytics": ml_summary,
        "data_completeness": completeness_checks,
        "methodology": METHODOLOGY,
        "disclaimer": (
            "Scores are derived strictly from recorded institutional and diagnostic data. "
            "Predictions are probabilistic decision-support indicators, not guaranteed outcomes."
        ),
    }


def build_recommendations_from_profile(
    *,
    overall_score: float | None,
    weak_subjects: list[dict[str, Any]],
    weak_topics: list[dict[str, Any]],
    attendance_analysis: dict[str, Any],
    declining_subjects: list[dict[str, Any]],
    consistency_index: float | None,
    semester_comparison: dict[str, Any],
    career_name: str | None,
) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []

    if overall_score is None:
        recs.append({
            "priority": "high",
            "category": "baseline",
            "title": "Establish your academic baseline",
            "reason": "No valid assessment results are currently recorded for your profile.",
            "action": "Complete 1 diagnostic quiz in a core subject to generate topic-level insights.",
            "target_metric": "Complete 1 diagnostic quiz",
            "estimated_effort": "20 mins",
        })
        return recs

    for subj in weak_subjects[:2]:
        target = min(95.0, round(subj["average"] + 10.0, 0))
        matching_topics = [t["topic"] for t in weak_topics if t["subject_id"] == subj["subject_id"]][:2]
        topic_hint = f" Focus first on: {', '.join(matching_topics)}." if matching_topics else ""
        recs.append({
            "priority": "high" if subj["average"] < 55 else "medium",
            "category": "subject_improvement",
            "subject_id": subj["subject_id"],
            "subject": subj["subject"],
            "title": f"Raise {subj['subject']} from {subj['average']}% to {target:.0f}%",
            "reason": f"{subj['subject']} is {abs(subj['gap_vs_mean']):.1f} pts {'below' if subj['gap_vs_mean'] < 0 else 'around'} your subject mean ({subj['average']}%).",
            "action": f"Schedule 3×45 min active-recall sessions this week and retake a topic diagnostic.{topic_hint}",
            "target_metric": f"+10% in {subj['subject']} (target {target:.0f}%)",
            "baseline_value": subj["average"],
            "target_value": target,
            "estimated_effort": "2.5 hrs/week",
        })

    for dec in declining_subjects[:1]:
        if any(r.get("subject") == dec["subject"] for r in recs):
            continue
        recs.append({
            "priority": "high",
            "category": "decline_recovery",
            "subject": dec["subject"],
            "title": f"Reverse downward trend in {dec['subject']}",
            "reason": f"Scores show a declining slope of {dec['trend_slope']} pts per assessment.",
            "action": "Compare your most recent paper against your highest-scoring attempt to isolate recurring error patterns.",
            "target_metric": "Stabilize next assessment >= current avg",
            "estimated_effort": "1.5 hrs/week",
        })

    below_75 = attendance_analysis.get("below_75_subjects") or []
    if below_75 or (attendance_analysis.get("overall_percent") is not None and attendance_analysis["overall_percent"] < 75):
        subj_list = ", ".join(below_75[:3]) if below_75 else "enrolled subjects"
        recs.append({
            "priority": "critical" if (attendance_analysis.get("overall_percent") or 100) < 65 else "high",
            "category": "attendance",
            "title": "Recover attendance above 75% threshold",
            "reason": f"Recorded attendance is {attendance_analysis.get('overall_percent')}% with low attendance in {subj_list}.",
            "action": f"Attend the next 8 consecutive lectures/labs in {subj_list} and review missed lecture notes.",
            "target_metric": "Attendance >= 75%",
            "baseline_value": attendance_analysis.get("overall_percent"),
            "target_value": 75.0,
            "estimated_effort": "Scheduled classes",
        })

    if weak_topics:
        top_topic = weak_topics[0]
        recs.append({
            "priority": "medium",
            "category": "topic_mastery",
            "subject_id": top_topic["subject_id"],
            "subject": top_topic["subject"],
            "title": f"Master weak topic: {top_topic['topic']}",
            "reason": f"{top_topic['topic']} ({top_topic['subject']}) currently averages {top_topic['average']}%.",
            "action": f"Run a targeted diagnostic quiz on {top_topic['topic']} and complete 5 practice problems without notes.",
            "target_metric": f"{top_topic['topic']} diagnostic >= 75%",
            "baseline_value": top_topic["average"],
            "target_value": 75.0,
            "estimated_effort": "1 hr",
        })

    if consistency_index is not None and consistency_index < 65:
        recs.append({
            "priority": "medium",
            "category": "consistency",
            "title": "Improve cross-assessment consistency",
            "reason": f"Your Consistency Index is {consistency_index}/100, indicating wide swings across assessments.",
            "action": "Adopt a fixed weekly spaced-repetition cadence rather than last-minute exam cramming.",
            "target_metric": "Consistency Index >= 75",
            "estimated_effort": "30 mins/day",
        })

    if semester_comparison.get("available") and semester_comparison["delta_points"] >= 3.0:
        recs.append({
            "priority": "low",
            "category": "momentum",
            "title": "Maintain positive semester momentum",
            "reason": f"You improved by +{semester_comparison['delta_points']} pts compared to {semester_comparison['previous_session']}.",
            "action": "Keep your current study cadence and stretch your strongest subject toward an A+ benchmark (90%+).",
            "target_metric": f"Hold or exceed {semester_comparison['current_average']}%",
            "estimated_effort": "Ongoing",
        })

    if career_name:
        recs.append({
            "priority": "low",
            "category": "career_alignment",
            "title": f"Align weekly projects with {career_name}",
            "reason": f"Your profile targets {career_name}; practical application reinforces theory scores.",
            "action": f"Complete one mini-lab or coding artifact this week tied to {career_name} competencies.",
            "target_metric": "1 career-aligned artifact",
            "estimated_effort": "2 hrs/week",
        })

    return recs


def build_improvement_plan(db: Session, student: Student) -> dict[str, Any]:
    """Generate a structured, actionable 7-day personalized improvement plan from real records."""
    profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=True)
    weak_subjects = profile["weak_subjects"]
    weak_topics = profile["weak_topics"]
    below_75 = profile["attendance"]["below_75_subjects"]
    overall = profile["summary"]["overall_score"]

    primary_subject = (
        weak_subjects[0]["subject"]
        if weak_subjects
        else (profile["subjects"][0]["subject"] if profile["subjects"] else "Core Subject")
    )
    primary_subject_id = (
        weak_subjects[0]["subject_id"]
        if weak_subjects
        else (profile["subjects"][0]["subject_id"] if profile["subjects"] else None)
    )
    primary_avg = (
        weak_subjects[0]["average"]
        if weak_subjects
        else (profile["subjects"][0]["average"] if profile["subjects"] else None)
    )
    secondary_subject = (
        weak_subjects[1]["subject"]
        if len(weak_subjects) >= 2
        else (profile["subjects"][1]["subject"] if len(profile["subjects"]) >= 2 else primary_subject)
    )
    focus_topic = weak_topics[0]["topic"] if weak_topics else "core fundamentals"
    secondary_topic = weak_topics[1]["topic"] if len(weak_topics) >= 2 else "applied problem solving"

    target_score = min(95.0, round((primary_avg or 60.0) + 10.0, 0)) if primary_avg is not None else None

    if overall is None:
        days = [
            {"day": 1, "focus": "Baseline Setup", "task": "Complete a diagnostic quiz in your primary enrolled subject", "duration": "25 min", "measurable_outcome": "1 baseline score recorded"},
            {"day": 2, "focus": "Review Gaps", "task": "Review missed diagnostic questions and summarize key formulas", "duration": "30 min", "measurable_outcome": "1 summary sheet"},
            {"day": 3, "focus": "Guided Practice", "task": "Solve 5 foundational problems covering weak areas", "duration": "45 min", "measurable_outcome": "5 solved problems"},
            {"day": 4, "focus": "Attendance & Notes", "task": "Log attendance notes and summarize latest lecture", "duration": "30 min", "measurable_outcome": "Lecture log complete"},
            {"day": 5, "focus": "Skill Alignment", "task": "Update your career path and self-assessed skills in Profile", "duration": "15 min", "measurable_outcome": "Profile 100% complete"},
            {"day": 6, "focus": "Check-in Quiz", "task": "Retake diagnostic to measure early recall improvement", "duration": "25 min", "measurable_outcome": "2nd attempt logged"},
            {"day": 7, "focus": "Weekly Reflection", "task": "Review Growth heatmap and plan next week's goal", "duration": "20 min", "measurable_outcome": "Next goal queued"},
        ]
    else:
        days = [
            {
                "day": 1,
                "focus": f"{primary_subject} Audit",
                "task": f"Review lowest-scoring assessment in {primary_subject} ({primary_avg}%) and list missed concepts in {focus_topic}",
                "duration": "45 min",
                "measurable_outcome": "Error log with top 3 gaps",
            },
            {
                "day": 2,
                "focus": f"Deep Dive: {focus_topic}",
                "task": f"Study {focus_topic} with active recall flashcards and solve 4 core problems without notes",
                "duration": "60 min",
                "measurable_outcome": "4 solved problems verified",
            },
            {
                "day": 3,
                "focus": f"{secondary_subject} & Theory-Lab Bridge",
                "task": f"Practice {secondary_topic} and convert 1 theoretical concept into a hands-on exercise",
                "duration": "50 min",
                "measurable_outcome": "1 applied drill completed",
            },
            {
                "day": 4,
                "focus": "Attendance & Office Hours" if below_75 else "Mid-Week Recall Sprint",
                "task": (
                    f"Attend all scheduled classes in {', '.join(below_75[:2])} and ask 1 clarifying question on {focus_topic}"
                    if below_75
                    else f"Complete a 40-minute timed problem set on {primary_subject}"
                ),
                "duration": "45 min",
                "measurable_outcome": "Zero missed classes / timed set done",
            },
            {
                "day": 5,
                "focus": "Timed Simulation",
                "task": f"Solve 1 past paper or mixed practice set in {primary_subject} under exam timing",
                "duration": "60 min",
                "measurable_outcome": "Target >= 70% practice score",
            },
            {
                "day": 6,
                "focus": "Diagnostic Verification",
                "task": f"Run a Diagnostic Quiz in {primary_subject} to verify score lift on {focus_topic}",
                "duration": "30 min",
                "measurable_outcome": f"Verified lift toward {target_score:.0f}%" if target_score else "Updated topic score",
            },
            {
                "day": 7,
                "focus": "Consolidation & Next Cycle",
                "task": "Review weak points remaining, log study session in Growth, and update your Planner goal status",
                "duration": "30 min",
                "measurable_outcome": "Weekly cycle completed",
            },
        ]

    # Check progress on existing academic goals tied to subjects
    goals = db.query(StudentGoal).filter(StudentGoal.student_id == student.id).order_by(StudentGoal.id.desc()).all()
    subj_avg_map = {s["subject_id"]: s["average"] for s in profile["subjects"]}
    goal_tracking = []
    for g in goals:
        tasks_total = len(g.tasks)
        tasks_done = sum(1 for t in g.tasks if t.is_complete)
        task_progress = round((tasks_done / tasks_total) * 100, 1) if tasks_total else (100.0 if g.status == "completed" else 0.0)
        current_metric = None
        metric_delta = None
        if g.subject_id and g.subject_id in subj_avg_map:
            current_metric = subj_avg_map[g.subject_id]
            if g.baseline_value is not None:
                metric_delta = round(current_metric - g.baseline_value, 1)
        elif g.metric_type == "attendance":
            current_metric = profile["summary"]["attendance_percent"]
            if current_metric is not None and g.baseline_value is not None:
                metric_delta = round(current_metric - g.baseline_value, 1)

        goal_tracking.append({
            "id": g.id,
            "title": g.title,
            "status": g.status,
            "subject_id": g.subject_id,
            "metric_type": g.metric_type,
            "baseline_value": g.baseline_value,
            "current_value": current_metric,
            "target_value": g.target_value,
            "target_unit": g.target_unit,
            "metric_delta": metric_delta,
            "task_progress": task_progress,
            "tasks_done": tasks_done,
            "tasks_total": tasks_total,
            "deadline": g.deadline.isoformat() if g.deadline else None,
        })

    return {
        "title": f"7-Day Personalized Improvement Plan — {primary_subject}",
        "focus_subject": primary_subject,
        "focus_subject_id": primary_subject_id,
        "baseline_score": primary_avg,
        "target_score": target_score,
        "focus_topics": [focus_topic, secondary_topic],
        "weekly_plan": days,
        "recommendations": profile["recommendations"],
        "goal_tracking": goal_tracking,
        "generated_for_session": profile["summary"]["current_session"],
        "adaptive_note": (
            "Recommendations automatically recalculate whenever new assessments, diagnostics, "
            "or attendance summaries are recorded."
        ),
    }
