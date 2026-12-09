from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.auth import hash_password
from backend.main import app
from database import sandbox


SNAPSHOT = Path(__file__).resolve().parents[1] / "sql" / "exam-module" / "test-snapshot.sql"
API = "/api/v1"
STUDENT_EXAMS = API + "/me/exams"
INVIGILATIONS = API + "/teacher/invigilations"
TERM = "2026-2027-1"
PASSWORD = "example-exam-test-password"


@pytest.fixture
def exam_database(monkeypatch, backend_db_options):
    with sandbox(schema=SNAPSHOT) as connection:
        monkeypatch.setenv("DB_NAME", connection.database)
        encoded_password = hash_password(PASSWORD)
        with connection.cursor() as db:
            # The application must resolve courses and terms through the actual enrollment tables.
            db.execute("DROP VIEW preflight_enrollment_result")
            for identity, student_no, teacher_no, role in (
                ("S1", "S1", None, "STUDENT"),
                ("S2-no-role", "S2", None, None),
                ("S3", "S3", None, "STUDENT"),
                ("S4-dropped", "S4", None, "STUDENT"),
                ("T-C", None, "T-C", "TEACHER"),
                ("teacher-no-identity", None, None, "TEACHER"),
            ):
                db.execute("""INSERT INTO user_account(login_name,password_hash,student_no,teacher_no)
                              VALUES (%s,%s,%s,%s)""", (identity, encoded_password, student_no, teacher_no))
                if role:
                    db.execute("INSERT INTO user_role VALUES (%s,%s)", (db.lastrowid, role))
            db.execute("""INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at,state) VALUES
                          (21001,'MIDTERM','REGULAR','2026-11-06 09:00','2026-11-06 11:00','DRAFT'),
                          (21002,'MIDTERM','REGULAR','2026-11-07 09:00','2026-11-07 11:00','CANCELLED'),
                          (21003,'MIDTERM','REGULAR','2026-11-08 09:00','2026-11-08 11:00','PUBLISHED')""")
            db.execute("""INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES
                          (21001,1,'A101'),(21002,1,'A101'),(21003,4,'A101')""")
            db.execute("""INSERT INTO invigilation (exam_id,teacher_no,room_code) VALUES
                          (21001,'T-C','A101'),(21002,'T-C','A101'),(21003,'T-C','A101')""")
            db.execute("UPDATE enrollment SET state='DROPPED' WHERE enrollment_id=4")
        yield


@contextmanager
def signed_in(login):
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post(API + "/auth/login", json={"login_name": login, "password": PASSWORD})
        assert response.status_code == 200, response.text
        yield client


def schedule(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_student_sees_only_own_published_exams(exam_database):
    with signed_in("S1") as student:
        rows = schedule(student, STUDENT_EXAMS, student_no="S3")
        assert [(row["exam_period"], row["attempt_kind"], row["room_code"]) for row in rows] == [
            ("MIDTERM", "REGULAR", "A101"),
            ("FINAL", "REGULAR", "A101"),
            ("FINAL", "FOLLOW_UP", "A102"),
        ]
        assert {(row["campus_code"], row["course_code"]) for row in rows} == {("CP", "DB26")}
        assert {row["room_code"] for row in rows} == {"A101", "A102"}
        assert "ticket_no" not in rows[0] and "seat_no" not in rows[0]

    with signed_in("S3") as student:
        rows = schedule(student, STUDENT_EXAMS, exam_period="MIDTERM")
        assert [row["exam_id"] for row in rows] == [101]
        assert rows[0]["room_code"] == "A102"

    with signed_in("S4-dropped") as student:
        assert schedule(student, STUDENT_EXAMS) == []


def test_follow_up_is_filterable_by_original_term(exam_database):
    with signed_in("S1") as student:
        rows = schedule(student, STUDENT_EXAMS, term=TERM, exam_period="FINAL")
        assert [row["attempt_kind"] for row in rows] == ["REGULAR", "FOLLOW_UP"]
        assert rows[0]["starts_at"] == "2026-12-21T09:00:00"
        follow_up = rows[1]
        assert follow_up["attempt_kind"] == "FOLLOW_UP"
        assert follow_up["origin_term"] == TERM
        assert follow_up["starts_at"] == "2027-03-02T09:00:00"
        assert schedule(student, STUDENT_EXAMS, term="2026-2027-2") == []
        invalid = student.get(STUDENT_EXAMS, params={"exam_period": "OTHER"})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "INVALID_INPUT"


def test_teacher_sees_own_published_rooms_once(exam_database):
    with signed_in("T-C") as teacher:
        rows = schedule(teacher, INVIGILATIONS, teacher_no="T-A")
        assert [(row["exam_period"], row["attempt_kind"], row["room_code"]) for row in rows] == [
            ("MIDTERM", "REGULAR", "A101"),
            ("MIDTERM", "FOLLOW_UP", "A102"),
            ("FINAL", "REGULAR", "A101"),
            ("FINAL", "FOLLOW_UP", "A102"),
        ]
        assert {row["course_name"] for row in rows} == {"数据库原理"}
        assert all("student_no" not in row for row in rows)
        final = schedule(teacher, INVIGILATIONS, term=TERM, exam_period="FINAL")
        assert [row["attempt_kind"] for row in final] == ["REGULAR", "FOLLOW_UP"]
        assert schedule(teacher, INVIGILATIONS, term="2026-2027-2") == []


def test_exam_queries_require_login_role_and_linked_identity(exam_database):
    with TestClient(app, base_url="https://testserver") as guest:
        for path in (STUDENT_EXAMS, INVIGILATIONS):
            response = guest.get(path)
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "SESSION_REQUIRED"

    for login, path in (
        ("S1", INVIGILATIONS), ("T-C", STUDENT_EXAMS),
        ("S2-no-role", STUDENT_EXAMS), ("teacher-no-identity", INVIGILATIONS),
    ):
        with signed_in(login) as client:
            response = client.get(path)
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "FORBIDDEN"
