import io

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.cache import clear_all_caches_for_tests
from app.core.security import hash_password
from app.database.session import Base, get_db
from app.main import app
from app.models import (
    College,
    Competition,
    Department,
    Role,
    Student,
    StudentProfile,
    Subject,
    User,
)


def _setup(tmp_path):
    clear_all_caches_for_tests()
    db_path = tmp_path / "hardening.db"
    eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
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
        r_cadm = Role(name="college_admin")
        r_sadm = Role(name="system_admin")
        db.add_all([r_stu, r_fac, r_cadm, r_sadm])
        db.flush()

        col = College(name="Hardening Tech", code="HT")
        db.add(col)
        db.flush()
        dept = Department(college_id=col.id, name="CSE", code="CSE")
        db.add(dept)
        db.flush()
        subj = Subject(department_id=dept.id, code="CS101", name="Programming", semester=1)
        db.add(subj)
        db.flush()

        def mk(email, name, role, approved=True, status="approved"):
            u = User(
                email=email,
                hashed_password=hash_password("Pass@1234"),
                full_name=name,
                role_id=role.id,
                is_active=True,
                is_approved=approved,
                approval_status=status,
            )
            db.add(u)
            db.flush()
            return u

        u_stu = mk("stu@h.edu", "Stu One", r_stu)
        u_pending = mk("pend@h.edu", "Pending User", r_stu, approved=False, status="pending")
        u_cadm = mk("cadm@h.edu", "College Admin", r_cadm)
        u_sadm = mk("sadm@h.edu", "System Admin", r_sadm)

        stu = Student(user_id=u_stu.id, college_id=col.id, department_id=dept.id, student_code="HT01", semester=1)
        db.add(stu)
        db.flush()
        db.add(StudentProfile(student_id=stu.id))
        db.add(
            Competition(
                slug="h-comp",
                title="Test Arena",
                subtitle="Sub",
                description="Desc",
                category="Consistency",
                metric_type="activities",
                target_value=5,
                reward_xp=100,
                badge_code="h_badge",
            )
        )
        db.commit()
        return TestClient(app), eng, {
            "stu": u_stu.id,
            "pending": u_pending.id,
            "cadm": u_cadm.id,
            "sadm": u_sadm.id,
        }
    finally:
        db.close()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": "Pass@1234"})
    assert r.status_code == 200, r.text
    return r.json()


def test_rbac_hierarchy_auth_revocation_refresh_and_validation(tmp_path):
    client, eng, ids = _setup(tmp_path)
    try:
        # 1. Health live & ready + X-Request-ID header
        live = client.get("/api/health/live")
        assert live.status_code == 200
        assert "x-request-id" in live.headers
        ready = client.get("/api/health/ready")
        assert ready.status_code in (200, 503)

        # 2. Pending user cannot log in
        pend = client.post("/api/auth/login", json={"email": "pend@h.edu", "password": "Pass@1234"})
        assert pend.status_code == 403

        # 3. College admin CANNOT delete/suspend/reject system_admin
        cadm_auth = _login(client, "cadm@h.edu")
        cadm_h = {"Authorization": f"Bearer {cadm_auth['access_token']}"}
        assert client.delete(f"/api/admin/users/{ids['sadm']}", headers=cadm_h).status_code == 403
        assert client.patch(f"/api/admin/users/{ids['sadm']}/suspend", json={"suspend": True}, headers=cadm_h).status_code == 403
        assert client.patch(f"/api/admin/users/{ids['sadm']}/approval", json={"status": "rejected"}, headers=cadm_h).status_code == 403

        # 4. Refresh token rotation & replay rejection
        stu_auth = _login(client, "stu@h.edu")
        old_refresh = stu_auth["refresh_token"]
        ref1 = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
        assert ref1.status_code == 200
        new_access = ref1.json()["access_token"]
        assert client.post("/api/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401

        # 5. Logout actually revokes the access token
        h = {"Authorization": f"Bearer {new_access}"}
        assert client.get("/api/auth/me", headers=h).status_code == 200
        assert client.post("/api/auth/logout", headers=h).status_code == 200
        assert client.get("/api/auth/me", headers=h).status_code == 401

        # 6. Validation: semester bounds, typed skills, invalid mentor persona
        stu_auth2 = _login(client, "stu@h.edu")
        sh = {"Authorization": f"Bearer {stu_auth2['access_token']}"}
        assert client.put("/api/students/me", json={"semester": 12}, headers=sh).status_code == 422
        assert client.put("/api/students/me", json={"skills": [{"skill_name": "Python", "self_level": 99}]}, headers=sh).status_code == 422
        assert client.put("/api/mentor/config", json={"provider": "local", "persona": "hacked_persona"}, headers=sh).status_code == 400

        # 7. Forged proposal_id is rejected
        assert client.post("/api/agent/confirm", json={"proposal_id": "prop_does_not_exist", "approved": True}, headers=sh).status_code == 404

        # 8. Level consistency between ranking & competitions
        r_lvl = client.get("/api/ranking/me", headers=sh).json()["level"]
        c_lvl = client.get("/api/competitions/overview", headers=sh).json()["wallet"]["level"]
        assert r_lvl == c_lvl

        # 9. CSV upload creates an ImportBatch entry visible in history
        csv_body = "student_code,subject_code,assessment_name,assessment_type,max_marks,marks_obtained,academic_session,attended,conducted\nHT01,CS101,Quiz1,theory,100,88,2025-26-odd,18,20\n"
        up = client.post(
            "/api/admin/import/upload",
            files={"file": ("marks.csv", io.BytesIO(csv_body.encode("utf-8")), "text/csv")},
            headers=cadm_h,
        )
        assert up.status_code == 200
        hist = client.get("/api/admin/import/history", headers=cadm_h).json()
        assert any(item["source_path"] == "upload:marks.csv" for item in hist)

        # 10. GDPR data export & self-service anonymize/delete
        exp = client.get("/api/auth/me/export", headers=sh)
        assert exp.status_code == 200 and exp.json()["student"]["student_code"] == "HT01"
        dele = client.delete("/api/auth/me", headers=sh)
        assert dele.status_code == 200
        assert client.post("/api/auth/login", json={"email": "stu@h.edu", "password": "Pass@1234"}).status_code == 401
    finally:
        app.dependency_overrides.clear()
        eng.dispose()
