import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pymysql
import pytest
from fastapi.testclient import TestClient

from backend.auth import hash_password
from backend.db import transaction
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]
API = "/api/v1"
TERM = "2026-FALL"
PASSWORD = "example-test-password"


@pytest.fixture
def database(monkeypatch):
    if "TEST_DB_USER" not in os.environ:
        pytest.skip("设置 TEST_DB_USER 后运行真实 MySQL 集成测试")
    name = "backend_test_" + uuid4().hex
    for key in ("USER", "PASSWORD", "HOST", "PORT"):
        if "TEST_DB_" + key in os.environ:
            monkeypatch.setenv("DB_" + key, os.environ["TEST_DB_" + key])
        else:
            monkeypatch.delenv("DB_" + key, raising=False)
    monkeypatch.setenv("DB_NAME", name)
    admin = pymysql.connect(host=os.getenv("DB_HOST", "127.0.0.1"), port=int(os.getenv("DB_PORT", "3306")),
                            user=os.environ["DB_USER"], password=os.getenv("DB_PASSWORD", ""), autocommit=True)
    try:
        with admin.cursor() as db:
            db.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        with transaction() as db:
            for filename in ("sql/02-schema.sql", "sql/03-backend-access.sql", "sql/04-schedule-break.sql",
                             "sql/05-campus-periods.sql", "sql/09-campus-lunch-break.sql", "backend/demo.sql"):
                lines = (ROOT / filename).read_text(encoding="utf-8").splitlines()
                for stmt in "\n".join(line for line in lines if not line.lstrip().startswith("--")).split(";"):
                    if stmt.strip():
                        db.execute(stmt)
            for role, identity in [("ADMIN", "admin"), ("STUDENT", "S1"), ("STUDENT", "S2"), ("TEACHER", "T1")]:
                db.execute("""INSERT INTO user_account(login_name,password_hash,student_no,teacher_no)
                              VALUES (%s,%s,%s,%s)""", (identity, hash_password(PASSWORD),
                              identity if role == "STUDENT" else None, identity if role == "TEACHER" else None))
                db.execute("INSERT INTO user_role VALUES (%s,%s)", (db.lastrowid, role))
        yield
    finally:
        with admin.cursor() as db:
            db.execute(f"DROP DATABASE IF EXISTS `{name}`")
        admin.close()


def client(identity=None):
    c = TestClient(app, base_url="https://testserver")
    if identity:
        r = c.post(API + "/auth/login", json={"login_name": identity, "password": PASSWORD})
        assert r.status_code == 200, r.text
        c.headers["X-CSRF-Token"] = r.json()["data"]["csrf_token"]
    return c


def publish(admin, **changes):
    now = datetime.now(timezone.utc)
    payload = dict(term_code=TERM, round_name="正选", round_kind="MAIN", section_ids=[1],
                   starts_at=(now - timedelta(days=1)).isoformat(), ends_at=(now + timedelta(days=1)).isoformat())
    return admin.post(API + "/admin/selection-rounds", json=payload | changes)


def change(c, action="SELECT", rid=1, sid=1):
    return c.put(f"{API}/selection/rounds/{rid}/sections/{sid}/enrollment", json={"action": action})


def test_auth_and_role_scope(database):
    c = client()
    assert c.get(API + "/health").json()["data"]["connected"] == 1
    assert c.get(API + "/auth/me").status_code == 401
    assert c.post(API + "/auth/login", json={"login_name": "S1", "password": "wrong"}).status_code == 401
    c = client("S1")
    assert c.get(API + "/auth/me").json()["data"]["student_no"] == "S1"
    assert publish(c).status_code == 403
    assert c.get(API + "/teacher/sections/1/roster").status_code == 403
    assert client("T1").get(API + "/teacher/sections/2/roster").status_code == 404
    csrf = c.headers.pop("X-CSRF-Token")
    assert change(c).status_code == 403
    token = c.cookies.get("course_session")
    assert c.delete(API + "/auth/session", headers={"X-CSRF-Token": csrf}).status_code == 200
    c.cookies.set("course_session", token)
    assert c.get(API + "/auth/me").status_code == 401


def test_last_seat_and_add_drop(database):
    admin = client("admin")
    assert publish(admin).status_code == 201
    first, second = client("S1"), client("S2")
    assert first.get(API + "/selection/rounds", params={"term": TERM}).json()["data"][0]["is_open"]
    assert len(first.get(API + "/selection/rounds/1/sections").json()["data"]) == 1
    gate = Barrier(2)

    def race(c):
        gate.wait(timeout=5)
        return change(c)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, [first, second]))
    assert sorted(r.status_code for r in results) == [200, 409]
    i = next(i for i, r in enumerate(results) if r.status_code == 200)
    assert results[1-i].json()["error"]["code"] == "SECTION_FULL"
    winner, other = [first, second][i], [first, second][1-i]
    eid = results[i].json()["data"]["enrollment_id"]
    assert change(winner).json()["data"]["enrollment_id"] == eid
    teacher = client("T1")
    assert len(teacher.get(API + "/teacher/sections", params={"term": TERM}).json()["data"]) == 1
    assert len(teacher.get(API + "/teacher/sections/1/roster").json()["data"]) == 1
    assert other.get(API + "/me/selections", params={"term": TERM}).json()["data"] == []
    assert winner.get(API + "/me/timetable", params={"term": TERM, "week": 1}).json()["data"][0]["room_name"] == "101"
    assert publish(admin, round_name="退补选", round_kind="ADD_DROP").status_code == 201
    assert change(winner, "DROP", 2).status_code == 200
    assert change(winner, "DROP", 2).status_code == 200
    assert change(winner, rid=2).json()["data"]["enrollment_id"] == eid
    with transaction() as db:
        db.execute("SELECT enrolled_count FROM section WHERE section_id=1")
        assert db.fetchone()["enrolled_count"] == 1
        db.execute("SELECT action_type,round_id FROM enroll_log ORDER BY log_id")
        assert [(r["action_type"], r["round_id"]) for r in db.fetchall()] == [("SELECT", 1), ("DROP", 2), ("SELECT", 2)]


def test_round_guards_and_rollback(database):
    admin, student = client("admin"), client("S1")
    assert publish(admin, class_nos=["UNKNOWN"]).status_code == 409
    with transaction() as db:
        db.execute("SELECT COUNT(*) AS n FROM selection_round")
        assert db.fetchone()["n"] == 0
    for idx, (opts, expected) in enumerate([
        ({"class_nos": ["C2"]}, "SELECTION_UNAVAILABLE"),
        ({"ends_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()}, "SELECTION_UNAVAILABLE"),
        ({"credit_limit": 2}, "CREDIT_LIMIT"),
    ]):
        r = publish(admin, round_name=f"轮次{idx}", **opts)
        assert r.status_code == 201, r.text
        rid = r.json()["data"]["round_id"]
        assert change(student, rid=rid).json()["error"]["code"] == expected
    with transaction() as db:
        db.execute("SELECT enrolled_count FROM section WHERE section_id=1")
        assert db.fetchone()["enrolled_count"] == 0
        db.execute("SELECT COUNT(*) AS n FROM enroll_log")
        assert db.fetchone()["n"] == 0


def test_password_change_revokes_all_sessions(database):
    first, second = client("S1"), client("S1")
    body = {"old_password": PASSWORD, "new_password": "replacement-password"}
    assert first.patch(API + "/auth/password", json=body | {"old_password": "wrong"}).status_code == 403
    assert first.patch(API + "/auth/password", json=body).status_code == 200
    assert second.get(API + "/auth/me").status_code == 401
    assert first.post(API + "/auth/login", json={"login_name": "S1", "password": PASSWORD}).status_code == 401
    assert first.post(API + "/auth/login", json={"login_name": "S1", "password": body["new_password"]}).status_code == 200


def test_timetable_card_uses_student_program_and_meeting_weeks(database):
    with transaction() as db:
        db.execute("INSERT INTO program(major_code,entry_year,required_credits) VALUES ('SE',2026,120)")
        db.execute("""INSERT INTO program_course(program_id,course_code,curriculum_group,course_attribute,suggested_term)
                      VALUES (%s,'DB','专业核心','REQUIRED',1)""", (db.lastrowid,))
        db.execute("INSERT INTO section_class VALUES (1,'C2')")
        db.execute("UPDATE schedule_week SET week_no=14 WHERE week_no=2")
    assert publish(client("admin")).status_code == 201
    student = client("S1")
    assert change(student).status_code == 200
    card, = student.get(API + "/me/timetable", params={"term": TERM, "week": 14}).json()["data"]
    assert card["campus_name"] == "主校区"
    assert float(card["offered_credits"]) == 3
    assert card["course_attribute"] == "REQUIRED"
    assert card["class_nos"] == ["C1", "C2"]
    assert card["weeks"] == [1, 14]
    assert student.get(API + "/me/timetable", params={"term": TERM, "week": 2}).json()["data"] == []


def test_same_student_concurrent_sections_and_campus_times(database):
    with transaction() as db:
        db.execute("INSERT INTO campus VALUES ('B','第二校区')")
        db.execute("INSERT INTO period_time VALUES ('B',3,'09:00','09:45')")
        db.execute("""INSERT INTO classroom(room_code,campus_code,building,room_name,seat_count,exam_capacity,
                          is_active,source_system,synced_at)
                      VALUES ('B01','B','教学楼','B01',30,15,1,'DEMO',UTC_TIMESTAMP())""")
        db.execute("""INSERT INTO course(course_code,course_name,department_code,credits,assessment,course_nature)
                      VALUES ('OS','操作系统','CS',3,'EXAM','专业必修')""")
        db.execute("""INSERT INTO section(offering_no,course_code,term_code,section_no,campus_code,offered_credits,
                          offered_hours,offered_nature,offered_assessment,capacity,state)
                      VALUES ('DB-02','DB','2026-FALL','02','A',3,48,'专业必修','EXAM',2,'OPEN'),
                             ('OS-01','OS','2026-FALL','01','B',3,48,'专业必修','EXAM',2,'OPEN')""")
        db.execute("""INSERT INTO schedule(section_id,room_code,day_of_week,first_period,last_period)
                      VALUES (2,'101',1,1,2),(3,'B01',1,3,3)""")
        db.execute("INSERT INTO schedule_week VALUES (2,1),(3,1)")
    assert publish(client("admin"), section_ids=[1,2,3]).status_code == 201
    students = [client("S1"), client("S1")]
    gate = Barrier(2)

    def select_parallel(sid):
        gate.wait(timeout=5)
        return change(students[sid-1], sid=sid)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(select_parallel, [1,2]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert next(r for r in results if r.status_code == 409).json()["error"]["code"] == "DUPLICATE_COURSE"
    assert change(students[0], sid=3).json()["error"]["code"] == "TIMETABLE_CONFLICT"
    with transaction() as db:
        db.execute("UPDATE schedule_week SET week_no=3 WHERE schedule_id=3")
    assert change(students[0], sid=3).status_code == 200


def lunch_fixture(db):
    db.execute("INSERT INTO period_time VALUES ('A',4,'11:30','12:15'),('A',5,'13:00','13:45')")
    db.execute("""INSERT INTO teacher(teacher_no,teacher_name,department_code,source_system,synced_at)
                  VALUES ('T2','教师乙','CS','DEMO',UTC_TIMESTAMP())""")
    db.execute("""INSERT INTO course(course_code,course_name,department_code,credits,assessment,course_nature)
                  VALUES ('OS','操作系统','CS',3,'EXAM','专业必修')""")
    db.execute("""INSERT INTO section(offering_no,course_code,term_code,section_no,campus_code,offered_credits,
                      offered_hours,offered_nature,offered_assessment,capacity,state)
                  VALUES ('OS-01','OS','2026-FALL','01','A',3,48,'专业必修','EXAM',2,'OPEN')""")
    db.execute("INSERT INTO section_teacher(section_id,teacher_no,duty) VALUES (2,'T2','LEAD'),(2,'T1','CO_LEAD')")


def meeting(period, teacher, weeks):
    return dict(room_code="101", day_of_week=3, first_period=period, last_period=period,
                weeks=weeks, teacher_nos=[teacher])


def test_schedule_requires_multimedia(database):
    with transaction() as db:
        db.execute("UPDATE section SET requires_multimedia=1 WHERE section_id=1")
        db.execute("""INSERT INTO classroom(room_code,campus_code,building,room_name,seat_count,exam_capacity,
                          room_type,has_multimedia,source_system,synced_at)
                      VALUES ('102','A','教学楼','102',30,15,'GENERAL',0,'DEMO',UTC_TIMESTAMP())""")
    admin = client("admin")
    url = f"{API}/admin/sections/1/meetings"
    body = meeting(1, "T1", [1])
    general_room = body | {"room_code": "102"}
    rejected = admin.post(url, json=general_room)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "INVALID_ROOM_OR_PERIOD"
    created = admin.post(url, json=body)
    assert created.status_code == 201, created.text
    mid = created.json()["data"]["schedule_id"]
    rejected = admin.put(f"{url}/{mid}", json=general_room)
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "INVALID_ROOM_OR_PERIOD"
    with transaction() as db:
        db.execute("SELECT room_code FROM schedule WHERE schedule_id=%s", (mid,))
        assert db.fetchone()["room_code"] == "101"
        db.execute("UPDATE section SET requires_multimedia=0 WHERE section_id=1")
    assert admin.put(f"{url}/{mid}", json=general_room).status_code == 200


@pytest.mark.parametrize("campus,morning,allowed_start", [
    ("HAINAN", 4, 5), ("MAIN", 5, 4), ("SHAHE", 5, 4),
])
def test_campus_lunch_block_create_move_and_select(database, campus, morning, allowed_start):
    with transaction() as db:
        db.execute("UPDATE classroom SET campus_code=%s WHERE room_code='101'", (campus,))
    admin, student = client("admin"), client("S1")
    url = f"{API}/admin/sections/1/meetings"
    crossing = meeting(morning, "T1", [1]) | {"last_period": morning + 1}
    allowed = meeting(allowed_start, "T1", [1]) | {"last_period": allowed_start + 1}
    refused = admin.post(url, json=crossing)
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "LUNCH_BREAK_CONFLICT"
    created = admin.post(url, json=allowed)
    assert created.status_code == 201, created.text
    mid = created.json()["data"]["schedule_id"]
    moved = admin.put(f"{url}/{mid}", json=crossing)
    assert moved.status_code == 409
    assert moved.json()["error"]["code"] == "LUNCH_BREAK_CONFLICT"
    with transaction() as db:
        db.execute("SELECT first_period,last_period FROM schedule WHERE schedule_id=%s", (mid,))
        assert db.fetchone() == {"first_period": allowed_start, "last_period": allowed_start + 1}
        # Simulate an existing schedule imported before the campus rule was added.
        db.execute("UPDATE schedule SET first_period=%s,last_period=%s WHERE schedule_id=%s",
                   (morning, morning + 1, mid))
    assert publish(admin).status_code == 201
    selected = change(student)
    assert selected.status_code == 409
    assert selected.json()["error"]["code"] == "LUNCH_BREAK_CONFLICT"


@pytest.mark.parametrize("reverse", [False, True])
def test_cross_campus_lunch_uses_each_meetings_room(database, reverse):
    with transaction() as db:
        lunch_fixture(db)
        db.execute("""INSERT INTO classroom
                      (room_code,campus_code,building,room_name,seat_count,exam_capacity,
                       is_active,source_system,synced_at)
                      VALUES ('HN01','HAINAN','楼','HN01',30,15,1,'DEMO',UTC_TIMESTAMP()),
                      ('BJ01','MAIN','楼','BJ01',30,15,1,'DEMO',UTC_TIMESTAMP())""")
    admin, student = client("admin"), client("S1")
    hainan = meeting(4, "T1", [1]) | {"room_code": "HN01"}
    beijing = meeting(6, "T1", [1]) | {"room_code": "BJ01"}
    first, second = (beijing, hainan) if reverse else (hainan, beijing)
    url = f"{API}/admin/sections"
    assert admin.post(f"{url}/1/meetings", json=first).status_code == 201
    refused = admin.post(f"{url}/2/meetings", json=second)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "TIMETABLE_CONFLICT"
    assert admin.post(f"{url}/2/meetings", json=second | {"teacher_nos": ["T2"]}).status_code == 201
    assert publish(admin, section_ids=[1, 2]).status_code == 201
    assert change(student).status_code == 200
    assert change(student, sid=2).json()["error"]["code"] == "TIMETABLE_CONFLICT"

    # In Beijing period 4 ends at 11:25 too, but only Hainan treats that as its lunch boundary.
    before_lunch = meeting(4, "T1", [2]) | {"room_code": "BJ01"}
    after_lunch = meeting(5, "T1", [2]) | {"room_code": "HN01"}
    assert admin.post(f"{url}/1/meetings", json=before_lunch).status_code == 201
    assert admin.post(f"{url}/2/meetings", json=after_lunch).status_code == 201


def test_schedule_lunch_concurrent_and_reschedule(database):
    with transaction() as db:
        lunch_fixture(db)
        db.execute("INSERT INTO section_class VALUES (2,'C1')")
    admins = [client("admin"), client("admin")]
    gate = Barrier(2)
    bodies = [meeting(4, "T1", [1,2]), meeting(5, "T2", [2,3])]

    def submit(i):
        gate.wait(timeout=5)
        return admins[i].post(f"{API}/admin/sections/{i+1}/meetings", json=bodies[i])

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0,1]))
    assert sorted(r.status_code for r in results) == [201,409], [r.text for r in results]
    loser = next(i for i,r in enumerate(results) if r.status_code == 409)
    url = f"{API}/admin/sections/{loser+1}/meetings"
    admin = admins[loser]
    new = admin.post(url, json=bodies[loser] | {"weeks":[4]})
    assert new.status_code == 201
    mid = new.json()["data"]["schedule_id"]
    assert admin.put(f"{url}/{mid}", json=bodies[loser]).status_code == 409
    with transaction() as db:
        db.execute("SELECT week_no FROM schedule_week WHERE schedule_id=%s", (mid,))
        assert db.fetchall() == [{"week_no":4}]


@pytest.mark.parametrize("first,second", [(4,5),(5,4)])
def test_lunch_teacher_and_student_either_order(database, first, second):
    with transaction() as db:
        lunch_fixture(db)
    admin, student = client("admin"), client("S1")
    url = f"{API}/admin/sections"
    assert admin.post(url+"/1/meetings", json=meeting(first,"T1",[1])).status_code == 201
    assert admin.post(url+"/2/meetings", json=meeting(second,"T1",[1])).status_code == 409
    assert admin.post(url+"/2/meetings", json=meeting(4,"T2",[2]) | {"last_period":5}).status_code == 409
    # Unrelated people can use the same room on opposite sides of lunch.
    assert admin.post(url+"/2/meetings", json=meeting(second,"T2",[1])).status_code == 201
    assert publish(admin, section_ids=[1,2]).status_code == 201
    assert change(student).status_code == 200
    assert change(student, sid=2).json()["error"]["code"] == "TIMETABLE_CONFLICT"
    assert change(student, "DROP").status_code == 200
    assert change(student, sid=2).status_code == 200
    with transaction() as db:
        db.execute("SELECT schedule_id FROM schedule WHERE section_id=1 AND day_of_week=3")
        mid = db.fetchone()["schedule_id"]
    move = f"{url}/1/meetings/{mid}"
    assert admin.put(move, json=meeting(first,"T1",[2])).status_code == 200
    assert change(student).status_code == 200
    # The two sections now share a student, but have different classes and teachers.
    assert admin.put(move, json=meeting(first,"T1",[1])).status_code == 409
