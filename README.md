# 🎓 STUDENT OS v3.1 — Intelligent Student Performance Platform

An industry-hardened, AI-powered student intelligence, early-warning analytics, and faculty intervention platform built with **FastAPI**, **SQLAlchemy**, **Alembic**, **scikit-learn**, and **React + Vite + Tailwind**.

---

## ✨ Key Capabilities

- **Student Intelligence & Analytics:** Weighted scores, consistency index, semester-over-semester comparisons, theory vs. practical imbalance detection, and Pearson attendance correlation.
- **Leak-Free ML Early-Warning Suite:** Separate `ml_risk_tier` vs. deterministic `rule_flags`, CV model comparison, score regression, clustering with silhouette confidence labels, and background retraining (`POST /api/ml/retrain` → `202 Accepted` + status endpoint).
- **Agentic AI & Voice Mentor:** Typed, student-scoped tools with **server-verified `proposal_id` confirmation gates**, SSRF-allowlisted LLM endpoints, Fernet-encrypted BYO API keys (separate `ENCRYPTION_KEY`), and offline built-in fallback.
- **Faculty Command Center:** Fail-closed department/semester RBAC, cached cohort rankings with pagination, Student 360° telemetry (excluding private chats/reflections), and closed-loop intervention playbooks.
- **Gamification & Arenas:** Competitions, badges, XP rewards shop with race-safe redemptions, grouped-SQL leaderboards (no N+1 queries), and a single unified `compute_level()` formula.
- **Automated PDF Report Center:** Routed at `/app/reports` for students and staff, generating ReportLab + Matplotlib PDFs backed by pluggable local or S3/R2 storage.
- **Digital Twin Simulator:** What-if score/attendance projections returning both raw ML risk probability and directional estimates.

---

## 🛡️ Production Hardening (v3.1)

- **Auth & Sessions:** Short-lived access tokens + rotating refresh tokens (httpOnly cookies + Bearer API support), server-side revocation on logout (`revoked_tokens` / `refresh_tokens`), approval gating (`pending`/`rejected` blocked), and RBAC hierarchy enforcement (`college_admin` cannot modify `system_admin`).
- **Privacy & Compliance:** `GET /api/auth/me/export` (data portability) and `DELETE /api/auth/me` (account deactivation & anonymization). Atomic audit logging via `write_audit()` (`db.flush()`, no premature commits).
- **Infrastructure:**
  - Real **Alembic** config (`backend/alembic.ini`, `alembic/env.py`, `alembic/script.py.mako`).
  - Pluggable **Redis** cache & bounded sliding-window rate limiting (`app/core/cache.py`).
  - Pluggable **S3/R2** object storage for sanitized WebP profile pictures (EXIF-stripped) and PDF reports (`app/core/storage.py`).
  - Structured **JSON logging** with `X-Request-ID`, optional **Sentry**, security headers, and `/api/health/live` + `/api/health/ready` probes.
  - **Docker Compose** (PostgreSQL 16 + Redis 7 + FastAPI + Nginx/React) and **GitHub Actions CI**.
- **Frontend:** `ErrorBoundary`, route-level `React.lazy` + `Suspense` code splitting, automatic 401 refresh interceptor, and routed `ReportsCenter`.

---

## 🚀 Quick Start (Local Development)

### Backend
```bash
cd backend
cp .env.example .env
pip install -r requirements.txt
python import_500_students.py
python -m uvicorn app.main:app --reload --port 8001
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`. API docs: `http://127.0.0.1:8001/docs`.

### Docker Compose (Full Stack with Postgres + Redis)
```bash
docker compose up --build
```

### Database Migrations (Alembic)
```bash
cd backend
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

---

## 🔐 Demo Accounts (Development Only)

Demo staff seeding is automatically skipped when `APP_ENV=production` and `SEED_DEMO_STAFF=false`.

| Role | Email | Password |
|---|---|---|
| Student | `tanvi.jain1@studentos.demo` | `Student@123` |
| Faculty | `faculty.ananya@studentos.demo` | `Faculty@123` |
| College Admin | `admin.college@studentos.demo` | `College@123` |
| System Admin | `admin.system@studentos.demo` | `System@123` |

---

## 🧪 Verification

```bash
# Backend test suite
cd backend && python -m pytest -q

# Frontend production build
cd frontend && npm run build
```

---

## ⚙️ Production Environment Checklist

Set these before deploying (see [backend/render.yaml](backend/render.yaml) and [backend/.env.example](backend/.env.example)):

1. `APP_ENV=production` and `SEED_DEMO_STAFF=false`
2. Strong random `SECRET_KEY` (32+ chars) and **separate** `ENCRYPTION_KEY` (32+ chars)
3. Managed PostgreSQL `DATABASE_URL` (`sqlite` is blocked in production by default)
4. `REDIS_URL` for distributed caching & rate limiting
5. `STORAGE_BACKEND=s3` with `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`
6. `COOKIE_SECURE=true` and exact `CORS_ORIGINS`
7. Optional `SENTRY_DSN` for error tracking
