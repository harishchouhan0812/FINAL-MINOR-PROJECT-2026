from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt import InvalidTokenError
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.database.session import get_db
from app.models import FacultyAssignment, RevokedToken, Student, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)
ACCESS_COOKIE_NAME = "studentos_access_token"


def get_current_user(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    credentials_error = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials")
    token = bearer_token or request.cookies.get(ACCESS_COOKIE_NAME)
    if not token:
        raise credentials_error
    try:
        payload = decode_token(token)
        if payload.get("typ") not in (None, "access"):
            raise credentials_error
        jti = payload.get("jti")
        if jti and db.query(RevokedToken.id).filter(RevokedToken.jti == jti).first() is not None:
            raise credentials_error
        user_id = int(payload.get("sub"))
    except (InvalidTokenError, TypeError, ValueError):
        raise credentials_error
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).one_or_none()
    if user is None:
        raise credentials_error
    if user.approval_status == "rejected":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account registration was rejected")
    return user


def require_roles(*roles: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role.name not in roles:
            raise HTTPException(status_code=403, detail="Not authorized for this resource")
        return user

    return checker


def get_current_student(
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> Student:
    student = db.query(Student).filter(Student.user_id == user.id).one_or_none()
    if student is None:
        raise HTTPException(status_code=404, detail="Student profile is not linked to this account")
    return student


def get_authorized_department_ids(db: Session, user: User) -> set[int] | None:
    """Return allowed department IDs for faculty, or None for institution-wide admin access.

    Fail-closed: faculty users without any FacultyAssignment receive an empty set.
    """
    if user.role.name in {"college_admin", "system_admin"}:
        return None
    if user.role.name != "faculty":
        return set()
    rows = db.query(FacultyAssignment).filter(FacultyAssignment.faculty_user_id == user.id).all()
    return {r.department_id for r in rows}


def get_authorized_student_ids(db: Session, user: User) -> set[int] | None:
    """Return allowed student IDs for faculty based on FacultyAssignment (dept + optional semester).

    Returns None for college_admin/system_admin (unrestricted access).
    """
    if user.role.name in {"college_admin", "system_admin"}:
        return None
    if user.role.name != "faculty":
        return set()
    assignments = db.query(FacultyAssignment).filter(FacultyAssignment.faculty_user_id == user.id).all()
    if not assignments:
        return set()

    allowed: set[int] = set()
    for a in assignments:
        q = db.query(Student.id).filter(Student.department_id == a.department_id)
        if a.semester is not None:
            q = q.filter(Student.semester == a.semester)
        for (sid,) in q.all():
            allowed.add(sid)
    return allowed


def ensure_staff_can_access_student(db: Session, user: User, student: Student) -> None:
    allowed = get_authorized_student_ids(db, user)
    if allowed is None:
        return
    if student.id not in allowed:
        raise HTTPException(status_code=403, detail="You are not authorized to access this student's records")
