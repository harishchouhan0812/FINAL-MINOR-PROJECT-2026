from collections import defaultdict
import hashlib
import math

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.cache import cache_delete_prefix, cache_get, cache_set
from app.core.config import get_settings
from app.core.constants import compute_level
from app.core.deps import get_authorized_student_ids, get_current_student, require_roles
from app.database.session import get_db
from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    FacultyIntervention,
    LearningActivity,
    Student,
    StudentGoal,
    StudentProfile,
    User,
)
from ml_service.predict import get_predictor

router = APIRouter(prefix="/api/ranking", tags=["ranking"])


class VisibilityRequest(BaseModel):
    is_public: bool


def _points_formula(activity_count: int, completed_goals: int, active_goals: int) -> int:
    points = (activity_count * 10) + (completed_goals * 100) + (active_goals * 25)
    if activity_count >= 30:
        points += 200
    if activity_count >= 60:
        points += 300
    return points


def calculate_student_points(db: Session, student: Student) -> int:
    """Calculate total points for a student based on activities and achievements."""
    activity_count = db.query(LearningActivity).filter(
        LearningActivity.student_id == student.id
    ).count()
    completed_goals = db.query(StudentGoal).filter(
        StudentGoal.student_id == student.id,
        StudentGoal.status == "completed",
    ).count()
    active_goals = db.query(StudentGoal).filter(
        StudentGoal.student_id == student.id,
        StudentGoal.status == "active",
    ).count()
    return _points_formula(activity_count, completed_goals, active_goals)


def invalidate_ranking_cache() -> None:
    cache_delete_prefix("rankings:")


def _ranking_cache_key(db: Session, allowed_student_ids: set[int] | None) -> str:
    bind_url = str(db.get_bind().url) if db.get_bind() is not None else "default"
    scope = "ALL" if allowed_student_ids is None else ",".join(str(i) for i in sorted(allowed_student_ids))
    digest = hashlib.sha256(f"{bind_url}|{scope}".encode("utf-8")).hexdigest()[:24]
    return f"rankings:{digest}"


def build_faculty_student_rankings(
    db: Session,
    *,
    allowed_student_ids: set[int] | None = None,
    use_cache: bool = True,
) -> list[dict]:
    """Compute academic performance, attendance, points, leak-free ML risk (batched),
    and rank for authorized students without fabricating missing scores.
    """
    if allowed_student_ids is not None and len(allowed_student_ids) == 0:
        return []

    cache_key = _ranking_cache_key(db, allowed_student_ids)
    if use_cache:
        cached = cache_get(cache_key)
        if cached is not None:
            return cached

    stu_q = (
        db.query(Student)
        .options(joinedload(Student.user), joinedload(Student.department), joinedload(Student.profile))
    )
    if allowed_student_ids is not None:
        stu_q = stu_q.filter(Student.id.in_(allowed_student_ids))
    students = stu_q.all()
    if not students:
        return []

    student_ids = [s.id for s in students]

    activity_counts = dict(
        db.query(LearningActivity.student_id, func.count(LearningActivity.id))
        .filter(LearningActivity.student_id.in_(student_ids))
        .group_by(LearningActivity.student_id)
        .all()
    )

    goal_rows = (
        db.query(StudentGoal.student_id, StudentGoal.status, func.count(StudentGoal.id))
        .filter(StudentGoal.student_id.in_(student_ids))
        .group_by(StudentGoal.student_id, StudentGoal.status)
        .all()
    )
    completed_goals_map: dict[int, int] = defaultdict(int)
    active_goals_map: dict[int, int] = defaultdict(int)
    for sid, status, cnt in goal_rows:
        if status == "completed":
            completed_goals_map[sid] = cnt
        elif status == "active":
            active_goals_map[sid] = cnt

    # Load assessment results grouped by student & session for accurate current + previous averages
    assmt_rows = (
        db.query(
            AssessmentResult.student_id,
            AssessmentResult.marks_obtained,
            Assessment.max_marks,
            Assessment.academic_session,
        )
        .join(Assessment, Assessment.id == AssessmentResult.assessment_id)
        .filter(AssessmentResult.student_id.in_(student_ids))
        .all()
    )
    assmt_by_stu_sess: dict[int, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    for sid, obtained, max_m, sess in assmt_rows:
        if max_m and max_m > 0 and obtained is not None and 0 <= obtained <= max_m:
            assmt_by_stu_sess[sid][sess or "default"].append((float(obtained), float(max_m)))

    att_rows = (
        db.query(
            AttendanceSummary.student_id,
            func.sum(AttendanceSummary.attended),
            func.sum(AttendanceSummary.conducted),
        )
        .filter(AttendanceSummary.student_id.in_(student_ids))
        .group_by(AttendanceSummary.student_id)
        .all()
    )
    att_map: dict[int, tuple[int, int]] = {
        sid: (int(att or 0), int(cond or 0)) for sid, att, cond in att_rows
    }

    intervention_rows = (
        db.query(FacultyIntervention)
        .filter(FacultyIntervention.student_id.in_(student_ids))
        .all()
    )
    interventions_by_student: dict[int, list[FacultyIntervention]] = defaultdict(list)
    for iv in intervention_rows:
        interventions_by_student[iv.student_id].append(iv)

    # Prepare feature dicts for ONE vectorized batch ML call
    ml_inputs: list[dict] = []
    meta_rows: list[dict] = []

    for student in students:
        sid = student.id
        activity_count = int(activity_counts.get(sid, 0))
        completed_goals = int(completed_goals_map.get(sid, 0))
        active_goals = int(active_goals_map.get(sid, 0))
        points = _points_formula(activity_count, completed_goals, active_goals)

        sess_map = assmt_by_stu_sess.get(sid, {})
        sessions = sorted(sess_map.keys())
        scores = sess_map[sessions[-1]] if sessions else []

        if scores:
            total_obtained = sum(m for m, _ in scores)
            total_max = sum(mx for _, mx in scores)
            overall_percentage: float | None = (total_obtained / total_max * 100.0) if total_max > 0 else None
            pct_list = [(m / mx * 100.0) for m, mx in scores]
            mean_p = sum(pct_list) / len(pct_list)
            perf_std = math.sqrt(sum((p - mean_p) ** 2 for p in pct_list) / len(pct_list))
            failing_assmts = sum(1 for p in pct_list if p < 50.0)
        else:
            overall_percentage = None
            perf_std = 0.0
            failing_assmts = 0

        prev_percentage: float | None = None
        if len(sessions) >= 2:
            prev_scores = sess_map[sessions[-2]]
            pm = sum(m for m, _ in prev_scores)
            pmx = sum(mx for _, mx in prev_scores)
            prev_percentage = (pm / pmx * 100.0) if pmx > 0 else None

        attended, conducted = att_map.get(sid, (0, 0))
        attendance_pct: float | None = (attended / conducted * 100.0) if conducted > 0 else None

        ml_inputs.append({
            "semester": student.semester or 1,
            "department_id": student.department_id or 1,
            "overall_percentage": overall_percentage,
            "prev_session_percentage": prev_percentage,
            "performance_std": perf_std,
            "assessment_count": len(scores),
            "failing_assessments": failing_assmts,
            "attendance_percentage": attendance_pct,
            "total_classes": conducted if conducted > 0 else None,
            "classes_missed": max(0, conducted - attended) if conducted > 0 else None,
            "activity_count": activity_count,
            "completed_goals": completed_goals,
            "active_goals": active_goals,
            "total_goals": completed_goals + active_goals,
            "total_points": points,
        })

        ivs = interventions_by_student.get(sid, [])
        open_ivs = [iv for iv in ivs if iv.status in {"open", "in_progress"}]
        latest_iv = max(ivs, key=lambda x: x.id) if ivs else None
        meta_rows.append({
            "student_id": sid,
            "student_name": student.user.full_name if student.user else "Unknown",
            "student_code": student.student_code,
            "semester": student.semester,
            "department_id": student.department_id,
            "department_name": student.department.name if student.department else "General",
            "total_points": points,
            "activities_count": activity_count,
            "completed_goals": completed_goals,
            "overall_percentage": round(overall_percentage, 2) if overall_percentage is not None else None,
            "prev_session_percentage": round(prev_percentage, 2) if prev_percentage is not None else None,
            "attendance_percentage": round(attendance_pct, 2) if attendance_pct is not None else None,
            "open_interventions": len(open_ivs),
            "intervention_status": latest_iv.status if latest_iv else "none",
        })

    predictor = get_predictor()
    risk_batch = predictor.predict_batch(ml_inputs)

    rankings = []
    for meta, risk in zip(meta_rows, risk_batch):
        rankings.append({
            **meta,
            "at_risk": bool(risk["at_risk"]),
            "has_sufficient_data": bool(risk.get("has_sufficient_data", meta["overall_percentage"] is not None)),
            "risk_probability": risk["risk_probability"],
            "risk_tier": risk["risk_tier"],
            "risk_method": risk["method"],
            "risk_drivers": risk.get("drivers", []),
            "rank": 0,
        })

    # Place students with real marks first, sorted by overall %, then points; missing-data students last
    rankings.sort(
        key=lambda x: (
            x["overall_percentage"] is not None,
            x["overall_percentage"] if x["overall_percentage"] is not None else -1.0,
            x["total_points"],
        ),
        reverse=True,
    )
    for idx, item in enumerate(rankings, 1):
        item["rank"] = idx
    if use_cache:
        cache_set(cache_key, rankings, ttl_seconds=get_settings().ranking_cache_ttl_seconds)
    return rankings


@router.get("/faculty/students")
def get_faculty_students(
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    """Get authorized students with rankings for faculty/admin."""
    allowed_ids = get_authorized_student_ids(db, user)
    rows = build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)
    if limit is not None:
        return rows[offset : offset + limit]
    return rows[offset:]


@router.get("")
def get_all_rankings(
    limit: int | None = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    """Get rankings for authorized students."""
    allowed_ids = get_authorized_student_ids(db, user)
    rows = build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)
    if limit is not None:
        return rows[offset : offset + limit]
    return rows[offset:]


@router.get("/me")
def get_my_ranking(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    """Get current student's department engagement ranking, points, and real class averages."""
    students_in_dept = db.query(Student).filter(
        Student.department_id == student.department_id
    ).all()
    dept_ids = [s.id for s in students_in_dept]

    act_map = dict(
        db.query(LearningActivity.student_id, func.count(LearningActivity.id))
        .filter(LearningActivity.student_id.in_(dept_ids))
        .group_by(LearningActivity.student_id)
        .all()
    ) if dept_ids else {}

    goal_rows = (
        db.query(StudentGoal.student_id, StudentGoal.status, func.count(StudentGoal.id))
        .filter(StudentGoal.student_id.in_(dept_ids))
        .group_by(StudentGoal.student_id, StudentGoal.status)
        .all()
    ) if dept_ids else []
    comp_map: dict[int, int] = defaultdict(int)
    act_goal_map: dict[int, int] = defaultdict(int)
    for sid, status, cnt in goal_rows:
        if status == "completed":
            comp_map[sid] = cnt
        elif status == "active":
            act_goal_map[sid] = cnt

    rankings = []
    dept_activities = []
    dept_completed_goals = []
    my_activities = 0
    my_completed_goals = 0
    my_points = 0

    for s in students_in_dept:
        act_count = int(act_map.get(s.id, 0))
        goal_count = int(comp_map.get(s.id, 0))
        active_g = int(act_goal_map.get(s.id, 0))
        points = _points_formula(act_count, goal_count, active_g)
        dept_activities.append(act_count)
        dept_completed_goals.append(goal_count)
        if s.id == student.id:
            my_activities = act_count
            my_completed_goals = goal_count
            my_points = points
        rankings.append({"student_id": s.id, "points": points, "is_me": s.id == student.id})

    rankings.sort(key=lambda x: x["points"], reverse=True)
    my_rank = next((idx for idx, r in enumerate(rankings, 1) if r["is_me"]), 1)

    total_students = len(rankings)
    percentile = ((total_students - my_rank + 1) / total_students) * 100 if total_students > 0 else 0.0
    is_public = bool(getattr(student.profile, "rank_visibility", False)) if student.profile else False

    class_avg_activities = round(sum(dept_activities) / total_students, 1) if total_students > 0 else 0.0
    class_avg_goals = round(sum(dept_completed_goals) / total_students, 1) if total_students > 0 else 0.0

    return {
        "rank": my_rank,
        "ranking_basis": "engagement_xp",
        "total_students": total_students,
        "points": my_points,
        "percentile": round(percentile, 1),
        "is_public": is_public,
        "department": student.department.name if student.department else None,
        "level": compute_level(my_points),
        "activities_count": my_activities,
        "completed_goals": my_completed_goals,
        "class_avg_activities": class_avg_activities,
        "class_avg_goals": class_avg_goals,
    }


@router.patch("/visibility")
def toggle_ranking_visibility(
    payload: VisibilityRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    profile = student.profile
    if profile is None:
        profile = StudentProfile(student_id=student.id, rank_visibility=payload.is_public)
        db.add(profile)
    else:
        profile.rank_visibility = payload.is_public
    db.commit()
    return {
        "is_public": payload.is_public,
        "message": f"Ranking visibility set to {'public' if payload.is_public else 'private'}",
    }


@router.get("/leaderboard")
def get_leaderboard(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
    limit: int = 10,
):
    students_in_dept = (
        db.query(Student)
        .options(joinedload(Student.user), joinedload(Student.profile))
        .filter(Student.department_id == student.department_id)
        .all()
    )
    dept_ids = [s.id for s in students_in_dept]
    act_map = dict(
        db.query(LearningActivity.student_id, func.count(LearningActivity.id))
        .filter(LearningActivity.student_id.in_(dept_ids))
        .group_by(LearningActivity.student_id)
        .all()
    ) if dept_ids else {}
    goal_rows = (
        db.query(StudentGoal.student_id, StudentGoal.status, func.count(StudentGoal.id))
        .filter(StudentGoal.student_id.in_(dept_ids))
        .group_by(StudentGoal.student_id, StudentGoal.status)
        .all()
    ) if dept_ids else []
    comp_map: dict[int, int] = defaultdict(int)
    act_goal_map: dict[int, int] = defaultdict(int)
    for sid, status, cnt in goal_rows:
        if status == "completed":
            comp_map[sid] = cnt
        elif status == "active":
            act_goal_map[sid] = cnt

    rankings = []
    for s in students_in_dept:
        points = _points_formula(act_map.get(s.id, 0), comp_map.get(s.id, 0), act_goal_map.get(s.id, 0))
        is_public = bool(getattr(s.profile, "rank_visibility", False)) if s.profile else False
        rankings.append({
            "student_id": s.id,
            "points": points,
            "is_me": s.id == student.id,
            "is_public": is_public,
            "name": s.user.full_name if s.user else "Anonymous",
        })

    rankings.sort(key=lambda x: x["points"], reverse=True)

    leaderboard = []
    for idx, r in enumerate(rankings[:limit], 1):
        display_name = "You" if r["is_me"] else (r["name"] if r["is_public"] else f"Peer #{idx}")
        leaderboard.append({
            "rank": idx,
            "display_name": display_name,
            "points": r["points"],
            "level": compute_level(r["points"]),
            "is_me": r["is_me"],
        })

    return {
        "leaderboard": leaderboard,
        "department": student.department.name if student.department else None,
        "total_students": len(rankings),
    }
