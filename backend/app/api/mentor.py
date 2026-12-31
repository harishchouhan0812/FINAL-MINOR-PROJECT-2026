from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.provider import PERSONA_INSTRUCTIONS, PROVIDER_PRESETS, MentorService, mask_api_key
from app.core.deps import get_current_student, get_current_user
from app.core.security import decrypt_secret, encrypt_secret, validate_llm_base_url
from app.database.session import get_db
from app.models import GoalTask, MentorMessage, Student, StudentGoal, StudentMentorConfig, User
from app.schemas import MentorChatRequest
from app.services.audit import write_audit
from app.services.dashboard import student_dashboard
from app.services.insights import refresh_student_insights, serialize_insight

router = APIRouter(prefix="/api/mentor", tags=["mentor"])
mentor = MentorService()


class MentorConfigUpdate(BaseModel):
    provider: str = "local"
    base_url: str = ""
    model_name: str = "studentos-context-v2"
    api_key: str | None = None
    persona: str = "career_strategist"


class MentorTestRequest(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    model_name: str = "gpt-4o-mini"
    api_key: str | None = None


class ConvertGoalRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    advice_content: str = Field(min_length=3, max_length=4000)


def _get_student_config_dict(db: Session, student_id: int) -> dict | None:
    cfg = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == student_id).one_or_none()
    if cfg is None:
        return None
    return {
        "provider": cfg.provider,
        "base_url": cfg.base_url,
        "model_name": cfg.model_name,
        "api_key": decrypt_secret(cfg.api_key),
        "persona": cfg.persona,
    }


def _safe_context(db: Session, student: Student) -> dict:
    dashboard = student_dashboard(db, student)
    insights = refresh_student_insights(db, student)
    goals = db.query(StudentGoal).filter(StudentGoal.student_id == student.id).all()

    career_path_name = None
    if student.profile and student.profile.career_path:
        career_path_name = student.profile.career_path.name

    return {
        "student": {
            "first_name": (student.user.full_name.split()[0] if student.user else "Student"),
            "department": student.department.name if student.department else None,
            "semester": student.semester,
            "career_path": career_path_name,
            "career_goals": student.profile.personal_goals_text if student.profile else None,
        },
        "academic_overview": {
            "overall": dashboard["academic"]["overall"],
            "subjects": dashboard["academic"]["subjects"],
            "topics": dashboard["academic"]["topics"],
        },
        "insights": [serialize_insight(item) for item in insights],
        "goals": [{"title": item.title, "status": item.status} for item in goals],
        "career_context": {
            "path": career_path_name,
            "personalized": bool(career_path_name),
            "instruction": (
                f"Student is focused on: {career_path_name}. Prioritize advice for this career path."
                if career_path_name
                else "No specific career path set."
            ),
        },
        "rules": [
            "Do not invent additional marks.",
            "If evidence is thin, say so.",
            "Private reflections and other students are out of scope.",
            f"IMPORTANT: If career path is set, focus ONLY on relevant subjects for {career_path_name}."
            if career_path_name
            else "",
        ],
    }


@router.get("/status")
def status(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    cfg = _get_student_config_dict(db, student.id)
    return mentor.status(cfg)


@router.get("/config")
def get_config(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    cfg = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == student.id).one_or_none()
    decrypted_key = decrypt_secret(cfg.api_key) if cfg else ""
    cfg_dict = _get_student_config_dict(db, student.id)
    return {
        "provider": cfg.provider if cfg else "local",
        "base_url": cfg.base_url if cfg else "",
        "model_name": cfg.model_name if cfg else "studentos-context-v2",
        "has_api_key": bool(decrypted_key),
        "masked_api_key": mask_api_key(decrypted_key),
        "persona": cfg.persona if cfg else "career_strategist",
        "presets": PROVIDER_PRESETS,
        "status": mentor.status(cfg_dict),
    }


@router.put("/config")
def update_config(
    payload: MentorConfigUpdate,
    student: Student = Depends(get_current_student),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if payload.provider not in PROVIDER_PRESETS:
        raise HTTPException(status_code=400, detail="Unsupported mentor provider")
    if payload.persona not in PERSONA_INSTRUCTIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported persona. Choose: {', '.join(sorted(PERSONA_INSTRUCTIONS))}")

    cfg = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == student.id).one_or_none()
    preset = PROVIDER_PRESETS[payload.provider]
    resolved_base = (payload.base_url or preset["base_url"]).strip()
    resolved_model = (payload.model_name or preset["default_model"]).strip()

    if payload.provider != "local" and resolved_base:
        ok_url, err_msg = validate_llm_base_url(resolved_base)
        if not ok_url:
            raise HTTPException(status_code=400, detail=err_msg)

    encrypted_key = encrypt_secret(payload.api_key) if payload.api_key and payload.api_key.strip() else None

    if cfg is None:
        cfg = StudentMentorConfig(
            student_id=student.id,
            provider=payload.provider,
            base_url=resolved_base,
            model_name=resolved_model,
            api_key=encrypted_key if payload.provider != "local" else None,
            persona=payload.persona,
        )
        db.add(cfg)
    else:
        cfg.provider = payload.provider
        cfg.base_url = resolved_base
        cfg.model_name = resolved_model
        cfg.persona = payload.persona
        if payload.provider == "local":
            cfg.api_key = None
        elif encrypted_key:
            cfg.api_key = encrypted_key

    write_audit(db, user.id, "update_mentor_config", "mentor_config", f"provider={payload.provider}, persona={payload.persona}, key_updated={bool(encrypted_key)}")
    db.commit()
    db.refresh(cfg)
    decrypted_key = decrypt_secret(cfg.api_key)
    return {
        "saved": True,
        "provider": cfg.provider,
        "base_url": cfg.base_url,
        "model_name": cfg.model_name,
        "has_api_key": bool(decrypted_key),
        "masked_api_key": mask_api_key(decrypted_key),
        "persona": cfg.persona,
        "status": mentor.status(_get_student_config_dict(db, student.id)),
    }


@router.delete("/config")
def clear_config(
    student: Student = Depends(get_current_student),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cfg = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == student.id).one_or_none()
    if cfg is not None:
        cfg.provider = "local"
        cfg.api_key = None
        cfg.base_url = ""
        cfg.model_name = "studentos-context-v2"
        write_audit(db, user.id, "clear_mentor_config", "mentor_config", "Cleared saved LLM API key")
        db.commit()
    return {"cleared": True, "status": mentor.status(None)}


@router.post("/test")
def test_config(
    payload: MentorTestRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    cfg = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == student.id).one_or_none()
    preset = PROVIDER_PRESETS.get(payload.provider, PROVIDER_PRESETS["custom"])
    base_url = (payload.base_url or preset["base_url"]).strip()
    if base_url:
        ok_url, err_msg = validate_llm_base_url(base_url)
        if not ok_url:
            return {"ok": False, "latency_ms": 0, "message": err_msg}
    model_name = (payload.model_name or preset["default_model"]).strip()
    api_key = (payload.api_key or "").strip() or (decrypt_secret(cfg.api_key) if cfg else "")
    return mentor.test_connection(api_key=api_key, base_url=base_url, model_name=model_name)


@router.get("/history")
def history(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    rows = (
        db.query(MentorMessage)
        .filter(MentorMessage.student_id == student.id)
        .order_by(MentorMessage.created_at.asc())
        .all()
    )
    return [
        {
            "id": item.id,
            "role": item.role,
            "content": item.content,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in rows
    ]


@router.delete("/history")
def clear_history(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    db.query(MentorMessage).filter(MentorMessage.student_id == student.id).delete()
    db.commit()
    return {"cleared": True}


@router.post("/chat")
def chat(payload: MentorChatRequest, student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    prior_rows = (
        db.query(MentorMessage)
        .filter(MentorMessage.student_id == student.id)
        .order_by(MentorMessage.created_at.desc())
        .limit(8)
        .all()
    )
    prior_history = [{"role": row.role, "content": row.content} for row in reversed(prior_rows)]
    cfg = _get_student_config_dict(db, student.id)

    db.add(MentorMessage(student_id=student.id, role="user", content=payload.message))
    result = mentor.reply(
        payload.message,
        _safe_context(db, student),
        api_config=cfg,
        history=prior_history,
        allow_local_fallback=True,
    )
    db.add(MentorMessage(student_id=student.id, role="assistant", content=result["content"]))
    db.commit()
    return result


@router.post("/convert-goal")
def convert_advice_to_goal(
    payload: ConvertGoalRequest,
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    lines = [
        line.strip().lstrip("-*•0123456789. ").replace("**", "")
        for line in payload.advice_content.splitlines()
        if line.strip().startswith(("-", "*", "•", "1.", "2.", "3.", "4.", "5."))
    ]
    tasks = [line[:280] for line in lines if len(line) >= 6][:6]
    if not tasks:
        tasks = [
            "Review weak topic fundamentals for 30 minutes",
            "Complete 1 targeted diagnostic practice quiz",
            "Log study session in Growth timeline",
        ]

    goal = StudentGoal(
        student_id=student.id,
        title=payload.title[:200],
        description="Created directly from Personal AI Mentor action plan.",
        status="active",
        deadline=date.today() + timedelta(days=7),
    )
    db.add(goal)
    db.flush()
    for idx, t in enumerate(tasks, start=1):
        db.add(GoalTask(goal_id=goal.id, title=t, day_index=idx))
    db.commit()
    db.refresh(goal)
    return {
        "created": True,
        "goal_id": goal.id,
        "title": goal.title,
        "tasks_count": len(tasks),
    }
