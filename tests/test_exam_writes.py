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


def publish_sample_section(lab, term, section_no, capacity, room):
    section = lab.sql("""INSERT INTO teaching_section(term_code,course_code,section_no,planned_capacity)
                        VALUES (%s,'DB26',%s,%s)""", (term, section_no, capacity))
    lab.sql("INSERT INTO section_teacher(section_id,teacher_no,role,can_enter_score) VALUES (%s,'T-A','LEAD',1)",
            (section,))
    lab.sql("CALL sp_assign_schedule(%s,'T-A',%s,'THEORY','ANY',7,1,2,1,@schedule_id)", (section, room))
    lab.sql("CALL sp_publish_section(%s)", (section,))
    return section


def add_students(lab, size):
    lab.sql("""INSERT INTO classroom(room_code,campus_code,building,room_name,seat_count,exam_capacity)
               VALUES ('BULK','MAIN','教学楼','容量测试教室',%s,0)""", (size,))
    section = publish_sample_section(lab, TERM, "88", size, "BULK")
    lab.sql("SET SESSION cte_max_recursion_depth=65535")
    lab.sql("CREATE TEMPORARY TABLE api_load_numbers (n INT PRIMARY KEY)")
    lab.sql("""INSERT INTO api_load_numbers (n)
               WITH RECURSIVE series AS (SELECT 1 AS n UNION ALL SELECT n+1 FROM series WHERE n<%s)
               SELECT n FROM series""", (size,))
    lab.sql("""INSERT INTO student(student_no,class_no,student_name,academic_state)
               SELECT CONCAT('X',LPAD(n,8,'0')),'CLS',CONCAT('样例考生',n),'ACTIVE'
               FROM api_load_numbers""")
    lab.sql("""INSERT INTO enrollment(section_id,student_no,state,is_exempt)
               SELECT %s,CONCAT('X',LPAD(n,8,'0')),'ENROLLED',0 FROM api_load_numbers ORDER BY n""", (section,))
    ids = [eid for (eid,) in lab.sql("SELECT enrollment_id FROM enrollment WHERE section_id=%s ORDER BY enrollment_id",
                                    (section,))]
    assert len(ids) == size
    assert lab.sql("SELECT enrolled_count FROM teaching_section WHERE section_id=%s", (section,)) == [(size,)]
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


def test_64_requests_commit_one_deferral_decision(lab):
    admin, s1 = lab.actor("exam-admin"), lab.actor("S1")
    eid = final_exam(lab)
    ok(apply(s1, eid), 201)
    decisions = race(lambda _: review(admin, 1, "FINAL"), list(range(64)))
    assert sum(r.status_code == 200 for r in decisions) == 1
    assert sum(r.status_code == 409 and r.json()["error"]["code"] == "DEFERRAL_ALREADY_REVIEWED"
               for r in decisions) == 63
    assert lab.sql("SELECT state FROM deferral_req WHERE enrollment_id=1 AND exam_period='FINAL'") == [("APPROVED",)]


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

    original_schedules = lab.sql("SELECT schedule_id FROM course_schedule ORDER BY schedule_id")
    rejects_conflict(assign, 2, "T-B", "A101")  # Exam room
    rejects_conflict(assign, 3, "T-C", "A102")  # Assigned invigilator
    rejects_conflict(assign, 1, "T-A", "A102")  # Exam candidate with a lesson
    assert lab.sql("SELECT schedule_id FROM course_schedule ORDER BY schedule_id") == original_schedules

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
    lab.sql("UPDATE enrollment SET state='DROPPED' WHERE enrollment_id=%s", (exempt,))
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
    with pytest.raises(MySQLError, match="选课记录的学生和教学班不能修改"):
        lab.sql("UPDATE enrollment SET section_id=2 WHERE enrollment_id=1")
    with pytest.raises(MySQLError, match="选课记录的学生和教学班不能修改"):
        lab.sql("UPDATE enrollment SET student_no='S3' WHERE enrollment_id=1")
    with pytest.raises(MySQLError, match="EXAM_SECTION_SCOPE_LOCKED"):
        lab.sql("UPDATE teaching_section SET course_code='DB25' WHERE section_id=1")
    with pytest.raises(MySQLError, match="EXAM_SCOPE_IMMUTABLE"):
        lab.sql("UPDATE exam SET term_code='2026-2027-2' WHERE exam_id=%s", (context["exam_id"],))
    lab.sql("UPDATE enrollment SET state='COMPLETED' WHERE enrollment_id=1")
    assert lab.sql("SELECT section_id,student_no,state FROM enrollment WHERE enrollment_id=1") == [
        (1, "S1", "COMPLETED"),
    ]
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (context["exam_id"],)) == [(1,)]


def test_courses_are_scoped_by_term_and_code_and_students_are_not_duplicated(lab):
    a = lab.actor("T-A")
    earlier = ok(write_schedule(a, [(6, "A101")], course="DB25", term="2025-2026-1",
                                when=("2025-12-22T09:00:00", "2025-12-22T11:00:00")))
    current = ok(write_schedule(a, [(1, "A101")], when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))
    assert earlier["exam_id"] != current["exam_id"]
    with pytest.raises(MySQLError, match="同一门课.*其他教学班"):
        lab.sql("INSERT INTO enrollment(section_id,student_no,state) VALUES (2,'S1','ENROLLED')")
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (current["exam_id"],)) == [(1,)]

    section = publish_sample_section(lab, "2026-2027-2", "99", 30, "A103")
    enrollment = lab.sql("INSERT INTO enrollment(section_id,student_no,state) VALUES (%s,'S1','ENROLLED')", (section,))
    following = ok(write_schedule(a, [(enrollment, "A101")], term="2026-2027-2",
                                  when=("2027-06-14T09:00:00", "2027-06-14T11:00:00")))
    assert len({earlier["exam_id"], current["exam_id"], following["exam_id"]}) == 3
    assert ok(write_schedule(a, [(2, "A101")]))["exam_id"] == current["exam_id"]
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s", (following["exam_id"],)) == [
        (enrollment,),
    ]


def test_database_enforces_exam_candidate_scope(lab):
    teacher_a, teacher_b = lab.actor("T-A"), lab.actor("T-B")
    exam_id = ok(write_schedule(teacher_a, [(1, "A101")],
                                when=(FINAL + "T09:00:00", FINAL + "T11:00:00")))["exam_id"]
    assert ok(write_schedule(teacher_b, [(3, "A102")]))["exam_id"] == exam_id

    next_term = "2026-2027-2"
    section = publish_sample_section(lab, next_term, "99", 30, "A103")
    next_enrollment = lab.sql("INSERT INTO enrollment(section_id,student_no) VALUES (%s,'S1')", (section,))
    next_exam = ok(write_schedule(teacher_a, [(next_enrollment, "A101")], term=next_term,
                                  when=("2027-06-14T09:00:00", "2027-06-14T11:00:00")))["exam_id"]

    # Enrollment 5 belongs to another course in the same term. The other enrollment
    # belongs to the same course in a different term.
    for invalid_enrollment in (5, next_enrollment):
        rejects(write_schedule(teacher_a, [(2, "A101"), (invalid_enrollment, "A101")]),
                409, "EXAM_CANDIDATE_INELIGIBLE")
        with pytest.raises(MySQLError, match="EXAM_CANDIDATE_SCOPE_MISMATCH"):
            lab.sql("""INSERT INTO exam_candidate(exam_id,enrollment_id,room_code)
                       VALUES (%s,2,'A101'),(%s,%s,'A101')""", (exam_id, exam_id, invalid_enrollment))
        with pytest.raises(MySQLError, match="EXAM_CANDIDATE_SCOPE_MISMATCH"):
            lab.sql("UPDATE exam_candidate SET enrollment_id=%s WHERE exam_id=%s AND enrollment_id=1",
                    (invalid_enrollment, exam_id))

    with pytest.raises(MySQLError, match="EXAM_CANDIDATE_SCOPE_MISMATCH"):
        lab.sql("UPDATE exam_candidate SET exam_id=%s WHERE exam_id=%s AND enrollment_id=1",
                (next_exam, exam_id))
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s ORDER BY enrollment_id", (exam_id,)) == [
        (1,), (3,),
    ]


def test_empty_exam_draft_has_scope_and_rebooking_keeps_history(lab):
    admin, teacher = lab.actor("exam-admin"), lab.actor("T-A")
    insert = """INSERT INTO exam(term_code,course_code,exam_period,attempt_kind,starts_at,ends_at)
                VALUES (%s,%s,'FINAL','REGULAR','2026-12-21 09:00','2026-12-21 11:00')"""
    for foreign_scope in (("2099-2100-1", COURSE), (TERM, "MISSING")):
        with pytest.raises(MySQLError) as foreign_key:
            lab.sql(insert, foreign_scope)
        assert foreign_key.value.errno == 1452

    draft = lab.sql(insert, (TERM, COURSE))
    with pytest.raises(MySQLError) as duplicate:
        lab.sql(insert, (TERM, COURSE))
    assert duplicate.value.errno == 1062

    listing = ok(admin.get(API + "/admin/exams", params={"term": TERM, "state": "DRAFT"}))
    assert [(row["exam_id"], row["term_code"], row["course_code"]) for row in listing] == [(draft, TERM, COURSE)]
    details = ok(admin.get(f"{API}/admin/exams/{draft}"))
    assert details["candidates"] == []
    rejects(publish(admin, draft), 409, "EXAM_ROSTER_EMPTY")
    roster = ok(teacher.get(f"{API}/teacher/exam-courses/{COURSE}/roster",
                            params={"term": TERM, "exam_period": "FINAL"}))
    assert roster["exam"]["exam_id"] == draft
    assignment = ok(write_schedule(teacher, [(1, "A101")]))
    assert assignment["exam_id"] == draft and assignment["created"] is False

    assert ok(admin.post(f"{API}/admin/exams/{draft}/cancel"))["state"] == "CANCELLED"
    second = lab.sql(insert, (TERM, COURSE))
    assert ok(admin.post(f"{API}/admin/exams/{second}/cancel"))["state"] == "CANCELLED"
    third = lab.sql(insert, (TERM, COURSE))
    assert lab.sql("SELECT exam_id,state FROM exam ORDER BY exam_id") == [
        (draft, "CANCELLED"), (second, "CANCELLED"), (third, "DRAFT"),
    ]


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
