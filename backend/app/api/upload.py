"""File upload endpoints for profile pictures and other assets."""

import io
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.orm import Session

from app.core.deps import get_current_student
from app.core.storage import get_storage
from app.database.session import get_db
from app.models import Student, StudentProfile

router = APIRouter(prefix="/api/upload", tags=["upload"])

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB
MAX_DIMENSION = 1024
Image.MAX_IMAGE_PIXELS = 25_000_000  # guard against decompression bombs


@router.post("/profile-picture")
async def upload_profile_picture(
    file: UploadFile = File(...),
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Upload a validated, sanitized (EXIF-stripped & re-encoded) profile picture."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")

    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"File too large. Maximum size: {MAX_FILE_SIZE / (1024 * 1024):.1f}MB",
        )

    # Re-encode through Pillow to verify image integrity and strip EXIF/GPS/polyglot payloads
    try:
        with Image.open(io.BytesIO(content)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB") if img.mode not in {"RGB", "RGBA"} else img
            img.thumbnail((MAX_DIMENSION, MAX_DIMENSION))
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=85, method=4)
            clean_bytes = buf.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid or safe image")

    storage = get_storage()
    if student.profile and student.profile.profile_picture_url:
        storage.delete_profile_picture(student.profile.profile_picture_url)

    unique_filename = f"{student.id}_{uuid.uuid4().hex[:10]}.webp"
    profile_url = storage.save_profile_picture(unique_filename, clean_bytes, content_type="image/webp")

    if not student.profile:
        profile = StudentProfile(student_id=student.id)
        db.add(profile)
        db.flush()
    else:
        profile = student.profile

    profile.profile_picture_url = profile_url
    db.commit()

    return {
        "success": True,
        "profile_picture_url": profile_url,
        "message": "Profile picture uploaded successfully",
    }


@router.delete("/profile-picture")
def delete_profile_picture(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    """Delete the current student's profile picture."""
    if not student.profile or not student.profile.profile_picture_url:
        raise HTTPException(status_code=404, detail="No profile picture found")

    get_storage().delete_profile_picture(student.profile.profile_picture_url)
    student.profile.profile_picture_url = None
    db.commit()

    return {"success": True, "message": "Profile picture deleted successfully"}
