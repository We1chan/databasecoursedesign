from datetime import datetime, time, timedelta

from fastapi import HTTPException


def validate_time(context, term):
    if context["ends_at"] <= context["starts_at"]:
        raise HTTPException(422, "EXAM_TIME_ORDER")
    if context["exam_period"] == "FINAL" and context["attempt_kind"] == "REGULAR":
        first_week = datetime.combine(term["starts_on"], time())
        if (context["starts_at"] < first_week + timedelta(weeks=16)
                or context["ends_at"] > first_week + timedelta(weeks=18)):
            raise HTTPException(409, "FINAL_OUTSIDE_EXAM_WEEKS")


def teaching_conflict(db, exam_id, starts, ends):
    db.execute("""SELECT 1
                  FROM course_schedule lesson
                  JOIN teaching_section s USING (section_id)
                  JOIN term t ON t.term_code=lesson.term_code
                  JOIN period_time p1 ON p1.period_no=lesson.start_period
                  JOIN period_time p2 ON p2.period_no=lesson.end_period
                  WHERE lesson.status='ACTIVE' AND s.status<>'CANCELLED'
                    AND (EXISTS (
                        SELECT 1 FROM exam_candidate k
                        WHERE k.exam_id=%s AND k.room_code=lesson.room_code
                    ) OR EXISTS (
                        SELECT 1 FROM exam_candidate k JOIN enrollment candidate USING (enrollment_id)
                        JOIN enrollment attendee USING (student_no)
                        WHERE k.exam_id=%s AND attendee.section_id=lesson.section_id
                          AND attendee.state='ENROLLED' AND NOT attendee.is_exempt
                    ) OR EXISTS (
                        SELECT 1 FROM invigilation i
                        WHERE i.exam_id=%s AND i.teacher_no=lesson.teacher_no
                    ))
                    AND fn_exam_teaching_overlap(%s,%s,t.start_date,t.week_count,
                        lesson.day_of_week,lesson.week_mask,p1.start_time,p2.end_time)
                  LIMIT 1""", (exam_id, exam_id, exam_id, starts, ends))
    return db.fetchone() is not None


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
