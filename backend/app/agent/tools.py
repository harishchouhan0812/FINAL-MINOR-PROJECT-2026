"""Typed, Permission-Scoped Tool Registry for the STUDENT OS Agentic AI.

Security guarantees:
- Tools ALWAYS execute strictly for the authenticated `student` object.
- No arbitrary SQL, no shell commands, no cross-student access.
- State-changing tools (e.g., creating goals/tasks) return a confirmation proposal
  unless explicitly executed with `confirmed=True` via `/api/agent/confirm`.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.intelligence import build_improvement_plan, build_student_intelligence_profile
from app.models import GoalTask, Student, StudentGoal, User
from app.services.audit import write_audit
from app.services.reports import generate_student_report_pdf

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_student_profile",
            "description": "Retrieve the authenticated student's basic profile, department, semester, and career path.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_academic_performance",
            "description": "Get overall weighted academic score, grade, consistency index, ML risk indicator, and data completeness.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_subject_performance",
            "description": "Analyze subject-wise scores, theory vs practical averages, grades, and trends. Optionally filter to one subject name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject_name": {"type": "string", "description": "Optional partial or full subject name."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "identify_weak_subjects",
            "description": "Identify the student's weakest subjects, weak topics, and active decline alerts based on recorded data.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_performance_trends",
            "description": "Compare previous and current academic session performance and return chronological score trend slope.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_attendance_summary",
            "description": "Retrieve overall and subject-wise attendance plus Pearson correlation with academic performance.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_improvement_plan",
            "description": "Generate a personalized, measurable 7-day improvement plan based on actual weak subjects, topics, and attendance.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_academic_task",
            "description": "Propose creating a new academic study task/goal in the student's Planner. Requires explicit student confirmation before saving.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Short actionable study task or goal title."},
                    "description": {"type": "string", "description": "Optional extra context for the task."},
                    "deadline_days": {"type": "integer", "description": "Days until deadline (default 7)."},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_performance_report",
            "description": "Generate a downloadable PDF Academic Intelligence Report using actual verified student records and charts.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

MUTATING_TOOLS = {"create_academic_task"}


def execute_tool(
    name: str,
    args: dict[str, Any] | None,
    *,
    db: Session,
    student: Student,
    user: User,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Execute one registered tool safely in the authenticated student's scope."""
    params = args or {}

    if name == "get_student_profile":
        profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=False)
        return {"tool": name, "ok": True, "data": profile["student"]}

    if name == "get_academic_performance":
        profile = build_student_intelligence_profile(db, student, include_ml=True, include_insights=True)
        return {
            "tool": name,
            "ok": True,
            "data": {
                "summary": profile["summary"],
                "strong_subjects": [{"subject": s["subject"], "average": s["average"]} for s in profile["strong_subjects"]],
                "weak_subjects": [{"subject": s["subject"], "average": s["average"]} for s in profile["weak_subjects"]],
                "ml_risk": (profile.get("ml_analytics") or {}).get("risk"),
                "score_prediction": (profile.get("ml_analytics") or {}).get("score_prediction"),
                "cluster": (profile.get("ml_analytics") or {}).get("cluster"),
                "engagement": profile["engagement"],
                "disclaimer": profile["disclaimer"],
            },
        }

    if name == "analyze_subject_performance":
        profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=False)
        query = str(params.get("subject_name") or "").strip().lower()
        subjects = profile["subjects"]
        if query:
            matched = [s for s in subjects if query in s["subject"].lower() or query in s["subject_code"].lower()]
            subjects = matched if matched else subjects
        return {"tool": name, "ok": True, "data": {"subjects": subjects, "assessment_breakdown": profile["assessment_breakdown"]}}

    if name == "identify_weak_subjects":
        profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=True)
        return {
            "tool": name,
            "ok": True,
            "data": {
                "weak_subjects": profile["weak_subjects"],
                "weak_topics": profile["weak_topics"],
                "decline_alerts": profile["decline_alerts"],
                "top_insights": [
                    {"title": i["title"], "priority": i["priority"], "recommended_action": i["recommended_action"]}
                    for i in profile["insights"][:4]
                ],
            },
        }

    if name == "calculate_performance_trends":
        profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=False)
        return {
            "tool": name,
            "ok": True,
            "data": {
                "semester_trends": profile["semester_trends"],
                "semester_comparison": profile["semester_comparison"],
                "overall_trend_slope": profile["summary"]["trend_slope"],
                "recent_assessments": profile["chronological_trend"][-6:],
            },
        }

    if name == "get_attendance_summary":
        profile = build_student_intelligence_profile(db, student, include_ml=False, include_insights=False)
        return {"tool": name, "ok": True, "data": profile["attendance"]}

    if name == "generate_improvement_plan":
        plan = build_improvement_plan(db, student)
        return {"tool": name, "ok": True, "data": plan}

    if name == "create_academic_task":
        raw_title = str(params.get("title") or "Focused Study Session").strip()[:180]
        desc = str(params.get("description") or "Created via STUDENT OS Agentic AI Assistant.").strip()[:500]
        deadline_days = max(1, min(int(params.get("deadline_days") or 7), 60))

        if not confirmed:
            return {
                "tool": name,
                "ok": True,
                "requires_confirmation": True,
                "pending_action": {
                    "action_type": "create_academic_task",
                    "title": raw_title,
                    "description": desc,
                    "deadline_days": deadline_days,
                    "summary": f"Create study goal '{raw_title}' due in {deadline_days} days inside your Planner.",
                },
            }

        goal = StudentGoal(
            student_id=student.id,
            title=raw_title,
            description=desc,
            status="active",
            deadline=date.today() + timedelta(days=deadline_days),
        )
        db.add(goal)
        db.flush()
        db.add(GoalTask(goal_id=goal.id, title=raw_title, day_index=1))
        write_audit(db, user.id, "agent_create_goal", "goal", f"Created goal '{raw_title}' via Agentic AI")
        db.commit()
        db.refresh(goal)
        return {
            "tool": name,
            "ok": True,
            "executed": True,
            "data": {"goal_id": goal.id, "title": goal.title, "deadline": goal.deadline.isoformat()},
        }

    if name == "generate_performance_report":
        report = generate_student_report_pdf(db, student, user)
        return {
            "tool": name,
            "ok": True,
            "data": {
                "report_id": report.id,
                "title": report.title,
                "file_name": report.file_name,
                "download_url": f"/api/reports/{report.id}/download",
                "created_at": report.created_at.isoformat() if report.created_at else None,
            },
        }

    return {"tool": name, "ok": False, "error": f"Unknown tool: {name}"}
