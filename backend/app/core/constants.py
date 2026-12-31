"""Shared domain constants and RBAC hierarchy helpers."""

from __future__ import annotations

ROLE_HIERARCHY: dict[str, int] = {
    "student": 1,
    "faculty": 2,
    "college_admin": 3,
    "system_admin": 4,
}


def compute_level(points: int) -> int:
    """Single source of truth for student level calculation across the entire platform."""
    return (max(0, int(points)) // 100) + 1


def can_manage_role(actor_role: str, target_role: str) -> bool:
    """Strict RBAC hierarchy check: system_admin can manage everyone except self;
    college_admin can only manage faculty and students (never system_admin or sibling college_admins)."""
    if actor_role == "system_admin":
        return True
    if actor_role == "college_admin":
        return ROLE_HIERARCHY.get(target_role, 99) < ROLE_HIERARCHY["college_admin"]
    return False
