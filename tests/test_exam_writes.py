from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime
from threading import Barrier
from types import SimpleNamespace

from fastapi.testclient import TestClient
from mysql.connector import Error as MySQLError
import pytest

from backend import exam_common as exam
from backend.auth import hash_password
from backend.main import app
from exam_module.database_v2 import exam_sandbox, execute, seed_accounts


API = "/api/v1"
TERM = "2026-2027-1"
COURSE = "DB26"
FINAL = "2026-12-21"
PASSWORD = "exam-write-fixture-password"


@pytest.fixture
def lab(exam_sandbox, monkeypatch):
    clock = SimpleNamespace(value=datetime.fromisoformat("2026-12-20T16:00:00"))
    monkeypatch.setattr(exam, "now", lambda: clock.value)
    accounts = [
        (teacher, "TEACHER", None, teacher)
        for teacher in ("T-A", "T-B", "T-C", "T-D", "T-N", "T-S")
    ] + [
        (student, "STUDENT", student, None)
        for student in ("S1", "S2", "S3", "S4")
    ] + [("exam-admin", "ADMIN", None, None)]
    seed_accounts(exam_sandbox, hash_password(PASSWORD), accounts)

    with ExitStack() as stack:
        actors = {}

        def actor(login):
            if login not in actors:
                client = stack.enter_context(TestClient(app, base_url="https://testserver"))
                if login is not None:
                    logged_in = client.post(API + "/auth/login", json={"login_name": login, "password": PASSWORD})
                    client.headers["X-CSRF-Token"] = ok(logged_in)["csrf_token"]
                actors[login] = client
            return actors[login]

        def at(timestamp):
            clock.value = datetime.fromisoformat(timestamp)

        def sql(statement, args=()):
            return execute(exam_sandbox, statement, args)

        yield SimpleNamespace(actor=actor, at=at, sql=sql)


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def rejects(response, status, error):
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == error, response.text


def slot(starts, ends):
    return {"starts_at": starts, "ends_at": ends}


def write_schedule(teacher, rows, *, period="FINAL", kind="REGULAR", when=None, course=COURSE, term=TERM):
    body = {"term": term, "exam_period": period, "attempt_kind": kind,
            "assignments": [{"enrollment_id": key, "room_code": room} for key, room in rows]}
    if when is not None:
        body["time"] = slot(*when)
    return teacher.put(f"{API}/teacher/exam-courses/{course}/schedule", json=body)


def monitors(admin, exam_id, rows):
    return admin.put(f"{API}/admin/exams/{exam_id}/invigilators", json={
        "assignments": [{"teacher_no": key, "room_code": room} for key, room in rows],
    })


def publish(admin, exam_id):
    return admin.post(f"{API}/admin/exams/{exam_id}/publish")


def final_exam(lab, *, four=False):
    rows = [(3, "A102"), (4, "A102")] if four else [(3, "A102")]
    teacher_a, teacher_b = lab.actor("T-A"), lab.actor("T-B")
    first = ok(write_schedule(teacher_a, [(1, "A101"), (2, "A101")],
                              when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    eid = first["exam_id"]
    assert ok(write_schedule(teacher_b, rows))["exam_id"] == eid
    admin = lab.actor("exam-admin")
    ok(monitors(admin, eid, [("T-C", "A101"), ("T-B", "A102")]))
    ok(publish(admin, eid))
    return eid


def apply(student, exam_id, reason="病假", proof="proof/sample"):
    return student.post(f"{API}/me/exams/{exam_id}/deferrals", json={"reason": reason, "evidence_ref": proof})


def review(admin, enrollment_id, period, state="APPROVED"):
    return admin.patch(f"{API}/admin/exam-deferrals/{enrollment_id}/{period}", json={"state": state})


def test_schedule_permissions_calendar_and_first_batch_rollback(lab):
    teacher = lab.actor("T-A")
    time = (FINAL + "T09:00:00", FINAL + "T11:00:00")
    rejects(write_schedule(lab.actor(None), [(1, "A101")], when=time), 401, "SESSION_REQUIRED")
    rejects(write_schedule(lab.actor("S1"), [(1, "A101")], when=time), 403, "FORBIDDEN")
    absent_csrf = teacher.headers.pop("X-CSRF-Token")
    rejects(write_schedule(teacher, [(1, "A101")], when=time), 403, "INVALID_CSRF")
    teacher.headers["X-CSRF-Token"] = absent_csrf
    rejects(write_schedule(lab.actor("T-C"), [(1, "A101")], when=time), 403, "EXAM_TEACHING_SCOPE_REQUIRED")
    rejects(write_schedule(teacher, [(3, "A101")], when=time), 403, "EXAM_CANDIDATE_NOT_OWN_STUDENT")
    rejects(write_schedule(teacher, [(5, "A101")], when=time, course="LAB26"), 403, "EXAM_TEACHING_SCOPE_REQUIRED")
    rejects(write_schedule(teacher, [(4, "A101")], when=time), 409, "EXAM_CANDIDATE_INELIGIBLE")
    rejects(write_schedule(teacher, [(6, "A101")], when=time), 409, "EXAM_CANDIDATE_INELIGIBLE")
    rejects(write_schedule(teacher, [(1, "A101")]), 422, "FIRST_EXAM_REQUIRES_TIME")
    rejects(write_schedule(teacher, [(1, "A101")], when=time, kind="REG"), 422, "INVALID_INPUT")
    rejects(write_schedule(teacher, [(1, "A101")], when=time, period="FIN"), 422, "INVALID_INPUT")
    for when in (("2026-12-20T23:59:59.999", time[1]), (time[0], "2027-01-04T00:00:00.001")):
        rejects(write_schedule(teacher, [(1, "A101")], when=when), 409, "FINAL_OUTSIDE_EXAM_WEEKS")
    for when in ((time[0], time[0]), (time[1], time[0]), ("2026-12-21T09:00:00.0001", time[1])):
        rejects(write_schedule(teacher, [(1, "A101")], when=when), 422, "INVALID_INPUT")
    rejects(write_schedule(teacher, [(1, "A101"), (1, "A102")], when=time), 422, "INVALID_INPUT")
    rejects(write_schedule(teacher, [(1, "A101"), (2, "MISSING")], when=time), 409, "DATA_CONFLICT")
    assert lab.sql("SELECT COUNT(*) FROM exam") == [(0,)]
    assert lab.sql("SELECT COUNT(*) FROM exam_candidate") == [(0,)]
    lab.sql("UPDATE classroom SET exam_capacity=0 WHERE room_code='A103'")
    rejects(write_schedule(teacher, [(1, "A103")], when=time), 409, "EXAM_ROOM_UNAVAILABLE")
    lab.sql("UPDATE classroom SET exam_capacity=2,is_active=0 WHERE room_code='A103'")
    rejects(write_schedule(teacher, [(1, "A103")], when=time), 409, "EXAM_ROOM_UNAVAILABLE")
    data = ok(write_schedule(teacher, [(1, "A101")], when=("2026-12-21T00:00:00", "2027-01-04T00:00:00")))
    assert data["created"] and data["starts_at"] == "2026-12-21T00:00:00"


def test_combined_publication_capacity_monitors_and_rollback(lab):
    admin, a, b = lab.actor("exam-admin"), lab.actor("T-A"), lab.actor("T-B")
    time = (FINAL + "T09:00:00", FINAL + "T11:00:00")
    first = ok(write_schedule(a, [(1, "A101"), (2, "A101")], when=time))
    eid = first["exam_id"]
    rejects(publish(admin, eid), 409, "EXAM_ROSTER_INCOMPLETE")
    rejects(write_schedule(b, [(3, "A101")], when=(FINAL + "T10:00:00", FINAL + "T12:00:00")),
            409, "EXAM_TIME_ALREADY_SET")
    rejects(write_schedule(b, [(3, "A101")]), 409, "EXAM_ROOM_FULL")
    assert lab.sql("SELECT COUNT(*) FROM exam_candidate WHERE exam_id=%s", (eid,)) == [(2,)]
    assert ok(write_schedule(b, [(3, "A102")]))["exam_id"] == eid
    assert ok(b.get(f"{API}/teacher/exam-courses/{COURSE}/roster", params={"term": TERM, "exam_period": "FINAL"}))[
        "candidates"][0]["enrollment_id"] == 3
    rejects(publish(admin, eid), 409, "EXAM_ROOM_WITHOUT_INVIGILATOR")
    rejects(monitors(a, eid, [("T-C", "A101")]), 403, "FORBIDDEN")
    rejects(monitors(admin, eid, [("T-C", "A101"), ("T-C", "A102")]), 422, "INVALID_INPUT")
    ok(monitors(admin, eid, [("T-C", "A101")]))
    rejects(monitors(admin, eid, [("T-C", "A103")]), 409, "EXAM_INVIGILATION_INVALID")
    assert lab.sql("SELECT teacher_no,room_code FROM invigilation WHERE exam_id=%s", (eid,)) == [("T-C", "A101")]
    rejects(publish(admin, eid), 409, "EXAM_ROOM_WITHOUT_INVIGILATOR")
    assert len(ok(monitors(admin, eid, [("T-C", "A101"), ("T-A", "A101"), ("T-B", "A102")]))["invigilators"]) == 3
    assert ok(publish(admin, eid))["state"] == "PUBLISHED"
    assert [row["exam_id"] for row in ok(lab.actor("S3").get(API + "/me/exams"))] == [eid]
    assert [row["room_code"] for row in ok(lab.actor("T-C").get(API + "/teacher/invigilations"))] == ["A101"]
    rejects(monitors(admin, eid, [("T-C", "A101")]), 409, "EXAM_ROOM_WITHOUT_INVIGILATOR")
    assert lab.sql("SELECT COUNT(*) FROM invigilation WHERE exam_id=%s", (eid,)) == [(3,)]
    assert ok(admin.post(f"{API}/admin/exams/{eid}/unpublish"))["state"] == "DRAFT"
    lab.sql("UPDATE classroom SET exam_capacity=3 WHERE room_code='A101'")
    assert ok(write_schedule(b, [(3, "A101")]))["exam_id"] == eid
    assert lab.sql("SELECT DISTINCT room_code FROM invigilation WHERE exam_id=%s", (eid,)) == [("A101",)]
    assert ok(publish(admin, eid))["state"] == "PUBLISHED"


def test_room_student_invigilator_and_teaching_time_conflicts(lab):
    admin, a, b = lab.actor("exam-admin"), lab.actor("T-A"), lab.actor("T-B")
    lesson = ("2026-11-02T09:00:00", "2026-11-02T10:00:00")
    for room in ("A103", "A101"):
        rejects(write_schedule(a, [(1, room)], period="MIDTERM", when=lesson), 409, "EXAM_TEACHING_CONFLICT")
    first = ok(write_schedule(a, [(1, "A101")], period="MIDTERM",
                              when=("2026-11-04T09:00:00", "2026-11-04T11:00:00")))
    ok(monitors(admin, first["exam_id"], [("T-C", "A101")]))
    overlap = ("2026-11-04T10:59:59.999", "2026-11-04T12:00:00")
    rejects(write_schedule(b, [(3, "A101")], period="BEGINNING", when=overlap), 409, "EXAM_ROOM_TIME_CONFLICT")
    rejects(write_schedule(a, [(1, "A102")], period="BEGINNING", when=overlap), 409, "EXAM_STUDENT_TIME_CONFLICT")
    other = ok(write_schedule(b, [(3, "A102")], period="BEGINNING", when=overlap))
    eid = other["exam_id"]
    rejects(monitors(admin, eid, [("T-C", "A102")]), 409, "EXAM_INVIGILATOR_TIME_CONFLICT")
    assert ok(admin.patch(f"{API}/admin/exams/{eid}/time",
                          json=slot("2026-11-04T11:00:00", "2026-11-04T12:00:00")))["starts_at"].endswith("11:00:00")
    ok(monitors(admin, eid, [("T-C", "A102")]))
    rejects(admin.patch(f"{API}/admin/exams/{eid}/time", json=slot(*overlap)), 409,
            "EXAM_INVIGILATOR_TIME_CONFLICT")
    assert lab.sql("SELECT starts_at FROM exam WHERE exam_id=%s", (eid,)) == [
        (datetime.fromisoformat("2026-11-04T11:00:00"),),
    ]


def test_deferral_cutoffs_material_privacy_and_rebooking(lab):
    eid = final_exam(lab)
    s1, s2, teacher, admin = (lab.actor(role) for role in ("S1", "S2", "T-A", "exam-admin"))
    for reason, proof in (("\t\n", "ok"), ("ok", "　\t"), ("字" * 501, "ok"), ("ok", "证" * 251)):
        rejects(apply(s1, eid, reason, proof), 422, "INVALID_INPUT")
    rejects(apply(lab.actor("S4"), eid), 404, "DEFERRAL_EXAM_NOT_FOUND")
    assert ok(apply(s1, eid, "字" * 500, "证" * 250), 201)["state"] == "PENDING"
    rejects(apply(s1, eid), 409, "DEFERRAL_ALREADY_EXISTS")
    assert ok(s2.get(API + "/me/exam-deferrals")) == []
    assert len(ok(s1.get(API + "/me/exam-deferrals"))[0]["evidence_ref"]) == 250
    rejects(teacher.get(API + "/admin/exam-deferrals"), 403, "FORBIDDEN")
    rejects(review(teacher, 1, "FINAL"), 403, "FORBIDDEN")
    lab.at(FINAL + "T09:00:00")
    rejects(apply(s2, eid), 409, "DEFERRAL_DEADLINE_PASSED")
    rejects(review(admin, 1, "FINAL"), 409, "DEFERRAL_DEADLINE_PASSED")
    lab.at(FINAL + "T08:59:59.999")
    rejects(review(admin, 1, "FINAL", "APPROVE"), 422, "INVALID_INPUT")
    assert ok(review(admin, 1, "FINAL"))["state"] == "APPROVED"
    rejects(review(admin, 1, "FINAL", "REJECTED"), 409, "DEFERRAL_ALREADY_REVIEWED")
    assert ok(admin.post(f"{API}/admin/exams/{eid}/cancel"))["state"] == "CANCELLED"
    replacement = ok(write_schedule(teacher, [(1, "A101"), (2, "A101")],
                                    when=("2026-12-22T09:00:00", "2026-12-22T11:00:00")))["exam_id"]
    assert eid != replacement
    ok(write_schedule(lab.actor("T-B"), [(3, "A102")]))
    ok(monitors(admin, replacement, [("T-C", "A101"), ("T-B", "A102")]))
    ok(publish(admin, replacement))
    assert ok(s1.get(API + "/me/exam-deferrals"))[0]["state"] == "APPROVED"
    roster_url = f"{API}/teacher/exam-courses/{COURSE}/roster"
    follow = ok(teacher.get(roster_url, params={"term": TERM, "exam_period": "FINAL", "attempt_kind": "FOLLOW_UP"}))
    assert [(row["enrollment_id"], row["participation_kind"]) for row in follow["candidates"]] == [(1, "DEFERRED")]


def grade_setup(lab, *, final_corrections=True):
    admin = lab.actor("exam-admin")
    scale = ok(admin.post(API + "/admin/exam-grade-scales", json={
        "scale_code": "NUM-70", "version_no": 1, "scale_name": "测试总评", "value_kind": "NUMERIC",
        "rules": [{"min_score": 0, "max_score": "69.99", "gpa": 0, "passed": False},
                  {"min_score": 70, "max_score": 100, "gpa": 4, "passed": True}],
    }), 201)["scale_id"]
    for kind, opens, closes in (
        ("REGULAR", "2026-12-22T00:00:00", "2026-12-27T18:00:00"),
        ("FOLLOW_UP", "2027-03-02T11:30:00", "2027-03-05T18:00:00"),
    ):
        ok(admin.put(f"{API}/admin/exam-grade-windows/{TERM}/{kind}",
                     json={"opens_at": opens, "closes_at": closes}))
    if final_corrections:
        ok(admin.put(f"{API}/admin/exam-grade-correction-windows/{TERM}/FINAL", json={
            "opens_at": "2026-12-22T00:00:00", "closes_at": "2027-02-25T09:30:00",
        }))
    return scale


def sheet(teacher, exam_id, scale_id):
    return teacher.put(f"{API}/teacher/exams/{exam_id}/grade-sheet", json={"scale_id": scale_id})


def grade(teacher, exam_id, enrollment_id, **data):
    return teacher.put(f"{API}/teacher/exams/{exam_id}/grades/{enrollment_id}", json=data)


def submit(teacher, exam_id):
    return teacher.post(f"{API}/teacher/exams/{exam_id}/grade-sheet/submit")


def official_absent_results(lab, scale_id):
    window_id, = lab.sql("SELECT window_id FROM grade_input_window WHERE term_code=%s AND attempt_kind='REGULAR'",
                         (TERM,))[0]
    section_sheet = lab.sql("""INSERT INTO grade_sheet(section_id,window_id,scale_id,state,submitted_at,published_at)
                              VALUES (2,%s,%s,'PUBLISHED','2027-02-23 12:00','2027-02-23 13:00')""",
                          (window_id, scale_id))
    for eid, score, outcome in ((3, "69.99", 0), (4, "86.00", 1)):
        rule_id, gpa = lab.sql("SELECT rule_id,gpa FROM gpa_rule WHERE scale_id=%s AND passed=%s",
                               (scale_id, outcome))[0]
        lab.sql("""INSERT INTO grade(sheet_id,enrollment_id,total_score,rule_id,gpa_snapshot,
                                     credits_snapshot,hours_snapshot,nature_snapshot)
                   VALUES (%s,%s,%s,%s,%s,3,48,'专业课')""", (section_sheet, eid, score, rule_id, gpa))


def test_follow_up_and_one_sheet_per_exam_through_correction(lab):
    lab.sql("UPDATE enrollment SET state='ENROLLED' WHERE enrollment_id=4")
    lab.sql("UPDATE teaching_section SET enrolled_count=2 WHERE section_id=2")
    admin, a, b, s1 = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B", "S1"))
    eid = final_exam(lab, four=True)
    scale = grade_setup(lab)
    ok(apply(s1, eid), 201)
    ok(review(admin, 1, "FINAL"))
    lab.at(FINAL + "T11:00:00")
    original_sheet = ok(sheet(a, eid, scale))["sheet_id"]
    assert ok(sheet(b, eid, scale))["sheet_id"] == original_sheet
    for teacher in ("T-C", "T-N", "T-S"):
        rejects(sheet(lab.actor(teacher), eid, scale), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    assert ok(sheet(lab.actor("T-D"), eid, scale))["sheet_id"] == original_sheet
    assert lab.sql("SELECT COUNT(*) FROM grade_sheet WHERE exam_id=%s", (eid,)) == [(1,)]
    rejects(sheet(a, eid, scale + 1), 409, "EXAM_GRADE_SHEET_SCALE_ALREADY_SET")

    lab.at("2026-12-21T23:59:59.999")
    rejects(grade(a, eid, 2, total_score=65), 409, "EXAM_GRADE_WINDOW_CLOSED")
    lab.at("2026-12-22T00:00:00")
    rejects(grade(b, eid, 2, total_score=65), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    rejects(grade(a, eid, 3, grade_flag="ABSENT"), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    rejects(grade(lab.actor("T-D"), eid, 3, grade_flag="ABSENT"), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    for teacher in ("T-N", "T-S"):
        rejects(grade(lab.actor(teacher), eid, 2, total_score=65), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    rejects(grade(a, eid, 2, grade_flag="ABS"), 422, "INVALID_INPUT")
    rejects(grade(a, eid, 1, total_score=80), 409, "EXAM_DEFERRAL_FLAG_MISMATCH")
    assert ok(grade(a, eid, 1, grade_flag="DEFERRED"))["outcome"] == "INSERTED"
    assert ok(grade(a, eid, 2, total_score=65))["outcome"] == "INSERTED"
    assert ok(grade(a, eid, 2, total_score=65))["outcome"] == "UNCHANGED"
    assert ok(grade(lab.actor("T-D"), eid, 2, total_score=65))["outcome"] == "UNCHANGED"
    rejects(grade(a, eid, 2, total_score=75), 409, "GRADE_CORRECTION_REQUIRED")
    rejects(submit(a, eid), 409, "EXAM_GRADES_INCOMPLETE")
    ok(grade(b, eid, 3, grade_flag="ABSENT"))
    ok(grade(b, eid, 4, grade_flag="ABSENT"))
    rejects(submit(admin, eid), 403, "FORBIDDEN")
    assert ok(submit(b, eid))["state"] == "PUBLISHED"

    lab.at("2027-02-25T09:30:00")
    when = ("2027-03-02T09:00:00", "2027-03-02T11:00:00")
    follow = ok(write_schedule(a, [(1, "A101"), (2, "A101")], kind="FOLLOW_UP", when=when))["exam_id"]
    ok(monitors(admin, follow, [("T-C", "A101")]))
    rejects(write_schedule(b, [(3, "A102")], kind="FOLLOW_UP"), 409, "EXAM_CANDIDATE_INELIGIBLE")
    rejects(publish(admin, follow), 409, "FINAL_COURSE_RESULTS_PENDING")
    official_absent_results(lab, scale)
    rejects(publish(admin, follow), 409, "EXAM_ROSTER_INCOMPLETE")
    rejects(write_schedule(b, [(4, "A102")], kind="FOLLOW_UP"), 409, "EXAM_CANDIDATE_INELIGIBLE")
    assert ok(write_schedule(b, [(3, "A102")], kind="FOLLOW_UP"))["exam_id"] == follow
    ok(monitors(admin, follow, [("T-C", "A101"), ("T-B", "A102")]))
    ok(publish(admin, follow))
    assert [row["exam_id"] for row in ok(s1.get(API + "/me/exams", params={"term": TERM}))] == [eid, follow]
    assert ok(s1.get(API + "/me/exams", params={"term": "2026-2027-2"})) == []

    lab.at("2027-03-02T11:00:00")
    follow_sheet = ok(sheet(a, follow, scale))["sheet_id"]
    assert ok(sheet(b, follow, scale))["sheet_id"] == follow_sheet
    assert lab.sql("SELECT COUNT(*) FROM grade_sheet WHERE exam_id=%s", (follow,)) == [(1,)]
    lab.at("2027-03-02T11:30:00")
    rejects(grade(a, follow, 1, total_score="-0.01"), 422, "INVALID_INPUT")
    rejects(grade(a, follow, 1, total_score="100.01"), 422, "INVALID_INPUT")
    rejects(grade(a, follow, 1, grade_flag="DEFERRED"), 409, "EXAM_DEFERRAL_FLAG_MISMATCH")
    assert ok(grade(a, follow, 1, total_score=0))["score_mark"] == "NORMAL"
    assert ok(grade(a, follow, 2, total_score=100))["score_mark"] == "MAKEUP"
    lab.at("2027-03-05T18:00:00")
    rejects(grade(b, follow, 3, total_score=75), 409, "EXAM_GRADE_WINDOW_CLOSED")
    lab.at("2027-03-05T17:59:59.999")
    assert ok(grade(b, follow, 3, total_score=75))["participation_kind"] == "MAKEUP"
    b_rows = ok(b.get(f"{API}/teacher/exams/{follow}/grade-sheet"))["grades"]
    assert [row["enrollment_id"] for row in b_rows] == [3]
    assert ok(submit(a, follow))["state"] == "PUBLISHED"
    assert ok(submit(b, follow))["state"] == "PUBLISHED"

    url = f"{API}/teacher/exams/{follow}/grades/1/corrections"
    change = {"score": {"total_score": 72}, "reason": "核对试卷后更正"}
    rejects(b.post(url, json=change), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    pending = ok(a.post(url, json=change), 201)
    rejects(a.post(url, json=change), 409, "GRADE_CORRECTION_PENDING")
    rows = ok(admin.get(f"{API}/admin/exams/{follow}/grade-sheet"))["grades"]
    assert [(row["total_score"], row["version_no"]) for row in rows] == [(0, 1), (100, 1), (75, 1)]
    pending_rows = ok(admin.get(API + "/admin/exam-grade-corrections", params={"state": "PENDING"}))
    assert [row["request_id"] for row in pending_rows] == [pending["request_id"]]
    assert ok(b.get(f"{API}/teacher/exams/{follow}/grade-corrections")) == []
    reply = f"{API}/admin/exam-grade-corrections/{pending['request_id']}"
    corrected = ok(admin.patch(reply, json={"state": "APPROVED"}))["grade"]
    assert (corrected["total_score"], corrected["version_no"], corrected["score_mark"]) == (72, 2, "NORMAL")
    rejects(admin.patch(reply, json={"state": "APPROVED"}), 409, "GRADE_CORRECTION_ALREADY_REVIEWED")
    assert lab.sql("SELECT old_version,new_version FROM grade_log WHERE correction_request_id=%s",
                   (pending["request_id"],)) == [(1, 2)]
    assert lab.sql("""SELECT v.student_no,v.score_mark FROM v_student_grade v JOIN grade g USING (grade_id)
                      WHERE g.sheet_id=%s ORDER BY v.student_no""",
                   (follow_sheet,)) == [("S1", "NORMAL"), ("S2", "MAKEUP"), ("S3", "MAKEUP")]


def test_midterm_follow_up_only_contains_approved_midterm_deferrals(lab):
    admin, a, b = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B"))
    lab.at("2026-11-03T09:00:00")
    mid = ok(write_schedule(a, [(1, "A101"), (2, "A101")], period="MIDTERM",
                            when=("2026-11-04T09:00:00", "2026-11-04T11:00:00")))["exam_id"]
    ok(write_schedule(b, [(3, "A102")], period="MIDTERM"))
    ok(monitors(admin, mid, [("T-C", "A101"), ("T-B", "A102")]))
    ok(publish(admin, mid))
    ok(apply(lab.actor("S1"), mid), 201)
    ok(apply(lab.actor("S2"), mid), 201)
    ok(apply(lab.actor("S3"), mid), 201)
    ok(review(admin, 1, "MIDTERM"))
    ok(review(admin, 2, "MIDTERM", "REJECTED"))
    when = ("2026-11-11T09:00:00", "2026-11-11T11:00:00")
    eid = ok(write_schedule(a, [(1, "A101")], period="MIDTERM", kind="FOLLOW_UP", when=when))["exam_id"]
    rejects(write_schedule(a, [(2, "A101")], period="MIDTERM", kind="FOLLOW_UP"), 409, "EXAM_CANDIDATE_INELIGIBLE")
    rejects(write_schedule(b, [(3, "A102")], period="MIDTERM", kind="FOLLOW_UP"), 409, "EXAM_CANDIDATE_INELIGIBLE")
    ok(monitors(admin, eid, [("T-C", "A101")]))
    rejects(publish(admin, eid), 409, "ORIGINAL_DEFERRAL_WINDOW_OPEN")
    lab.at("2026-11-04T09:00:00")
    assert ok(publish(admin, eid))["state"] == "PUBLISHED"
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (eid,)) == [(1,)]


def add_students(lab, size):
    lab.sql("""INSERT INTO teaching_section
                   (section_id,term_code,course_code,section_no,planned_capacity,effective_capacity,enrolled_count,status)
               VALUES (88,%s,'DB26','88',65535,65535,%s,'IN_PROGRESS')""", (TERM, size))
    lab.sql("INSERT INTO section_teacher(section_id,teacher_no,role,can_enter_score) VALUES (88,'T-A','LEAD',1)")
    lab.sql("SET SESSION cte_max_recursion_depth=65535")
    lab.sql("CREATE TEMPORARY TABLE api_load_numbers (n INT PRIMARY KEY)")
    lab.sql("""INSERT INTO api_load_numbers (n)
               WITH RECURSIVE series AS (SELECT 1 AS n UNION ALL SELECT n+1 FROM series WHERE n<%s)
               SELECT n FROM series""", (size,))
    lab.sql("""INSERT INTO student(student_no,class_no,student_name,academic_state)
               SELECT CONCAT('X',LPAD(n,8,'0')),'CLS',CONCAT('样例考生',n),'ACTIVE'
               FROM api_load_numbers""")
    lab.sql("""INSERT INTO enrollment(section_id,student_no,state,is_exempt)
               SELECT 88,CONCAT('X',LPAD(n,8,'0')),'ENROLLED',0 FROM api_load_numbers ORDER BY n""")
    ids = [eid for (eid,) in lab.sql("SELECT enrollment_id FROM enrollment WHERE section_id=88 ORDER BY enrollment_id")]
    assert len(ids) == size
    return ids


def race(action, items):
    barrier = Barrier(len(items))

    def request(item):
        barrier.wait(25)
        return action(item)

    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        return list(pool.map(request, items))


def test_64_writes_share_one_exam_and_one_last_seat(lab):
    a = lab.actor("T-A")
    ids = add_students(lab, 64)
    time = (FINAL + "T09:00:00", FINAL + "T11:00:00")
    starts = race(lambda _: write_schedule(a, [(1, "A101")], when=time), list(range(64)))
    saved = [ok(response) for response in starts]
    assert sum(row["created"] for row in saved) == 1
    assert len({row["exam_id"] for row in saved}) == 1
    eid = saved[0]["exam_id"]
    race_results = race(lambda eid: write_schedule(a, [(eid, "A101")]), ids)
    assert sum(r.status_code == 200 for r in race_results) == 1
    assert sum(r.status_code == 409 and r.json()["error"]["code"] == "EXAM_ROOM_FULL" for r in race_results) == 63
    assert lab.sql("SELECT COUNT(*),COUNT(DISTINCT enrollment_id) FROM exam_candidate WHERE exam_id=%s", (eid,)) == [
        (2, 2),
    ]
    assert lab.sql("SELECT COUNT(*) FROM exam") == [(1,)]


def test_64_requests_commit_one_deferral_decision_and_one_grade(lab):
    admin, a, s1 = (lab.actor(role) for role in ("exam-admin", "T-A", "S1"))
    eid = final_exam(lab)
    ok(apply(s1, eid), 201)
    decisions = race(lambda _: review(admin, 1, "FINAL"), list(range(64)))
    assert sum(r.status_code == 200 for r in decisions) == 1
    assert sum(r.status_code == 409 and r.json()["error"]["code"] == "DEFERRAL_ALREADY_REVIEWED"
               for r in decisions) == 63
    assert lab.sql("SELECT state FROM deferral_req WHERE enrollment_id=1 AND exam_period='FINAL'") == [("APPROVED",)]
    scale = grade_setup(lab)
    lab.at("2026-12-22T09:00:00")
    sid = ok(sheet(a, eid, scale))["sheet_id"]
    writes = race(lambda score: grade(a, eid, 2, total_score=score), list(range(64)))
    winners = [ok(r) for r in writes if r.status_code == 200]
    assert len(winners) == 1 and winners[0]["outcome"] == "INSERTED"
    assert sum(r.status_code == 409 and r.json()["error"]["code"] == "GRADE_CORRECTION_REQUIRED"
               for r in writes) == 63
    assert lab.sql("SELECT COUNT(*),MAX(total_score),MAX(version_no) FROM grade WHERE sheet_id=%s", (sid,)) == [
        (1, winners[0]["total_score"], 1),
    ]


def test_api_room_capacity_at_65535_and_one_over(lab):
    a, b, admin = (lab.actor(role) for role in ("T-A", "T-B", "exam-admin"))
    lab.sql("UPDATE classroom SET exam_capacity=65535,seat_count=65535 WHERE room_code='A101'")
    ids = add_students(lab, 65534)
    full = ok(write_schedule(a, [(1, "A101"), *((eid, "A101") for eid in ids)],
                             when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    eid = full["exam_id"]
    assert full["written_candidates"] == 65535
    rejects(write_schedule(a, [(2, "A101")]), 409, "EXAM_ROOM_FULL")
    assert lab.sql("SELECT COUNT(*),COUNT(DISTINCT enrollment_id) FROM exam_candidate WHERE exam_id=%s", (eid,)) == [
        (65535, 65535),
    ]
    ok(write_schedule(a, [(2, "A102")]))
    ok(write_schedule(b, [(3, "A102")]))
    ok(monitors(admin, eid, [("T-C", "A101"), ("T-B", "A102")]))
    assert ok(publish(admin, eid))["state"] == "PUBLISHED"
    assert lab.sql("""SELECT room_code,COUNT(*) FROM exam_candidate WHERE exam_id=%s
                      GROUP BY room_code ORDER BY room_code""", (eid,)) == [("A101", 65535), ("A102", 2)]


def test_teaching_and_selection_cannot_introduce_exam_conflicts(lab):
    a, admin = lab.actor("T-A"), lab.actor("exam-admin")
    time = ("2026-11-04T09:00:00", "2026-11-04T11:00:00")
    eid = ok(write_schedule(a, [(1, "A101")], period="MIDTERM", when=time))["exam_id"]
    ok(monitors(admin, eid, [("T-C", "A101")]))
    lab.sql("INSERT INTO section_teacher(section_id,teacher_no,role) VALUES (3,'T-C','CO_LEAD')")

    def assign(section, teacher, room, weeks=512, start=1, end=2):
        lab.sql("CALL sp_assign_schedule(%s,%s,%s,%s,'ANY',3,%s,%s,%s,@schedule_id)",
                (section, teacher, room, "LAB" if section == 3 else "THEORY", start, end, weeks))
        return lab.sql("SELECT @schedule_id")[0][0]

    def rejects_conflict(operation, *args):
        with pytest.raises(MySQLError, match="EXAM_TEACHING_CONFLICT") as rejected:
            operation(*args)
        assert (rejected.value.errno, rejected.value.sqlstate) == (1644, "45000")

    rejects_conflict(assign, 2, "T-B", "A101")  # Exam room
    rejects_conflict(assign, 3, "T-C", "A102")  # Assigned invigilator
    rejects_conflict(assign, 1, "T-A", "A102")  # Exam candidate with a lesson
    assert lab.sql("SELECT schedule_id FROM course_schedule ORDER BY schedule_id") == [(1,), (2,)]

    week_nine = assign(2, "T-B", "A101", weeks=256)
    rejects_conflict(lab.sql, "UPDATE course_schedule SET week_mask=512 WHERE schedule_id=%s", (week_nine,))
    assert lab.sql("SELECT week_mask FROM course_schedule WHERE schedule_id=%s", (week_nine,)) == [(256,)]
    assign(2, "T-B", "A101", start=3, end=4)  # Adjacent to the 11:00 exam end
    assign(3, "T-A", "A103")

    select = "INSERT INTO enrollment(section_id,student_no,state,is_exempt) VALUES (3,'S1','ENROLLED',%s)"
    rejects_conflict(lab.sql, select, (False,))
    assert lab.sql("SELECT COUNT(*) FROM enrollment WHERE student_no='S1' AND section_id=3") == [(0,)]
    assert lab.sql("SELECT enrolled_count FROM teaching_section WHERE section_id=3") == [(1,)]

    exempt = lab.sql(select, (True,))
    rejects_conflict(lab.sql, "UPDATE enrollment SET is_exempt=0 WHERE enrollment_id=%s", (exempt,))
    assert lab.sql("SELECT state,is_exempt FROM enrollment WHERE enrollment_id=%s", (exempt,)) == [("ENROLLED", 1)]
    plan = lab.sql("""INSERT INTO program(major_code,entry_year,program_name,required_total_credits)
                       VALUES ('SE',2025,'选课联动测试培养方案',160)""")
    lab.sql("""INSERT INTO program_course(program_id,course_code,course_attr,suggested_term)
               VALUES (%s,'LAB26','ELECTIVE',1)""", (plan,))
    lab.sql("SET timestamp = UNIX_TIMESTAMP('2026-09-10 00:00:00')")
    try:
        lab.sql("UPDATE enrollment SET state='DROPPED',is_exempt=0 WHERE enrollment_id=%s", (exempt,))
    finally:
        lab.sql("SET timestamp = DEFAULT")
    reopen = "UPDATE enrollment SET state='ENROLLED' WHERE enrollment_id=%s"
    rejects_conflict(lab.sql, reopen, (exempt,))
    assert lab.sql("SELECT state FROM enrollment WHERE enrollment_id=%s", (exempt,)) == [("DROPPED",)]
    ok(admin.post(f"{API}/admin/exams/{eid}/cancel"))
    lab.sql(reopen, (exempt,))
    assert lab.sql("SELECT state FROM enrollment WHERE enrollment_id=%s", (exempt,)) == [("ENROLLED",)]


def test_exam_candidate_keeps_the_original_enrollment_scope(lab):
    teacher = lab.actor("T-A")
    context = ok(write_schedule(teacher, [(1, "A101")],
                                when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    with pytest.raises(MySQLError, match="EXAM_ENROLLMENT_SCOPE_FIXED"):
        lab.sql("UPDATE enrollment SET section_id=2 WHERE enrollment_id=1")
    with pytest.raises(MySQLError, match="EXAM_ENROLLMENT_SCOPE_FIXED"):
        lab.sql("UPDATE enrollment SET student_no='S3' WHERE enrollment_id=1")
    lab.sql("UPDATE enrollment SET state='COMPLETED' WHERE enrollment_id=1")
    assert lab.sql("SELECT section_id,student_no,state FROM enrollment WHERE enrollment_id=1") == [
        (1, "S1", "COMPLETED"),
    ]
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (context["exam_id"],)) == [(1,)]


def test_courses_are_scoped_by_term_and_code_and_students_are_not_duplicated(lab):
    a, b = lab.actor("T-A"), lab.actor("T-B")
    earlier = ok(write_schedule(a, [(6, "A101")], course="DB25", term="2025-2026-1",
                                when=("2025-12-22T09:00:00", "2025-12-22T11:00:00")))
    current = ok(write_schedule(a, [(1, "A101")], when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    assert earlier["exam_id"] != current["exam_id"]
    duplicate = lab.sql("INSERT INTO enrollment(section_id,student_no,state) VALUES (2,'S1','ENROLLED')")
    rejects(write_schedule(b, [(duplicate, "A102")]), 409, "EXAM_STUDENT_ASSIGNED_TWICE")
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (current["exam_id"],)) == [(1,)]

    section = lab.sql("""INSERT INTO teaching_section
                             (term_code,course_code,section_no,planned_capacity,effective_capacity,enrolled_count,status)
                         VALUES ('2026-2027-2','DB26','99',30,4,1,'IN_PROGRESS')""")
    lab.sql("INSERT INTO section_teacher(section_id,teacher_no,role,can_enter_score) VALUES (%s,'T-A','LEAD',1)",
            (section,))
    enrollment = lab.sql("INSERT INTO enrollment(section_id,student_no,state) VALUES (%s,'S1','ENROLLED')", (section,))
    following = ok(write_schedule(a, [(enrollment, "A101")], term="2026-2027-2",
                                  when=("2027-06-14T09:00:00", "2027-06-14T11:00:00")))
    assert len({earlier["exam_id"], current["exam_id"], following["exam_id"]}) == 3
    assert ok(write_schedule(a, [(2, "A101")]))["exam_id"] == current["exam_id"]
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (following["exam_id"],)) == [
        (enrollment,),
    ]


def test_level_scale_rejection_and_stale_correction(lab):
    eid = final_exam(lab)
    grade_setup(lab)
    admin, a = lab.actor("exam-admin"), lab.actor("T-A")
    scales = API + "/admin/exam-grade-scales"
    body = {
        "scale_code": "LEVEL-TEST", "version_no": 1, "scale_name": "等级示例", "value_kind": "LEVEL",
        "rules": [{"level_code": "PASS", "comparable_score": 80, "gpa": 4, "passed": True},
                  {"level_code": "FAIL", "comparable_score": 40, "gpa": 0, "passed": False}],
    }
    rejects(admin.post(scales, json=body | {"rules": [body["rules"][0], body["rules"][0]]}), 422, "INVALID_INPUT")
    level = ok(admin.post(scales, json=body), 201)["scale_id"]
    lab.at("2026-12-22T09:00:00")
    sid = ok(sheet(a, eid, level))["sheet_id"]
    rejects(admin.post(scales, json=body), 409, "DATA_CONFLICT")
    next_level = ok(admin.post(scales, json=body | {"version_no": 2}), 201)["scale_id"]
    rejects(sheet(a, eid, next_level), 409, "EXAM_GRADE_SHEET_SCALE_ALREADY_SET")
    assert lab.sql("SELECT scale_id FROM grade_sheet WHERE sheet_id=%s", (sid,)) == [(level,)]
    published_scales = ok(a.get(API + "/exam-grade-configuration"))["scales"]
    assert [(row["scale_id"], row["version_no"]) for row in published_scales if row["scale_code"] == "LEVEL-TEST"] == [
        (next_level, 2), (level, 1),
    ]
    rejects(grade(a, eid, 1, total_score=80), 422, "EXAM_GRADE_VALUE_OUTSIDE_SCALE")
    rejects(grade(a, eid, 1, level_code="UNDEFINED"), 422, "EXAM_GRADE_VALUE_OUTSIDE_SCALE")
    saved = ok(grade(a, eid, 1, level_code="pass"))
    assert saved["level_code"] == "PASS"

    route = f"{API}/teacher/exams/{eid}/grades/1/corrections"
    proposed = {"score": {"level_code": "FAIL"}, "reason": "试卷复查"}
    rid = ok(a.post(route, json=proposed), 201)["request_id"]
    reply = f"{API}/admin/exam-grade-corrections/{rid}"
    assert ok(admin.patch(reply, json={"state": "REJECTED"}))["grade"]["level_code"] == "PASS"
    assert lab.sql("SELECT COUNT(*) FROM grade_log") == [(0,)]

    rid = ok(a.post(route, json=proposed), 201)["request_id"]
    lab.sql("UPDATE grade SET version_no=2 WHERE sheet_id=%s AND enrollment_id=1", (sid,))
    reply = f"{API}/admin/exam-grade-corrections/{rid}"
    rejects(admin.patch(reply, json={"state": "APPROVED"}), 409, "GRADE_CORRECTION_STALE")
    assert lab.sql("SELECT level_code,version_no FROM grade WHERE sheet_id=%s", (sid,)) == [("PASS", 2)]
    assert lab.sql("SELECT state FROM request WHERE request_id=%s", (rid,)) == [("PENDING",)]

    lab.at("2026-12-27T18:00:00")
    rejects(grade(a, eid, 2, level_code="PASS"), 409, "EXAM_GRADE_WINDOW_CLOSED")
    original_window = lab.sql("SELECT window_id FROM grade_sheet WHERE sheet_id=%s", (sid,))[0][0]
    window_path = f"{API}/admin/exam-grade-windows/{TERM}/REGULAR"
    window = {"opens_at": "2026-12-28T09:00:00", "closes_at": "2026-12-28T10:00:00"}
    rejects(admin.put(window_path, json=window | {"closes_at": window["opens_at"]}), 422, "INVALID_INPUT")
    assert ok(admin.put(window_path, json=window))["window_id"] == original_window
    lab.at("2026-12-28T08:59:59.999")
    rejects(grade(a, eid, 2, level_code="PASS"), 409, "EXAM_GRADE_WINDOW_CLOSED")
    lab.at(window["opens_at"])
    assert ok(grade(a, eid, 2, level_code="PASS"))["outcome"] == "INSERTED"


def test_grade_batch_checks_each_candidate_and_rolls_back_every_write(lab):
    eid = final_exam(lab)
    a = lab.actor("T-A")
    scale_id = grade_setup(lab)
    lab.at("2026-12-22T09:00:00")
    sid = ok(sheet(a, eid, scale_id))["sheet_id"]
    ok(grade(a, eid, 2, total_score=60))
    path = f"{API}/teacher/exams/{eid}/grades"
    first = {"enrollment_id": 1, "score": {"total_score": 50}}
    second = {"enrollment_id": 2, "score": {"total_score": 80}}
    rejects(a.put(path, json={"entries": [first, first]}), 422, "INVALID_INPUT")
    rejects(a.put(path, json={"entries": [first, second | {"enrollment_id": 3}]}), 403, "EXAM_GRADE_NOT_OWN_STUDENT")
    rejects(a.put(path, json={"entries": [first, second]}), 409, "GRADE_CORRECTION_REQUIRED")
    assert lab.sql("SELECT enrollment_id,total_score FROM grade WHERE sheet_id=%s", (sid,)) == [(2, 60)]
    result = ok(a.put(path, json={"entries": [first, second | {"score": {"total_score": 60}}]}))
    assert [row["outcome"] for row in result] == ["INSERTED", "UNCHANGED"]
    assert lab.sql("SELECT COUNT(*) FROM grade WHERE sheet_id=%s", (sid,)) == [(2,)]


def test_exam_catalog_and_draft_removal(lab):
    admin, a, b, student = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B", "S1"))
    courses = ok(a.get(API + "/teacher/exam-courses", params={"term": TERM}))
    assert [row["course_code"] for row in courses] == [COURSE]
    assert len(ok(a.get(API + "/exam-rooms"))) == 3
    rejects(student.get(API + "/exam-rooms"), 403, "FORBIDDEN")
    data = ok(write_schedule(a, [(1, "A101"), (2, "A102")],
                             when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    eid = data["exam_id"]
    ok(monitors(admin, eid, [("T-C", "A101"), ("T-B", "A102")]))
    assert [row["exam_id"] for row in ok(admin.get(API + "/admin/exams", params={"term": TERM, "state": "DRAFT"}))] == [
        eid,
    ]
    rejects(admin.get(API + "/admin/exams", params={"term": TERM, "state": "DRAF"}), 422, "INVALID_INPUT")

    def remove(teacher, enrollment_id):
        return teacher.delete(f"{API}/teacher/exams/{eid}/candidates/{enrollment_id}")

    rejects(remove(b, 2), 403, "EXAM_CANDIDATE_NOT_OWN_STUDENT")
    rejects(remove(a, 6), 404, "EXAM_CANDIDATE_NOT_FOUND")
    assert ok(remove(a, 2))["removed"]
    rejects(remove(a, 1), 409, "EXAM_ROSTER_EMPTY")
    details = ok(admin.get(f"{API}/admin/exams/{eid}"))
    assert [row["enrollment_id"] for row in details["candidates"]] == [1]
    assert [row["room_code"] for row in details["invigilators"]] == ["A101"]


def test_student_grades_respect_publication_and_evaluation(lab):
    eid = final_exam(lab)
    a, b, s1, s2 = (lab.actor(role) for role in ("T-A", "T-B", "S1", "S2"))
    scale = grade_setup(lab)
    config = ok(a.get(API + "/exam-grade-configuration"))
    assert {w["attempt_kind"] for w in config["windows"]} == {"REGULAR", "FOLLOW_UP"}
    assert [item["scale_id"] for item in config["scales"]] == [scale]
    rejects(s1.get(API + "/exam-grade-configuration"), 403, "FORBIDDEN")
    lab.at("2026-12-22T09:00:00")
    ok(sheet(a, eid, scale))
    ok(grade(a, eid, 1, total_score=97))
    ok(grade(a, eid, 2, total_score=68))
    ok(grade(b, eid, 3, total_score=86))
    student_path = API + "/me/exam-grades"
    assert ok(s1.get(student_path)) == []
    assert ok(submit(a, eid))["state"] == "PUBLISHED"
    assert [(row["exam_id"], row["total_score"]) for row in ok(s1.get(student_path))] == [(eid, 97)]
    assert [(row["exam_id"], row["total_score"]) for row in ok(s2.get(student_path))] == [(eid, 68)]
    assert ok(s1.get(student_path, params={"term": "2026-2027-2"})) == []

    lab.sql("""CREATE OR REPLACE VIEW v_exam_grade_visibility_block AS
               SELECT e.student_no,s.term_code FROM enrollment e JOIN teaching_section s USING (section_id)
               WHERE e.enrollment_id=1""")
    assert ok(s1.get(student_path)) == []
    assert ok(s2.get(student_path))[0]["total_score"] == 68
    lab.sql("""CREATE OR REPLACE VIEW v_exam_grade_visibility_block AS
               SELECT CAST(NULL AS CHAR(10)) AS student_no,CAST(NULL AS CHAR(11)) AS term_code WHERE FALSE""")
    assert ok(s1.get(student_path))[0]["total_score"] == 97
