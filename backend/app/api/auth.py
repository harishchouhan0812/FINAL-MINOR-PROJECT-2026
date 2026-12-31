from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from jwt import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import ACCESS_COOKIE_NAME, get_current_user, oauth2_scheme
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.database.session import get_db
from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    CareerPath,
    Department,
    LearningActivity,
    RefreshToken,
    RevokedToken,
    Role,
    Student,
    StudentGoal,
    StudentProfile,
    Subject,
    User,
)
from app.schemas import LoginRequest, RegisterRequest
from app.services.audit import write_audit

router = APIRouter(prefix="/api/auth", tags=["auth"])
REFRESH_COOKIE_NAME = "studentos_refresh_token"


class RefreshRequest(BaseModel):
    refresh_token: str | None = None


def _user_payload(user: User) -> dict:
    student = user.student
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.name,
        "student_id": student.id if student else None,
    }


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.refresh_token_expire_days * 86400,
        path="/api/auth",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(REFRESH_COOKIE_NAME, path="/api/auth")


def _issue_session(db: Session, user: User, response: Response) -> dict:
    access_token = create_access_token(str(user.id), {"role": user.role.name})
    refresh_token, jti, expires_at = create_refresh_token(str(user.id))
    db.add(
        RefreshToken(
            user_id=user.id,
            jti=jti,
            token_hash=hash_token(refresh_token),
            expires_at=expires_at.replace(tzinfo=None),
        )
    )
    db.commit()
    _set_auth_cookies(response, access_token, refresh_token)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": _user_payload(user),
    }


@router.post("/register")
def register(payload: RegisterRequest, response: Response, db: Session = Depends(get_db)):
    email = payload.email.lower().strip()
    if db.query(User).filter(User.email == email).one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")
    if db.query(Student).filter(Student.student_code == payload.student_code.strip()).one_or_none():
        raise HTTPException(status_code=400, detail="Student ID already exists")

    dept = db.query(Department).filter(Department.id == payload.department_id).one_or_none()
    if dept is None:
        raise HTTPException(status_code=400, detail="Selected department does not exist")

    if payload.semester < 1 or payload.semester > 8:
        raise HTTPException(status_code=400, detail="Semester must be between 1 and 8")

    if payload.career_path_id is not None:
        if db.query(CareerPath).filter(CareerPath.id == payload.career_path_id).one_or_none() is None:
            raise HTTPException(status_code=400, detail="Selected career path does not exist")

    role = db.query(Role).filter(Role.name == "student").one()
    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        role_id=role.id,
        is_active=True,
        is_approved=True,
        approval_status="approved",
    )
    db.add(user)
    db.flush()
    student = Student(
        user_id=user.id,
        college_id=dept.college_id,
        department_id=dept.id,
        student_code=payload.student_code.strip(),
        semester=payload.semester,
    )
    db.add(student)
    db.flush()
    db.add(StudentProfile(student_id=student.id, career_path_id=payload.career_path_id))
    write_audit(db, user.id, "register", "user", f"Registered student {student.student_code}")
    return _issue_session(db, user, response)


@router.post("/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower().strip()).one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Your account has been suspended")

    if user.approval_status == "rejected":
        raise HTTPException(status_code=403, detail="Your account registration was rejected")

    if user.approval_status == "pending" or not user.is_approved:
        raise HTTPException(status_code=403, detail="Your account is pending administrator approval")

    return _issue_session(db, user, response)


@router.post("/refresh")
def refresh_session(
    request: Request,
    response: Response,
    payload: RefreshRequest | None = None,
    db: Session = Depends(get_db),
):
    raw_refresh = (payload.refresh_token if payload and payload.refresh_token else None) or request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Missing refresh token")
    try:
        decoded = decode_token(raw_refresh)
        if decoded.get("typ") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
        jti = decoded.get("jti")
        user_id = int(decoded.get("sub"))
    except (InvalidTokenError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    stored = (
        db.query(RefreshToken)
        .filter(RefreshToken.jti == jti, RefreshToken.user_id == user_id)
        .one_or_none()
    )
    if stored is None or stored.revoked_at is not None or stored.token_hash != hash_token(raw_refresh):
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")
    if stored.expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(status_code=401, detail="Refresh token expired")

    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="Account unavailable")

    stored.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
    return _issue_session(db, user, response)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    bearer_token: str | None = Depends(oauth2_scheme),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    token = bearer_token or request.cookies.get(ACCESS_COOKIE_NAME)
    if token:
        try:
            decoded = decode_token(token)
            jti = decoded.get("jti")
            exp_ts = decoded.get("exp")
            if jti and not db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first():
                exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc).replace(tzinfo=None) if exp_ts else None
                db.add(RevokedToken(jti=jti, expires_at=exp_dt))
        except InvalidTokenError:
            pass

    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_refresh:
        try:
            decoded_r = decode_token(raw_refresh)
            r_jti = decoded_r.get("jti")
            if r_jti:
                row = db.query(RefreshToken).filter(RefreshToken.jti == r_jti, RefreshToken.user_id == user.id).one_or_none()
                if row and row.revoked_at is None:
                    row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        except InvalidTokenError:
            pass

    db.commit()
    _clear_auth_cookies(response)
    return {"ok": True, "message": "Session revoked successfully."}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return _user_payload(user)


@router.get("/me/export")
def export_my_data(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """DPDP/GDPR data portability export for the authenticated user."""
    data: dict = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "user": _user_payload(user),
    }
    if user.student:
        s = user.student
        results = (
            db.query(Subject.code, Subject.name, Assessment.name, AssessmentResult.marks_obtained, Assessment.max_marks, Assessment.academic_session)
            .join(Assessment, Assessment.id == AssessmentResult.assessment_id)
            .join(Subject, Subject.id == Assessment.subject_id)
            .filter(AssessmentResult.student_id == s.id)
            .all()
        )
        attendance = (
            db.query(Subject.code, Subject.name, AttendanceSummary.academic_session, AttendanceSummary.attended, AttendanceSummary.conducted)
            .join(Subject, Subject.id == AttendanceSummary.subject_id)
            .filter(AttendanceSummary.student_id == s.id)
            .all()
        )
        goals = db.query(StudentGoal).filter(StudentGoal.student_id == s.id).all()
        activities = db.query(LearningActivity).filter(LearningActivity.student_id == s.id).all()
        data["student"] = {
            "student_code": s.student_code,
            "semester": s.semester,
            "department": s.department.name if s.department else None,
            "assessments": [
                {"subject_code": r[0], "subject": r[1], "assessment": r[2], "marks": r[3], "max_marks": r[4], "session": r[5]}
                for r in results
            ],
            "attendance": [
                {"subject_code": a[0], "subject": a[1], "session": a[2], "attended": a[3], "conducted": a[4]}
                for a in attendance
            ],
            "goals": [{"title": g.title, "status": g.status, "deadline": g.deadline.isoformat() if g.deadline else None} for g in goals],
            "activities": [{"type": act.activity_type, "title": act.title, "date": act.occurred_on.isoformat()} for act in activities],
        }
    write_audit(db, user.id, "data_export", "user", "User exported personal data archive")
    db.commit()
    return data


@router.delete("/me")
def deactivate_and_anonymize_me(
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Self-service DPDP/GDPR account deletion request (deactivates & revokes sessions)."""
    if user.role.name == "system_admin":
        raise HTTPException(status_code=400, detail="System admin accounts cannot be self-deleted.")
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    user.is_active = False
    user.full_name = "Deleted User"
    user.email = f"deleted-{user.id}-{int(now_naive.timestamp())}@deleted.local"
    if user.student and user.student.profile:
        user.student.profile.bio = None
        user.student.profile.personal_goals_text = None
        user.student.profile.profile_picture_url = None
        user.student.profile.rank_visibility = False
    db.query(RefreshToken).filter(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).update({"revoked_at": now_naive})
    write_audit(db, user.id, "self_delete_anonymize", "user", "User requested account deletion & anonymization")
    db.commit()
    _clear_auth_cookies(response)
    return {"deleted": True, "message": "Account deactivated, anonymized, and all sessions revoked."}
