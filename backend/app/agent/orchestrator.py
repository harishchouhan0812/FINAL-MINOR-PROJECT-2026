"""Modular Agentic AI Orchestration Layer.

Supports two interchangeable execution engines over the exact same tool registry:
1. External LLM with native OpenAI-compatible function/tool calling (multi-step loop).
2. Built-in deterministic intent-to-tool router (works offline with zero API keys).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.agent.tools import TOOL_SCHEMAS, execute_tool
from app.core.config import get_settings
from app.core.security import validate_llm_base_url
from app.models import Student, User

logger = logging.getLogger(__name__)

AGENT_SYSTEM_PROMPT = """You are the STUDENT OS Agentic AI Assistant.
Tagline: Understand Yourself. Improve Yourself.

You have real read/action tools connected to the authenticated student's verified database records.
Rules:
- ALWAYS call the relevant tool(s) before citing numbers, grades, attendance, trends, or reports.
- NEVER invent marks, attendance, predictions, or causes.
- If a tool reports insufficient data, clearly explain what is missing and suggest completing a diagnostic quiz.
- Never mention or compare against named other students.
- Treat ML outputs as probabilistic decision-support indicators, not guaranteed outcomes.
- When `create_academic_task` returns `requires_confirmation: true`, inform the student that the proposed action awaits their approval card below.
- Keep responses structured, clear, concise, and actionable.
"""

VOICE_NAV_ROUTES: list[tuple[list[str], str, str]] = [
    (["open dashboard", "open my dashboard", "performance dashboard", "go to dashboard", "show dashboard", "show my dashboard"], "/app/dashboard", "Opening your Performance Dashboard."),
    (["open planner", "open my planner", "go to planner", "show my goals", "open goals"], "/app/planner", "Opening your Academic Planner."),
    (["open diagnostics", "take a quiz", "start diagnostic", "open quiz"], "/app/diagnostics", "Opening Diagnostics."),
    (["open grey areas", "open insights", "show insights", "open my insights"], "/app/insights", "Opening Grey Areas & Insights."),
    (["open simulator", "digital twin", "what if simulator"], "/app/simulator", "Opening the Digital Twin Simulator."),
    (["open growth", "activity heatmap", "open my growth"], "/app/growth", "Opening your Growth Timeline."),
    (["open competitions", "open arenas", "open rewards"], "/app/competitions", "Opening Arenas & Rewards."),
    (["open profile", "my profile", "open my profile"], "/app/profile", "Opening your Profile."),
]


def _extract_task_title(message: str) -> str:
    m = re.search(r"(?:create|add|schedule|make)\s+(?:a\s+)?(?:study\s+)?(?:task|goal|reminder)\s*(?:to|for|:)?\s*(.+)", message, re.IGNORECASE)
    if m:
        candidate = m.group(1).strip().strip(".\"'")
        if len(candidate) >= 3:
            return candidate[:140]
    return "Focused Study Session on Weakest Subject"


def _strip_markdown(text: str) -> str:
    clean = re.sub(r"[#*`]+", "", text)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:320]


class AgentOrchestrator:
    def run(
        self,
        *,
        message: str,
        db: Session,
        student: Student,
        user: User,
        api_config: dict[str, Any] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        q = message.lower().strip()

        # Check explicit navigation voice commands first
        for phrases, route, speech in VOICE_NAV_ROUTES:
            if any(p in q for p in phrases):
                return {
                    "content": f"Sure! **{speech}**",
                    "speech_summary": speech,
                    "mode": "voice_navigation",
                    "tool_calls": [],
                    "pending_action": None,
                    "report_link": None,
                    "navigation_target": route,
                }

        settings = get_settings()
        personal_active = bool(
            api_config
            and api_config.get("provider") != "local"
            and (
                api_config.get("api_key")
                or "localhost" in (api_config.get("base_url") or "")
                or "127.0.0.1" in (api_config.get("base_url") or "")
            )
        )
        use_global = not personal_active and settings.llm_configured and not (api_config and api_config.get("provider") == "local")

        if personal_active or use_global:
            llm_result = self._run_llm_agent(
                message=message,
                db=db,
                student=student,
                user=user,
                api_config=api_config if personal_active else None,
                history=history,
            )
            if llm_result is not None:
                return llm_result

        return self._run_builtin_agent(message=message, db=db, student=student, user=user)

    def _run_llm_agent(
        self,
        *,
        message: str,
        db: Session,
        student: Student,
        user: User,
        api_config: dict[str, Any] | None,
        history: list[dict[str, str]] | None,
    ) -> dict[str, Any] | None:
        settings = get_settings()
        if api_config:
            api_key = api_config.get("api_key") or ""
            base_url = (api_config.get("base_url") or "https://api.openai.com/v1").strip()
            model_name = (api_config.get("model_name") or "gpt-4o-mini").strip()
            mode = "personal_llm_agent"
        else:
            api_key = settings.llm_api_key
            base_url = settings.llm_base_url
            model_name = settings.llm_model
            mode = "system_llm_agent"

        ok_url, _ = validate_llm_base_url(base_url)
        if not ok_url:
            return None

        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        messages: list[dict[str, Any]] = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}]
        for h in (history or [])[-6:]:
            if h.get("role") in {"user", "assistant"} and h.get("content"):
                messages.append({"role": h["role"], "content": h["content"][:1000]})
        messages.append({"role": "user", "content": message})

        tool_trace: list[dict[str, Any]] = []
        pending_action: dict[str, Any] | None = None
        report_link: dict[str, Any] | None = None

        try:
            for _ in range(4):
                payload = {
                    "model": model_name,
                    "messages": messages,
                    "tools": TOOL_SCHEMAS,
                    "tool_choice": "auto",
                    "temperature": 0.2,
                }
                resp = httpx.post(url, headers=headers, json=payload, timeout=40)
                if resp.status_code >= 400:
                    logger.warning("LLM agent endpoint returned HTTP %s (model=%s)", resp.status_code, model_name)
                    return None
                data = resp.json()
                choice_msg = data["choices"][0]["message"]
                calls = choice_msg.get("tool_calls") or []
                if not calls:
                    final_text = choice_msg.get("content") or "Done."
                    return {
                        "content": final_text,
                        "speech_summary": _strip_markdown(final_text),
                        "mode": mode,
                        "model": model_name,
                        "tool_calls": tool_trace,
                        "pending_action": pending_action,
                        "report_link": report_link,
                        "navigation_target": None,
                    }

                messages.append(choice_msg)
                for call in calls:
                    fn_name = call["function"]["name"]
                    try:
                        fn_args = json.loads(call["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        fn_args = {}
                    tool_res = execute_tool(fn_name, fn_args, db=db, student=student, user=user, confirmed=False)
                    tool_trace.append({"tool": fn_name, "args": fn_args, "ok": tool_res.get("ok", False)})
                    if tool_res.get("requires_confirmation"):
                        pending_action = tool_res.get("pending_action")
                    if fn_name == "generate_performance_report" and tool_res.get("ok"):
                        report_link = tool_res.get("data")
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(tool_res),
                    })
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("LLM agent call failed (%s); falling back to built-in engine.", exc.__class__.__name__)
            return None

    def _run_builtin_agent(self, *, message: str, db: Session, student: Student, user: User) -> dict[str, Any]:
        """Intelligent deterministic tool-calling engine using real DB tools."""
        q = message.lower().strip()
        tool_trace: list[dict[str, Any]] = []
        pending_action: dict[str, Any] | None = None
        report_link: dict[str, Any] | None = None
        lines: list[str] = []
        speech_parts: list[str] = []

        def call_tool(tname: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
            res = execute_tool(tname, args, db=db, student=student, user=user, confirmed=False)
            tool_trace.append({"tool": tname, "args": args or {}, "ok": res.get("ok", False)})
            return res

        # Intent 1: Report generation
        if any(k in q for k in ["report", "pdf", "download", "export summary"]):
            res = call_tool("generate_performance_report")
            if res.get("ok"):
                report_link = res["data"]
                lines.append("### Academic Performance Report Generated")
                lines.append(f"- **Document:** {report_link['title']}")
                lines.append(f"- **File:** `{report_link['file_name']}`")
                lines.append("- Click the **Download PDF Report** button below to save your verified report with charts and formulas.")
                speech_parts.append("Your academic performance PDF report has been generated and is ready to download.")

        # Intent 2: Create study task / goal (ALWAYS requires confirmation)
        elif any(k in q for k in ["create task", "create a task", "add task", "study task", "create goal", "add goal", "make a task", "remind me to"]):
            title = _extract_task_title(message)
            res = call_tool("create_academic_task", {"title": title, "deadline_days": 7})
            if res.get("requires_confirmation"):
                pending_action = res["pending_action"]
                lines.append("### Confirmation Required")
                lines.append(f"I prepared a new Planner task for you: **{pending_action['title']}** (due in {pending_action['deadline_days']} days).")
                lines.append("- Please review and click **Approve & Create** below to save it to your Planner.")
                speech_parts.append(f"I prepared a study task called {pending_action['title']}. Please confirm to add it to your planner.")

        # Intent 3: Compare semesters / trends
        elif any(k in q for k in ["compare", "previous semester", "last semester", "semester", "trend", "over time", "progress"]):
            res = call_tool("calculate_performance_trends")
            d = res["data"]
            sc = d["semester_comparison"]
            lines.append("### Semester Comparison & Performance Trend")
            if sc.get("available"):
                lines.append(
                    f"- **{sc['previous_session']}:** `{sc['previous_average']}%` → "
                    f"**{sc['current_session']}:** `{sc['current_average']}%` "
                    f"(**{sc['delta_points']:+.1f} pts**, {sc['direction']})"
                )
                speech_parts.append(
                    f"Compared to {sc['previous_session']}, your average changed by {sc['delta_points']:+.1f} percentage points to {sc['current_average']} percent, which is {sc['direction']}."
                )
            else:
                lines.append(f"- {sc.get('reason', 'Insufficient session history.')}")
                speech_parts.append("There are not yet two semesters of recorded data to compare.")
            if d.get("overall_trend_slope") is not None:
                lines.append(f"- **Assessment Slope:** `{d['overall_trend_slope']:+.2f}` pts per assessment.")

        # Intent 4: Attendance summary
        elif any(k in q for k in ["attendance", "present", "absent", "classes missed", "missed"]):
            res = call_tool("get_attendance_summary")
            d = res["data"]
            lines.append("### Attendance Analysis")
            if d["overall_percent"] is None:
                lines.append("- No attendance summaries are recorded yet.")
                speech_parts.append("No attendance records are available yet.")
            else:
                lines.append(f"- **Overall Attendance:** `{d['overall_percent']}%` ({d['total_attended']}/{d['total_conducted']} classes) — Status: **{d['status'].title()}**")
                if d["below_75_subjects"]:
                    lines.append(f"- **Below 75% Alert:** {', '.join(d['below_75_subjects'])}")
                corr = d["correlation"]
                lines.append(f"- **Score Correlation:** {corr['interpretation']}")
                speech_parts.append(f"Your overall attendance is {d['overall_percent']} percent across {d['total_conducted']} conducted classes.")
                if d["below_75_subjects"]:
                    speech_parts.append(f"Attention is needed in {', '.join(d['below_75_subjects'][:2])}.")

        # Intent 5: Improvement plan
        elif any(k in q for k in ["improvement plan", "study plan", "7-day", "7 day", "weekly plan", "schedule", "how can i improve", "action plan"]):
            res = call_tool("generate_improvement_plan")
            plan = res["data"]
            lines.append(f"### {plan['title']}")
            if plan.get("baseline_score") is not None and plan.get("target_score") is not None:
                lines.append(f"- **Target:** Lift **{plan['focus_subject']}** from `{plan['baseline_score']}%` → `{plan['target_score']:.0f}%`")
            for day in plan["weekly_plan"]:
                lines.append(f"- **Day {day['day']} ({day['focus']}):** {day['task']} *(Outcome: {day['measurable_outcome']})*")
            speech_parts.append(
                f"I built a 7-day improvement plan focused on {plan['focus_subject']}. You can convert any recommendation directly into a trackable goal."
            )

        # Intent 6: Weak subjects / attention needed
        elif any(k in q for k in ["weak", "attention", "struggling", "lowest", "focus on", "worst", "problem", "theory", "practical"]):
            res = call_tool("identify_weak_subjects")
            d = res["data"]
            lines.append("### Priority Improvement Areas")
            if d["weak_subjects"]:
                for ws in d["weak_subjects"]:
                    lines.append(f"- **{ws['subject']}** (`{ws['average']}%`, Grade `{ws['grade']}`) — {ws['gap_vs_mean']:+.1f} pts vs your mean")
                speech_parts.append(
                    f"Your top priority subject is {d['weak_subjects'][0]['subject']} at {d['weak_subjects'][0]['average']} percent."
                )
            else:
                lines.append("- No subjects are currently flagged below your weak threshold! Maintain consistency across core modules.")
                speech_parts.append("None of your subjects are currently flagged as weak.")
            if d["weak_topics"]:
                lines.append("\n**Weak Topics:**")
                for wt in d["weak_topics"][:3]:
                    lines.append(f"- **{wt['topic']}** ({wt['subject']}): `{wt['average']}%`")
            if d["decline_alerts"]:
                lines.append("\n**Decline Alerts:**")
                for da in d["decline_alerts"]:
                    lines.append(f"- **{da['subject']}**: slope `{da['trend_slope']}` pts/assessment")

        # Intent 7: Full academic performance overview (default smart route)
        else:
            perf_res = call_tool("get_academic_performance")
            weak_res = call_tool("identify_weak_subjects")
            d = perf_res["data"]
            s = d["summary"]
            lines.append("### Academic Intelligence Summary")
            if s["overall_score"] is None:
                lines.append("- **Overall Score:** Insufficient assessment records yet. Complete a diagnostic quiz to establish your baseline.")
                speech_parts.append("You don't have enough assessment records yet. Complete a diagnostic quiz to build your baseline.")
            else:
                lines.append(f"- **Overall Weighted Score:** `{s['overall_score']}%` (Grade **{s['grade']}**, Confidence: {s['confidence']})")
                if s["consistency_index"] is not None:
                    lines.append(f"- **Consistency Index:** `{s['consistency_index']}/100` ({s['consistency_band'].replace('_', ' ').title()})")
                if s["attendance_percent"] is not None:
                    lines.append(f"- **Attendance:** `{s['attendance_percent']}%`")
                if d["strong_subjects"]:
                    lines.append(f"- **Strongest Area:** **{d['strong_subjects'][0]['subject']}** (`{d['strong_subjects'][0]['average']}%`)")
                if weak_res["data"]["weak_subjects"]:
                    ws = weak_res["data"]["weak_subjects"][0]
                    lines.append(f"- **Top Focus Area:** **{ws['subject']}** (`{ws['average']}%`)")
                if d.get("cluster"):
                    lines.append(f"- **Pattern Cluster:** {d['cluster']['label']}")
                ml_risk = d.get("ml_risk") or {}
                if ml_risk.get("risk_probability") is not None:
                    lines.append(f"- **Early-Warning Risk Signal:** `{ml_risk['risk_probability']*100:.1f}%` ({ml_risk['risk_tier'].title()} — probabilistic indicator)")
                speech_parts.append(
                    f"Your overall weighted academic score is {s['overall_score']} percent, grade {s['grade']}."
                )
                if weak_res["data"]["weak_subjects"]:
                    speech_parts.append(
                        f"Your highest priority area is {weak_res['data']['weak_subjects'][0]['subject']}."
                    )

        return {
            "content": "\n".join(lines),
            "speech_summary": " ".join(speech_parts) or _strip_markdown("\n".join(lines)),
            "mode": "builtin_agentic_engine",
            "model": "studentos-agent-v1",
            "tool_calls": tool_trace,
            "pending_action": pending_action,
            "report_link": report_link,
            "navigation_target": None,
        }
