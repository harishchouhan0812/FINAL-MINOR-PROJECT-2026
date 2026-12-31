from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import ensure_staff_can_access_student, get_current_student, require_roles
from app.database.session import get_db
from app.intelligence import METHODOLOGY, build_improvement_plan, build_student_intelligence_profile
from app.models import GoalTask, Student, StudentGoal, User

router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])


class CommitPlanRequest(BaseModel):
    title: str | None = None
    deadline_days: int = 7


@router.get("/methodology")
def get_methodology():
    """Publicly inspectable transparent scoring formulas used across STUDENT OS."""
    return {
        "formulas": METHODOLOGY,
        "principles": [
            "No fabricated marks, attendance, or predictions when data is missing.",
            "Every score clearly indicates its sample size and confidence tier.",
            "Probabilistic ML indicators are separated from deterministic threshold rules.",
        ],
    }


@router.get("/me")
def my_intelligence(
    include_ml: bool = True,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    return build_student_intelligence_profile(db, student, include_ml=include_ml, include_insights=True)


@router.get("/improvement-plan")
def my_improvement_plan(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    return build_improvement_plan(db, student)


@router.post("/improvement-plan/commit")
def commit_improvement_plan(
    payload: CommitPlanRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Turn the student's personalized 7-day plan into a trackable measurable goal."""
    plan = build_improvement_plan(db, student)
    days = max(3, min(payload.deadline_days, 60))
    title = (payload.title or plan["title"]).strip()[:200]
    goal = StudentGoal(
        student_id=student.id,
        subject_id=plan.get("focus_subject_id"),
        title=title,
        description=f"Generated from Student Intelligence Engine targeting {plan['focus_subject']}.",
        status="active",
        metric_type="subject_average" if plan.get("focus_subject_id") else "diagnostic",
        baseline_value=plan.get("baseline_score"),
        target_value=plan.get("target_score"),
        target_unit="%",
        deadline=date.today() + timedelta(days=days),
    )
    db.add(goal)
    db.flush()
    for d in plan["weekly_plan"]:
        db.add(GoalTask(goal_id=goal.id, title=f"Day {d['day']} ({d['focus']}): {d['task']}"[:300], day_index=d["day"]))
    db.commit()
    db.refresh(goal)
    return {
        "created": True,
        "goal_id": goal.id,
        "title": goal.title,
        "tasks_count": len(plan["weekly_plan"]),
        "baseline_value": goal.baseline_value,
        "target_value": goal.target_value,
    }


@router.get("/students/{student_id}")
def staff_student_intelligence(
    student_id: int,
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    student = db.query(Student).filter(Student.id == student_id).one_or_none()
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")
    ensure_staff_can_access_student(db, user, student)
    profile = build_student_intelligence_profile(db, student, include_ml=True, include_insights=True)
    # Remove private skill self-notes if needed; keep academic telemetry strictly
    profile["privacy_note"] = "Personal AI assistant chats and private reflections are excluded from staff views."
    return profile
