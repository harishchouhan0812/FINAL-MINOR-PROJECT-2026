from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.security import hash_password
from app.database.session import Base, get_db
from app.main import app
from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    College,
    Department,
    DiagnosticQuestion,
    FacultyAssignment,
    LearningActivity,
    Role,
    Student,
    StudentGoal,
    StudentMentorConfig,
    StudentProfile,
    Subject,
    Topic,
    TopicScore,
    User,
)
from ml_service.features import EARLY_WARNING_FEATURES
from ml_service.predict import get_predictor


def _build_env(tmp_path):
    db_path = tmp_path / "intel_test.db"
    eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    SL = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=eng)

    def override_db():
        db = SL()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db

    db = SL()
    try:
        r_stu = Role(name="student")
        r_fac = Role(name="faculty")
        r_adm = Role(name="college_admin")
        db.add_all([r_stu, r_fac, r_adm])
        db.flush()

        col = College(name="Test Tech", code="TT")
        db.add(col)
        db.flush()
        d_cse = Department(college_id=col.id, name="CSE", code="CSE")
        d_it = Department(college_id=col.id, name="IT", code="IT")
        db.add_all([d_cse, d_it])
        db.flush()

        def mk_user(email, name, role):
            u = User(
                email=email,
                hashed_password=hash_password("Pass@1234"),
                full_name=name,
                role_id=role.id,
                is_active=True,
                is_approved=True,
                approval_status="approved",
            )
            db.add(u)
            db.flush()
            return u

        u_s1 = mk_user("s1@test.edu", "Maya Patel", r_stu)
        u_s2 = mk_user("s2@test.edu", "Rohan IT", r_stu)
        u_s3 = mk_user("s3@test.edu", "Empty Student", r_stu)
        u_fac_cse = mk_user("fac.cse@test.edu", "Prof CSE", r_fac)
        u_fac_none = mk_user("fac.none@test.edu", "Unassigned Fac", r_fac)

        s1 = Student(user_id=u_s1.id, college_id=col.id, department_id=d_cse.id, student_code="CS01", semester=5)
        s2 = Student(user_id=u_s2.id, college_id=col.id, department_id=d_it.id, student_code="IT01", semester=5)
        s3 = Student(user_id=u_s3.id, college_id=col.id, department_id=d_cse.id, student_code="CS02", semester=4)
        db.add_all([s1, s2, s3])
        db.flush()
        db.add_all([StudentProfile(student_id=s1.id), StudentProfile(student_id=s2.id), StudentProfile(student_id=s3.id)])
        db.add(FacultyAssignment(faculty_user_id=u_fac_cse.id, department_id=d_cse.id))

        sub_math = Subject(department_id=d_cse.id, code="MA501", name="Mathematics", semester=5)
        sub_db = Subject(department_id=d_cse.id, code="CS502", name="DBMS", semester=5)
        sub_os = Subject(department_id=d_cse.id, code="CS503", name="Operating Systems", semester=5)
        db.add_all([sub_math, sub_db, sub_os])
        db.flush()

        t_calc = Topic(subject_id=sub_math.id, name="Calculus", order_index=1)
        db.add(t_calc)
        db.flush()

        # Previous session + current session for real semester comparison
        for sub, prev_m, curr_m, att in [
            (sub_math, 52.0, 48.0, 22),
            (sub_db, 76.0, 84.0, 36),
            (sub_os, 72.0, 82.0, 35),
        ]:
            a_prev = Assessment(subject_id=sub.id, name=f"{sub.code} Prev", assessment_type="theory", max_marks=100.0, scheduled_at=date(2025, 4, 1), academic_session="2024-25-even")
            a_c1 = Assessment(subject_id=sub.id, name=f"{sub.code} Mid", assessment_type="theory", max_marks=100.0, scheduled_at=date(2025, 9, 10), academic_session="2025-26-odd")
            a_c2 = Assessment(subject_id=sub.id, name=f"{sub.code} Lab", assessment_type="practical", max_marks=100.0, scheduled_at=date(2025, 11, 1), academic_session="2025-26-odd")
            db.add_all([a_prev, a_c1, a_c2])
            db.flush()
            db.add(AssessmentResult(assessment_id=a_prev.id, student_id=s1.id, marks_obtained=prev_m))
            db.add(AssessmentResult(assessment_id=a_c1.id, student_id=s1.id, marks_obtained=curr_m))
            db.add(AssessmentResult(assessment_id=a_c2.id, student_id=s1.id, marks_obtained=min(100.0, curr_m + 4)))
            db.add(AttendanceSummary(student_id=s1.id, subject_id=sub.id, academic_session="2025-26-odd", attended=att, conducted=40))

        db.add(TopicScore(student_id=s1.id, topic_id=t_calc.id, score_percent=42.0, source="assessment"))
        db.add(DiagnosticQuestion(subject_id=sub_math.id, topic_id=t_calc.id, question="Q1", option_a="1", option_b="2", option_c="3", option_d="4", correct_option="A"))
        db.add(DiagnosticQuestion(subject_id=sub_math.id, topic_id=t_calc.id, question="Q2", option_a="1", option_b="2", option_c="3", option_d="4", correct_option="B"))
        db.commit()
        return TestClient(app), eng, SL, {"s1": s1.id, "s2": s2.id, "s3": s3.id, "sub_math": sub_math.id}
    finally:
        db.close()


def _login(client, email):
    res = client.post("/api/auth/login", json={"email": email, "password": "Pass@1234"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_ml_features_have_no_current_session_leakage():
    forbidden = {"overall_percentage", "performance_min", "performance_max", "failing_assessments", "failing_rate", "risk_flag_count"}
    assert forbidden.isdisjoint(set(EARLY_WARNING_FEATURES))
    predictor = get_predictor()
    # Missing assessments must return insufficient_data, never critical risk
    res = predictor.predict_single({"overall_percentage": None, "assessment_count": 0, "semester": 4})
    assert res["risk_tier"] == "insufficient_data"
    assert res["at_risk"] is False
    assert res["risk_probability"] is None


def test_intelligence_agent_voice_reports_and_security(tmp_path):
    client, eng, SL, ids = _build_env(tmp_path)
    try:
        s1_h = _login(client, "s1@test.edu")
        s2_h = _login(client, "s2@test.edu")
        s3_h = _login(client, "s3@test.edu")
        fac_cse_h = _login(client, "fac.cse@test.edu")
        fac_none_h = _login(client, "fac.none@test.edu")

        # 1. Security headers present
        h = client.get("/api/health")
        assert h.headers.get("x-content-type-options") == "nosniff"
        assert h.headers.get("x-frame-options") == "DENY"

        # 2. Intelligence Engine: real formulas + semester comparison + correlation
        intel = client.get("/api/intelligence/me", headers=s1_h)
        assert intel.status_code == 200
        body = intel.json()
        assert body["summary"]["overall_score"] is not None
        assert body["summary"]["consistency_index"] is not None
        assert body["semester_comparison"]["available"] is True
        assert body["attendance"]["correlation"]["pearson_r"] is not None
        assert any(ws["subject"] == "Mathematics" for ws in body["weak_subjects"])

        # Empty student gets insufficient_data, never fabricated scores
        empty_intel = client.get("/api/intelligence/me", headers=s3_h).json()
        assert empty_intel["summary"]["status"] == "insufficient_data"
        assert empty_intel["summary"]["overall_score"] is None
        assert empty_intel["ml_analytics"]["risk_tier"] == "insufficient_data"

        # 3. Personalized Improvement Plan & Commit
        commit = client.post("/api/intelligence/improvement-plan/commit", json={"deadline_days": 7}, headers=s1_h)
        assert commit.status_code == 200
        assert commit.json()["tasks_count"] == 7

        # 4. Agentic AI Tool Calling + Confirmation Gate + Voice Navigation
        r_perf = client.post("/api/agent/chat", json={"message": "Analyze my overall academic performance"}, headers=s1_h).json()
        assert any(t["tool"] == "get_academic_performance" for t in r_perf["tool_calls"])

        r_sem = client.post("/api/agent/chat", json={"message": "Compare my previous and current semester"}, headers=s1_h).json()
        assert any(t["tool"] == "calculate_performance_trends" for t in r_sem["tool_calls"])
        assert "2024-25-even" in r_sem["content"]

        r_nav = client.post("/api/agent/chat", json={"message": "Open my dashboard", "modality": "voice"}, headers=s1_h).json()
        assert r_nav["navigation_target"] == "/app/dashboard"

        # Confirmation gate: task NOT saved before confirmation (server-verified proposal_id)
        r_task = client.post("/api/agent/chat", json={"message": "Create a study task for Calculus revision"}, headers=s1_h).json()
        assert r_task["pending_action"] is not None
        proposal_id = r_task["pending_action"]["proposal_id"]
        goals_before = len(client.get("/api/goals", headers=s1_h).json())
        confirm_res = client.post(
            "/api/agent/confirm",
            json={"proposal_id": proposal_id, "approved": True},
            headers=s1_h,
        )
        assert confirm_res.status_code == 200
        assert len(client.get("/api/goals", headers=s1_h).json()) == goals_before + 1
        # Re-confirming the same proposal must be rejected (409)
        assert client.post("/api/agent/confirm", json={"proposal_id": proposal_id, "approved": True}, headers=s1_h).status_code == 409

        # 5. Automated PDF Report Generation via Agent & Direct API + Auth check
        r_pdf = client.post("/api/agent/chat", json={"message": "Generate my academic performance report"}, headers=s1_h).json()
        assert r_pdf["report_link"] is not None
        dl_url = r_pdf["report_link"]["download_url"]
        dl_ok = client.get(dl_url, headers=s1_h)
        assert dl_ok.status_code == 200
        assert dl_ok.content.startswith(b"%PDF-")
        # Other student CANNOT download someone else's PDF
        assert client.get(dl_url, headers=s2_h).status_code == 403

        # Faculty class PDF report
        cls_rep = client.post("/api/reports/class", headers=fac_cse_h)
        assert cls_rep.status_code == 200
        cls_dl = client.get(cls_rep.json()["download_url"], headers=fac_cse_h)
        assert cls_dl.status_code == 200 and cls_dl.content.startswith(b"%PDF-")

        # 6. Strict Faculty RBAC Scoping (fail-closed)
        unassigned_list = client.get("/api/faculty/student-rankings", headers=fac_none_h).json()
        assert unassigned_list == []
        cse_list = client.get("/api/faculty/student-rankings", headers=fac_cse_h).json()
        assert {x["student_id"] for x in cse_list} == {ids["s1"], ids["s3"]}
        assert client.get(f"/api/faculty/students/{ids['s2']}/telemetry", headers=fac_cse_h).status_code == 403

        # 7. SSRF block + API key encryption at rest
        ssrf = client.post(
            "/api/mentor/test",
            json={"provider": "custom", "base_url": "http://169.254.169.254/latest/meta-data/", "model_name": "x"},
            headers=s1_h,
        )
        assert ssrf.status_code == 200 and ssrf.json()["ok"] is False

        client.put("/api/mentor/config", json={"provider": "openai", "model_name": "gpt-4o-mini", "api_key": "sk-secret-9999"}, headers=s1_h)
        db = SL()
        try:
            cfg_row = db.query(StudentMentorConfig).filter(StudentMentorConfig.student_id == ids["s1"]).one()
            assert cfg_row.api_key.startswith("enc::")
            assert "sk-secret-9999" not in cfg_row.api_key
        finally:
            db.close()

        # 8. Input validation: malformed date returns 400 (never 500)
        assert client.post("/api/goals", json={"title": "Bad date", "deadline": "not-a-date"}, headers=s1_h).status_code == 400
        assert client.post("/api/growth/activity", json={"activity_type": "study", "title": "Read", "duration": 30, "occurred_on": "invalid"}, headers=s1_h).status_code == 400

        # 9. Diagnostics scoring counts unanswered questions against total
        started = client.post("/api/diagnostics/start", json={"subject_id": ids["sub_math"]}, headers=s1_h).json()
        q1 = started["questions"][0]["id"]
        sub_res = client.post("/api/diagnostics/submit", json={"attempt_id": started["attempt_id"], "answers": {str(q1): "A"}}, headers=s1_h).json()
        assert sub_res["total"] == 2
        assert sub_res["score_percent"] == 50.0

        # 10. XP Farming check: toggling task ON->OFF->ON keeps exactly 1 log
        g = client.post("/api/goals", json={"title": "XP test", "tasks": ["Single task"]}, headers=s1_h).json()
        tid = g["tasks"][0]["id"]
        client.patch(f"/api/goals/{g['id']}/tasks/{tid}", headers=s1_h)
        client.patch(f"/api/goals/{g['id']}/tasks/{tid}", headers=s1_h)
        client.patch(f"/api/goals/{g['id']}/tasks/{tid}", headers=s1_h)
        db = SL()
        try:
            cnt = db.query(LearningActivity).filter(LearningActivity.student_id == ids["s1"], LearningActivity.extra_metadata == f"goal_task:{tid}").count()
            assert cnt == 1
        finally:
            db.close()
    finally:
        app.dependency_overrides.clear()
        eng.dispose()
