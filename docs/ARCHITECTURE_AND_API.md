# STUDENT OS — Architecture, API & Setup Guide

**Tagline:** Understand Yourself. Improve Yourself.  
**Version:** 3.0.0

## System Architecture

```mermaid
flowchart LR
    U[Student / Faculty / Admin] --> FE[React 18 + Vite + Tailwind]
    FE -->|Voice STT/TTS| VS[voiceService.js - Web Speech API]
    FE -->|REST + JWT| API[FastAPI Backend + Security Headers]
    API --> RBAC[Role & FacultyAssignment RBAC]
    API --> INTEL[Student Intelligence Engine]
    API --> AGENT[Agentic AI Orchestrator]
    AGENT --> TOOLS[9 Typed Scoped Tools]
    TOOLS --> INTEL
    TOOLS --> REP[PDF Report Engine - ReportLab + Matplotlib]
    API --> ML[Leak-Free ML Service - sklearn Pipelines]
    INTEL --> DB[(SQLite / PostgreSQL)]
    ML --> DB
    REP --> DB
```

## Key Security Controls
- **Authentication:** JWT (`HS256`) + salted `bcrypt` password hashing.
- **Authorization (RBAC):** Fail-closed `FacultyAssignment` scoping on all `/api/faculty/*`, `/api/ranking/*`, `/api/students/{id}`, `/api/intelligence/students/{id}`, and `/api/reports/*` endpoints.
- **API Key Encryption:** Personal LLM API keys encrypted at rest via Fernet (`enc::...`) derived from `ENCRYPTION_KEY` / `SECRET_KEY`.
- **SSRF Protection:** `validate_llm_base_url()` restricts remote LLM calls to allowlisted HTTPS provider hosts and blocks private/metadata IPs.
- **Security Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`.
- **SQLite Integrity:** `PRAGMA foreign_keys=ON` and `WAL` journal mode enforced on connection.
- **Upload Safety:** Shared upload root across `main.py` and `upload.py`, extension allowlist, size limit (5 MB), and PIL image verification.

## Core API Endpoints (New & Enhanced)

| Group | Method & Path | Access | Purpose |
|---|---|---|---|
| **Intelligence** | `GET /api/intelligence/methodology` | Public | Transparent scoring formulas & bands |
| | `GET /api/intelligence/me` | Student | Complete academic intelligence profile |
| | `GET /api/intelligence/improvement-plan` | Student | Personalized 7-day plan & goal tracking |
| | `POST /api/intelligence/improvement-plan/commit` | Student | Save 7-day plan as measurable Planner goal |
| | `GET /api/intelligence/students/{id}` | Staff (scoped) | Privacy-safe Student 360° intelligence |
| **ML Analytics** | `GET /api/ml/manifest` | Auth | Real CV metrics, features, leakage audit |
| | `GET /api/ml/me` | Student | Personal cluster, score range & risk |
| | `GET /api/ml/clusters` | Staff | Cohort K-Means cluster summaries |
| | `POST /api/ml/retrain` | System Admin | Retrain leak-free ML suite |
| **Agentic AI** | `GET /api/agent/tools` | Student | List registered tool schemas |
| | `GET /api/agent/voice/capabilities` | Public | Modular STT/TTS adapter metadata |
| | `POST /api/agent/chat` | Student | Tool-calling agent (text or voice) |
| | `POST /api/agent/confirm` | Student | Approve/cancel mutating tool actions |
| **Reports** | `GET /api/reports` | Auth (scoped) | List generated PDF reports |
| | `POST /api/reports/student/me` | Student | Generate personal PDF report |
| | `POST /api/reports/student/{id}` | Staff (scoped) | Generate student PDF report |
| | `POST /api/reports/class` | Staff (scoped) | Generate cohort PDF report |
| | `GET /api/reports/{id}/download` | Auth (scoped) | Authenticated PDF file download |

## Local Setup & Run

```bash
# Backend
cd backend
pip install -r requirements.txt
python -m app.cli init-db
python -m ml_service.train_models
python -m uvicorn app.main:app --reload --port 8001

# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Demo Accounts:
- **Student:** `tanvi.jain1@studentos.demo` / `Student@123`
- **Faculty:** `faculty.ananya@studentos.demo` / `Faculty@123`
- **College Admin:** `admin.college@studentos.demo` / `College@123`
- **System Admin:** `admin.system@studentos.demo` / `System@123`
