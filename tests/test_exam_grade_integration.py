from datetime import datetime
import os
from pathlib import Path

import pytest

from test_exam_writes import (
    API, COURSE, TERM, apply, exam_sandbox, final_exam, lab, monitors, ok, publish,
    rejects, review, slot, write_schedule,
)


@pytest.fixture
def grade_lab(lab):
    sql_dir = os.environ.get("EXAM_TEST_GRADE_SQL_DIR")
    if not sql_dir:
        pytest.skip("Set EXAM_TEST_GRADE_SQL_DIR to the hsqwq grade SQL directory.")
    for filename in ("06-grade-schema.sql", "06-grade-routines.sql", "06-grade-views.sql"):
        lab.sql((Path(sql_dir) / filename).read_text(encoding="utf-8"))
    return lab


def set_grade_clock(lab, utc_timestamp):
    lab.sql("SET SESSION timestamp = UNIX_TIMESTAMP(%s)", (utc_timestamp,))
    assert lab.sql("SELECT UTC_TIMESTAMP(3)") == [(datetime.fromisoformat(utc_timestamp),)]


def save_regular_grade(
    lab, enrollment_id, teacher_no, *, status="SUBMITTED", flag="NORMAL",
    final_score=None, total_score=None,
):
    lab.sql(
        """CALL sp_upsert_grade(%s,'REGULAR',1,'PERCENT',NULL,NULL,%s,%s,NULL,%s,%s,%s,@grade_id)""",
        (enrollment_id, final_score, total_score, flag, status, teacher_no),
    )


def follow_up_roster(teacher, period):
    data = ok(teacher.get(
        f"{API}/teacher/exam-courses/{COURSE}/roster",
        params={"term": TERM, "exam_period": period, "attempt_kind": "FOLLOW_UP"},
    ))
    return [(row["enrollment_id"], row["participation_kind"]) for row in data["candidates"]]


def save_cutoff(admin, closes_at, *, term=TERM):
    return admin.put(f"{API}/admin/exam-follow-up-cutoffs/{term}", json={"closes_at": closes_at})


def test_regular_and_midterm_deferral_work_without_grade_tables(lab):
    assert lab.sql("""SELECT table_name FROM information_schema.tables
                      WHERE table_schema=DATABASE() AND table_name IN ('grade','grade_sheet')""") == []
    admin, teacher_a, teacher_b, student = (
        lab.actor(name) for name in ("exam-admin", "T-A", "T-B", "S1")
    )
    lab.at("2026-11-03T09:00:00")
    midterm_slot = ("2026-11-04T09:00:00", "2026-11-04T11:00:00")
    midterm = ok(write_schedule(teacher_a, [(1, "A101"), (2, "A101")],
                                period="MIDTERM", when=midterm_slot))["exam_id"]
    assert ok(write_schedule(teacher_b, [(3, "A102")], period="MIDTERM"))["exam_id"] == midterm
    ok(monitors(admin, midterm, [("T-C", "A101"), ("T-B", "A102")]))
    assert ok(publish(admin, midterm))["state"] == "PUBLISHED"
    ok(apply(student, midterm), 201)
    ok(review(admin, 1, "MIDTERM"))

    lab.at("2026-11-04T09:00:00")
    assert follow_up_roster(teacher_a, "MIDTERM") == [(1, "DEFERRED")]
    when = ("2026-11-11T09:00:00", "2026-11-11T11:00:00")
    follow_up = ok(write_schedule(teacher_a, [(1, "A101")], period="MIDTERM",
                                  kind="FOLLOW_UP", when=when))["exam_id"]
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"

    lab.at("2026-12-20T16:00:00")
    final = final_exam(lab)
    rows = ok(student.get(f"{API}/me/exams", params={"term": TERM, "exam_period": "FINAL"}))
    assert [row["exam_id"] for row in rows] == [final]

    ok(apply(student, final), 201)
    ok(review(admin, 1, "FINAL"))
    ok(save_cutoff(admin, "2027-02-25T09:30:00"))
    lab.at("2027-02-25T09:30:00")
    when = ("2027-03-02T09:00:00", "2027-03-02T11:00:00")
    final_follow_up = ok(write_schedule(teacher_a, [(1, "A101")],
                                        kind="FOLLOW_UP", when=when))["exam_id"]
    ok(monitors(admin, final_follow_up, [("T-C", "A101")]))
    rejects(publish(admin, final_follow_up), 409, "FINAL_COURSE_RESULTS_PENDING")


def test_final_follow_up_uses_only_submitted_regular_totals(grade_lab):
    lab = grade_lab
    admin, teacher_a, teacher_b, student = (
        lab.actor(name) for name in ("exam-admin", "T-A", "T-B", "S1")
    )
    lab.sql("UPDATE enrollment SET state='ENROLLED' WHERE enrollment_id=4")
    regular = final_exam(lab, four=True)
    ok(apply(student, regular), 201)
    ok(review(admin, 1, "FINAL"))
    ok(save_cutoff(admin, "2027-02-25T09:30:00"))

    set_grade_clock(lab, "2027-02-24 01:00:00")
    save_regular_grade(lab, 2, "T-A", flag="ABSENT")
    save_regular_grade(lab, 3, "T-B", total_score=72)
    assert lab.sql("""SELECT enrollment_id,grade_flag,total_score,status,is_passed
                      FROM grade ORDER BY enrollment_id""") == [
        (2, "ABSENT", None, "SUBMITTED", 0),
        (3, "NORMAL", 72, "SUBMITTED", 1),
    ]

    lab.at("2027-02-25T09:30:00")
    assert follow_up_roster(teacher_a, "FINAL") == [(1, "DEFERRED"), (2, "MAKEUP")]
    assert follow_up_roster(teacher_b, "FINAL") == []
    when = ("2027-03-02T09:00:00", "2027-03-02T11:00:00")
    follow_up = ok(write_schedule(teacher_a, [(1, "A101"), (2, "A101")],
                                  kind="FOLLOW_UP", when=when))["exam_id"]
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    rejects(publish(admin, follow_up), 409, "FINAL_COURSE_RESULTS_PENDING")

    save_regular_grade(lab, 4, "T-B", status="DRAFT", flag="ABSENT")
    assert follow_up_roster(teacher_b, "FINAL") == []
    rejects(write_schedule(teacher_b, [(4, "A102")], kind="FOLLOW_UP"),
            409, "EXAM_CANDIDATE_INELIGIBLE")
    rejects(publish(admin, follow_up), 409, "FINAL_COURSE_RESULTS_PENDING")

    set_grade_clock(lab, "2027-02-25 01:30:00.001")
    save_regular_grade(lab, 4, "T-B", final_score=75, total_score=54)
    rejects(publish(admin, follow_up), 409, "FINAL_COURSE_RESULTS_PENDING")
    lab.at("2027-02-25T09:30:00.001")
    assert follow_up_roster(teacher_b, "FINAL") == [(4, "MAKEUP")]
    rejects(write_schedule(teacher_b, [(3, "A102")], kind="FOLLOW_UP"),
            409, "EXAM_CANDIDATE_INELIGIBLE")
    assert ok(write_schedule(teacher_b, [(4, "A102")], kind="FOLLOW_UP"))["exam_id"] == follow_up
    ok(monitors(admin, follow_up, [("T-C", "A101"), ("T-B", "A102")]))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"
    assert lab.sql("SELECT enrollment_id FROM exam_candidate WHERE exam_id=%s ORDER BY enrollment_id",
                   (follow_up,)) == [(1,), (2,), (4,)]


def test_final_follow_up_release_checks_and_locks_origin_term_cutoff(grade_lab):
    lab = grade_lab
    admin, teacher = (lab.actor(name) for name in ("exam-admin", "T-A"))
    final_exam(lab)
    set_grade_clock(lab, "2027-02-24 01:00:00")
    save_regular_grade(lab, 1, "T-A", total_score=58)
    save_regular_grade(lab, 2, "T-A", total_score=80)
    save_regular_grade(lab, 3, "T-B", total_score=85)

    lab.at("2027-03-01T09:00:00")
    closes_at = "2027-03-02T09:30:00"
    ends_at = "2027-03-02T11:00:00"
    follow_up = ok(write_schedule(teacher, [(1, "A101")], kind="FOLLOW_UP",
                                  when=("2027-03-02T09:00:00", ends_at)))["exam_id"]
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    ok(save_cutoff(admin, "2027-03-02T10:00:00", term="2026-2027-2"))
    rejects(publish(admin, follow_up), 409, "EXAM_FOLLOW_UP_CUTOFF_NOT_CONFIGURED")
    ok(save_cutoff(admin, closes_at))

    lab.at("2027-03-02T09:29:59.999")
    rejects(publish(admin, follow_up), 409, "ORIGINAL_CORRECTION_WINDOW_OPEN")
    lab.at(closes_at)
    rejects(publish(admin, follow_up), 409, "FOLLOW_UP_BEFORE_CORRECTION_WINDOW_END")
    ok(admin.patch(f"{API}/admin/exams/{follow_up}/time",
                   json=slot(closes_at, ends_at)))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"

    later = "2027-03-02T12:00:00"
    rejects(save_cutoff(admin, later), 409, "EXAM_FOLLOW_UP_CUTOFF_LOCKED")
    assert ok(admin.post(f"{API}/admin/exams/{follow_up}/unpublish"))["state"] == "DRAFT"
    rejects(save_cutoff(admin, later), 409, "EXAM_FOLLOW_UP_CUTOFF_LOCKED")
