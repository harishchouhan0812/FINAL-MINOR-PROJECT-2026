import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.admin import router as admin_router
from app.api.agent import router as agent_router
from app.api.auth import router as auth_router
from app.api.catalog import router as catalog_router
from app.api.competitions import router as competitions_router
from app.api.dashboard import router as dashboard_router
from app.api.diagnostics import router as diagnostics_router
from app.api.faculty import router as faculty_router
from app.api.goals import router as goals_router
from app.api.growth import router as growth_router
from app.api.insights import router as insights_router
from app.api.intelligence import router as intelligence_router
from app.api.mentor import router as mentor_router
from app.api.ml import router as ml_router
from app.api.ranking import router as ranking_router
from app.api.reports import router as reports_router
from app.api.simulator import router as simulator_router
from app.api.students import router as students_router
from app.api.upload import router as upload_router
from app.core.cache import rate_limit_check
from app.core.config import REPO_ROOT, get_settings, get_uploads_dir
from app.core.logging_config import configure_logging, request_id_var
from app.database.session import SessionLocal
from app.services.bootstrap import init_database
from ml_service.predict import get_predictor

DATASET_DIR = REPO_ROOT / "dataset"
logger = logging.getLogger(__name__)


def _init_sentry(dsn: str, env: str) -> None:
    if not dsn.strip():
        return
    try:
        import sentry_sdk  # type: ignore[import-not-found]

        sentry_sdk.init(dsn=dsn.strip(), environment=env, traces_sample_rate=0.1)
        logger.info("Sentry error tracking initialized.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Sentry init skipped (%s).", exc.__class__.__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_runtime()
    _init_sentry(settings.sentry_dsn, settings.app_env)
    db = SessionLocal()
    try:
        init_database(db, DATASET_DIR)
    finally:
        db.close()
    logger.info("STUDENT OS API started (env=%s, storage=%s).", settings.app_env, settings.storage_backend)
    yield


settings = get_settings()
configure_logging(settings.log_level)

app = FastAPI(
    title=settings.app_name,
    version="3.1.0",
    description="AI-Powered Student Intelligence & Academic Performance Management Platform.",
    lifespan=lifespan,
)

cors_kwargs: dict = {
    "allow_origins": settings.cors_origin_list,
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if settings.cors_origin_regex.strip():
    cors_kwargs["allow_origin_regex"] = settings.cors_origin_regex.strip()
app.add_middleware(CORSMiddleware, **cors_kwargs)


_RATE_LIMITED_RULES: tuple[tuple[str, int], ...] = (
    ("/api/auth/login", 20),
    ("/api/auth/register", 10),
    ("/api/auth/refresh", 30),
    ("/api/agent/chat", 40),
    ("/api/mentor/chat", 40),
    ("/api/mentor/test", 15),
    ("/api/reports/", 20),
    ("/api/ml/retrain", 5),
)


def _extract_client_ip(request: Request) -> str:
    if settings.trusted_proxies.strip():
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def observability_security_and_rate_limit_middleware(request: Request, call_next):
    req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    token = request_id_var.set(req_id)
    start = time.perf_counter()
    try:
        if settings.rate_limit_enabled:
            path = request.url.path
            matched_limit = None
            for prefix, specific_limit in _RATE_LIMITED_RULES:
                if path.startswith(prefix):
                    matched_limit = max(specific_limit, settings.rate_limit_per_minute) if settings.rate_limit_per_minute > 60 else specific_limit
                    break
            if matched_limit is not None:
                client_ip = _extract_client_ip(request)
                allowed, retry_after = rate_limit_check(f"{client_ip}:{path}", limit=matched_limit, window_seconds=60)
                if not allowed:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(retry_after), "X-Request-ID": req_id},
                        content={"detail": "Too many requests. Please wait a moment and retry."},
                    )

        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path != "/api/health/live":
            logger.info(
                "%s %s -> %s (%.1fms)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        return response
    finally:
        request_id_var.reset(token)


app.include_router(auth_router)
app.include_router(students_router)
app.include_router(dashboard_router)
app.include_router(intelligence_router)
app.include_router(ml_router)
app.include_router(insights_router)
app.include_router(diagnostics_router)
app.include_router(goals_router)
app.include_router(mentor_router)
app.include_router(agent_router)
app.include_router(reports_router)
app.include_router(growth_router)
app.include_router(ranking_router)
app.include_router(admin_router)
app.include_router(faculty_router)
app.include_router(catalog_router)
app.include_router(upload_router)
app.include_router(competitions_router)
app.include_router(simulator_router)

# Shared uploads directory matching api/upload.py (used when STORAGE_BACKEND=local)
app.mount("/uploads", StaticFiles(directory=str(get_uploads_dir())), name="uploads")


@app.get("/api/health")
def health():
    return {"ok": True, "service": settings.app_name, "version": "3.1.0"}


@app.get("/api/health/live")
def health_live():
    return {"status": "alive"}


@app.get("/api/health/ready")
def health_ready():
    db_ok = False
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        logger.error("Readiness DB check failed: %s", exc.__class__.__name__)
    finally:
        db.close()

    predictor = get_predictor()
    ml_ready = predictor.risk_pipe is not None
    status_code = 200 if db_ok else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
            "ml_model": "loaded" if ml_ready else "heuristic_fallback",
            "storage": settings.storage_backend,
            "cache": "redis" if settings.redis_url.strip() else "memory",
        },
    )
