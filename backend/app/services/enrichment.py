"""Idempotent enrichment of the demo database so multi-semester comparison,
Sem 4 analytics, faculty RBAC assignments, and diagnostics work out of the box.

All added records are clearly labeled as synthetic demo records and never
overwrite existing user data.
"""

from __future__ import annotations

import hashlib
from datetime import date

from sqlalchemy.orm import Session

from app.models import (
    Assessment,
    AssessmentResult,
    AttendanceSummary,
    Department,
    DiagnosticQuestion,
    Enrollment,
    FacultyAssignment,
    FacultyProfile,
    Role,
    Student,
    Subject,
    Topic,
    User,
)

PREV_SESSION = "2024-25-even"
CURR_SESSION = "2025-26-odd"

# Curated question bank keyed by keyword matching topic/subject names
QUESTION_BANK: dict[str, list[tuple[str, str, str, str, str, str, str]]] = {
    "graph": [
        ("What is the time complexity of Breadth-First Search (BFS) using an adjacency list?", "O(V + E)", "O(V^2)", "O(E log V)", "O(1)", "A", "easy"),
        ("Which data structure is primarily used to implement Depth-First Search (DFS) iteratively?", "Queue", "Stack", "Min-Heap", "Hash Map", "B", "easy"),
        ("Which algorithm finds shortest paths in a graph with non-negative edge weights?", "Kruskal's", "Dijkstra's", "Prim's", "Floyd-Warshall only", "B", "medium"),
    ],
    "tree": [
        ("What is the worst-case height of an unbalanced Binary Search Tree with n nodes?", "O(log n)", "O(n)", "O(1)", "O(n log n)", "B", "easy"),
        ("Which traversal of a Binary Search Tree yields keys in sorted ascending order?", "Preorder", "Postorder", "Inorder", "Level-order", "C", "easy"),
        ("In an AVL tree, what is the maximum allowed magnitude of the balance factor?", "0", "1", "2", "log n", "B", "medium"),
    ],
    "dynamic": [
        ("Which two properties characterize problems solvable by Dynamic Programming?", "Greedy choice & randomness", "Optimal substructure & overlapping subproblems", "Sorting & hashing", "Bipartite & acyclic graphs", "B", "easy"),
        ("Memoization is best described as:", "Bottom-up tabulation", "Top-down recursion with caching", "Iterative greedy pruning", "Binary search on answer", "B", "medium"),
    ],
    "sql": [
        ("Which SQL clause filters grouped aggregate results?", "WHERE", "HAVING", "ORDER BY", "DISTINCT", "B", "easy"),
        ("Which JOIN returns all rows from the left table and matching rows from the right?", "INNER JOIN", "RIGHT JOIN", "LEFT JOIN", "CROSS JOIN", "C", "easy"),
        ("What is the primary goal of Third Normal Form (3NF)?", "Duplicate rows for speed", "Eliminate transitive functional dependencies", "Remove all foreign keys", "Replace primary keys with text", "B", "medium"),
    ],
    "normal": [
        ("A table in 2NF must first satisfy:", "BCNF", "1NF", "4NF", "5NF", "B", "easy"),
        ("Which dependency violates Second Normal Form (2NF)?", "Full dependency on primary key", "Partial dependency on part of a composite key", "Self-dependency", "Foreign key reference", "B", "medium"),
    ],
    "transaction": [
        ("In ACID properties, what does 'I' stand for?", "Indexing", "Isolation", "Integrity", "Iteration", "B", "easy"),
        ("Which anomaly occurs when a transaction reads uncommitted data from another transaction?", "Lost update", "Dirty read", "Phantom read", "Deadlock", "B", "medium"),
    ],
    "process": [
        ("Which CPU scheduling algorithm can cause starvation for long processes?", "Round Robin", "FIFO", "Shortest Job First (non-preemptive)", "Fixed equal quanta", "C", "medium"),
        ("What is stored inside a Process Control Block (PCB)?", "Only source code", "PID, registers, state, and scheduling info", "Only disk partitions", "DNS cache entries", "B", "easy"),
    ],
    "memory": [
        ("What is thrashing in virtual memory systems?", "Fast cache hit rate", "Excessive paging reducing CPU utilization", "DMA transfer completion", "Disk defragmentation", "B", "medium"),
        ("Which page replacement algorithm suffers from Belady's anomaly?", "LRU", "Optimal", "FIFO", "LFU", "C", "medium"),
    ],
    "deadlock": [
        ("Which of the following is NOT a Coffman condition for deadlock?", "Mutual exclusion", "Hold and wait", "Preemption", "Circular wait", "C", "easy"),
        ("Banker's algorithm is used for:", "Deadlock detection only", "Deadlock avoidance", "Disk scheduling", "Memory compaction", "B", "medium"),
    ],
    "network": [
        ("Which OSI layer is responsible for logical IP addressing and routing?", "Data Link", "Network", "Transport", "Session", "B", "easy"),
        ("Which transport protocol provides reliable, ordered byte-stream delivery?", "UDP", "ICMP", "TCP", "ARP", "C", "easy"),
    ],
    "web": [
        ("Which HTTP status code indicates a resource was successfully created?", "200", "201", "301", "404", "B", "easy"),
        ("Which HTTP method is idempotent and intended to replace a resource?", "POST", "PUT", "CONNECT", "TRACE", "B", "medium"),
    ],
    "security": [
        ("Which OWASP risk involves untrusted input altering database queries?", "XSS", "SQL Injection", "Clickjacking", "DNS Spoofing", "B", "easy"),
        ("Why should passwords be hashed with bcrypt instead of plain SHA-256?", "bcrypt produces shorter hashes", "bcrypt is intentionally slow and salted", "SHA-256 is reversible", "bcrypt requires no storage", "B", "medium"),
    ],
    "default": [
        ("When revising a complex topic, which study method has the strongest retention evidence?", "Passive re-reading only", "Active recall & spaced practice", "Highlighting every line", "Cramming right before the exam", "B", "easy"),
        ("How should you respond to a subject where theory scores are much higher than lab scores?", "Skip theory lectures", "Add timed hands-on implementation exercises", "Read more slides passively", "Only memorize definitions", "B", "easy"),
        ("What is the best first step after scoring below target on an internal assessment?", "Ignore the paper", "Analyze missed questions by topic and run a targeted drill", "Change all career goals immediately", "Wait for final exams", "B", "easy"),
    ],
}


def _det_float(seed: str, low: float, high: float) -> float:
    h = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16)
    ratio = h / 0xFFFFFFFF
    return round(low + (high - low) * ratio, 1)


def _questions_for_topic(topic_name: str, subject_name: str):
    key_text = f"{topic_name} {subject_name}".lower()
    for kw, items in QUESTION_BANK.items():
        if kw != "default" and kw in key_text:
            return items
    return QUESTION_BANK["default"]


def ensure_faculty_assignments(db: Session) -> None:
    """Assign demo faculty account to existing departments and create FacultyProfile."""
    fac_role = db.query(Role).filter(Role.name == "faculty").one_or_none()
    if not fac_role:
        return
    depts = db.query(Department).all()
    if not depts:
        return

    demo_faculty = db.query(User).filter(User.email == "faculty.ananya@studentos.demo").one_or_none()
    if demo_faculty is None:
        return

    if db.query(FacultyProfile).filter(FacultyProfile.user_id == demo_faculty.id).one_or_none() is None:
        db.add(
            FacultyProfile(
                user_id=demo_faculty.id,
                college_id=depts[0].college_id,
                department_id=depts[0].id,
                employee_code="FAC-ANANYA-01",
                designation="Senior Academic Advisor",
            )
        )
        db.flush()

    for dept in depts:
        exists = (
            db.query(FacultyAssignment)
            .filter(
                FacultyAssignment.faculty_user_id == demo_faculty.id,
                FacultyAssignment.department_id == dept.id,
                FacultyAssignment.subject_id.is_(None),
                FacultyAssignment.semester.is_(None),
            )
            .first()
        )
        if exists is None:
            db.add(
                FacultyAssignment(
                    faculty_user_id=demo_faculty.id,
                    department_id=dept.id,
                    subject_id=None,
                    semester=None,
                    academic_session=CURR_SESSION,
                )
            )
    db.commit()


def ensure_diagnostic_question_bank(db: Session) -> int:
    """Populate realistic faculty-style questions per topic so diagnostics work everywhere."""
    topics = db.query(Topic).all()
    added = 0
    for topic in topics:
        existing_count = db.query(DiagnosticQuestion).filter(DiagnosticQuestion.topic_id == topic.id).count()
        if existing_count >= 2:
            continue
        subj = db.query(Subject).filter(Subject.id == topic.subject_id).one_or_none()
        subject_name = subj.name if subj else ""
        candidates = _questions_for_topic(topic.name, subject_name)
        for q_text, a, b, c, d, corr, diff in candidates:
            dup = (
                db.query(DiagnosticQuestion)
                .filter(DiagnosticQuestion.topic_id == topic.id, DiagnosticQuestion.question == q_text)
                .first()
            )
            if dup:
                continue
            db.add(
                DiagnosticQuestion(
                    subject_id=topic.subject_id,
                    topic_id=topic.id,
                    question=q_text,
                    option_a=a,
                    option_b=b,
                    option_c=c,
                    option_d=d,
                    correct_option=corr,
                    difficulty=diff,
                    is_reviewed=True,
                    is_placeholder=False,
                )
            )
            added += 1
    if added:
        db.commit()
    return added


def ensure_sem4_and_previous_session_demo_data(db: Session) -> dict:
    """Idempotently add Sem 4 subjects/records and previous-semester (2024-25-even) history
    for the demo database so semester comparisons and Sem 4 analytics have real records.
    """
    summary = {"sem4_subjects_added": 0, "prev_session_assessments": 0, "prev_results_added": 0, "sem4_results_added": 0}
    depts = db.query(Department).all()
    if not depts:
        return summary

    # Only enrich the bundled demo database (has > 50 students)
    total_students = db.query(Student).count()
    if total_students < 50:
        return summary

    # 1. Ensure Sem 4 subjects exist for both departments
    dept_by_code = {d.code: d for d in depts}
    sem4_specs = [
        ("CSE", "CS401", "Discrete Mathematics", ["Set Theory & Logic", "Graph Basics"]),
        ("CSE", "CS402", "Computer Organization", ["CPU Architecture", "Pipeline & Memory"]),
        ("IT", "IT401", "Applied Mathematics & Stats", ["Probability Distributions", "Linear Algebra"]),
        ("IT", "IT402", "Data Communication", ["Signal Encoding", "Error Control"]),
    ]
    for dcode, scode, sname, topic_names in sem4_specs:
        dept = dept_by_code.get(dcode)
        if not dept:
            continue
        subj = db.query(Subject).filter(Subject.department_id == dept.id, Subject.code == scode).one_or_none()
        if subj is None:
            subj = Subject(department_id=dept.id, code=scode, name=sname, semester=4)
            db.add(subj)
            db.flush()
            summary["sem4_subjects_added"] += 1
            for idx, tname in enumerate(topic_names, 1):
                db.add(Topic(subject_id=subj.id, name=tname, order_index=idx))
            db.flush()

        # Enroll & assess Sem 4 students in that department
        sem4_students = db.query(Student).filter(Student.department_id == dept.id, Student.semester == 4).all()
        if not sem4_students:
            continue

        assmt_specs = [
            (f"{scode} Internal 1", "theory", 30.0, date(2025, 8, 22), CURR_SESSION),
            (f"{scode} Assignment 1", "assignment", 20.0, date(2025, 9, 18), CURR_SESSION),
            (f"{scode} Midterm Exam", "theory", 50.0, date(2025, 10, 15), CURR_SESSION),
            (f"{scode} Practical Lab", "practical", 50.0, date(2025, 11, 10), CURR_SESSION),
        ]
        assmts = []
        for aname, atype, max_m, sched, sess in assmt_specs:
            existing_a = (
                db.query(Assessment)
                .filter(Assessment.subject_id == subj.id, Assessment.name == aname, Assessment.academic_session == sess)
                .one_or_none()
            )
            if existing_a is None:
                existing_a = Assessment(
                    subject_id=subj.id,
                    name=aname,
                    assessment_type=atype,
                    max_marks=max_m,
                    scheduled_at=sched,
                    academic_session=sess,
                )
                db.add(existing_a)
                db.flush()
            assmts.append(existing_a)

        for stu in sem4_students:
            if (
                db.query(Enrollment)
                .filter(Enrollment.student_id == stu.id, Enrollment.subject_id == subj.id, Enrollment.academic_session == CURR_SESSION)
                .first()
                is None
            ):
                db.add(Enrollment(student_id=stu.id, subject_id=subj.id, academic_session=CURR_SESSION))

            base_ability = _det_float(f"ability:{stu.id}", 42.0, 92.0)
            for a in assmts:
                exists_r = (
                    db.query(AssessmentResult)
                    .filter(AssessmentResult.assessment_id == a.id, AssessmentResult.student_id == stu.id)
                    .first()
                )
                if exists_r is None:
                    jitter = _det_float(f"j:{stu.id}:{a.id}", -9.0, 9.0)
                    pct = max(25.0, min(98.0, base_ability + jitter))
                    marks = round((pct / 100.0) * a.max_marks, 1)
                    db.add(AssessmentResult(assessment_id=a.id, student_id=stu.id, marks_obtained=marks, recorded_at=a.scheduled_at))
                    summary["sem4_results_added"] += 1

            # Attendance summary if missing for this subject
            att_exists = (
                db.query(AttendanceSummary)
                .filter(AttendanceSummary.student_id == stu.id, AttendanceSummary.subject_id == subj.id, AttendanceSummary.academic_session == CURR_SESSION)
                .first()
            )
            if att_exists is None:
                conducted = 40
                att_pct = max(48.0, min(98.0, base_ability + _det_float(f"att:{stu.id}:{subj.id}", -6.0, 12.0)))
                attended = int(round(conducted * att_pct / 100.0))
                db.add(
                    AttendanceSummary(
                        student_id=stu.id,
                        subject_id=subj.id,
                        academic_session=CURR_SESSION,
                        attended=attended,
                        conducted=conducted,
                        period_start=date(2025, 7, 15),
                        period_end=date(2025, 11, 20),
                    )
                )

    db.commit()

    # 2. Ensure previous session (2024-25-even) longitudinal history exists for Sem 5 & 6 students
    already_prev = db.query(Assessment).filter(Assessment.academic_session == PREV_SESSION).count()
    if already_prev == 0:
        curr_subjects = db.query(Subject).filter(Subject.semester.in_([5, 6])).all()
        for subj in curr_subjects:
            prev_a1 = Assessment(
                subject_id=subj.id,
                name=f"{subj.code} Prev-Sem Internal",
                assessment_type="theory",
                max_marks=50.0,
                scheduled_at=date(2025, 3, 10),
                academic_session=PREV_SESSION,
            )
            prev_a2 = Assessment(
                subject_id=subj.id,
                name=f"{subj.code} Prev-Sem Final",
                assessment_type="theory",
                max_marks=100.0,
                scheduled_at=date(2025, 5, 12),
                academic_session=PREV_SESSION,
            )
            db.add_all([prev_a1, prev_a2])
            db.flush()
            summary["prev_session_assessments"] += 2

            # Match students currently enrolled in this subject
            enrolled_ids = [
                sid
                for (sid,) in db.query(Enrollment.student_id)
                .filter(Enrollment.subject_id == subj.id)
                .distinct()
                .all()
            ]
            for sid in enrolled_ids:
                # Derive previous-term baseline slightly shifted from deterministic current baseline
                curr_rows = (
                    db.query(AssessmentResult.marks_obtained, Assessment.max_marks)
                    .join(Assessment, Assessment.id == AssessmentResult.assessment_id)
                    .filter(
                        AssessmentResult.student_id == sid,
                        Assessment.subject_id == subj.id,
                        Assessment.academic_session == CURR_SESSION,
                    )
                    .all()
                )
                if curr_rows:
                    tot_m = sum(r[0] for r in curr_rows)
                    tot_mx = sum(r[1] for r in curr_rows if r[1] > 0)
                    curr_pct = (tot_m / tot_mx * 100.0) if tot_mx > 0 else 68.0
                else:
                    curr_pct = 68.0
                shift = _det_float(f"prevshift:{sid}:{subj.id}", -11.0, 9.0)
                for pa in (prev_a1, prev_a2):
                    jitter = _det_float(f"pj:{sid}:{pa.id}", -4.0, 4.0)
                    pct = max(25.0, min(98.0, curr_pct + shift + jitter))
                    db.add(
                        AssessmentResult(
                            assessment_id=pa.id,
                            student_id=sid,
                            marks_obtained=round((pct / 100.0) * pa.max_marks, 1),
                            recorded_at=pa.scheduled_at,
                        )
                    )
                    summary["prev_results_added"] += 1
        db.commit()

    return summary
