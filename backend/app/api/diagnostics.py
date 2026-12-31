from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.deps import get_current_student
from app.database.session import get_db
from app.models import (
    DiagnosticAttempt,
    DiagnosticQuestion,
    DiagnosticResponse,
    LearningActivity,
    Student,
    Subject,
    Topic,
    TopicScore,
)
from app.schemas import DiagnosticStartRequest, DiagnosticSubmitRequest

router = APIRouter(prefix="/api/diagnostics", tags=["diagnostics"])


@router.get("/subjects")
def subjects(db: Session = Depends(get_db), student: Student = Depends(get_current_student)):
    # Return student's department subjects first (fallback to all if none configured)
    rows = db.query(Subject).filter(Subject.department_id == student.department_id).all()
    if not rows:
        rows = db.query(Subject).all()
    return [{"id": item.id, "code": item.code, "name": item.name, "semester": item.semester} for item in rows]


@router.get("/topics")
def topics(subject_id: int, db: Session = Depends(get_db), student: Student = Depends(get_current_student)):
    rows = db.query(Topic).filter(Topic.subject_id == subject_id).order_by(Topic.order_index).all()
    return [{"id": item.id, "name": item.name, "subject_id": item.subject_id} for item in rows]


@router.post("/start")
def start_quiz(payload: DiagnosticStartRequest, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    query = db.query(DiagnosticQuestion).filter(DiagnosticQuestion.subject_id == payload.subject_id)
    if payload.topic_id:
        query = query.filter(DiagnosticQuestion.topic_id == payload.topic_id)
    questions = query.all()
    if not questions:
        raise HTTPException(status_code=404, detail="No diagnostic questions are available for that selection")
    attempt = DiagnosticAttempt(
        student_id=student.id,
        subject_id=payload.subject_id,
        topic_id=payload.topic_id,
        started_at=datetime.now(timezone.utc),
    )
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    has_placeholder = any(item.is_placeholder for item in questions)
    return {
        "attempt_id": attempt.id,
        "placeholder_notice": (
            "Some items are synthetic placeholders until faculty-reviewed items are added."
            if has_placeholder
            else None
        ),
        "questions": [
            {
                "id": item.id,
                "question": item.question,
                "options": {"A": item.option_a, "B": item.option_b, "C": item.option_c, "D": item.option_d},
                "difficulty": item.difficulty,
                "is_placeholder": item.is_placeholder,
                "is_reviewed": item.is_reviewed,
                "topic_id": item.topic_id,
            }
            for item in questions
        ],
    }


@router.post("/submit")
def submit_quiz(payload: DiagnosticSubmitRequest, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    attempt = (
        db.query(DiagnosticAttempt)
        .filter(DiagnosticAttempt.id == payload.attempt_id, DiagnosticAttempt.student_id == student.id)
        .one_or_none()
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    if attempt.submitted_at is not None:
        raise HTTPException(status_code=400, detail="Attempt already submitted")

    # Scope valid questions strictly to this attempt's subject/topic
    q_query = db.query(DiagnosticQuestion).filter(DiagnosticQuestion.subject_id == attempt.subject_id)
    if attempt.topic_id:
        q_query = q_query.filter(DiagnosticQuestion.topic_id == attempt.topic_id)
    attempt_questions = {item.id: item for item in q_query.all()}
    if not attempt_questions:
        raise HTTPException(status_code=400, detail="No valid questions found for this attempt")

    correct = 0
    details = []
    for raw_qid, selected in payload.answers.items():
        qid = int(raw_qid)
        question = attempt_questions.get(qid)
        if question is None:
            continue
        chosen = selected.strip().upper()
        if chosen not in {"A", "B", "C", "D"}:
            continue
        is_correct = chosen == question.correct_option
        correct += int(is_correct)
        db.add(
            DiagnosticResponse(
                attempt_id=attempt.id,
                question_id=question.id,
                selected_option=chosen,
                is_correct=is_correct,
            )
        )
        details.append({"question_id": question.id, "correct": is_correct, "correct_option": question.correct_option})

    # Score against the full question set of the attempt so unanswered items aren't skipped
    total = len(attempt_questions)
    score = round((correct / total) * 100, 1)
    attempt.submitted_at = datetime.now(timezone.utc)
    attempt.score_percent = score
    if attempt.topic_id:
        db.add(
            TopicScore(
                student_id=student.id,
                topic_id=attempt.topic_id,
                score_percent=score,
                source="diagnostic",
                scored_at=date.today(),
            )
        )
    subj = db.query(Subject).filter(Subject.id == attempt.subject_id).one_or_none()
    db.add(
        LearningActivity(
            student_id=student.id,
            activity_type="diagnostic",
            title=f"Diagnostic quiz: {subj.name if subj else 'Subject'} ({score}%)",
            occurred_on=date.today(),
            extra_metadata=f"attempt:{attempt.id}",
        )
    )
    db.commit()
    recommendation = (
        "Review the missed questions and retry after a short practice set."
        if score < 70
        else "Keep this topic in weekly rotation and move to a related weaker topic if one exists."
    )
    return {
        "attempt_id": attempt.id,
        "score_percent": score,
        "correct": correct,
        "total": total,
        "answered": len(details),
        "details": details,
        "recommendation": recommendation,
        "placeholder_notice": (
            "Diagnostic scores help identify practice areas and are not formal academic grades."
        ),
    }


@router.get("/results")
def results(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    rows = (
        db.query(DiagnosticAttempt)
        .filter(DiagnosticAttempt.student_id == student.id, DiagnosticAttempt.submitted_at.is_not(None))
        .order_by(DiagnosticAttempt.submitted_at.desc())
        .all()
    )
    subjects_map = {s.id: s.name for s in db.query(Subject).all()}
    topics_map = {t.id: t.name for t in db.query(Topic).all()}
    return [
        {
            "id": item.id,
            "subject_id": item.subject_id,
            "subject_name": subjects_map.get(item.subject_id, "Subject"),
            "topic_id": item.topic_id,
            "topic_name": topics_map.get(item.topic_id, "All Topics") if item.topic_id else "All Topics",
            "score_percent": item.score_percent,
            "submitted_at": item.submitted_at.isoformat() if item.submitted_at else None,
        }
        for item in rows
    ]
