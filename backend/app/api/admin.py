from collections import defaultdict
from datetime import date, datetime, timezone
import csv
import hashlib
import io
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.ranking import build_faculty_student_rankings, invalidate_ranking_cache
from app.core.constants import can_manage_role
from app.core.deps import get_authorized_student_ids, require_roles
from app.database.session import get_db
from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    AuditLog,
    Department,
    FacultyAssignment,
    FacultyIntervention,
    ImportBatch,
    RefreshToken,
    Role,
    Student,
    Subject,
    User,
)
from app.services.audit import write_audit
from app.services.importer import import_dataset

router = APIRouter(prefix="/api/admin", tags=["admin"])

CSV_TEMPLATE = (
    "student_code,subject_code,assessment_name,assessment_type,max_marks,marks_obtained,academic_session,attended,conducted\n"
    "STU0001,CS501,Midterm Exam,theory,100,82,2025-26-odd,36,40\n"
)


class SuspendRequest(BaseModel):
    suspend: bool


class ApprovalRequest(BaseModel):
    status: str  # approved | rejected
    reason: str | None = None


class FacultyAssignmentCreate(BaseModel):
    faculty_user_id: int
    department_id: int
    semester: int | None = Field(default=None, ge=1, le=8)
    subject_id: int | None = None
    academic_session: str | None = "2025-26-odd"


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    admin: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not can_manage_role(admin.role.name, user.role.name):
        raise HTTPException(status_code=403, detail="Insufficient privileges to update approval for this account")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    if not can_manage_role(admin.role.name, user.role.name):
        raise HTTPException(status_code=403, detail="Insufficient privileges to delete this account")

    write_audit(db, admin.id, "delete_user", "user", f"Deleted user {user.email}")
    if user.student:
        user.student.user_id = None
    db.query(AuditLog).filter(AuditLog.user_id == user.id).update({"user_id": None})
    db.query(ImportBatch).filter(ImportBatch.user_id == user.id).update({"user_id": None})
    db.query(FacultyIntervention).filter(FacultyIntervention.faculty_user_id == user.id).update({"faculty_user_id": None})
    db.query(RefreshToken).filter(RefreshToken.user_id == user.id).delete()
    db.query(FacultyAssignment).filter(FacultyAssignment.faculty_user_id == user.id).delete()
    db.delete(user)
    db.commit()
    return {"success": True, "message": f"User {user.full_name} deleted successfully"}


@router.patch("/users/{user_id}/suspend")
def toggle_user_suspend(
    user_id: int,
    payload: SuspendRequest,
    admin: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not can_manage_role(admin.role.name, user.role.name):
        raise HTTPException(status_code=403, detail="Insufficient privileges to update approval for this account")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot suspend your own account")
    if not can_manage_role(admin.role.name, user.role.name):
        raise HTTPException(status_code=403, detail="Insufficient privileges to modify this account")

    user.is_active = not payload.suspend
    if payload.suspend:
        db.query(RefreshToken).filter(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).update(
            {"revoked_at": datetime.now(timezone.utc).replace(tzinfo=None)}
        )
    action = "suspend" if payload.suspend else "activate"
    write_audit(db, admin.id, f"{action}_user", "user", f"{action.title()}d user {user.email}")
    db.commit()
    return {
        "success": True,
        "message": f"User {user.full_name} {'suspended' if payload.suspend else 'activated'} successfully",
        "is_active": user.is_active,
    }


@router.patch("/users/{user_id}/approval")
def update_user_approval(
    user_id: int,
    payload: ApprovalRequest,
    admin: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    if payload.status not in {"approved", "rejected"}:
        raise HTTPException(status_code=400, detail="Status must be 'approved' or 'rejected'")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not can_manage_role(admin.role.name, user.role.name):
        raise HTTPException(status_code=403, detail="Insufficient privileges to update approval for this account")
    user.approval_status = payload.status
    user.is_approved = payload.status == "approved"
    user.approved_by = admin.id
    user.approved_at = datetime.now(timezone.utc)
    user.rejection_reason = payload.reason if payload.status == "rejected" else None
    write_audit(db, admin.id, f"approval_{payload.status}", "user", f"{user.email} -> {payload.status}")
    db.commit()
    return {
        "success": True,
        "approval_status": user.approval_status,
        "is_approved": user.is_approved,
    }


@router.get("/users")
def list_users(user: User = Depends(require_roles("college_admin", "system_admin")), db: Session = Depends(get_db)):
    rows = db.query(User).order_by(User.id.asc()).all()
    return [
        {
            "id": item.id,
            "email": item.email,
            "full_name": item.full_name,
            "role": item.role.name,
            "is_active": item.is_active,
            "is_approved": item.is_approved,
            "approval_status": item.approval_status,
        }
        for item in rows
    ]


@router.get("/faculty-assignments")
def list_faculty_assignments(
    user: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    rows = db.query(FacultyAssignment).order_by(FacultyAssignment.id.desc()).all()
    users_map = {u.id: u for u in db.query(User).all()}
    depts_map = {d.id: d.name for d in db.query(Department).all()}
    subjs_map = {s.id: f"{s.code} · {s.name}" for s in db.query(Subject).all()}
    return [
        {
            "id": r.id,
            "faculty_user_id": r.faculty_user_id,
            "faculty_name": users_map[r.faculty_user_id].full_name if r.faculty_user_id in users_map else "Unknown",
            "faculty_email": users_map[r.faculty_user_id].email if r.faculty_user_id in users_map else "",
            "department_id": r.department_id,
            "department_name": depts_map.get(r.department_id, "Unknown"),
            "subject_id": r.subject_id,
            "subject_label": subjs_map.get(r.subject_id, "All Subjects") if r.subject_id else "All Subjects",
            "semester": r.semester,
            "academic_session": r.academic_session,
        }
        for r in rows
    ]


@router.post("/faculty-assignments")
def create_faculty_assignment(
    payload: FacultyAssignmentCreate,
    admin: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    fac = db.query(User).filter(User.id == payload.faculty_user_id).one_or_none()
    if fac is None or fac.role.name != "faculty":
        raise HTTPException(status_code=400, detail="Target user must exist and have role 'faculty'")
    dept = db.query(Department).filter(Department.id == payload.department_id).one_or_none()
    if dept is None:
        raise HTTPException(status_code=400, detail="Department not found")
    if payload.subject_id is not None:
        if db.query(Subject.id).filter(Subject.id == payload.subject_id).first() is None:
            raise HTTPException(status_code=400, detail="Subject not found")

    dup = (
        db.query(FacultyAssignment)
        .filter(
            FacultyAssignment.faculty_user_id == payload.faculty_user_id,
            FacultyAssignment.department_id == payload.department_id,
            FacultyAssignment.subject_id == payload.subject_id,
            FacultyAssignment.semester == payload.semester,
            FacultyAssignment.academic_session == payload.academic_session,
        )
        .first()
    )
    if dup:
        return {"id": dup.id, "duplicate": True, "message": "Assignment already exists"}

    row = FacultyAssignment(
        faculty_user_id=payload.faculty_user_id,
        department_id=payload.department_id,
        subject_id=payload.subject_id,
        semester=payload.semester,
        academic_session=payload.academic_session,
    )
    db.add(row)
    write_audit(db, admin.id, "create_faculty_assignment", "rbac", f"{fac.email} -> {dept.name} (Sem {payload.semester or 'All'})")
    db.commit()
    db.refresh(row)
    return {"id": row.id, "created": True, "message": "Faculty assignment added"}


@router.delete("/faculty-assignments/{assignment_id}")
def delete_faculty_assignment(
    assignment_id: int,
    admin: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    row = db.query(FacultyAssignment).filter(FacultyAssignment.id == assignment_id).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    db.delete(row)
    write_audit(db, admin.id, "delete_faculty_assignment", "rbac", f"Removed assignment #{assignment_id}")
    db.commit()
    return {"deleted": True}


@router.get("/roles")
def roles(user: User = Depends(require_roles("system_admin")), db: Session = Depends(get_db)):
    return [{"id": item.id, "name": item.name} for item in db.query(Role).all()]


@router.get("/audit")
def audit(user: User = Depends(require_roles("system_admin")), db: Session = Depends(get_db)):
    rows = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(200).all()
    return [
        {
            "id": item.id,
            "user_id": item.user_id,
            "action": item.action,
            "entity": item.entity,
            "details": item.details,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in rows
    ]


@router.post("/import/csv")
def import_csv(
    user: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    dataset_dir = Path(__file__).resolve().parents[3] / "dataset"
    if not dataset_dir.exists():
        raise HTTPException(status_code=400, detail="dataset directory was not found")
    result = import_dataset(db, dataset_dir, user_id=user.id)
    write_audit(db, user.id, "import_csv", "dataset", str(result.get("status")))
    db.commit()
    invalidate_ranking_cache()
    return result


@router.get("/import/template")
def download_csv_template(user: User = Depends(require_roles("college_admin", "system_admin"))):
    return PlainTextResponse(
        content=CSV_TEMPLATE,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="student_os_marks_template.csv"'},
    )


@router.post("/import/upload")
async def import_upload(
    file: UploadFile = File(...),
    user: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    """Parse, validate, and upsert a single CSV of assessment marks and optional attendance."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are supported.")
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="CSV file exceeds 2 MB limit.")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded.")

    reader = csv.DictReader(io.StringIO(text))
    required_cols = {"student_code", "subject_code", "assessment_name", "max_marks", "marks_obtained", "academic_session"}
    if not reader.fieldnames or not required_cols.issubset({c.strip() for c in reader.fieldnames}):
        raise HTTPException(
            status_code=400,
            detail=f"Missing required columns. Expected: {', '.join(sorted(required_cols))}",
        )

    students_map = {s.student_code: s for s in db.query(Student).all()}
    subjects_map = {s.code: s for s in db.query(Subject).all()}

    imported_marks = 0
    updated_marks = 0
    imported_attendance = 0
    errors: list[str] = []

    for row_num, row in enumerate(reader, start=2):
        sc = (row.get("student_code") or "").strip()
        subc = (row.get("subject_code") or "").strip()
        aname = (row.get("assessment_name") or "").strip()
        atype = (row.get("assessment_type") or "theory").strip().lower() or "theory"
        sess = (row.get("academic_session") or "2025-26-odd").strip()

        stu = students_map.get(sc)
        if not stu:
            errors.append(f"Row {row_num}: Unknown student_code '{sc}'")
            continue
        subj = subjects_map.get(subc)
        if not subj:
            errors.append(f"Row {row_num}: Unknown subject_code '{subc}'")
            continue
        if not aname:
            errors.append(f"Row {row_num}: Missing assessment_name")
            continue

        try:
            max_m = float(row.get("max_marks") or 0)
            obt = float(row.get("marks_obtained") or 0)
            if max_m <= 0 or obt < 0 or obt > max_m:
                raise ValueError("Marks out of bounds")
        except ValueError:
            errors.append(f"Row {row_num}: Invalid marks ({row.get('marks_obtained')}/{row.get('max_marks')})")
            continue

        assmt = (
            db.query(Assessment)
            .filter(Assessment.subject_id == subj.id, Assessment.name == aname, Assessment.academic_session == sess)
            .first()
        )
        if assmt is None:
            assmt = Assessment(
                subject_id=subj.id,
                name=aname,
                assessment_type=atype,
                max_marks=max_m,
                scheduled_at=date.today(),
                academic_session=sess,
            )
            db.add(assmt)
            db.flush()

        existing_res = (
            db.query(AssessmentResult)
            .filter(AssessmentResult.assessment_id == assmt.id, AssessmentResult.student_id == stu.id)
            .first()
        )
        if existing_res:
            existing_res.marks_obtained = obt
            existing_res.recorded_at = date.today()
            updated_marks += 1
        else:
            db.add(AssessmentResult(assessment_id=assmt.id, student_id=stu.id, marks_obtained=obt, recorded_at=date.today()))
            imported_marks += 1

        att_raw = (row.get("attended") or "").strip()
        cond_raw = (row.get("conducted") or "").strip()
        if att_raw and cond_raw:
            try:
                attended = int(att_raw)
                conducted = int(cond_raw)
                if conducted > 0 and 0 <= attended <= conducted:
                    att_row = (
                        db.query(AttendanceSummary)
                        .filter(
                            AttendanceSummary.student_id == stu.id,
                            AttendanceSummary.subject_id == subj.id,
                            AttendanceSummary.academic_session == sess,
                        )
                        .first()
                    )
                    if att_row:
                        att_row.attended = attended
                        att_row.conducted = conducted
                    else:
                        db.add(
                            AttendanceSummary(
                                student_id=stu.id,
                                subject_id=subj.id,
                                academic_session=sess,
                                attended=attended,
                                conducted=conducted,
                            )
                        )
                    imported_attendance += 1
            except ValueError:
                errors.append(f"Row {row_num}: Invalid attendance values ({att_raw}/{cond_raw})")

    content_hash = hashlib.sha256(raw).hexdigest()
    status_label = "completed" if not errors else "completed_with_warnings"
    existing_batch = db.query(ImportBatch).filter(ImportBatch.content_hash == content_hash).first()
    summary_text = f"marks_new={imported_marks}, marks_updated={updated_marks}, attendance={imported_attendance}, errors={len(errors)}"
    if existing_batch is None:
        db.add(
            ImportBatch(
                user_id=user.id,
                source_path=f"upload:{file.filename}",
                content_hash=content_hash,
                status=status_label,
                row_counts=summary_text,
            )
        )
    else:
        existing_batch.status = status_label
        existing_batch.row_counts = summary_text

    write_audit(
        db,
        user.id,
        "import_csv_upload",
        "csv",
        f"{file.filename}: +{imported_marks} new, {updated_marks} updated, {imported_attendance} attendance, {len(errors)} errors",
    )
    db.commit()
    invalidate_ranking_cache()
    return {
        "status": status_label,
        "filename": file.filename,
        "imported_marks": imported_marks,
        "updated_marks": updated_marks,
        "imported_attendance": imported_attendance,
        "error_count": len(errors),
        "errors": errors[:20],
    }


@router.get("/import/history")
def import_history(
    user: User = Depends(require_roles("college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    rows = db.query(ImportBatch).order_by(ImportBatch.created_at.desc()).all()
    return [
        {
            "id": item.id,
            "status": item.status,
            "source_path": item.source_path,
            "row_counts": item.row_counts,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in rows
    ]


@router.get("/faculty-students")
def get_faculty_student_rankings(
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
    db: Session = Depends(get_db),
):
    allowed_ids = get_authorized_student_ids(db, user)
    return build_faculty_student_rankings(db, allowed_student_ids=allowed_ids)
