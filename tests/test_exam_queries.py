from contextlib import contextmanager

from fastapi.testclient import TestClient
import pytest

from backend.auth import hash_password
from backend.main import app
from exam_module.database_v2 import exam_sandbox, execute, seed_accounts


API = "/api/v1"
STUDENT_EXAMS = API + "/me/exams"
INVIGILATIONS = API + "/teacher/invigilations"
TERM = "2026-2027-1"
PASSWORD = "example-exam-test-password"
CAMPUS_BY_ROOM = {"A101": ("MAIN", "海淀校本部"), "A102": ("SHAHE", "沙河校区")}


@pytest.fixture
def exam_database(exam_sandbox):
    seed_accounts(exam_sandbox, hash_password(PASSWORD), (
        ("S1", "STUDENT", "S1", None),
        ("S3", "STUDENT", "S3", None),
        ("S4-dropped", "STUDENT", "S4", None),
        ("student-no-identity", "STUDENT", None, None),
        ("T-C", "TEACHER", None, "T-C"),
        ("teacher-no-identity", "TEACHER", None, None),
        ("exam-admin", "ADMIN", None, None),
    ))
    execute(exam_sandbox, """INSERT INTO exam (exam_id,term_code,course_code,exam_period,attempt_kind,starts_at,ends_at,state) VALUES
                             (4,'2026-2027-1','DB26','FINAL','REGULAR','2026-12-21 09:00','2026-12-21 11:00','PUBLISHED'),
                             (101,'2026-2027-1','DB26','MIDTERM','REGULAR','2026-11-04 09:00','2026-11-04 11:00','PUBLISHED'),
                             (102,'2026-2027-1','DB26','FINAL','FOLLOW_UP','2027-03-02 09:00','2027-03-02 11:00','PUBLISHED'),
                             (103,'2026-2027-1','DB26','MIDTERM','FOLLOW_UP','2026-11-11 09:00','2026-11-11 11:00','PUBLISHED'),
                             (21001,'2026-2027-1','DB26','BEGINNING','FOLLOW_UP','2026-09-07 09:00','2026-09-07 11:00','DRAFT'),
                             (21002,'2026-2027-1','DB26','MIDTERM','REGULAR','2026-11-07 09:00','2026-11-07 11:00','CANCELLED'),
                             (21003,'2026-2027-1','DB26','BEGINNING','REGULAR','2026-08-30 09:00','2026-08-30 11:00','PUBLISHED')""")
    execute(exam_sandbox, """INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES
                             (4,1,'A101'),(4,2,'A101'),(4,3,'A102'),(4,4,'A102'),
                             (101,1,'A101'),(101,2,'A101'),(101,3,'A102'),
                             (102,1,'A102'),(102,2,'A102'),(102,3,'A102'),(103,2,'A102'),
                             (21001,1,'A101'),(21002,1,'A101'),(21003,4,'A101')""")
    execute(exam_sandbox, """INSERT INTO invigilation (exam_id,teacher_no,room_code) VALUES
                             (4,'T-A','A101'),(4,'T-C','A101'),(4,'T-B','A102'),
                             (101,'T-C','A101'),(101,'T-B','A102'),(102,'T-C','A102'),(103,'T-C','A102'),
                             (21001,'T-C','A101'),(21002,'T-C','A101'),(21003,'T-C','A101')""")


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


def campus_by_room(rows):
    return {row["room_code"]: (row["campus_code"], row["campus_name"]) for row in rows}


def test_exam_room_catalog_shows_campuses(exam_database):
    with signed_in("exam-admin") as admin:
        assert campus_by_room(schedule(admin, API + "/exam-rooms")) == {
            **CAMPUS_BY_ROOM, "A103": ("MAIN", "海淀校本部"),
        }


def test_student_sees_only_own_published_exams(exam_database):
    with signed_in("S1") as student:
        rows = schedule(student, STUDENT_EXAMS, student_no="S3")
        assert [(row["exam_period"], row["attempt_kind"], row["room_code"]) for row in rows] == [
            ("MIDTERM", "REGULAR", "A101"),
            ("FINAL", "REGULAR", "A101"),
            ("FINAL", "FOLLOW_UP", "A102"),
        ]
        assert {(row["building"], row["course_code"], row["origin_term"]) for row in rows} == {
            ("教学楼", "DB26", TERM),
        }
        assert {row["room_name"] for row in rows} == {"A101", "A102"}
        assert campus_by_room(rows) == CAMPUS_BY_ROOM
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
        for invalid_period in ("OTHER", "MID", "FINAL_EXTRA"):
            invalid = student.get(STUDENT_EXAMS, params={"exam_period": invalid_period})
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
        assert campus_by_room(rows) == CAMPUS_BY_ROOM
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

        for login in ("student-no-identity", "teacher-no-identity"):
            response = guest.post(API + "/auth/login", json={"login_name": login, "password": PASSWORD})
            assert response.status_code == 401, response.text
            assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"

    for login, path in (
        ("S1", INVIGILATIONS), ("T-C", STUDENT_EXAMS), ("exam-admin", STUDENT_EXAMS),
    ):
        with signed_in(login) as client:
            response = client.get(path)
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "FORBIDDEN"


def test_v2_exam_account_revokes_sessions_on_password_change_and_lock(exam_database, exam_sandbox, monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "1")
    with signed_in("S1") as student, signed_in("S1") as second_session:
        me = schedule(student, API + "/auth/me")
        body = {"old_password": PASSWORD, "new_password": "updated-exam-test-password"}
        assert student.patch(API + "/auth/password", json=body).json()["error"]["code"] == "INVALID_CSRF"
        response = student.patch(API + "/auth/password", json=body, headers={"X-CSRF-Token": me["csrf_token"]})
        assert response.status_code == 200, response.text
        for session in (student, second_session):
            assert session.get(STUDENT_EXAMS).status_code == 401

        stale_login = student.post(API + "/auth/login", json={"login_name": "S1", "password": PASSWORD})
        assert stale_login.status_code == 401
        new_login = student.post(API + "/auth/login", json={"login_name": "S1", "password": body["new_password"]})
        assert new_login.status_code == 200, new_login.text
        cookie = new_login.headers["set-cookie"].lower()
        assert all(option in cookie for option in ("httponly", "secure", "samesite=strict", "path=/api/v1"))
        assert student.get(STUDENT_EXAMS).status_code == 200
        execute(exam_sandbox, "UPDATE user_account SET account_state='LOCKED' WHERE login_name='S1'")
        assert student.get(STUDENT_EXAMS).status_code == 401
