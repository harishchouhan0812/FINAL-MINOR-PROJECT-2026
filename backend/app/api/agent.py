from datetime import datetime, timedelta, timezone
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent import AgentOrchestrator, TOOL_SCHEMAS, execute_tool
from app.api.ranking import invalidate_ranking_cache
from app.core.deps import get_current_student, get_current_user
from app.core.security import decrypt_secret
from app.database.session import get_db
from app.models import MentorMessage, PendingAgentAction, Student, StudentMentorConfig, User

router = APIRouter(prefix="/api/agent", tags=["agent"])
orchestrator = AgentOrchestrator()


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    modality: str = "text"  # text | voice
    session_id: str | None = None


class AgentConfirmRequest(BaseModel):
    proposal_id: str = Field(min_length=8, max_length=64)
    approved: bool


def _load_llm_config(db: Session, student_id: int) -> dict | None:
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


@router.get("/tools")
def list_tools(student: Student = Depends(get_current_student)):
    """Expose available agentic tools for transparency."""
    return [
        {
            "name": t["function"]["name"],
            "description": t["function"]["description"],
            "parameters": t["function"]["parameters"],
            "requires_confirmation": t["function"]["name"] == "create_academic_task",
        }
        for t in TOOL_SCHEMAS
    ]


@router.get("/voice/capabilities")
def voice_capabilities():
    """Modular STT/TTS capability metadata."""
    return {
        "stt": {"default_engine": "browser_web_speech_api", "adapter_ready": True, "optional_backend": "whisper_compatible"},
        "tts": {"default_engine": "browser_speech_synthesis", "adapter_ready": True, "optional_backend": "external_tts"},
        "confirmation_required_for_mutations": True,
    }


@router.get("/history")
def agent_history(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(MentorMessage)
        .filter(MentorMessage.student_id == student.id)
        .order_by(MentorMessage.created_at.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    out = []
    for item in rows:
        tools = []
        pending = None
        if item.tool_calls_json:
            try:
                tools = json.loads(item.tool_calls_json)
            except json.JSONDecodeError:
                tools = []
        if item.pending_action_json:
            try:
                pending = json.loads(item.pending_action_json)
            except json.JSONDecodeError:
                pending = None
        out.append({
            "id": item.id,
            "role": item.role,
            "content": item.content,
            "modality": item.modality or "text",
            "tool_calls": tools,
            "pending_action": pending,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        })
    return out


@router.delete("/history")
def clear_agent_history(student: Student = Depends(get_current_student), db: Session = Depends(get_db)):
    db.query(MentorMessage).filter(MentorMessage.student_id == student.id).delete()
    db.commit()
    return {"cleared": True}


@router.post("/chat")
def agent_chat(
    payload: AgentChatRequest,
    student: Student = Depends(get_current_student),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    modality = "voice" if payload.modality == "voice" else "text"
    prior_rows = (
        db.query(MentorMessage)
        .filter(MentorMessage.student_id == student.id)
        .order_by(MentorMessage.created_at.desc())
        .limit(8)
        .all()
    )
    history = [{"role": r.role, "content": r.content} for r in reversed(prior_rows)]
    cfg = _load_llm_config(db, student.id)

    db.add(
        MentorMessage(
            student_id=student.id,
            session_id=payload.session_id,
            role="user",
            content=payload.message.strip(),
            modality=modality,
        )
    )
    result = orchestrator.run(
        message=payload.message.strip(),
        db=db,
        student=student,
        user=user,
        api_config=cfg,
        history=history,
    )

    pending = result.get("pending_action")
    if pending:
        proposal_id = f"prop_{uuid.uuid4().hex}"
        pending["proposal_id"] = proposal_id
        db.add(
            PendingAgentAction(
                proposal_id=proposal_id,
                student_id=student.id,
                action_type=pending["action_type"],
                params_json=json.dumps({
                    "title": pending.get("title"),
                    "description": pending.get("description"),
                    "deadline_days": pending.get("deadline_days", 7),
                }),
                status="pending",
                expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None),
            )
        )

    db.add(
        MentorMessage(
            student_id=student.id,
            session_id=payload.session_id,
            role="assistant",
            content=result["content"],
            modality=modality,
            tool_calls_json=json.dumps(result.get("tool_calls") or []),
            pending_action_json=json.dumps(pending) if pending else None,
        )
    )
    db.commit()
    return result


@router.post("/confirm")
def confirm_action(
    payload: AgentConfirmRequest,
    student: Student = Depends(get_current_student),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Server-verified confirmation gate: executes only the stored proposal for this student."""
    proposal = (
        db.query(PendingAgentAction)
        .filter(
            PendingAgentAction.proposal_id == payload.proposal_id,
            PendingAgentAction.student_id == student.id,
        )
        .one_or_none()
    )
    if proposal is None:
        raise HTTPException(status_code=404, detail="Pending action proposal not found")
    if proposal.status != "pending":
        raise HTTPException(status_code=409, detail=f"Proposal was already {proposal.status}")
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    if proposal.expires_at < now_naive:
        proposal.status = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="Proposal has expired. Please ask the assistant again.")

    def _clear_message_pending() -> None:
        msgs = (
            db.query(MentorMessage)
            .filter(MentorMessage.student_id == student.id, MentorMessage.pending_action_json.is_not(None))
            .all()
        )
        for m in msgs:
            if m.pending_action_json and proposal.proposal_id in m.pending_action_json:
                m.pending_action_json = None

    if not payload.approved:
        proposal.status = "cancelled"
        proposal.resolved_at = now_naive
        _clear_message_pending()
        db.commit()
        return {"executed": False, "cancelled": True, "message": "Action cancelled. No changes were made."}

    if proposal.action_type != "create_academic_task":
        raise HTTPException(status_code=400, detail=f"Unsupported action type: {proposal.action_type}")

    stored_params = json.loads(proposal.params_json)
    res = execute_tool(
        proposal.action_type,
        stored_params,
        db=db,
        student=student,
        user=user,
        confirmed=True,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Failed to execute action"))

    proposal.status = "executed"
    proposal.resolved_at = now_naive
    _clear_message_pending()

    msg = f"Created study goal **\"{res['data']['title']}\"** (due {res['data']['deadline']}) in your Planner!"
    db.add(
        MentorMessage(
            student_id=student.id,
            role="assistant",
            content=msg,
            modality="text",
            tool_calls_json=json.dumps([{"tool": proposal.action_type, "confirmed": True, "ok": True}]),
        )
    )
    db.commit()
    invalidate_ranking_cache()
    return {"executed": True, "result": res["data"], "message": msg}
