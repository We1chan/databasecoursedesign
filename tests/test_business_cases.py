"""《数据库测试业务.xlsx》范围内 33 项业务。

11 月 17 日检查点排除毕设管理 4 项和教室借用 2 项。
课表、排课和选课复用现有服务函数。成绩审批、排考及评教写入通过
本文件内的 SQL 事务验证，查询复用 08-business-tests.sql。
连接沿用 TEST_DB_USER 等环境变量，每项业务使用独立样例库。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
from threading import Barrier
from uuid import uuid4

from fastapi import HTTPException
import pymysql
import pytest

from backend.db import transaction
from backend.scheduling import Meeting, save
from backend.selection import Change, change, roster, timetable
from scripts.seed_data import TERMS, load_data, make_data

ROOT = Path(__file__).resolve().parents[1]
GRADUATE = "2023211001"
CURRENT_STUDENT = "2024211001"
ADMIN = {"account_id": 1}


def statements(source):
    return tuple(statement.strip() for statement in
                 re.sub(r"^[ \t]*--[^\n]*", "", source, flags=re.M).split(";") if statement.strip())


def business_sql():
    source = (ROOT / "sql/08-business-tests.sql").read_text(encoding="utf-8")
    header, *sections = re.split(r"^-- ([GKEP]-\d{2}) [^\n]*\n", source, flags=re.M)
    return statements(header), {case: statements(body) for case, body in zip(sections[::2], sections[1::2])}


DEMO_SETUP, CASE_SQL = business_sql()


def query(db, case, **parameters):
    for statement in DEMO_SETUP:
        db.execute(statement)
    if parameters:
        db.execute("SET " + ", ".join(f"@{key} = %s" for key in parameters), tuple(parameters.values()))
    statement, = CASE_SQL[case]
    return rows(db, statement)


def rows(db, statement, parameters=None):
    db.execute(statement, parameters)
    return list(db.fetchall())


def row(db, statement, parameters=None):
    db.execute(statement, parameters)
    return db.fetchone()


def count(db, table, key, value):
    return row(db, f"SELECT COUNT(*) AS n FROM {table} WHERE {key} = %s", (value,))["n"]


@pytest.fixture(scope="session")
def seed_batches():
    return make_data()


@pytest.fixture
def business_db(monkeypatch, seed_batches):
    if "TEST_DB_USER" not in os.environ:
        pytest.skip("设置 TEST_DB_USER 后运行真实 MySQL 业务测试")
    name = "business_test_" + uuid4().hex
    for key in ("USER", "PASSWORD", "HOST", "PORT"):
        value = os.getenv("TEST_DB_" + key)
        if value is None:
            monkeypatch.delenv("DB_" + key, raising=False)
        else:
            monkeypatch.setenv("DB_" + key, value)
    monkeypatch.setenv("DB_NAME", name)
    options = dict(host=os.getenv("DB_HOST", "127.0.0.1"), port=int(os.getenv("DB_PORT", "3306")),
                   user=os.environ["DB_USER"], password=os.getenv("DB_PASSWORD", ""), charset="utf8mb4")
    with pymysql.connect(**options, autocommit=True) as admin, admin.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        try:
            with pymysql.connect(**options, database=name) as connection:
                with connection.cursor() as db:
                    for filename in ("02-schema.sql", "03-backend-access.sql", "04-schedule-break.sql",
                                     "05-campus-periods.sql", "06-request-queue-index.sql",
                                     "09-campus-lunch-break.sql"):
                        for statement in statements((ROOT / "sql" / filename).read_text(encoding="utf-8")):
                            db.execute(statement)
                load_data(connection, seed_batches)
            yield name
        finally:
            cursor.execute(f"DROP DATABASE {name}")


def require_role(db, actor, role):
    found = row(db, """SELECT ua.teacher_no, ua.student_no FROM user_account ua JOIN user_role ur USING (account_id)
                       WHERE ua.account_id = %s AND ua.account_state = 'ACTIVE' AND ur.role_code = %s""", (actor, role))
    if found is None:
        raise PermissionError(role)
    return found


def grade_record(db, grade_id):
    return row(db, """SELECT g.*, sh.section_id, sh.scale_id, sh.state AS sheet_state
                      FROM grade g JOIN grade_sheet sh USING (sheet_id)
                      WHERE g.grade_id = %s FOR UPDATE""", (grade_id,))


def require_lead(db, actor, grade):
    teacher = require_role(db, actor, "TEACHER")["teacher_no"]
    if not row(db, "SELECT 1 FROM section_teacher WHERE section_id = %s AND teacher_no = %s AND duty = 'LEAD'",
               (grade["section_id"], teacher)):
        raise PermissionError("LEAD")


def grade_snapshot(db, grade):
    items = rows(db, """SELECT component_id, item_score FROM grade_item WHERE grade_id = %s
                      ORDER BY component_id""", (grade["grade_id"],))
    return {"total_score": str(grade["total_score"]), "rule_id": grade["rule_id"],
            "items": {str(item["component_id"]): str(item["item_score"]) for item in items}}


def score_proposal(db, grade, scores):
    components = rows(db, """SELECT component_id, weight_percent FROM grade_component
                            WHERE sheet_id = %s ORDER BY order_no""", (grade["sheet_id"],))
    if len(scores) != len(components) or sum(item["weight_percent"] for item in components) != 100:
        raise ValueError("成绩分项")
    scores = list(map(Decimal, scores))
    if any(not 0 <= score <= 100 for score in scores):
        raise ValueError("成绩范围")
    total = sum(score * item["weight_percent"] / 100 for score, item in zip(scores, components))
    total = total.quantize(Decimal("0.01"), ROUND_HALF_UP)
    rule = row(db, """SELECT rule_id, gpa FROM gpa_rule
                      WHERE scale_id = %s AND %s BETWEEN min_score AND max_score""", (grade["scale_id"], total))
    return {"total_score": str(total), **rule,
            "items": {str(item["component_id"]): str(score) for score, item in zip(scores, components)}}


def write_scores(db, grade_id, proposal, version):
    db.execute("""UPDATE grade SET total_score = %s, rule_id = %s, gpa_snapshot = %s, version_no = %s
                  WHERE grade_id = %s AND grade_flag = 'NORMAL'""",
               (proposal["total_score"], proposal["rule_id"], proposal["gpa"], version, grade_id))
    db.executemany("""UPDATE grade_item SET item_score = %s WHERE grade_id = %s AND component_id = %s""",
                   [(score, grade_id, int(component)) for component, score in proposal["items"].items()])


def edit_draft(db, actor, grade_id, scores):
    grade = grade_record(db, grade_id)
    require_lead(db, actor, grade)
    if grade["sheet_state"] != "DRAFT":
        raise ValueError("成绩已提交")
    write_scores(db, grade_id, score_proposal(db, grade, scores), grade["version_no"])


def create_request(db, actor, kind, reason):
    db.execute("INSERT INTO request (applicant_id, request_type, reason) VALUES (%s, %s, %s)", (actor, kind, reason))
    return db.lastrowid


def approve_request(db, request_id, actor):
    db.execute("UPDATE request SET state = 'APPROVED' WHERE request_id = %s AND state = 'PENDING'", (request_id,))
    if db.rowcount != 1:
        raise ValueError("申请状态")
    db.execute("INSERT INTO approval_log (request_id, actor_id, action_type) VALUES (%s, %s, 'APPROVE')",
               (request_id, actor))


def request_correction(db, actor, grade_id, scores):
    grade = grade_record(db, grade_id)
    require_lead(db, actor, grade)
    if grade["sheet_state"] != "PUBLISHED":
        raise ValueError("成绩尚未发布")
    old = grade_snapshot(db, grade)
    proposal = score_proposal(db, grade, scores)
    proposal["gpa"] = str(proposal["gpa"])
    request_id = create_request(db, actor, "GRADE_CORRECTION", "分项复核")
    db.execute("""INSERT INTO correction_req (request_id, grade_id, expected_version, old_snapshot, proposed_snapshot)
                  VALUES (%s, %s, %s, %s, %s)""",
               (request_id, grade_id, grade["version_no"], json.dumps(old), json.dumps(proposal)))
    return request_id


def approve_correction(db, actor, request_id):
    require_role(db, actor, "ADMIN")
    correction = row(db, """SELECT c.*, r.state FROM correction_req c JOIN request r USING (request_id)
                           WHERE c.request_id = %s FOR UPDATE""", (request_id,))
    grade = grade_record(db, correction["grade_id"])
    version = correction["expected_version"]
    if grade["version_no"] != version or correction["state"] != "PENDING" or grade["sheet_state"] != "PUBLISHED":
        raise ValueError("成绩版本或申请状态")
    proposal = json.loads(correction["proposed_snapshot"])
    write_scores(db, grade["grade_id"], proposal, version + 1)
    approve_request(db, request_id, actor)
    db.execute("""INSERT INTO grade_log (grade_id, correction_request_id, actor_id, old_version,
                  new_version, old_snapshot, new_snapshot) VALUES (%s, %s, %s, %s, %s, %s, %s)""",
               (grade["grade_id"], request_id, actor, version, version + 1,
                correction["old_snapshot"], json.dumps(grade_snapshot(db, grade_record(db, grade["grade_id"])))))


def correction_state(db, request_id, grade_id=1):
    grade = grade_record(db, grade_id)
    return (row(db, "SELECT state FROM request WHERE request_id = %s", (request_id,))["state"],
            rows(db, "SELECT * FROM approval_log WHERE request_id = %s", (request_id,)),
            grade["version_no"], grade_snapshot(db, grade),
            rows(db, "SELECT * FROM grade_log WHERE correction_request_id = %s", (request_id,)))


class InjectedFailure(Exception):
    pass


def test_G_01_student_course_grade_visibility(business_db):
    with transaction() as db:
        visible, = query(db, "G-01")
        assert (visible["student_no"], visible["course_code"], visible["total_score"]) == (GRADUATE, "BUPT0001", 95)
        assert not query(db, "G-01", term=TERMS[1])
        assert query(db, "G-01", student="2023211007", term=TERMS[1])


def test_G_02_teacher_edit_and_approved_correction(business_db):
    with transaction() as db:
        draft = row(db, "SELECT grade_id FROM grade WHERE sheet_id = 36 ORDER BY grade_id LIMIT 1")["grade_id"]
        with pytest.raises(PermissionError):
            edit_draft(db, 11, draft, (72, 82))
        edit_draft(db, 16, draft, (72, 82))
        assert grade_record(db, draft)["total_score"] == 78
        with pytest.raises(ValueError, match="已提交"):
            edit_draft(db, 11, 1, (90, 80))
        with pytest.raises(PermissionError, match="LEAD"):
            request_correction(db, 40, 1, (90, 80))
        with pytest.raises(PermissionError):
            request_correction(db, 2, 1, (90, 80))
        request_id = request_correction(db, 11, 1, (90, 80))
        stale_request = request_correction(db, 11, 1, (95, 95))
        assert correction_state(db, request_id)[0::4] == ("PENDING", [])
        with pytest.raises(PermissionError):
            approve_correction(db, 11, request_id)
        approve_correction(db, 1, request_id)
        with pytest.raises(ValueError, match="版本"):
            approve_correction(db, 1, stale_request)
    with transaction() as db:
        state, approvals, version, grade, logs = correction_state(db, request_id)
        assert (state, version, grade) == ("APPROVED", 3, {"total_score": "84.00", "rule_id": 2,
                                                           "items": {"1": "90.00", "2": "80.00"}})
        assert grade_record(db, 1)["gpa_snapshot"] == 3
        assert [(item["action_type"], item["actor_id"]) for item in approvals] == [("APPROVE", 1)]
        log, = logs
        assert (log["old_version"], log["new_version"], log["actor_id"]) == (2, 3, 1)
        assert json.loads(log["old_snapshot"])["total_score"] == "95.00"
        assert json.loads(log["new_snapshot"]) == grade
        assert len(query(db, "G-02")) == 2
        assert not query(db, "G-02", teacher="T00003")


def test_G_03_teacher_course_grade_roster(business_db):
    with transaction() as db:
        roster_rows = query(db, "G-03")
        expected = rows(db, "SELECT student_no FROM enrollment WHERE section_id = 1 AND state = 'COMPLETED'")
        assert {item["student_no"] for item in roster_rows} == {item["student_no"] for item in expected}
        assert roster_rows[0]["total_score"] == 95
        assert not query(db, "G-03", teacher="T00003")


def test_G_04_student_term_grades(business_db):
    with transaction() as db:
        result = query(db, "G-04")
        assert [(item["course_code"], item["total_score"], item["passed"]) for item in result] == [
            ("BUPT0001", 95, 1), ("BUPT0002", 86, 1), ("BUPT0003", 52, 0),
        ]
        assert not query(db, "G-04", term=TERMS[1])
        attempts = query(db, "G-04", student="2023211007")
        assert [(item["attempt_kind"], item["total_score"]) for item in attempts if item["course_code"] == "BUPT0003"] == [
            ("REGULAR", 51), ("MAKEUP", 68),
        ]


def test_G_05_grade_distribution(business_db):
    with transaction() as db:
        bands = query(db, "G-05")
        scores = [item["total_score"] for item in rows(db, """SELECT total_score FROM grade
                                                              WHERE sheet_id = 1 AND total_score IS NOT NULL""")]
        expected_counts = [sum(low <= score < high for score in scores) for low, high in
                           ((0, 60), (60, 70), (70, 80), (80, 90), (90, 101))]
        assert sum(expected_counts) == len(scores) and all(expected_counts)
        assert [item["score_count"] for item in bands] == expected_counts
        for band, student_count in zip(bands, expected_counts):
            assert band["total_count"] == len(scores)
            assert band["score_percent"] == (Decimal(100 * student_count) / len(scores)).quantize(Decimal(".01"), ROUND_HALF_UP)
            assert band["average_score"] == (sum(scores) / len(scores)).quantize(Decimal(".01"), ROUND_HALF_UP)
            assert (band["min_score"], band["max_score"]) == (min(scores), max(scores))
            expected = Decimal(100 * sum(score >= 60 for score in scores)) / len(scores)
            assert band["pass_percent"] == expected.quantize(Decimal(".01"), ROUND_HALF_UP)


def test_G_06_cohort_failed_courses(business_db):
    with transaction() as db:
        failures = query(db, "G-06")
        assert {item["student_no"] for item in failures} <= {item["student_no"] for item in rows(db, """
            SELECT s.student_no FROM student s JOIN admin_class ac USING (class_no)
            WHERE ac.entry_year = 2023 AND ac.major_code = 'SE'""")}
        assert {(item["course_code"], item["best_failed_score"]) for item in failures if item["student_no"] == GRADUATE} == {
            ("BUPT0003", 54)
        }
        assert ("2023211007", "BUPT0003") not in {(item["student_no"], item["course_code"]) for item in failures}


def test_G_07_failed_credits_once_per_course(business_db):
    with transaction() as db:
        assert query(db, "G-07") == [{"failed_credits": 3}]
        assert query(db, "G-07", student="2023211999") == [{"failed_credits": 0}]


def test_G_08_graduate_elective_credit_dedup(business_db):
    with transaction() as db:
        candidates = rows(db, """SELECT sec.course_code, g.credits_snapshot, e.study_type
            FROM grade g JOIN enrollment e USING (enrollment_id) JOIN section sec USING (section_id)
            JOIN grade_sheet sh ON sh.sheet_id = g.sheet_id
            WHERE e.student_no = %s AND g.total_score >= 60 AND sh.state = 'PUBLISHED'
              AND sec.offered_nature = '专业选修' ORDER BY sh.sheet_id""", (GRADUATE,))
        assert [(item["course_code"], item["credits_snapshot"], item["study_type"]) for item in candidates] == [
            ("BUPT0002", 3, "FIRST"), ("BUPT0002", 3, "RETAKE"),
        ]
        graduates = query(db, "G-08")
        assert len(graduates) == 64 and len({item["student_no"] for item in graduates}) == 64
        assert graduates[0]["student_no"] == GRADUATE and graduates[0]["elective_credits"] == 3
        assert any(item["elective_credits"] == 0 for item in graduates)


def test_G_09_score_check_3819(business_db):
    with transaction() as db:
        with pytest.raises(pymysql.MySQLError) as error:
            db.execute("""INSERT INTO grade (sheet_id, enrollment_id, total_score, credits_snapshot,
                          hours_snapshot, nature_snapshot) VALUES (101, 3, 101, 3, 48, '专业必修')""")
        assert error.value.args[0] == 3819
        assert query(db, "G-09")
        assert not row(db, "SELECT 1 FROM grade WHERE sheet_id = 101 AND enrollment_id = 3")


def test_G_10_correction_atomic_rollback(business_db):
    with transaction() as db:
        request_id = request_correction(db, 11, 1, (96, 96))
        before = correction_state(db, request_id)
    with pytest.raises(InjectedFailure), transaction() as db:
        approve_correction(db, 1, request_id)
        state, approvals, version, grade, logs = correction_state(db, request_id)
        assert (state, len(approvals), version, grade["total_score"], len(logs)) == ("APPROVED", 1, 3, "96.00", 1)
        raise InjectedFailure()
    with transaction() as db:
        assert correction_state(db, request_id) == before


def meeting(room="MAIN-001", day=7, first=1, last=None, weeks=(17,), teachers=("T00001",)):
    return Meeting(room_code=room, day_of_week=day, first_period=first, last_period=last or first,
                   weeks=weeks, teacher_nos=teachers)


def meeting_snapshot(db, meeting_id):
    result = row(db, """SELECT room_code, day_of_week, first_period, last_period
                        FROM schedule WHERE schedule_id = %s""", (meeting_id,))
    result["weeks"] = [item["week_no"] for item in rows(db, """SELECT week_no FROM schedule_week
                       WHERE schedule_id = %s ORDER BY week_no""", (meeting_id,))]
    result["teacher_nos"] = [item["teacher_no"] for item in rows(db, """SELECT teacher_no FROM schedule_teacher
                              WHERE schedule_id = %s ORDER BY teacher_no""", (meeting_id,))]
    return result


def request_move(db, actor, meeting_id, body):
    teacher = require_role(db, actor, "TEACHER")["teacher_no"]
    if not row(db, """SELECT 1 FROM schedule s JOIN section_teacher st USING (section_id)
                      WHERE s.schedule_id = %s AND st.teacher_no = %s""", (meeting_id, teacher)):
        raise PermissionError("TEACHING_SECTION")
    original = meeting_snapshot(db, meeting_id)
    proposed = body.model_dump() | {"weeks": sorted(body.weeks), "teacher_nos": sorted(body.teacher_nos)}
    request_id = create_request(db, actor, "RESCHEDULE", "教师申请调整上课时间")
    db.execute("""INSERT INTO reschedule_req (request_id, schedule_id, change_type, original_schedule, proposed_schedule)
                  VALUES (%s, %s, 'MOVE_ALL', %s, %s)""",
               (request_id, meeting_id, json.dumps(original), json.dumps(proposed)))
    return request_id, original, proposed


def approve_move(db, actor, request_id):
    require_role(db, actor, "ADMIN")
    request = row(db, """SELECT r.state, rs.*, s.section_id FROM request r JOIN reschedule_req rs USING (request_id)
                         JOIN schedule s USING (schedule_id) WHERE request_id = %s FOR UPDATE OF r""", (request_id,))
    if request["state"] != "PENDING" or meeting_snapshot(db, request["schedule_id"]) != json.loads(request["original_schedule"]):
        raise ValueError("申请状态或原课次已变更")
    save(db, request["section_id"], request["schedule_id"], Meeting.model_validate_json(request["proposed_schedule"]),
         {"account_id": actor})
    approve_request(db, request_id, actor)


def test_K_01_teacher_reschedule_request_and_approval(business_db):
    body = meeting(room="SHAHE-002", first=3, last=4, weeks=(17, 18))
    with transaction() as db:
        with pytest.raises(PermissionError):
            request_move(db, 12, 1, body)
        request_id, original, proposed = request_move(db, 11, 1, body)
        assert set(original) == set(proposed) and all(original[key] != proposed[key] for key in original)
        assert meeting_snapshot(db, 1) == original
    with transaction() as db:
        with pytest.raises(PermissionError):
            approve_move(db, 11, request_id)
        approve_move(db, 1, request_id)
    with transaction() as db:
        record = next(item for item in query(db, "K-01") if item["request_id"] == request_id)
        assert record["state"] == "APPROVED"
        assert json.loads(record["original_schedule"]) == original
        assert json.loads(record["proposed_schedule"]) == meeting_snapshot(db, 1) == proposed
        assert count(db, "approval_log", "request_id", request_id) == 1


def test_K_02_student_timetable(business_db):
    with transaction() as db:
        result = query(db, "K-02")
        assert [item["section_id"] for item in result] == [1, 2, 3]
        assert [str(item["starts_at"]) for item in result] == ["8:00:00", "9:50:00", "15:50:00"]
        assert timetable(TERMS[0], 2, {"student_no": GRADUATE}, db)["data"][1]["campus_code"] == "SHAHE"
        assert not query(db, "K-02", week=5)
        db.execute("UPDATE enrollment SET is_exempt = 1 WHERE enrollment_id = 2")
        assert [item["section_id"] for item in query(db, "K-02")] == [1, 3]


def test_K_03_teacher_timetable_uses_meeting_assignment(business_db):
    with transaction() as db:
        db.execute("INSERT INTO section_teacher (section_id, teacher_no, duty) VALUES (2, 'T00030', 'CO_LEAD')")
        assert [item["schedule_id"] for item in query(db, "K-03", teacher="T00030")] == [1, 4]
        assert [item["schedule_id"] for item in query(db, "K-03", teacher="T00030", term=TERMS[1])] == [19, 30]
        assert not query(db, "K-03", teacher="T00030", week=17)


def test_K_04_class_timetable(business_db):
    with transaction() as db:
        result = query(db, "K-04")
        assert {item["section_id"] for item in result} == {1, 2, 3, 7, 8, 9, 13, 14, 15}
        assert {item["section_id"] for item in query(db, "K-04", class_no="20230102")} == {4, 5, 10, 11, 16, 17}
        assert not query(db, "K-04", week=17)


def test_K_05_classroom_timetable(business_db):
    with transaction() as db:
        result, = query(db, "K-05", room="HAINAN-003")
        assert (result["section_id"], str(result["starts_at"]), str(result["ends_at"])) == (3, "15:50:00", "17:25:00")
        assert not query(db, "K-05", room="HAINAN-003", week=17)


def test_K_06_teacher_elective_roster(business_db):
    with transaction() as db:
        result = query(db, "K-06")
        source = roster(2, {"teacher_no": "T00002"}, db)["data"]
        assert len(result) > 20 and result[0]["student_no"] == GRADUATE
        assert result == [{key: item[key] for key in result[0]} for item in source]
        assert not query(db, "K-06", elective_teacher="T00001")
        with pytest.raises(HTTPException, match="TEACHING_SECTION_NOT_FOUND"):
            roster(2, {"teacher_no": "T00001"}, db)


def reject_meeting(section_id, body, code):
    with pytest.raises(HTTPException) as error, transaction() as db:
        save(db, section_id, None, body, ADMIN)
    assert (error.value.status_code, error.value.detail) == (409, code)


def test_K_07_validate_room_resources_and_lunch(business_db):
    with transaction() as db:
        db.execute("INSERT INTO section_teacher (section_id, teacher_no, duty) VALUES (4, 'T00001', 'CO_LEAD')")
        save(db, 1, None, meeting(first=5), ADMIN)
    reject_meeting(4, meeting(room="SHAHE-002", first=5), "TIMETABLE_CONFLICT")
    reject_meeting(2, meeting(room="SHAHE-002", first=5, teachers=("T00002",)), "TIMETABLE_CONFLICT")
    reject_meeting(2, meeting(room="SHAHE-002", first=6, teachers=("T00002",)), "TIMETABLE_CONFLICT")
    reject_meeting(4, meeting(room="MAIN-004", first=5, last=6, weeks=(18,)), "LUNCH_BREAK_CONFLICT")
    reject_meeting(2, meeting(weeks=(18,), teachers=("T00002",)), "INVALID_ROOM_OR_PERIOD")
    # MAIN period 5 and HAINAN period 5 lie on opposite sides of their own lunch breaks.
    reject_meeting(4, meeting(room="HAINAN-003", first=5), "TIMETABLE_CONFLICT")
    with transaction() as db:
        rooms = query(db, "K-07", section=2)
        assert rooms and all(item["has_multimedia"] and item["seat_count"] >= 80 for item in rooms)
        save(db, 4, None, meeting(room="HAINAN-003", first=6), ADMIN)
        db.execute("UPDATE classroom SET seat_count = 79 WHERE room_code = 'SHAHE-002'")
        db.execute("DELETE FROM section_class WHERE section_id IN (37, 38)")
        assert row(db, """SELECT 1 FROM enrollment a JOIN enrollment b USING (student_no)
                          WHERE a.section_id = 37 AND b.section_id = 38
                            AND a.state = 'ENROLLED' AND b.state = 'ENROLLED' LIMIT 1""")
        save(db, 37, None, meeting(first=5, teachers=("T00007",)), ADMIN)
    reject_meeting(2, meeting(room="SHAHE-002", weeks=(18,), teachers=("T00002",)), "INVALID_ROOM_OR_PERIOD")
    reject_meeting(38, meeting(room="MAIN-004", first=5, teachers=("T00008",)), "TIMETABLE_CONFLICT")
    reject_meeting(38, meeting(room="MAIN-004", first=6, teachers=("T00008",)), "TIMETABLE_CONFLICT")


def copy_section(db, source, offering, state="OPEN"):
    db.execute("""INSERT INTO section (offering_no, course_code, term_code, section_no, campus_code, offered_credits,
                  offered_hours, offered_nature, offered_assessment, offering_kind, min_enrollment, capacity, state)
                  SELECT %s, course_code, term_code, %s, campus_code, offered_credits, offered_hours, offered_nature,
                         offered_assessment, offering_kind, min_enrollment, capacity, %s
                  FROM section WHERE section_id = %s""", (offering, offering, state, source))
    return db.lastrowid


def test_K_08_term_offering_statistics(business_db):
    with transaction() as db:
        copy_section(db, 1, "CANCELLED", "CANCELLED")
        result = query(db, "K-08")
        assert len(result) == 36 and sum(item["section_count"] for item in result) == 19
        assert result[0]["section_count"] == 2 and result[0]["cancelled_count"] == 1
        assert sum(item["enrolled_count"] for item in result) == count(db, "enrollment", "state", "COMPLETED") - row(db, """
            SELECT COUNT(*) AS n FROM enrollment WHERE round_id = 2 AND state = 'COMPLETED'""")["n"]
        assert result[-1]["section_count"] == result[-1]["enrolled_count"] == 0


def select_course(section_id, student):
    with transaction() as db:
        return change(3, section_id, Change(action="SELECT"), student, db)["data"]


def test_K_09_elective_eligibility_last_seat_and_logs(business_db):
    first = {"account_id": 2, "student_no": CURRENT_STUDENT}
    with transaction() as db:
        db.execute("""INSERT INTO user_account (login_name, password_hash, student_no)
                      SELECT 'test.selection.peer', password_hash, '2024211002' FROM user_account WHERE account_id = 2""")
        second = {"account_id": db.lastrowid, "student_no": "2024211002"}
        db.execute("INSERT INTO user_role VALUES (%s, 'STUDENT')", (second["account_id"],))
        db.execute("""UPDATE selection_round SET starts_at = UTC_TIMESTAMP() - INTERVAL 1 DAY,
                      ends_at = UTC_TIMESTAMP() + INTERVAL 1 DAY WHERE round_id = 3""")
        db.execute("UPDATE section SET capacity = enrolled_count + 1 WHERE section_id = 42")
        before = row(db, "SELECT capacity, enrolled_count FROM section WHERE section_id = 42")
        duplicate = copy_section(db, 42, "DUPLICATE")
        conflicting = copy_section(db, 48, "CONFLICT")
        db.executemany("INSERT INTO round_section (round_id, section_id) VALUES (3, %s)", [(duplicate,), (conflicting,)])
    barrier = Barrier(2)

    def select_in_parallel(student):
        barrier.wait(timeout=5)
        try:
            return student, select_course(42, student)
        except HTTPException as error:
            return student, error.detail

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(select_in_parallel, (first, second)))
    assert [result for _, result in results if isinstance(result, str)] == ["SECTION_FULL"]
    (winner, selected), = [(student, result) for student, result in results if isinstance(result, dict)]
    assert select_course(42, winner) == selected
    with pytest.raises(HTTPException, match="DUPLICATE_COURSE"):
        select_course(duplicate, winner)
    with transaction() as db:
        original = row(db, """SELECT s.room_code, c.campus_code, s.day_of_week, s.first_period, s.last_period
                              FROM enrollment e JOIN schedule s USING (section_id) JOIN classroom c USING (room_code)
                              WHERE e.student_no = %s AND e.round_id = 3 AND e.state = 'ENROLLED'
                                AND e.section_id <> 42 ORDER BY s.schedule_id LIMIT 1""", (winner["student_no"],))
        alternate = row(db, """SELECT room_code FROM classroom WHERE campus_code = %s AND room_code <> %s
                               ORDER BY room_code LIMIT 1""", (original["campus_code"], original["room_code"]))
        db.execute("""INSERT INTO schedule (section_id, room_code, day_of_week, first_period, last_period)
                      VALUES (%s, %s, %s, %s, %s)""", (conflicting, alternate["room_code"], original["day_of_week"],
                                                     original["first_period"], original["last_period"]))
        db.execute("INSERT INTO schedule_week VALUES (%s, 1)", (db.lastrowid,))
    with pytest.raises(HTTPException, match="TIMETABLE_CONFLICT"):
        select_course(conflicting, winner)
    with transaction() as db:
        result, = query(db, "K-09", section=42, round=3)
        assert result["enrolled_count"] == before["enrolled_count"] + 1 == result["capacity"]
        assert result["seats_left"] == 0
        log, = rows(db, "SELECT action_type, new_state, actor_id FROM enroll_log WHERE enrollment_id = %s",
                    (selected["enrollment_id"],))
        assert log == {"action_type": "SELECT", "new_state": "ENROLLED", "actor_id": winner["account_id"]}
        assert count(db, "enrollment", "section_id", duplicate) == count(db, "enrollment", "section_id", conflicting) == 0


def test_K_10_department_reschedules_by_teacher(business_db):
    with transaction() as db:
        result = query(db, "K-10")
        assert len(result) == 10
        assert [(item["teacher_no"], item["approved_count"], item["pending_count"]) for item in result] == [
            ("T00001", 1, 0), ("T00002", 1, 0), ("T00003", 0, 1),
            *((f"T{number:05d}", 0, 0) for number in range(4, 11)),
        ]
        assert sum(item["request_count"] for item in query(db, "K-10", department="SC", term=TERMS[1])) == 1


def test_K_11_same_room_overlap_rejected(business_db):
    with transaction() as db:
        conflict, = query(db, "K-11")
        assert conflict["section_id"] == 1
        before = count(db, "schedule", "section_id", 5)
    reject_meeting(5, meeting(day=1, weeks=(1,), teachers=("T00005",)), "TIMETABLE_CONFLICT")
    with transaction() as db:
        assert count(db, "schedule", "section_id", 5) == before


def test_K_12_schedule_atomic_rollback(business_db):
    with pytest.raises(InjectedFailure), transaction() as db:
        body = meeting(weeks=(17, 18), teachers=("T00001", "T00030"))
        meeting_id = save(db, 1, None, body, ADMIN)["data"]["schedule_id"]
        assert [count(db, table, "schedule_id", meeting_id) for table in
                ("schedule", "schedule_week", "schedule_teacher")] == [1, 2, 2]
        raise InjectedFailure()
    with transaction() as db:
        assert [count(db, table, "schedule_id", meeting_id) for table in
                ("schedule", "schedule_week", "schedule_teacher")] == [0, 0, 0]


def arrange_exam(db, term, section_id, start, end, room_code, enrollment_ids, invigilator):
    db.execute("SELECT term_code FROM term WHERE term_code = %s FOR UPDATE", (term,))
    capacity = row(db, "SELECT exam_capacity FROM classroom WHERE room_code = %s AND is_active", (room_code,))
    if not capacity or not 0 < len(enrollment_ids) <= capacity["exam_capacity"]:
        raise ValueError("EXAM_ROOM_CAPACITY")
    if not row(db, "SELECT teacher_no FROM teacher WHERE teacher_no = %s AND is_active", (invigilator,)):
        raise ValueError("EXAM_INVIGILATOR")
    candidates = rows(db, """SELECT enrollment_id, student_no FROM enrollment
          WHERE section_id = %s AND state IN ('ENROLLED', 'COMPLETED') AND enrollment_id IN %s""",
                      (section_id, tuple(enrollment_ids)))
    if len(candidates) != len(enrollment_ids):
        raise ValueError("EXAM_ROSTER")
    overlaps = """WHERE x.scheduled_term_code = %s AND x.state = 'PUBLISHED'
                  AND x.starts_at < %s AND x.ends_at > %s"""
    interval = (term, end, start)
    checks = (
        ("JOIN exam_room er USING (exam_id)", "er.room_code = %s", room_code, "EXAM_ROOM_CONFLICT"),
        ("JOIN invigilation i USING (exam_id)", "i.teacher_no = %s", invigilator, "EXAM_INVIGILATOR_CONFLICT"),
        ("JOIN exam_seat es USING (exam_id) JOIN enrollment e USING (enrollment_id)",
         "e.student_no IN %s AND es.candidate_state = 'SCHEDULED'", tuple(item["student_no"] for item in candidates),
         "EXAM_STUDENT_CONFLICT"),
    )
    for relation, rule, value, error in checks:
        if row(db, f"SELECT 1 FROM exam x {relation} {overlaps} AND {rule} LIMIT 1",
               (*interval, value)):
            raise ValueError(error)
    attempt_no = row(db, """SELECT COALESCE(MAX(attempt_no), 0) + 1 AS attempt_no FROM exam
                            WHERE section_id = %s AND attempt_kind = 'REGULAR'""", (section_id,))["attempt_no"]
    db.execute("""INSERT INTO exam (section_id, scheduled_term_code, exam_period, attempt_kind, attempt_no,
                  starts_at, ends_at, exam_method, state)
                  VALUES (%s, %s, 'FINAL', 'REGULAR', %s, %s, %s, '闭卷', 'PUBLISHED')""",
               (section_id, term, attempt_no, start, end))
    exam_id = db.lastrowid
    db.execute("INSERT INTO exam_room (exam_id, room_code, capacity_snapshot) VALUES (%s, %s, %s)",
               (exam_id, room_code, capacity["exam_capacity"]))
    db.executemany("""INSERT INTO exam_seat (exam_id, enrollment_id, room_code, seat_no, ticket_no)
                      VALUES (%s, %s, %s, %s, %s)""", [
        (exam_id, enrollment_id, room_code, seat, f"TEST{exam_id:04d}{seat:04d}")
        for seat, enrollment_id in enumerate(enrollment_ids, 1)
    ])
    db.execute("INSERT INTO invigilation (exam_id, room_code, teacher_no, duty) VALUES (%s, %s, %s, 'LEAD')",
               (exam_id, room_code, invigilator))
    return exam_id


def exam_candidates(db, section_id):
    return [item["enrollment_id"] for item in rows(db, """SELECT enrollment_id FROM enrollment
            WHERE section_id = %s AND state IN ('ENROLLED', 'COMPLETED') ORDER BY enrollment_id LIMIT 2""", (section_id,))]


def test_E_01_schedule_and_validate_exam(business_db):
    with transaction() as db:
        initial = row(db, "SELECT starts_at, ends_at FROM exam WHERE exam_id = 1")
        start, end = initial["starts_at"], initial["ends_at"]
        candidates = exam_candidates(db, 4)
        with pytest.raises(ValueError, match="EXAM_ROOM_CONFLICT"):
            arrange_exam(db, TERMS[0], 4, start, end, "MAIN-001", candidates, "T00004")
        with pytest.raises(ValueError, match="EXAM_INVIGILATOR_CONFLICT"):
            arrange_exam(db, TERMS[0], 4, start, end, "MAIN-004", candidates, "T00001")
        with pytest.raises(ValueError, match="EXAM_STUDENT_CONFLICT"):
            arrange_exam(db, TERMS[0], 2, start, end, "MAIN-004", (2,), "T00002")
        with pytest.raises(ValueError, match="EXAM_ROSTER"):
            arrange_exam(db, TERMS[0], 4, start, end, "MAIN-004", (1,), "T00004")
        assert count(db, "exam", "section_id", 4) == 1
        db.execute("UPDATE classroom SET exam_capacity = 1 WHERE room_code = 'MAIN-004'")
        start, end = "2027-01-10 01:00:00", "2027-01-10 03:00:00"
        candidates = exam_candidates(db, 37)
        with pytest.raises(ValueError, match="EXAM_ROOM_CAPACITY"):
            arrange_exam(db, TERMS[2], 37, start, end, "MAIN-004", candidates, "T00007")
        assert count(db, "exam", "section_id", 37) == 0
        db.execute("UPDATE classroom SET exam_capacity = 8 WHERE room_code = 'MAIN-004'")
        exam_id = arrange_exam(db, TERMS[2], 37, start, end, "MAIN-004", candidates, "T00007")
    with transaction() as db:
        assert query(db, "E-01", exam=exam_id) == [{"exam_id": exam_id, "room_code": "MAIN-004",
                "capacity_snapshot": 8, "exam_capacity": 8, "seats_assigned": 2, "last_seat": 2}]
        assert count(db, "invigilation", "exam_id", exam_id) == 1
        assert row(db, "SELECT state, scheduled_term_code FROM exam WHERE exam_id = %s", (exam_id,)) == {
            "state": "PUBLISHED", "scheduled_term_code": TERMS[2]}


def test_E_02_student_exam_calendar(business_db):
    with transaction() as db:
        assert [item["exam_id"] for item in query(db, "E-02")] == [1, 2, 3]
        deferred = query(db, "E-02", student="2023211007")
        assert [item["exam_id"] for item in deferred] == [2, 3]
        makeup = query(db, "E-02", student="2023211007", term=TERMS[1])
        assert (makeup[0]["exam_id"], makeup[0]["attempt_kind"], makeup[0]["seat_no"]) == (101, "MAKEUP", 1)
        assert not query(db, "E-02", term=TERMS[2])


def test_E_03_teacher_exam_calendar_and_invigilation(business_db):
    with transaction() as db:
        db.execute("INSERT INTO invigilation VALUES (2, 'SHAHE-002', 'T00001', 'INVIGILATOR')")
        events = query(db, "E-03")
        assert [(item["exam_id"], item["teaches"], item["duty"]) for item in events] == [
            (1, 1, "LEAD"), (2, 0, "INVIGILATOR"),
        ]
        assert [(item["exam_id"], item["invigilation_room"]) for item in query(db, "E-03", teacher="T00030")] == [
            (1, None), (4, None),
        ]


def test_E_04_teacher_candidate_list_with_tickets(business_db):
    with transaction() as db:
        result = query(db, "E-04")
        assert len(result) == count(db, "exam_seat", "exam_id", 1)
        assert len({item["ticket_no"] for item in result}) == len(result)
        assert (result[0]["student_no"], result[0]["room_code"], result[0]["seat_no"], result[0]["ticket_no"]) == (
            GRADUATE, "MAIN-001", 1, "ZK00100001")
        assert not query(db, "E-04", teacher="T00002")


def test_E_05_approved_deferrals(business_db):
    with transaction() as db:
        request_id = create_request(db, 2, "DEFERRAL", "待审材料")
        db.execute("INSERT INTO deferral_req (request_id, exam_seat_id, evidence_ref) VALUES (%s, 1, 'TEST-PENDING')",
                   (request_id,))
        db.execute("UPDATE exam_seat SET candidate_state = 'DEFERRED' WHERE exam_seat_id = 1")
        assert query(db, "E-05") == [{"exam_id": 1, "student_no": "2023211007", "course_code": "BUPT0001",
                                      "room_code": "MAIN-001", "seat_no": 2, "request_id": 6}]
        assert not query(db, "E-05", term=TERMS[1])


def test_E_06_exam_atomic_rollback(business_db):
    affected_tables = ("exam", "exam_room", "exam_seat", "invigilation")
    with pytest.raises(InjectedFailure), transaction() as db:
        exam_id = arrange_exam(db, TERMS[2], 37, "2027-01-10 01:00:00", "2027-01-10 03:00:00",
                               "MAIN-001", exam_candidates(db, 37), "T00007")
        assert [count(db, table, "exam_id", exam_id) for table in affected_tables] == [1, 1, 2, 1]
        raise InjectedFailure()
    with transaction() as db:
        assert [count(db, table, "exam_id", exam_id) for table in affected_tables] == [0, 0, 0, 0]


def publish_evaluation(db, actor, term, scheme):
    require_role(db, actor, "ADMIN")
    weight = row(db, """SELECT SUM(weight_percent) AS total FROM eval_indicator
                        WHERE scheme_id = %s""", (scheme,))
    if weight["total"] != 100:
        raise ValueError("评教指标权重")
    db.execute("""INSERT INTO eval_batch (term_code, scheme_id, batch_name, category, opens_at, closes_at, state)
                  VALUES (%s, %s, '课堂质量调查', '教学质量', '2026-12-01', '2027-01-01', 'OPEN')""", (term, scheme))
    batch_id = db.lastrowid
    db.execute("""INSERT INTO eval_target (batch_id, section_id, teacher_no)
                  SELECT %s, sec.section_id, st.teacher_no
                  FROM section sec JOIN section_teacher st USING (section_id)
                  WHERE sec.term_code = %s AND sec.state IN ('OPEN', 'LOCKED', 'COMPLETED')
                        AND EXISTS (SELECT 1 FROM enrollment e WHERE e.section_id = sec.section_id
                                    AND e.state IN ('ENROLLED', 'COMPLETED'))""", (batch_id, term))
    db.execute("""INSERT INTO eval_assignment (target_id, enrollment_id)
                  SELECT t.target_id, e.enrollment_id FROM eval_target t JOIN enrollment e USING (section_id)
                  WHERE t.batch_id = %s AND e.state IN ('ENROLLED', 'COMPLETED')""", (batch_id,))
    return batch_id


def submit_evaluation(db, student_no, assignment_id, scores, submitted_at):
    assignment = row(db, """SELECT b.scheme_id, b.state, b.opens_at, b.closes_at, e.student_no
                            FROM eval_assignment a
                            JOIN eval_target t USING (target_id)
                            JOIN eval_batch b USING (batch_id)
                            JOIN enrollment e ON e.enrollment_id = a.enrollment_id AND e.section_id = t.section_id
                            WHERE a.assignment_id = %s FOR SHARE OF b""", (assignment_id,))
    if assignment is None or assignment["student_no"] != student_no:
        raise PermissionError("待评任务归属")
    if assignment["state"] != "OPEN" or not assignment["opens_at"] <= submitted_at < assignment["closes_at"]:
        raise ValueError("评教窗口")
    db.execute("SELECT assignment_id FROM eval_assignment WHERE assignment_id = %s FOR UPDATE", (assignment_id,))
    if count(db, "evaluation", "assignment_id", assignment_id):
        raise ValueError("重复评教")
    criteria = rows(db, """SELECT indicator_id, weight_percent, max_score FROM eval_indicator
                           WHERE scheme_id = %s""", (assignment["scheme_id"],))
    if set(scores) != {item["indicator_id"] for item in criteria}:
        raise ValueError("指标集合")
    if any(not 0 <= scores[item["indicator_id"]] <= item["max_score"] for item in criteria):
        raise ValueError("指标分值范围")
    total = sum(item["weight_percent"] * scores[item["indicator_id"]] / item["max_score"] for item in criteria)
    db.execute("INSERT INTO evaluation (assignment_id, total_score, submitted_at) VALUES (%s, %s, %s)",
               (assignment_id, total.quantize(Decimal(".01"), ROUND_HALF_UP), submitted_at))
    db.executemany("INSERT INTO eval_answer (assignment_id, indicator_id, score) VALUES (%s, %s, %s)",
                   [(assignment_id, indicator_id, score) for indicator_id, score in scores.items()])


def test_P_01_publish_evaluation_and_assign_eligible_students(business_db):
    with transaction() as db:
        with pytest.raises(PermissionError):
            publish_evaluation(db, 11, TERMS[2], 1)
        db.execute("UPDATE eval_indicator SET weight_percent = 35 WHERE indicator_id = 2")
        with pytest.raises(ValueError, match="权重"):
            publish_evaluation(db, 1, TERMS[2], 1)
        assert not query(db, "P-01", term=TERMS[2])
        db.execute("UPDATE eval_indicator SET weight_percent = 40 WHERE indicator_id = 2")
        batch = publish_evaluation(db, 1, TERMS[2], 1)
    with transaction() as db:
        expected = rows(db, """SELECT e.enrollment_id, st.teacher_no
                               FROM enrollment e JOIN section_teacher st USING (section_id)
                               WHERE e.round_id = 3 AND e.state = 'ENROLLED'""")
        assert query(db, "P-01", term=TERMS[2]) == [{
            "batch_id": batch, "state": "OPEN", "weight_sum": 100, "target_count": 18, "assignment_count": len(expected),
        }]
        actual = rows(db, """SELECT a.enrollment_id, t.teacher_no FROM eval_assignment a JOIN eval_target t USING (target_id)
                             WHERE t.batch_id = %s""", (batch,))
        assert len(actual) == len(expected)
        assert {(item["enrollment_id"], item["teacher_no"]) for item in actual} == {
            (item["enrollment_id"], item["teacher_no"]) for item in expected}


def test_P_02_course_evaluation_indicators_without_identity(business_db):
    with transaction() as db:
        result = query(db, "P-02")
        assert [item["indicator_text"] for item in result] == ["教学内容清晰", "课堂互动充分"]
        assert all(set(item) == {"course_code", "indicator_text", "indicator_average", "response_count"}
                   and item["indicator_average"] == 65 and item["response_count"] > 0 for item in result)
        assert not query(db, "P-02", teacher="T00002")
        assert not query(db, "P-02", teacher="T00030", term=TERMS[1])


def test_P_03_teacher_term_evaluation_summary(business_db):
    with transaction() as db:
        result = query(db, "P-03", teacher="T00030")
        assert [(item["section_id"], item["average_score"]) for item in result] == [(1, 93), (4, 97)]
        count_responses = sum(item["response_count"] for item in result)
        total = sum(item["average_score"] * item["response_count"] for item in result)
        expected = (total / count_responses).quantize(Decimal(".01"), ROUND_HALF_UP)
        assert {item["term_average"] for item in result} == {expected}
        assert not query(db, "P-03", teacher="T00030", term=TERMS[1])


def test_P_04_co_teachers_all_evaluated_before_grades_visible(business_db):
    stamp = datetime(2026, 6, 15, 6)
    with transaction() as db:
        first, second = query(db, "P-04")
        assert [(item["teacher_no"], item["submitted"]) for item in (first, second)] == [
            ("T00019", 0), ("T00030", 0)]
        assert not query(db, "G-04", term=TERMS[1])
        with pytest.raises(PermissionError):
            submit_evaluation(db, "2023211007", first["assignment_id"], {1: 98, 2: 80}, stamp)
        with pytest.raises(ValueError, match="分值"):
            submit_evaluation(db, GRADUATE, first["assignment_id"], {1: 101, 2: 80}, stamp)
        submit_evaluation(db, GRADUATE, first["assignment_id"], {1: 98, 2: 80}, stamp)
        assert not query(db, "G-04", term=TERMS[1])
        with pytest.raises(ValueError, match="重复"):
            submit_evaluation(db, GRADUATE, first["assignment_id"], {1: 80, 2: 80}, stamp)
    with transaction() as db:
        submit_evaluation(db, GRADUATE, second["assignment_id"], {1: 90, 2: 90}, stamp)
    with transaction() as db:
        assert [item["submitted"] for item in query(db, "P-04")] == [1, 1]
        assert [(item["course_code"], item["total_score"]) for item in query(db, "G-04", term=TERMS[1])] == [
            ("BUPT0001", 84), ("BUPT0002", 88), ("BUPT0003", 54),
        ]
        first_score = row(db, "SELECT total_score FROM evaluation WHERE assignment_id = %s", (first["assignment_id"],))
        assert first_score["total_score"] == Decimal("90.80")
        assert count(db, "eval_answer", "assignment_id", first["assignment_id"]) == 2


def test_P_05_bottom_decile_teacher_ties(business_db):
    with transaction() as db:
        result = query(db, "P-05")
        assert [(item["teacher_no"], item["weighted_score"], item["teacher_rank"]) for item in result] == [
            ("T00001", 65, 1), ("T00002", 68, 2), ("T00003", 68, 2),
        ]
        assert {(item["teacher_count"], item["cutoff_rank"]) for item in result} == {(19, 2)}
        assert not query(db, "P-05", term=TERMS[1])
