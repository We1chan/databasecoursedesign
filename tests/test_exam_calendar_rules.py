from datetime import datetime

from mysql.connector import Error as MySQLError
import pytest

from test_exam_writes import API, TERM, final_exam, lab, exam_sandbox, ok, rejects, write_schedule


def test_final_exam_window_follows_actual_end_of_teaching(lab):
    lab.sql("UPDATE term SET normal_teaching_ends_on='2026-12-27' WHERE term_code=%s", (TERM,))
    assert lab.sql("SELECT opens_at,closes_at FROM v_final_exam_window WHERE term_code=%s", (TERM,)) == [
        (datetime(2026, 12, 28), datetime(2027, 1, 11)),
    ]

    teacher = lab.actor("T-A")
    for starts, ends in (
        ("2026-12-27T23:59:59.999", "2026-12-28T10:00:00"),
        ("2026-12-28T00:00:00", "2027-01-11T00:00:00.001"),
    ):
        rejects(write_schedule(teacher, [(1, "A101")], when=(starts, ends)),
                409, "FINAL_OUTSIDE_EXAM_WEEKS")
    assert lab.sql("SELECT COUNT(*) FROM exam") == [(0,)]

    result = ok(write_schedule(teacher, [(1, "A101")],
                               when=("2026-12-28T00:00:00", "2027-01-11T00:00:00")))
    assert result["starts_at"] == "2026-12-28T00:00:00"
    assert result["ends_at"] == "2027-01-11T00:00:00"


def test_database_guards_exam_and_term_changes(lab):
    lab.sql("UPDATE term SET normal_teaching_ends_on='2026-12-27' WHERE term_code=%s", (TERM,))
    insert = """INSERT INTO exam(term_code,course_code,exam_period,attempt_kind,starts_at,ends_at)
                VALUES (%s,'DB26','FINAL','REGULAR',%s,%s)"""
    with pytest.raises(MySQLError, match="FINAL_OUTSIDE_EXAM_WEEKS"):
        lab.sql(insert, (TERM, "2026-12-21 09:00", "2026-12-21 11:00"))
    assert lab.sql("SELECT COUNT(*) FROM exam") == [(0,)]

    exam_id = lab.sql(insert, (TERM, "2026-12-28 09:00", "2026-12-28 11:00"))
    with pytest.raises(MySQLError, match="TERM_CALENDAR_CONFLICTS_WITH_FINAL_EXAMS"):
        lab.sql("UPDATE term SET normal_teaching_ends_on='2027-01-03' WHERE term_code=%s", (TERM,))
    teacher = lab.actor("T-A")
    assert ok(write_schedule(teacher, [(1, "A101")]))["exam_id"] == exam_id
    with pytest.raises(MySQLError, match="FINAL_OUTSIDE_EXAM_WEEKS"):
        lab.sql("UPDATE exam SET starts_at='2026-12-27 09:00' WHERE exam_id=%s", (exam_id,))
    with pytest.raises(MySQLError, match="TERM_CALENDAR_CONFLICTS_WITH_FINAL_EXAMS"):
        lab.sql("UPDATE term SET normal_teaching_ends_on='2027-01-03' WHERE term_code=%s", (TERM,))
    assert lab.sql("SELECT starts_at FROM exam WHERE exam_id=%s", (exam_id,)) == [(datetime(2026, 12, 28, 9),)]


def test_final_exam_and_regular_lesson_cannot_overlap_in_either_direction(lab):
    lab.sql("UPDATE course_schedule SET week_mask=65536,week_desc='第17周' WHERE schedule_id=1")
    teacher = lab.actor("T-A")
    time = ("2026-12-21T09:00", "2026-12-21T11:00")
    for room in ("A103", "A102"):
        rejects(write_schedule(teacher, [(1, room)], when=time), 409, "EXAM_TEACHING_CONFLICT")
    assert lab.sql("SELECT COUNT(*) FROM exam") == [(0,)]

    lab.sql("UPDATE course_schedule SET week_mask=512,week_desc='第10周' WHERE schedule_id=1")
    exam_id = final_exam(lab)
    with pytest.raises(MySQLError, match="EXAM_TEACHING_CONFLICT"):
        lab.sql("UPDATE course_schedule SET week_mask=65536,week_desc='第17周' WHERE schedule_id=1")
    assert lab.sql("SELECT week_mask FROM course_schedule WHERE schedule_id=1") == [(512,)]

    admin = lab.actor("exam-admin")
    ok(admin.patch(f"{API}/admin/exams/{exam_id}/time", json={
        "starts_at": "2026-12-21T10:35:00", "ends_at": "2026-12-21T11:00:00",
    }))
    lab.sql("UPDATE course_schedule SET week_mask=65536,week_desc='第17周' WHERE schedule_id=1")
    assert lab.sql("SELECT week_mask FROM course_schedule WHERE schedule_id=1") == [(65536,)]
