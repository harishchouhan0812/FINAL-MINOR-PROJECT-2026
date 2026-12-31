import logging
import threading
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.ranking import invalidate_ranking_cache
from app.core.deps import get_current_student, require_roles
from app.database.session import get_db
from app.intelligence import build_student_intelligence_profile
from app.models import Student, User
from ml_service.predict import get_predictor

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/ml", tags=["ml"])

_retrain_lock = threading.Lock()
_retrain_status: dict = {"state": "idle", "job_id": None, "started_at": None, "finished_at": None, "summary": None, "error": None}


def _run_retrain_job(job_id: str) -> None:
    try:
        from ml_service.train_models import train_all_models

        manifest = train_all_models()
        get_predictor(force_reload=True)
        invalidate_ranking_cache()
        with _retrain_lock:
            _retrain_status.update({
                "state": "completed",
                "job_id": job_id,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "summary": {
                    "dataset_size": manifest["dataset_size"],
                    "risk_model": manifest["risk_classifier"]["selected_model"],
                    "score_model": manifest["score_predictor"]["selected_model"],
                },
                "error": None,
            })
        logger.info("ML retrain job %s completed successfully.", job_id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("ML retrain job %s failed.", job_id)
        with _retrain_lock:
            _retrain_status.update({
                "state": "failed",
                "job_id": job_id,
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "error": str(exc),
            })


@router.get("/manifest")
def get_ml_manifest(user: User = Depends(require_roles("student", "faculty", "college_admin", "system_admin"))):
    """Return honest ML model comparison metrics, features, leakage audit, and limitations."""
    predictor = get_predictor()
    if not predictor.manifest:
        raise HTTPException(
            status_code=404,
            detail="ML models have not been trained yet. Run `python -m ml_service.train_models`.",
        )
    return predictor.manifest


@router.get("/me")
def my_ml_insights(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
):
    profile = build_student_intelligence_profile(db, student, include_ml=True, include_insights=False)
    return {
        "student_id": student.id,
        "summary": profile["summary"],
        "ml_analytics": profile["ml_analytics"],
        "semester_comparison": profile["semester_comparison"],
    }


@router.get("/clusters")
def cluster_profiles(
    user: User = Depends(require_roles("faculty", "college_admin", "system_admin")),
):
    predictor = get_predictor()
    clustering = predictor.manifest.get("clustering")
    if not clustering:
        return {"available": False, "profiles": [], "note": "Train ML suite to compute cohort clusters."}
    sil = float(clustering.get("silhouette_score") or 0.0)
    confidence = "low" if sil < 0.35 else ("moderate" if sil < 0.55 else "strong")
    return {
        "available": True,
        "cluster_separation_confidence": confidence,
        **clustering,
    }


@router.get("/retrain/status")
def retrain_status(user: User = Depends(require_roles("system_admin"))):
    with _retrain_lock:
        return dict(_retrain_status)


@router.post("/retrain", status_code=202)
def retrain_models(
    background_tasks: BackgroundTasks,
    user: User = Depends(require_roles("system_admin")),
):
    """Queue leak-free retraining in the background (system_admin only)."""
    with _retrain_lock:
        if _retrain_status["state"] == "running":
            raise HTTPException(status_code=409, detail="A retraining job is already running.")
        job_id = uuid.uuid4().hex[:12]
        _retrain_status.update({
            "state": "running",
            "job_id": job_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "summary": None,
            "error": None,
        })
    background_tasks.add_task(_run_retrain_job, job_id)
    return {"queued": True, "job_id": job_id, "status_url": "/api/ml/retrain/status"}
