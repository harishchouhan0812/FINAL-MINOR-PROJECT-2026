import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.faculty import compute_scoped_overview
from app.api.ranking import build_faculty_student_rankings
from app.core.deps import (
    ensure_staff_can_access_student,
    get_authorized_student_ids,
    get_current_student,
    get_current_user,
    require_roles,
)
from app.core.storage import get_storage
from app.database.session import get_db
from app.models import GeneratedReport, Student, User
from app.services.reports import generate_class_report_pdf, generate_student_report_pdf

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _serialize_report(r: GeneratedReport) -> dict:
    meta = {}
    if r.metadata_json:
        try:
            meta = json.loads(r.metadata_json)
        except json.JSONDecodeError:
            meta = {}
    return {
        "id": r.id,
        "report_type": r.report_type,
        "title": r.title,
        "student_id": r.student_id,
        "department_id": r.department_id,
        "file_name": r.file_name,
        "download_url": f"/api/reports/{r.id}/download",
        "metadata": meta,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("")
def list_my_reports(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role.name == "student" and user.student:
        rows = (
            db.query(GeneratedReport)
            .filter(GeneratedReport.student_id == user.student.id)
            .order_by(GeneratedReport.created_at.desc())
            .limit(25)
            .all()
        )
    elif user.role.name in {"college_admin", "system_admin"}:
        rows = db.query(GeneratedReport).order_by(GeneratedReport.created_at.desc()).limit(50).all()
    else:
        rows = (
            db.query(GeneratedReport)
            .filter(GeneratedReport.created_by_user_id == user.id)
            .order_by(GeneratedReport.created_at.desc())
            .limit(50)
            .all()
        )
    return [_serialize_report(r) for r in rows]


@router.post("/student/me")
def create_my_student_report(
    student: Student = Depends(get_current_student),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = generate_student_report_pdf(db, student, user)
    return _serialize_report(report)


@router.post("/student/{student_id}")
def create_staff_student_report(
    student_id: int,
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    student = db.query(Student).filter(Student.id == student_id).one_or_none()
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")
    ensure_staff_can_access_student(db, user, student)
    report = generate_student_report_pdf(db, student, user)
    return _serialize_report(report)


@router.post("/class")
def create_class_report(
    department_id: int | None = None,
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    allowed_ids = get_authorized_student_ids(db, user)
    students = build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)
    if department_id is not None:
        students = [s for s in students if s["department_id"] == department_id]
    overview_data = compute_scoped_overview(db, students)
    report = generate_class_report_pdf(db, user, overview_data, students, department_id=department_id)
    return _serialize_report(report)


@router.get("/{report_id}/download")
def download_report(
    report_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = db.query(GeneratedReport).filter(GeneratedReport.id == report_id).one_or_none()
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")

    if user.role.name == "student":
        if not user.student or report.student_id != user.student.id:
            raise HTTPException(status_code=403, detail="Not authorized to download this report")
    elif user.role.name == "faculty":
        if report.report_type == "student_performance" and report.student_id is not None:
            stu = db.query(Student).filter(Student.id == report.student_id).one_or_none()
            if stu:
                ensure_staff_can_access_student(db, user, stu)
        elif report.created_by_user_id != user.id:
            raise HTTPException(status_code=403, detail="Not authorized to download this cohort report")

    pdf_bytes = get_storage().read_report_pdf(report.file_path)
    if pdf_bytes is None:
        raise HTTPException(status_code=404, detail="Report file is missing on server")

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{report.file_name}"'},
    )
