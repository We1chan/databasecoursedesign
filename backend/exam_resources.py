from datetime import datetime, time, timedelta

from fastapi import HTTPException
from pymysql import ProgrammingError
from pymysql.constants import ER


def validate_time(context, term):
    if context["ends_at"] <= context["starts_at"]:
        raise HTTPException(422, "EXAM_TIME_ORDER")
    if context["exam_period"] == "FINAL" and context["attempt_kind"] == "REGULAR":
        start = term["starts_on"]
        monday = datetime.combine(start - timedelta(days=start.weekday()), time())
        if context["starts_at"] < monday + timedelta(weeks=16) or context["ends_at"] > monday + timedelta(weeks=18):
            raise HTTPException(409, "FINAL_OUTSIDE_EXAM_WEEKS")


def _teaching_slots(filter_sql):
    return f"""WITH teaching AS (
                   SELECT slot.*,
                          TIMESTAMP(DATE_ADD(DATE_SUB(t.starts_on,INTERVAL WEEKDAY(t.starts_on) DAY),
                          INTERVAL ((slot.week_no-1)*7+slot.day_of_week-1) DAY),slot.starts_at) AS lesson_start,
                          TIMESTAMP(DATE_ADD(DATE_SUB(t.starts_on,INTERVAL WEEKDAY(t.starts_on) DAY),
                          INTERVAL ((slot.week_no-1)*7+slot.day_of_week-1) DAY),slot.ends_at) AS lesson_end
                   FROM v_schedule_slot slot JOIN term t USING (term_code)
                   JOIN section sec ON sec.section_id=slot.section_id
                   WHERE slot.week_no<=16 AND sec.state<>'CANCELLED' {filter_sql}
               )"""


def _resource_overlap(exam_ref):
    return f"""(
        EXISTS (SELECT 1 FROM exam_candidate k WHERE k.exam_id={exam_ref} AND k.room_code=t.room_code)
        OR EXISTS (
            SELECT 1 FROM exam_candidate k JOIN enrollment e USING (enrollment_id)
            JOIN enrollment lesson USING (student_no)
            WHERE k.exam_id={exam_ref} AND lesson.section_id=t.section_id
              AND lesson.state='ENROLLED' AND NOT lesson.is_exempt
        )
        OR EXISTS (
            SELECT 1 FROM invigilation i JOIN schedule_teacher teacher USING (teacher_no)
            WHERE i.exam_id={exam_ref} AND teacher.schedule_id=t.schedule_id
        )
    )"""


def teaching_conflict(db, exam_id, starts, ends):
    db.execute(f"""{_teaching_slots("")}
                   SELECT 1 FROM teaching t WHERE t.lesson_start<%s AND t.lesson_end>%s
                   AND {_resource_overlap("%s")} LIMIT 1""", (ends, starts, exam_id, exam_id, exam_id))
    return db.fetchone() is not None


def _guard_academic_write(db, filter_sql, resource_sql, params):
    try:
        db.execute(f"""{_teaching_slots(filter_sql)}
                       SELECT 1 FROM teaching t JOIN exam x
                           ON t.lesson_start<x.ends_at AND t.lesson_end>x.starts_at
                       WHERE x.exam_period='MIDTERM' AND x.state<>'CANCELLED'
                         AND {resource_sql} LIMIT 1""", params)
    except ProgrammingError as error:
        if error.args[0] != ER.NO_SUCH_TABLE or ".exam_candidate" not in error.args[1]:
            raise
        return  # The original teaching-only schema has no new exam assignments.
    if db.fetchone():
        raise HTTPException(409, "EXAM_TEACHING_CONFLICT")


def guard_meeting_change(db, schedule_id):
    _guard_academic_write(db, "AND slot.schedule_id=%s", _resource_overlap("x.exam_id"), (schedule_id,))


def guard_new_enrollment(db, section_id, student_no):
    _guard_academic_write(db, "AND slot.section_id=%s", """EXISTS (
        SELECT 1 FROM exam_candidate k JOIN enrollment e USING (enrollment_id)
        WHERE k.exam_id=x.exam_id AND e.student_no=%s
    ) AND NOT EXISTS (
        SELECT 1 FROM enrollment e WHERE e.section_id=t.section_id AND e.student_no=%s AND e.is_exempt
    )""", (section_id, student_no, student_no))


def validate_resources(db, context, *, published=False):
    eid, starts, ends = context["exam_id"], context["starts_at"], context["ends_at"]
    db.execute("""SELECT r.is_active,r.exam_capacity,COUNT(*) AS occupants
                  FROM exam_candidate k JOIN classroom r USING (room_code)
                  WHERE k.exam_id=%s GROUP BY r.room_code,r.is_active,r.exam_capacity""", (eid,))
    for room in db.fetchall():
        if not room["is_active"] or not room["exam_capacity"]:
            raise HTTPException(409, "EXAM_ROOM_UNAVAILABLE")
        if room["occupants"] > room["exam_capacity"]:
            raise HTTPException(409, "EXAM_ROOM_FULL")

    db.execute("""SELECT 1 FROM invigilation i JOIN teacher t USING (teacher_no)
                  WHERE i.exam_id=%s AND (NOT t.is_active OR NOT EXISTS (
                      SELECT 1 FROM exam_candidate k WHERE k.exam_id=i.exam_id AND k.room_code=i.room_code))
                  LIMIT 1""", (eid,))
    if db.fetchone():
        raise HTTPException(409, "EXAM_INVIGILATION_INVALID")

    comparisons = (
        ("EXAM_ROOM_TIME_CONFLICT",
         """exam_candidate own JOIN exam_candidate other ON other.room_code=own.room_code"""),
        ("EXAM_STUDENT_TIME_CONFLICT",
         """exam_candidate own JOIN enrollment e ON e.enrollment_id=own.enrollment_id
            JOIN enrollment e2 ON e2.student_no=e.student_no
            JOIN exam_candidate other ON other.enrollment_id=e2.enrollment_id"""),
        ("EXAM_INVIGILATOR_TIME_CONFLICT",
         """invigilation own JOIN invigilation other ON other.teacher_no=own.teacher_no"""),
    )
    for code, source in comparisons:
        db.execute(f"""SELECT 1 FROM {source} JOIN exam x ON x.exam_id=other.exam_id
                       WHERE own.exam_id=%s AND x.exam_id<>%s AND x.state<>'CANCELLED'
                         AND x.starts_at<%s AND x.ends_at>%s LIMIT 1""", (eid, eid, ends, starts))
        if db.fetchone():
            raise HTTPException(409, code)

    if context["exam_period"] == "MIDTERM" and teaching_conflict(db, eid, starts, ends):
        raise HTTPException(409, "EXAM_TEACHING_CONFLICT")

    if published:
        db.execute("""SELECT 1 FROM exam_candidate k
                      WHERE k.exam_id=%s AND NOT EXISTS (
                          SELECT 1 FROM invigilation i WHERE i.exam_id=k.exam_id AND i.room_code=k.room_code)
                      LIMIT 1""", (eid,))
        if db.fetchone():
            raise HTTPException(409, "EXAM_ROOM_WITHOUT_INVIGILATOR")


def discard_unused_invigilators(db, exam_id):
    db.execute("""DELETE i FROM invigilation i LEFT JOIN exam_candidate k
                  ON k.exam_id=i.exam_id AND k.room_code=i.room_code
                  WHERE i.exam_id=%s AND k.exam_id IS NULL""", (exam_id,))
