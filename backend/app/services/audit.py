from sqlalchemy.orm import Session

from app.models import AuditLog


def write_audit(db: Session, user_id: int | None, action: str, entity: str | None = None, details: str | None = None) -> None:
    """Stage an AuditLog row in the caller's transaction so audit writes stay atomic."""
    db.add(AuditLog(user_id=user_id, action=action, entity=entity, details=details))
    db.flush()
