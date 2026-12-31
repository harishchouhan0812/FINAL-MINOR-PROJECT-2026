from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.ranking import invalidate_ranking_cache
from app.core.deps import get_current_student
from app.database.session import get_db
from app.models import GoalTask, LearningActivity, Student, StudentGoal, Subject
from app.schemas import GoalCreateRequest, GoalUpdateRequest

router = APIRouter(prefix="/api/goals", tags=["goals"])


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid deadline date format. Use YYYY-MM-DD.")


def serialize_goal(goal: StudentGoal) -> dict:
    tasks = sorted(goal.tasks, key=lambda item: item.day_index)
    complete = sum(1 for item in tasks if item.is_complete)
    return {
        "id": goal.id,
        "title": goal.title,
        "description": goal.description,
        "status": goal.status,
        "subject_id": goal.subject_id,
        "metric_type": goal.metric_type,
        "baseline_value": goal.baseline_value,
        "target_value": goal.target_value,
        "target_unit": goal.target_unit,
        "deadline": goal.deadline.isoformat() if goal.deadline else None,
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
        "insight_id": goal.insight_id,
        "progress": round((complete / len(tasks)) * 100, 1) if tasks else (100.0 if goal.status == "completed" else 0.0),
        "tasks": [
            {
                "id": item.id,
                "title": item.title,
                "day_index": item.day_index,
                "is_complete": item.is_complete,
                "completed_at": item.completed_at.isoformat() if item.completed_at else None,
            }
            for item in tasks
        ],
    }


@router.get("")
def list_goals(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    rows = db.query(StudentGoal).filter(StudentGoal.student_id == student.id).order_by(StudentGoal.id.desc()).all()
    return [serialize_goal(item) for item in rows]


@router.post("")
def create_goal(payload: GoalCreateRequest, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    if not payload.title.strip():
        raise HTTPException(status_code=400, detail="Goal title is required")
    if payload.subject_id is not None:
        if db.query(Subject.id).filter(Subject.id == payload.subject_id).first() is None:
            raise HTTPException(status_code=400, detail="Unknown subject_id")
    deadline = _parse_iso_date(payload.deadline)
    goal = StudentGoal(
        student_id=student.id,
        title=payload.title.strip()[:200],
        description=payload.description,
        insight_id=payload.insight_id,
        subject_id=payload.subject_id,
        metric_type=payload.metric_type,
        baseline_value=payload.baseline_value,
        target_value=payload.target_value,
        target_unit=payload.target_unit,
        status="active",
        deadline=deadline,
    )
    db.add(goal)
    db.flush()
    for index, title in enumerate(payload.tasks or [], start=1):
        clean_t = title.strip()
        if clean_t:
            db.add(GoalTask(goal_id=goal.id, title=clean_t[:300], day_index=index))
    db.commit()
    db.refresh(goal)
    return serialize_goal(goal)


@router.put("/{goal_id}")
def update_goal(
    goal_id: int,
    payload: GoalUpdateRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    goal = db.query(StudentGoal).filter(StudentGoal.id == goal_id, StudentGoal.student_id == student.id).one_or_none()
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    if payload.title is not None:
        goal.title = payload.title.strip()[:200]
    if payload.description is not None:
        goal.description = payload.description
    if payload.status is not None:
        if payload.status not in {"active", "completed", "paused"}:
            raise HTTPException(status_code=400, detail="Invalid goal status")
        goal.status = payload.status
        if payload.status == "completed" and goal.completed_at is None:
            goal.completed_at = datetime.now(timezone.utc)
    if payload.deadline is not None:
        goal.deadline = _parse_iso_date(payload.deadline) if payload.deadline else None
    if payload.target_value is not None:
        goal.target_value = payload.target_value
    db.commit()
    invalidate_ranking_cache()
    db.refresh(goal)
    return serialize_goal(goal)


@router.patch("/{goal_id}/complete")
def complete_goal(goal_id: int, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    goal = db.query(StudentGoal).filter(StudentGoal.id == goal_id, StudentGoal.student_id == student.id).one_or_none()
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    if goal.status != "completed":
        goal.status = "completed"
        goal.completed_at = datetime.now(timezone.utc)
    for task in goal.tasks:
        if not task.is_complete:
            task.is_complete = True
            task.completed_at = date.today()
    db.commit()
    invalidate_ranking_cache()
    db.refresh(goal)
    return serialize_goal(goal)


@router.patch("/{goal_id}/tasks/{task_id}")
def toggle_task(
    goal_id: int,
    task_id: int,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    goal = db.query(StudentGoal).filter(StudentGoal.id == goal_id, StudentGoal.student_id == student.id).one_or_none()
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    task = db.query(GoalTask).filter(GoalTask.id == task_id, GoalTask.goal_id == goal.id).one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    task.is_complete = not task.is_complete
    task.completed_at = date.today() if task.is_complete else None
    marker = f"goal_task:{task.id}"
    existing_log = (
        db.query(LearningActivity)
        .filter(
            LearningActivity.student_id == student.id,
            LearningActivity.activity_type == "goal_task",
            LearningActivity.extra_metadata == marker,
        )
        .first()
    )
    # Prevent infinite XP farming by tying exactly one LearningActivity log per task
    if task.is_complete and existing_log is None:
        db.add(
            LearningActivity(
                student_id=student.id,
                activity_type="goal_task",
                title=task.title,
                occurred_on=date.today(),
                extra_metadata=marker,
            )
        )
    elif not task.is_complete and existing_log is not None:
        db.delete(existing_log)
    db.commit()
    db.refresh(goal)
    return serialize_goal(goal)


@router.delete("/{goal_id}")
def delete_goal(goal_id: int, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    """Delete a goal and all its associated tasks."""
    goal = db.query(StudentGoal).filter(StudentGoal.id == goal_id, StudentGoal.student_id == student.id).one_or_none()
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")

    db.query(GoalTask).filter(GoalTask.goal_id == goal.id).delete()
    db.delete(goal)
    db.commit()
    invalidate_ranking_cache()
    return {"success": True, "message": "Goal deleted successfully"}
