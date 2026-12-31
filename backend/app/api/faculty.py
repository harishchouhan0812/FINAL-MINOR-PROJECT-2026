from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.ranking import build_faculty_student_rankings, invalidate_ranking_cache
from app.core.deps import (
    ensure_staff_can_access_student,
    get_authorized_student_ids,
    require_roles,
)
from app.database.session import get_db
from app.models import (
    Assessment,
    AssessmentResult,
    DiagnosticAttempt,
    FacultyIntervention,
    Student,
    Subject,
    User,
)
from app.services.academic import load_assessment_records, load_attendance_records, load_topic_records
from app.services.audit import write_audit
from ml_service.predict import get_predictor

router = APIRouter(prefix="/api/faculty", tags=["faculty"])

INTERVENTION_PLAYBOOKS = [
    {
        "type": "1on1_advising",
        "title": "1:1 Academic Advising Sprint",
        "priority": "high",
        "description": "Schedule a focused 20-minute review of weak subjects and build a 2-week recovery plan.",
        "default_action_plan": "1. Audit missed midterm/quiz concepts\n2. Lock 2 weekly office-hour check-ins\n3. Assign 1 diagnostic refresher",
    },
    {
        "type": "attendance_recovery",
        "title": "Attendance Recovery Protocol",
        "priority": "critical",
        "description": "Address absenteeism before institutional 75% eligibility thresholds are breached.",
        "default_action_plan": "1. Send structured attendance alert & schedule check-in\n2. Identify schedule or lab conflicts\n3. Monitor 14-day attendance compliance",
    },
    {
        "type": "diagnostic_refresher",
        "title": "Targeted Topic Diagnostic Refresher",
        "priority": "moderate",
        "description": "Bridge theory vs. practical gaps through topic-level diagnostics and lab drills.",
        "default_action_plan": "1. Complete diagnostic quiz on lowest-scoring topic\n2. Pair theory notes with 3 practical exercises\n3. Re-evaluate after 7 days",
    },
    {
        "type": "peer_squad_match",
        "title": "Complementary Peer Study Squad",
        "priority": "moderate",
        "description": "Match student into a peer mentoring pod with complementary subject strengths.",
        "default_action_plan": "1. Pair with peer mentor in same department\n2. Run 2x45min collaborative problem sessions\n3. Log progress in Growth timeline",
    },
]


class InterventionCreate(BaseModel):
    student_id: int
    playbook_type: str = "1on1_advising"
    title: str = Field(min_length=3, max_length=200)
    priority: str = "high"
    notes: str | None = None
    action_plan: str | None = None


class InterventionUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None
    action_plan: str | None = None


def compute_scoped_overview(db: Session, students: list[dict]) -> dict:
    total = len(students)
    predictor = get_predictor()

    if total == 0:
        return {
            "kpis": {
                "total_students": 0,
                "assessed_students": 0,
                "insufficient_data_count": 0,
                "avg_performance": 0.0,
                "avg_attendance": 0.0,
                "pass_rate": 0,
                "top_performers": 0,
                "at_risk_count": 0,
                "critical_count": 0,
                "high_count": 0,
                "moderate_count": 0,
                "low_count": 0,
            },
            "risk_distribution": [],
            "performance_distribution": [],
            "attendance_distribution": [],
            "subject_averages": [],
            "department_breakdown": [],
            "semester_breakdown": [],
            "ml_engine": {
                "method": "ml" if predictor.model else "rule-based",
                "model_name": predictor.metadata.get("model_name", "Heuristic Risk Engine"),
                "f1_score": round(predictor.metadata.get("f1_score", 0.0), 3),
                "features_count": len(predictor.feature_names or []),
            },
            "intervention_efficacy": {
                "total_interventions": 0,
                "active_count": 0,
                "resolved_count": 0,
                "avg_recovery_delta": 0.0,
                "improved_count": 0,
            },
        }

    assessed = [s for s in students if s["overall_percentage"] is not None]
    with_att = [s for s in students if s["attendance_percentage"] is not None]
    insufficient_cnt = total - len(assessed)

    avg_perf = round(sum(s["overall_percentage"] for s in assessed) / len(assessed), 1) if assessed else 0.0
    avg_att = round(sum(s["attendance_percentage"] for s in with_att) / len(with_att), 1) if with_att else 0.0
    top_performers = sum(1 for s in assessed if s["overall_percentage"] >= 85)
    at_risk_count = sum(1 for s in assessed if s["at_risk"])
    pass_rate = round(((len(assessed) - at_risk_count) / len(assessed)) * 100) if assessed else 0

    tier_counts = defaultdict(int)
    for s in students:
        tier_counts[s["risk_tier"]] += 1

    # Performance distribution histogram
    perf_bins = {"0-44%": 0, "45-59%": 0, "60-74%": 0, "75-84%": 0, "85-100%": 0}
    for s in assessed:
        p = s["overall_percentage"]
        if p < 45:
            perf_bins["0-44%"] += 1
        elif p < 60:
            perf_bins["45-59%"] += 1
        elif p < 75:
            perf_bins["60-74%"] += 1
        elif p < 85:
            perf_bins["75-84%"] += 1
        else:
            perf_bins["85-100%"] += 1

    # Attendance distribution histogram
    att_bins = {"<65%": 0, "65-74%": 0, "75-84%": 0, "85-100%": 0}
    for s in with_att:
        a = s["attendance_percentage"]
        if a < 65:
            att_bins["<65%"] += 1
        elif a < 75:
            att_bins["65-74%"] += 1
        elif a < 85:
            att_bins["75-84%"] += 1
        else:
            att_bins["85-100%"] += 1

    # Subject-wise averages across authorized students
    stu_ids = [s["student_id"] for s in students]
    subj_rows = (
        db.query(Subject.name, Subject.code, AssessmentResult.marks_obtained, Assessment.max_marks)
        .join(Assessment, Assessment.subject_id == Subject.id)
        .join(AssessmentResult, AssessmentResult.assessment_id == Assessment.id)
        .filter(AssessmentResult.student_id.in_(stu_ids))
        .all()
    )
    subj_totals: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for sname, scode, obt, mx in subj_rows:
        if mx and mx > 0 and obt is not None and 0 <= obt <= mx:
            key = f"{scode} · {sname}" if scode else sname
            subj_totals[key][0] += float(obt)
            subj_totals[key][1] += float(mx)
            subj_totals[key][2] += 1.0
    subject_averages = sorted(
        [
            {"subject": k.split(" · ")[-1][:22], "code": k.split(" · ")[0], "average": round(v[0] / v[1] * 100.0, 1), "count": int(v[2])}
            for k, v in subj_totals.items()
            if v[1] > 0
        ],
        key=lambda x: x["average"],
    )

    dept_groups: dict[str, list[dict]] = defaultdict(list)
    sem_groups: dict[int, list[dict]] = defaultdict(list)
    for s in students:
        dept_groups[s["department_name"]].append(s)
        sem_groups[s["semester"] or 1].append(s)

    department_breakdown = []
    for dept_name, group in sorted(dept_groups.items()):
        g_ass = [x for x in group if x["overall_percentage"] is not None]
        g_att = [x for x in group if x["attendance_percentage"] is not None]
        department_breakdown.append({
            "department": dept_name,
            "students": len(group),
            "avg_performance": round(sum(x["overall_percentage"] for x in g_ass) / len(g_ass), 1) if g_ass else 0.0,
            "avg_attendance": round(sum(x["attendance_percentage"] for x in g_att) / len(g_att), 1) if g_att else 0.0,
            "at_risk_count": sum(1 for x in g_ass if x["at_risk"]),
        })

    semester_breakdown = []
    for sem, group in sorted(sem_groups.items()):
        g_ass = [x for x in group if x["overall_percentage"] is not None]
        g_att = [x for x in group if x["attendance_percentage"] is not None]
        semester_breakdown.append({
            "semester": f"Sem {sem}",
            "students": len(group),
            "avg_performance": round(sum(x["overall_percentage"] for x in g_ass) / len(g_ass), 1) if g_ass else 0.0,
            "avg_attendance": round(sum(x["attendance_percentage"] for x in g_att) / len(g_att), 1) if g_att else 0.0,
            "at_risk_count": sum(1 for x in g_ass if x["at_risk"]),
        })

    # Intervention efficacy scoped to authorized students
    student_perf_map = {s["student_id"]: s["overall_percentage"] for s in students if s["overall_percentage"] is not None}
    ivs = db.query(FacultyIntervention).filter(FacultyIntervention.student_id.in_(stu_ids)).all()
    deltas = []
    improved = 0
    for iv in ivs:
        current_pct = student_perf_map.get(iv.student_id, iv.baseline_percentage)
        delta = current_pct - iv.baseline_percentage
        deltas.append(delta)
        if delta > 0 or iv.status == "resolved":
            improved += 1

    return {
        "kpis": {
            "total_students": total,
            "assessed_students": len(assessed),
            "insufficient_data_count": insufficient_cnt,
            "avg_performance": avg_perf,
            "avg_attendance": avg_att,
            "pass_rate": pass_rate,
            "top_performers": top_performers,
            "at_risk_count": at_risk_count,
            "critical_count": tier_counts["critical"],
            "high_count": tier_counts["high"],
            "moderate_count": tier_counts["moderate"],
            "low_count": tier_counts["low"],
        },
        "risk_distribution": [
            {"tier": "Critical", "count": tier_counts["critical"], "color": "#ef4444"},
            {"tier": "High Risk", "count": tier_counts["high"], "color": "#f97316"},
            {"tier": "Moderate", "count": tier_counts["moderate"], "color": "#f59e0b"},
            {"tier": "Healthy", "count": tier_counts["low"], "color": "#10b981"},
            {"tier": "No Data", "count": tier_counts["insufficient_data"], "color": "#64748b"},
        ],
        "performance_distribution": [{"range": k, "count": v} for k, v in perf_bins.items()],
        "attendance_distribution": [{"range": k, "count": v} for k, v in att_bins.items()],
        "subject_averages": subject_averages,
        "department_breakdown": department_breakdown,
        "semester_breakdown": semester_breakdown,
        "ml_engine": {
            "method": "ml" if predictor.model else "rule-based",
            "model_name": predictor.metadata.get("model_name", "Heuristic Risk Engine"),
            "f1_score": round(predictor.metadata.get("f1_score", 0.0), 3),
            "roc_auc": round(predictor.metadata.get("roc_auc", 0.0), 3),
            "features_count": len(predictor.feature_names or []),
        },
        "intervention_efficacy": {
            "total_interventions": len(ivs),
            "active_count": sum(1 for iv in ivs if iv.status in {"open", "in_progress"}),
            "resolved_count": sum(1 for iv in ivs if iv.status == "resolved"),
            "avg_recovery_delta": round(sum(deltas) / len(deltas), 1) if deltas else 0.0,
            "improved_count": improved,
        },
    }


@router.get("/student-rankings")
def get_student_rankings(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    allowed_ids = get_authorized_student_ids(db, user)
    return build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)


@router.get("/playbooks")
def get_playbooks(
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    return INTERVENTION_PLAYBOOKS


@router.get("/overview")
def faculty_overview(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    allowed_ids = get_authorized_student_ids(db, user)
    students = build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)
    return compute_scoped_overview(db, students)


@router.get("/students/{student_id}/telemetry")
def student_telemetry(
    student_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    """Privacy-safe Student 360 view scoped strictly to authorized faculty."""
    student = db.query(Student).filter(Student.id == student_id).one_or_none()
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")
    ensure_staff_can_access_student(db, user, student)

    # Single-student ranking lookup instead of scanning all 500 students
    summary_list = build_faculty_student_rankings(db, allowed_student_ids={student_id})
    summary = summary_list[0] if summary_list else None

    assessments = load_assessment_records(db, student.id)
    topics = load_topic_records(db, student.id)
    attendance = load_attendance_records(db, student.id)

    subj_buckets: dict[str, dict] = {}
    for r in assessments:
        if r.percent is None:
            continue
        b = subj_buckets.setdefault(r.subject_name, {"subject": r.subject_name, "scores": [], "theory": [], "practical": []})
        b["scores"].append(r.percent)
        if r.assessment_type == "theory":
            b["theory"].append(r.percent)
        elif r.assessment_type == "practical":
            b["practical"].append(r.percent)

    subject_breakdown = [
        {
            "subject": name,
            "average": round(sum(b["scores"]) / len(b["scores"]), 1),
            "theory": round(sum(b["theory"]) / len(b["theory"]), 1) if b["theory"] else None,
            "practical": round(sum(b["practical"]) / len(b["practical"]), 1) if b["practical"] else None,
        }
        for name, b in subj_buckets.items()
    ]

    topic_breakdown = sorted(
        [{"topic": t.topic_name, "subject": t.subject_name, "score_percent": t.score_percent} for t in topics],
        key=lambda x: x["score_percent"],
    )[:8]

    attendance_breakdown = [
        {"subject": a.subject_name, "percent": a.percent, "attended": a.attended, "conducted": a.conducted}
        for a in attendance
    ]

    attempts = (
        db.query(DiagnosticAttempt)
        .filter(DiagnosticAttempt.student_id == student.id, DiagnosticAttempt.submitted_at.is_not(None))
        .order_by(DiagnosticAttempt.submitted_at.desc())
        .limit(5)
        .all()
    )
    subject_names = {s.id: s.name for s in db.query(Subject).all()}

    ivs = (
        db.query(FacultyIntervention)
        .filter(FacultyIntervention.student_id == student.id)
        .order_by(FacultyIntervention.created_at.desc())
        .all()
    )

    predictor = get_predictor()
    local_contributions = predictor.explain_contributions({
        "overall_percentage": summary.get("overall_percentage") if summary else None,
        "prev_session_percentage": summary.get("prev_session_percentage") if summary else None,
        "attendance_percentage": summary.get("attendance_percentage") if summary else None,
        "classes_missed": sum(max(0, a.conducted - a.attended) for a in attendance) if attendance else None,
        "activity_count": summary.get("activities_count", 0) if summary else 0,
        "total_points": summary.get("total_points", 0) if summary else 0,
    })

    return {
        "summary": summary,
        "local_contributions": local_contributions,
        "subjects": subject_breakdown,
        "weakest_topics": topic_breakdown,
        "attendance": attendance_breakdown,
        "recent_diagnostics": [
            {
                "id": a.id,
                "subject": subject_names.get(a.subject_id, "Subject"),
                "score_percent": a.score_percent,
                "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None,
            }
            for a in attempts
        ],
        "interventions": [
            {
                "id": iv.id,
                "playbook_type": iv.playbook_type,
                "title": iv.title,
                "priority": iv.priority,
                "status": iv.status,
                "notes": iv.notes,
                "action_plan": iv.action_plan,
                "baseline_percentage": iv.baseline_percentage,
                "created_at": iv.created_at.isoformat() if iv.created_at else None,
                "resolved_at": iv.resolved_at.isoformat() if iv.resolved_at else None,
            }
            for iv in ivs
        ],
        "privacy_note": "Private student reflections and personal AI mentor logs are strictly excluded.",
    }


@router.get("/interventions")
def list_interventions(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    allowed_ids = get_authorized_student_ids(db, user)
    students = {s["student_id"]: s for s in build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)}
    iv_q = db.query(FacultyIntervention).order_by(FacultyIntervention.created_at.desc())
    if allowed_ids is not None:
        if not allowed_ids:
            return []
        iv_q = iv_q.filter(FacultyIntervention.student_id.in_(allowed_ids))
    rows = iv_q.all()
    result = []
    for iv in rows:
        stu = students.get(iv.student_id, {})
        current_pct = stu.get("overall_percentage")
        if current_pct is None:
            current_pct = iv.baseline_percentage
        result.append({
            "id": iv.id,
            "student_id": iv.student_id,
            "student_name": stu.get("student_name", "Unknown"),
            "student_code": stu.get("student_code", ""),
            "department_name": stu.get("department_name", ""),
            "semester": stu.get("semester", 1),
            "playbook_type": iv.playbook_type,
            "title": iv.title,
            "priority": iv.priority,
            "notes": iv.notes,
            "action_plan": iv.action_plan,
            "baseline_percentage": iv.baseline_percentage,
            "current_percentage": current_pct,
            "recovery_delta": round(current_pct - iv.baseline_percentage, 1),
            "status": iv.status,
            "created_at": iv.created_at.isoformat() if iv.created_at else None,
            "resolved_at": iv.resolved_at.isoformat() if iv.resolved_at else None,
        })
    return result


@router.post("/interventions")
def create_intervention(
    payload: InterventionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    student = db.query(Student).filter(Student.id == payload.student_id).one_or_none()
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")
    ensure_staff_can_access_student(db, user, student)

    stu_rows = build_faculty_student_rankings(db, allowed_student_ids={payload.student_id})
    stu_row = stu_rows[0] if stu_rows else None
    baseline = float(stu_row["overall_percentage"]) if stu_row and stu_row["overall_percentage"] is not None else 0.0

    iv = FacultyIntervention(
        student_id=payload.student_id,
        faculty_user_id=user.id,
        playbook_type=payload.playbook_type,
        title=payload.title,
        priority=payload.priority,
        notes=payload.notes,
        action_plan=payload.action_plan,
        baseline_percentage=baseline,
        status="open",
    )
    db.add(iv)
    write_audit(db, user.id, "create_intervention", "student", f"Created {payload.playbook_type} for student {student.student_code}")
    db.commit()
    invalidate_ranking_cache()
    db.refresh(iv)

    return {
        "id": iv.id,
        "student_id": iv.student_id,
        "title": iv.title,
        "status": iv.status,
        "baseline_percentage": iv.baseline_percentage,
        "created_at": iv.created_at.isoformat() if iv.created_at else None,
    }


@router.patch("/interventions/{intervention_id}")
def update_intervention(
    intervention_id: int,
    payload: InterventionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    iv = db.query(FacultyIntervention).filter(FacultyIntervention.id == intervention_id).one_or_none()
    if iv is None:
        raise HTTPException(status_code=404, detail="Intervention not found")
    stu = db.query(Student).filter(Student.id == iv.student_id).one_or_none()
    if stu:
        ensure_staff_can_access_student(db, user, stu)

    if payload.status is not None:
        if payload.status not in {"open", "in_progress", "resolved"}:
            raise HTTPException(status_code=400, detail="Invalid intervention status")
        iv.status = payload.status
        iv.resolved_at = datetime.now(timezone.utc) if payload.status == "resolved" else None
    if payload.notes is not None:
        iv.notes = payload.notes
    if payload.action_plan is not None:
        iv.action_plan = payload.action_plan

    write_audit(db, user.id, "update_intervention", "intervention", f"Intervention #{iv.id} -> {iv.status}")
    db.commit()
    invalidate_ranking_cache()
    db.refresh(iv)
    return {
        "id": iv.id,
        "status": iv.status,
        "notes": iv.notes,
        "action_plan": iv.action_plan,
        "resolved_at": iv.resolved_at.isoformat() if iv.resolved_at else None,
    }
