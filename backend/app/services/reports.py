"""Professional Automated PDF Report Generator using ReportLab & Matplotlib.

Generates downloadable, publication-grade PDF reports strictly from real
database records with embedded high-DPI charts, transparent formulas, and
explicit data-completeness / prediction disclaimers.
"""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import cm, mm  # noqa: E402
from reportlab.platypus import (  # noqa: E402
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy.orm import Session

from app.core.storage import get_storage
from app.intelligence import METHODOLOGY, build_improvement_plan, build_student_intelligence_profile
from app.models import GeneratedReport, Student, User
from app.services.audit import write_audit

TEAL = colors.HexColor("#0d9488")
DARK = colors.HexColor("#0f172a")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#f1f5f9")
BORDER = colors.HexColor("#cbd5e1")
AMBER = colors.HexColor("#d97706")
RED = colors.HexColor("#dc2626")
EMERALD = colors.HexColor("#059669")


def _styles():
    base = getSampleStyleSheet()
    return {
        "brand": ParagraphStyle("Brand", parent=base["Heading1"], fontSize=18, textColor=colors.white, spaceAfter=2, fontName="Helvetica-Bold"),
        "subtitle": ParagraphStyle("Sub", parent=base["Normal"], fontSize=9, textColor=colors.HexColor("#ccfbf1"), spaceAfter=0),
        "h2": ParagraphStyle("H2", parent=base["Heading2"], fontSize=12.5, textColor=DARK, spaceBefore=12, spaceAfter=5, fontName="Helvetica-Bold"),
        "body": ParagraphStyle("Body", parent=base["Normal"], fontSize=8.8, textColor=SLATE, leading=12.5, spaceAfter=4),
        "small": ParagraphStyle("Small", parent=base["Normal"], fontSize=7.4, textColor=colors.HexColor("#64748b"), leading=10),
        "kpi_val": ParagraphStyle("KpiVal", parent=base["Normal"], fontSize=14, textColor=DARK, fontName="Helvetica-Bold", alignment=1),
        "kpi_lbl": ParagraphStyle("KpiLbl", parent=base["Normal"], fontSize=7, textColor=SLATE, alignment=1),
    }


def _header_banner(title: str, subtitle: str, timestamp: str, st) -> Table:
    tbl = Table(
        [
            [
                Paragraph(f"STUDENT OS — {title}", st["brand"]),
                Paragraph(f"<font color='#ccfbf1' size='8'>Generated: {timestamp}</font>", ParagraphStyle("R", alignment=2)),
            ],
            [
                Paragraph(subtitle, st["subtitle"]),
                Paragraph("<font color='#99f6e4' size='7.5'>Understand Yourself. Improve Yourself.</font>", ParagraphStyle("R2", alignment=2)),
            ],
        ],
        colWidths=[12.2 * cm, 5.4 * cm],
    )
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), DARK),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, 0), 12),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 11),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, -1), (-1, -1), 3, TEAL),
    ]))
    return tbl


def _chart_subject_bars(subjects: list[dict[str, Any]]) -> io.BytesIO | None:
    if not subjects:
        return None
    names = [s["subject"][:18] for s in subjects]
    vals = [s["average"] for s in subjects]
    bar_colors = ["#dc2626" if v < 60 else ("#0d9488" if v >= 75 else "#d97706") for v in vals]

    fig, ax = plt.subplots(figsize=(7.2, 2.7), dpi=180)
    fig.patch.set_facecolor("white")
    bars = ax.bar(names, vals, color=bar_colors, width=0.58, edgecolor="none", zorder=3)
    ax.axhline(60, color="#dc2626", linestyle="--", linewidth=0.9, label="60% Benchmark", zorder=2)
    ax.axhline(75, color="#0d9488", linestyle=":", linewidth=0.9, label="75% Target", zorder=2)
    for bar, v in zip(bars, vals):
        ax.text(bar.get_x() + bar.get_width() / 2, v + 1.8, f"{v:.0f}%", ha="center", va="bottom", fontsize=7.5, fontweight="bold", color="#0f172a")
    ax.set_ylim(0, 108)
    ax.set_ylabel("Score (%)", fontsize=8, color="#475569")
    ax.set_title("Subject-wise Performance Breakdown", fontsize=9.5, fontweight="bold", color="#0f172a", pad=8)
    ax.grid(axis="y", color="#e2e8f0", linewidth=0.6, zorder=0)
    ax.tick_params(axis="x", labelsize=7.5, rotation=15, colors="#334155")
    ax.tick_params(axis="y", labelsize=7.5, colors="#334155")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#cbd5e1")
    ax.spines["bottom"].set_color("#cbd5e1")
    ax.legend(fontsize=6.8, loc="upper right", frameon=False, ncol=2)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def _chart_trend_and_sessions(trend: list[dict[str, Any]], sessions: list[dict[str, Any]]) -> io.BytesIO | None:
    if len(trend) < 2 and len(sessions) < 2:
        return None
    fig, axes = plt.subplots(1, 2 if (len(trend) >= 2 and len(sessions) >= 2) else 1, figsize=(7.2, 2.35), dpi=180)
    fig.patch.set_facecolor("white")
    if not isinstance(axes, (list, tuple)) and not hasattr(axes, "__len__"):
        axes = [axes]
    idx = 0
    if len(trend) >= 2:
        ax = axes[idx]
        idx += 1
        xs = list(range(1, len(trend) + 1))
        ys = [t["percent"] for t in trend]
        ax.plot(xs, ys, color="#0d9488", marker="o", linewidth=2, markersize=4, zorder=3)
        ax.fill_between(xs, ys, alpha=0.12, color="#0d9488")
        ax.set_ylim(0, 105)
        ax.set_title("Chronological Assessment Trend", fontsize=8.8, fontweight="bold", color="#0f172a")
        ax.set_xlabel("Assessment #", fontsize=7.5, color="#475569")
        ax.set_ylabel("Score %", fontsize=7.5, color="#475569")
        ax.grid(color="#e2e8f0", linewidth=0.5)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.tick_params(labelsize=7)
    if len(sessions) >= 2:
        ax = axes[idx]
        s_labels = [s["session"] for s in sessions]
        s_vals = [s["average"] or 0 for s in sessions]
        bars = ax.bar(s_labels, s_vals, color=["#6366f1", "#0d9488"][: len(s_vals)], width=0.5, zorder=3)
        for b, v in zip(bars, s_vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 1.8, f"{v:.1f}%", ha="center", fontsize=7.5, fontweight="bold")
        ax.set_ylim(0, 108)
        ax.set_title("Session-over-Session Comparison", fontsize=8.8, fontweight="bold", color="#0f172a")
        ax.set_ylabel("Weighted Avg %", fontsize=7.5, color="#475569")
        ax.grid(axis="y", color="#e2e8f0", linewidth=0.5)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.tick_params(labelsize=7)
    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def _chart_class_overview(risk_dist: list[dict[str, Any]], score_hist: list[dict[str, Any]]) -> io.BytesIO | None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.5), dpi=180)
    fig.patch.set_facecolor("white")

    labels = [r["tier"] for r in risk_dist if r["count"] > 0]
    counts = [r["count"] for r in risk_dist if r["count"] > 0]
    r_colors = [r["color"] for r in risk_dist if r["count"] > 0]
    if counts:
        ax1.bar(labels, counts, color=r_colors, width=0.55, zorder=3)
        for i, c in enumerate(counts):
            ax1.text(i, c + max(counts) * 0.03, str(c), ha="center", fontsize=7.5, fontweight="bold")
    ax1.set_title("Cohort Risk Distribution", fontsize=8.8, fontweight="bold", color="#0f172a")
    ax1.grid(axis="y", color="#e2e8f0", linewidth=0.5, zorder=0)
    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.tick_params(axis="x", labelsize=7, rotation=15)
    ax1.tick_params(axis="y", labelsize=7)

    if score_hist:
        ax2.bar([b["range"] for b in score_hist], [b["count"] for b in score_hist], color="#0d9488", width=0.6, zorder=3)
    ax2.set_title("Score Distribution Histogram", fontsize=8.8, fontweight="bold", color="#0f172a")
    ax2.set_ylabel("Students", fontsize=7.5, color="#475569")
    ax2.grid(axis="y", color="#e2e8f0", linewidth=0.5, zorder=0)
    ax2.spines["top"].set_visible(False)
    ax2.spines["right"].set_visible(False)
    ax2.tick_params(axis="x", labelsize=7)
    ax2.tick_params(axis="y", labelsize=7)

    plt.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf


def generate_student_report_pdf(db: Session, student: Student, created_by_user: User) -> GeneratedReport:
    """Build and persist a complete Student Academic Intelligence PDF report."""
    profile = build_student_intelligence_profile(db, student, include_ml=True, include_insights=True)
    plan = build_improvement_plan(db, student)

    now = datetime.now(timezone.utc)
    ts_str = now.strftime("%Y-%m-%d %H:%M UTC")
    file_name = f"student_report_{student.student_code}_{uuid.uuid4().hex[:6]}.pdf"
    pdf_buf = io.BytesIO()

    st = _styles()
    doc = SimpleDocTemplate(
        pdf_buf,
        pagesize=A4,
        leftMargin=1.6 * cm,
        rightMargin=1.6 * cm,
        topMargin=1.3 * cm,
        bottomMargin=1.4 * cm,
        title=f"STUDENT OS Report - {profile['student']['name']}",
    )
    elements: list[Any] = []

    elements.append(_header_banner("Academic Intelligence Report", f"{profile['student']['name']} ({profile['student']['student_code']})", ts_str, st))
    elements.append(Spacer(1, 10))

    # Student metadata strip
    meta_rows = [
        [
            Paragraph(f"<b>Department:</b> {profile['student']['department'] or 'N/A'}", st["body"]),
            Paragraph(f"<b>Semester:</b> {profile['student']['semester']}", st["body"]),
            Paragraph(f"<b>Session:</b> {profile['summary']['current_session'] or 'N/A'}", st["body"]),
        ],
        [
            Paragraph(f"<b>Career Target:</b> {profile['student']['career_path'] or 'Not set'}", st["body"]),
            Paragraph(f"<b>Data Completeness:</b> {profile['summary']['data_completeness_percent']}%", st["body"]),
            Paragraph(f"<b>Confidence:</b> {profile['summary']['confidence'].title()}", st["body"]),
        ],
    ]
    meta_tbl = Table(meta_rows, colWidths=[6.8 * cm, 5.2 * cm, 5.6 * cm])
    meta_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, BORDER),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(meta_tbl)
    elements.append(Spacer(1, 10))

    # KPI Cards
    s = profile["summary"]
    ml_risk = (profile.get("ml_analytics") or {}).get("risk") or {}
    overall_txt = f"{s['overall_score']}%" if s["overall_score"] is not None else "N/A"
    cons_txt = f"{s['consistency_index']}/100" if s["consistency_index"] is not None else "N/A"
    att_txt = f"{s['attendance_percent']}%" if s["attendance_percent"] is not None else "N/A"
    risk_txt = (ml_risk.get("risk_tier") or "N/A").replace("_", " ").title()

    kpi_tbl = Table(
        [
            [
                Paragraph(overall_txt, st["kpi_val"]),
                Paragraph(s["grade"], st["kpi_val"]),
                Paragraph(cons_txt, st["kpi_val"]),
                Paragraph(att_txt, st["kpi_val"]),
                Paragraph(risk_txt, st["kpi_val"]),
            ],
            [
                Paragraph("OVERALL SCORE", st["kpi_lbl"]),
                Paragraph("GRADE", st["kpi_lbl"]),
                Paragraph("CONSISTENCY", st["kpi_lbl"]),
                Paragraph("ATTENDANCE", st["kpi_lbl"]),
                Paragraph("RISK INDICATOR", st["kpi_lbl"]),
            ],
        ],
        colWidths=[3.52 * cm] * 5,
    )
    kpi_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
        ("BOX", (0, 0), (-1, -1), 0.8, TEAL),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.4, BORDER),
        ("TOPPADDING", (0, 0), (-1, 0), 8),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
    ]))
    elements.append(kpi_tbl)
    elements.append(Spacer(1, 10))

    # Subject Chart
    subj_buf = _chart_subject_bars(profile["subjects"])
    if subj_buf:
        elements.append(Image(subj_buf, width=17.2 * cm, height=6.4 * cm))
        elements.append(Spacer(1, 6))

    # Trend + Session Comparison Chart
    trend_buf = _chart_trend_and_sessions(profile["chronological_trend"], profile["semester_trends"])
    if trend_buf:
        elements.append(Image(trend_buf, width=17.2 * cm, height=5.5 * cm))
        elements.append(Spacer(1, 6))

    # Subject-wise table
    elements.append(Paragraph("Subject-wise Academic Breakdown", st["h2"]))
    if profile["subjects"]:
        s_rows = [["Subject", "Avg %", "Grade", "Status", "Theory", "Practical", "Attendance"]]
        for sub in profile["subjects"]:
            s_rows.append([
                sub["subject"][:32],
                f"{sub['average']}%",
                sub["grade"],
                sub["classification"].title(),
                f"{sub['theory_average']}%" if sub["theory_average"] is not None else "—",
                f"{sub['practical_average']}%" if sub["practical_average"] is not None else "—",
                f"{sub['attendance_percent']}%" if sub["attendance_percent"] is not None else "—",
            ])
        s_tbl = Table(s_rows, colWidths=[5.6 * cm, 1.8 * cm, 1.6 * cm, 2.5 * cm, 1.9 * cm, 2.0 * cm, 2.2 * cm])
        s_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), DARK),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 7.8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
            ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.append(s_tbl)
    else:
        elements.append(Paragraph("No recorded assessment data available for this student yet.", st["body"]))

    # Semester comparison & Attendance correlation
    sc = profile["semester_comparison"]
    elements.append(Paragraph("Semester Trend & Attendance Correlation", st["h2"]))
    if sc.get("available"):
        elements.append(Paragraph(
            f"<b>Semester Comparison:</b> {sc['previous_session']} ({sc['previous_average']}%) → "
            f"{sc['current_session']} ({sc['current_average']}%) · Change: <b>{sc['delta_points']:+.1f} pts ({sc['direction'].title()})</b>.",
            st["body"],
        ))
    else:
        elements.append(Paragraph(f"<b>Semester Comparison:</b> {sc.get('reason', 'Insufficient history.')}", st["body"]))

    corr = profile["attendance"]["correlation"]
    elements.append(Paragraph(f"<b>Attendance Correlation:</b> {corr['interpretation']} <i>({corr['disclaimer']})</i>", st["body"]))

    # ML Probabilistic Insights
    ml_info = profile.get("ml_analytics") or {}
    if ml_info.get("score_prediction") or ml_info.get("cluster"):
        elements.append(Paragraph("AI/ML Pattern Analysis (Probabilistic)", st["h2"]))
        parts = []
        if ml_risk.get("risk_probability") is not None:
            parts.append(f"<b>Early-Warning Risk Probability:</b> {ml_risk['risk_probability']*100:.1f}% ({ml_risk.get('model_name', 'ML')})")
        sp = ml_info.get("score_prediction")
        if sp:
            parts.append(f"<b>Projected Score Band:</b> {sp['predicted_score']}% (range {sp['range_low']}–{sp['range_high']}%, CV MAE ±{sp['cv_mae']} pts)")
        cl = ml_info.get("cluster")
        if cl:
            parts.append(f"<b>Academic Pattern Cluster:</b> {cl['label']} — {cl['description']}")
        elements.append(Paragraph("<br/>".join(parts), st["body"]))

    # Personalized 7-Day Improvement Plan
    elements.append(Paragraph("Personalized 7-Day Improvement Plan", st["h2"]))
    p_rows = [["Day", "Focus", "Actionable Task", "Target Outcome"]]
    for d in plan["weekly_plan"]:
        p_rows.append([
            f"Day {d['day']}",
            d["focus"][:20],
            Paragraph(d["task"], ParagraphStyle("Cell", fontSize=7.2, leading=9.5, textColor=DARK)),
            Paragraph(d["measurable_outcome"], ParagraphStyle("Cell2", fontSize=7.2, leading=9.5, textColor=TEAL)),
        ])
    p_tbl = Table(p_rows, colWidths=[1.4 * cm, 3.3 * cm, 8.7 * cm, 4.2 * cm])
    p_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), TEAL),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
        ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(p_tbl)
    elements.append(Spacer(1, 8))

    # Methodology & Disclaimer Footer
    elements.append(Paragraph("Transparent Scoring Methodology & Limitations", st["h2"]))
    elements.append(Paragraph(
        f"• <b>Overall Score:</b> {METHODOLOGY['overall_score']['formula']}<br/>"
        f"• <b>Consistency Index:</b> {METHODOLOGY['consistency_index']['formula']}<br/>"
        f"• <b>Disclaimer:</b> {profile['disclaimer']}",
        st["small"],
    ))

    doc.build(elements)
    stored_path = get_storage().save_report_pdf(file_name, pdf_buf.getvalue())

    report = GeneratedReport(
        report_type="student_performance",
        title=f"Performance Report — {profile['student']['name']} ({profile['summary']['current_session'] or 'Current'})",
        student_id=student.id,
        department_id=student.department_id,
        created_by_user_id=created_by_user.id,
        file_name=file_name,
        file_path=stored_path,
        metadata_json=json.dumps({
            "overall_score": s["overall_score"],
            "attendance_percent": s["attendance_percent"],
            "session": s["current_session"],
            "completeness_percent": s["data_completeness_percent"],
        }),
    )
    db.add(report)
    write_audit(db, created_by_user.id, "generate_student_report", "report", f"Generated PDF for student {student.student_code}")
    db.commit()
    db.refresh(report)
    return report


def generate_class_report_pdf(
    db: Session,
    created_by_user: User,
    overview_data: dict[str, Any],
    students: list[dict[str, Any]],
    department_id: int | None = None,
) -> GeneratedReport:
    """Build and persist a Faculty Cohort/Class Performance PDF report."""
    now = datetime.now(timezone.utc)
    ts_str = now.strftime("%Y-%m-%d %H:%M UTC")
    file_name = f"class_report_{uuid.uuid4().hex[:8]}.pdf"
    pdf_buf = io.BytesIO()

    st = _styles()
    doc = SimpleDocTemplate(
        pdf_buf,
        pagesize=A4,
        leftMargin=1.6 * cm,
        rightMargin=1.6 * cm,
        topMargin=1.3 * cm,
        bottomMargin=1.4 * cm,
        title="STUDENT OS Class Performance Report",
    )
    elements: list[Any] = []

    kpis = overview_data["kpis"]
    elements.append(_header_banner("Faculty Cohort Report", f"Prepared for {created_by_user.full_name} · {kpis['total_students']} Students", ts_str, st))
    elements.append(Spacer(1, 10))

    kpi_tbl = Table(
        [
            [
                Paragraph(f"{kpis['avg_performance']}%", st["kpi_val"]),
                Paragraph(f"{kpis['avg_attendance']}%", st["kpi_val"]),
                Paragraph(str(kpis["at_risk_count"]), st["kpi_val"]),
                Paragraph(str(kpis.get("insufficient_data_count", 0)), st["kpi_val"]),
                Paragraph(f"{kpis['pass_rate']}%", st["kpi_val"]),
            ],
            [
                Paragraph("COHORT AVG", st["kpi_lbl"]),
                Paragraph("AVG ATTENDANCE", st["kpi_lbl"]),
                Paragraph("AT-RISK", st["kpi_lbl"]),
                Paragraph("NO DATA", st["kpi_lbl"]),
                Paragraph("ON-TRACK RATE", st["kpi_lbl"]),
            ],
        ],
        colWidths=[3.52 * cm] * 5,
    )
    kpi_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, TEAL),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.4, BORDER),
        ("TOPPADDING", (0, 0), (-1, 0), 8),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
    ]))
    elements.append(kpi_tbl)
    elements.append(Spacer(1, 10))

    # Build score histogram
    buckets = {"0-44%": 0, "45-59%": 0, "60-74%": 0, "75-84%": 0, "85-100%": 0}
    for s_row in students:
        if s_row.get("overall_percentage") is None:
            continue
        p = float(s_row["overall_percentage"])
        if p < 45:
            buckets["0-44%"] += 1
        elif p < 60:
            buckets["45-59%"] += 1
        elif p < 75:
            buckets["60-74%"] += 1
        elif p < 85:
            buckets["75-84%"] += 1
        else:
            buckets["85-100%"] += 1
    hist_list = [{"range": k, "count": v} for k, v in buckets.items()]

    chart_buf = _chart_class_overview(overview_data.get("risk_distribution", []), hist_list)
    if chart_buf:
        elements.append(Image(chart_buf, width=17.2 * cm, height=6.0 * cm))
        elements.append(Spacer(1, 6))

    # Department breakdown table
    dept_rows = overview_data.get("department_breakdown", [])
    if dept_rows:
        elements.append(Paragraph("Department Summary", st["h2"]))
        d_data = [["Department", "Students", "Avg Score", "Avg Attendance", "At-Risk"]]
        for d in dept_rows:
            d_data.append([d["department"], str(d["students"]), f"{d['avg_performance']}%", f"{d['avg_attendance']}%", str(d["at_risk_count"])])
        d_tbl = Table(d_data, colWidths=[7.4 * cm, 2.2 * cm, 2.6 * cm, 3.0 * cm, 2.4 * cm])
        d_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), DARK),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
            ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.append(d_tbl)

    # Priority support students
    priority_students = [s_row for s_row in students if s_row.get("at_risk")][:25]
    elements.append(Paragraph(f"Students Requiring Academic Support (Top {len(priority_students)})", st["h2"]))
    if priority_students:
        p_rows = [["Code", "Student", "Dept", "Sem", "Score", "Attendance", "Tier"]]
        for s_row in priority_students:
            p_rows.append([
                s_row["student_code"],
                s_row["student_name"][:24],
                s_row["department_name"][:14],
                str(s_row["semester"]),
                f"{s_row['overall_percentage']}%" if s_row["overall_percentage"] is not None else "N/A",
                f"{s_row['attendance_percentage']}%" if s_row["attendance_percentage"] is not None else "N/A",
                s_row["risk_tier"].title(),
            ])
        p_tbl = Table(p_rows, colWidths=[2.3 * cm, 4.4 * cm, 3.0 * cm, 1.3 * cm, 2.0 * cm, 2.3 * cm, 2.3 * cm])
        p_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), RED),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 7.4),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
            ("ALIGN", (3, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ]))
        elements.append(p_tbl)
    else:
        elements.append(Paragraph("No students currently flagged at-risk in this authorized cohort.", st["body"]))

    elements.append(Spacer(1, 8))
    elements.append(Paragraph(
        f"ML Engine: {overview_data['ml_engine']['model_name']} (CV F1={overview_data['ml_engine']['f1_score']}). "
        "Private student reflections and AI assistant chats are strictly excluded from cohort reports. "
        "Risk indicators are probabilistic support signals, not guaranteed outcomes.",
        st["small"],
    ))

    doc.build(elements)
    stored_path = get_storage().save_report_pdf(file_name, pdf_buf.getvalue())

    report = GeneratedReport(
        report_type="class_performance",
        title=f"Cohort Performance Report ({kpis['total_students']} students)",
        student_id=None,
        department_id=department_id,
        created_by_user_id=created_by_user.id,
        file_name=file_name,
        file_path=stored_path,
        metadata_json=json.dumps({"total_students": kpis["total_students"], "at_risk_count": kpis["at_risk_count"]}),
    )
    db.add(report)
    write_audit(db, created_by_user.id, "generate_class_report", "report", f"Generated cohort PDF ({kpis['total_students']} students)")
    db.commit()
    db.refresh(report)
    return report
