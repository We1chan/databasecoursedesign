from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import exam_common as exam, exam_roster as roster, exam_resources as resources
from .auth import Account


router = APIRouter(tags=["排考与监考"])
CourseCode = Annotated[str, Path(min_length=1, max_length=20)]
Term = Annotated[str, Query(min_length=1, max_length=11)]
TermPath = Annotated[str, Path(min_length=1, max_length=11)]


class TimeSlot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starts_at: datetime
    ends_at: datetime

    @field_validator("starts_at", "ends_at")
    @classmethod
    def campus_time(cls, value):
        return exam.local_time(value)

    @model_validator(mode="after")
    def chronological(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("考试结束时间须晚于开始时间")
        return self


class FollowUpCutoff(BaseModel):
    model_config = ConfigDict(extra="forbid")
    closes_at: datetime

    @field_validator("closes_at")
    @classmethod
    def campus_time(cls, value):
        return exam.local_time(value)


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: int = Field(gt=0, le=2**64 - 1)
    room_code: str = Field(min_length=1, max_length=24)


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term: str = Field(min_length=1, max_length=11)
    exam_period: exam.ExamPeriod
    attempt_kind: exam.AttemptKind
    time: TimeSlot | None = None
    assignments: list[Assignment] = Field(min_length=1)

    @field_validator("assignments")
    @classmethod
    def distinct_enrollments(cls, rows):
        if len({row.enrollment_id for row in rows}) != len(rows):
            raise ValueError("同一次提交中选课记录不得重复")
        return rows


class Invigilator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    teacher_no: str = Field(min_length=1, max_length=20)
    room_code: str = Field(min_length=1, max_length=24)


class InvigilationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignments: list[Invigilator]

    @field_validator("assignments")
    @classmethod
    def distinct_teachers(cls, rows):
        if len({row.teacher_no for row in rows}) != len(rows):
            raise ValueError("同一场考试每位监考老师只负责一间教室")
        return rows


def _teacher_scope(db, account, term, course):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    db.execute(f"""SELECT s.section_id FROM teaching_section s
                   JOIN course c USING (course_code) JOIN section_teacher st USING (section_id)
                   WHERE s.term_code=%s AND s.course_code=%s AND st.teacher_no=%s AND st.role='LEAD'
                     AND {exam.EXAM_COURSE}""", (term, course, teacher))
    sections = {row["section_id"] for row in db.fetchall()}
    if not sections:
        raise HTTPException(403, "EXAM_TEACHING_SCOPE_REQUIRED")
    return sections


def _mutable(db, context):
    if context["state"] == "CANCELLED":
        raise HTTPException(409, "EXAM_CANCELLED")
    exam.prevent_regular_changes_after_follow_up(db, context)


def _check_follow_up_correction_deadline(db, context):
    if context["exam_period"] != "FINAL" or context["attempt_kind"] != "FOLLOW_UP":
        return
    # Publication already holds calendar and follow-up locks before the regular exam lock.
    roster.regular_exam(db, context["term_code"], context["course_code"], context["exam_period"], lock=True)
    db.execute("SELECT final_grade_correction_closes_at FROM term WHERE term_code=%s", (context["term_code"],))
    closes_at = db.fetchone()["final_grade_correction_closes_at"]
    if closes_at is None:
        raise HTTPException(409, "EXAM_FOLLOW_UP_CUTOFF_NOT_CONFIGURED")
    if exam.now() < closes_at:
        raise HTTPException(409, "ORIGINAL_CORRECTION_WINDOW_OPEN")
    if context["starts_at"] < closes_at:
        raise HTTPException(409, "FOLLOW_UP_BEFORE_CORRECTION_WINDOW_END")


def _invigilators(db, exam_id):
    db.execute("""SELECT i.teacher_no,t.teacher_name,i.room_code FROM invigilation i JOIN teacher t USING (teacher_no)
                  WHERE i.exam_id=%s ORDER BY i.room_code,i.teacher_no""", (exam_id,))
    return db.fetchall()


@router.get("/teacher/exam-courses")
def teaching_courses(account: Account, db: exam.ExamDB, term: Term):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    db.execute(f"""SELECT DISTINCT s.course_code,c.course_name,s.term_code FROM teaching_section s
                   JOIN course c USING (course_code) JOIN section_teacher st USING (section_id)
                   WHERE s.term_code=%s AND st.teacher_no=%s AND st.role='LEAD'
                     AND {exam.EXAM_COURSE} ORDER BY s.course_code""", (term, teacher))
    return {"data": db.fetchall()}


@router.get("/teacher/exam-courses/{course_code}/roster")
def course_roster(course_code: CourseCode, account: Account, db: exam.ExamDB, term: Term,
                  exam_period: exam.ExamPeriod, attempt_kind: exam.AttemptKind = "REGULAR"):
    sections = _teacher_scope(db, account, term, course_code)
    exam.course_scope(db, term, course_code)
    context = exam.active_exam(db, term, course_code, exam_period, attempt_kind)
    candidates = roster.eligible(db, term, course_code, exam_period, attempt_kind,
                                 context["starts_at"] if context else None)
    rooms = {row["enrollment_id"]: row["room_code"] for row in roster.assigned(db, context["exam_id"])} if context else {}
    return {"data": {"exam": context, "candidates": [
        row | {"room_code": rooms.get(row["enrollment_id"])}
        for row in candidates if row["section_id"] in sections
    ]}}


@router.get("/exam-rooms")
def exam_rooms(account: Account, db: exam.ExamDB):
    if not exam.has_role(db, account, "ADMIN"):
        exam.role_identity(db, account, "TEACHER", "teacher_no")
    db.execute("""SELECT r.room_code,r.room_name,r.campus_code,c.campus_name,r.building,r.exam_capacity
                  FROM classroom r JOIN campus c USING (campus_code)
                  WHERE r.is_active AND r.exam_capacity>0 ORDER BY r.building,r.room_code""")
    return {"data": db.fetchall()}


@router.put("/admin/exam-follow-up-cutoffs/{term}")
def save_follow_up_cutoff(term: TermPath, body: FollowUpCutoff, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    db.execute("SELECT term_code,final_grade_correction_closes_at FROM term WHERE term_code=%s", (term,))
    row = db.fetchone()
    if row is None:
        raise HTTPException(404, "TERM_NOT_FOUND")
    previous_cutoff = row["final_grade_correction_closes_at"]
    if body.closes_at > (previous_cutoff or exam.now()):
        db.execute("""SELECT 1 FROM exam x JOIN exam_candidate k USING (exam_id)
                      JOIN enrollment e USING (enrollment_id) JOIN teaching_section s USING (section_id)
                      WHERE s.term_code=%s AND x.exam_period='FINAL' AND x.attempt_kind='FOLLOW_UP'
                        AND (x.state='PUBLISHED' OR EXISTS (
                            SELECT 1 FROM operation_log l WHERE l.action_code='EXAM_PUBLISH'
                              AND l.target_kind='exam' AND l.target_ref=CAST(x.exam_id AS CHAR)
                        )) LIMIT 1""", (term,))
        if db.fetchone():
            raise HTTPException(409, "EXAM_FOLLOW_UP_CUTOFF_LOCKED")
    db.execute("UPDATE term SET final_grade_correction_closes_at=%s WHERE term_code=%s", (body.closes_at, term))
    exam.audit(db, admin, "EXAM_FOLLOW_UP_CUTOFF_SAVE", "term", row["term_code"])
    return {"data": {"term_code": row["term_code"], "closes_at": body.closes_at}}


@router.put("/teacher/exam-courses/{course_code}/schedule")
def save_schedule(course_code: CourseCode, body: ScheduleInput, account: Account, db: exam.ExamDB):
    exam.lock_calendar(db)
    sections = _teacher_scope(db, account, body.term, course_code)
    term_info = exam.course_scope(db, body.term, course_code)
    context = exam.active_exam(db, body.term, course_code, body.exam_period, body.attempt_kind)
    if context is None:
        if body.time is None:
            raise HTTPException(422, "FIRST_EXAM_REQUIRES_TIME")
        context = {"term_code": body.term, "course_code": course_code, "exam_period": body.exam_period,
                   "attempt_kind": body.attempt_kind, "state": "DRAFT", **body.time.model_dump()}
    else:
        context = exam.get_exam(db, context["exam_id"], lock=True)
        _mutable(db, context)
        if body.time and any(context[key] != value for key, value in body.time.model_dump().items()):
            raise HTTPException(409, "EXAM_TIME_ALREADY_SET")

    resources.validate_time(context, term_info)
    start = context["starts_at"]
    eligible = roster.eligible(db, body.term, course_code, body.exam_period, body.attempt_kind, start)
    scope = {row["enrollment_id"]: row["section_id"] for row in eligible}
    ids = {row.enrollment_id for row in body.assignments}
    if not ids <= scope.keys():
        raise HTTPException(409, "EXAM_CANDIDATE_INELIGIBLE")
    if any(scope[eid] not in sections for eid in ids):
        raise HTTPException(403, "EXAM_CANDIDATE_NOT_OWN_STUDENT")

    created = "exam_id" not in context
    if created:
        db.execute("""INSERT INTO exam(exam_period,attempt_kind,starts_at,ends_at)
                      VALUES (%s,%s,%s,%s)""", (body.exam_period, body.attempt_kind, start, context["ends_at"]))
        context["exam_id"] = db.lastrowid
    eid = context["exam_id"]
    db.executemany("""INSERT INTO exam_candidate(exam_id,enrollment_id,room_code) VALUES (%s,%s,%s) AS incoming
                      ON DUPLICATE KEY UPDATE room_code=incoming.room_code""",
                   [(eid, row.enrollment_id, row.room_code) for row in body.assignments])

    resources.discard_unused_invigilators(db, eid)
    published = context["state"] == "PUBLISHED"
    roster.validate_members(db, context, complete=published)
    resources.validate_resources(db, context, published=published)
    exam.audit(db, account, "EXAM_CREATE" if created else "EXAM_ASSIGN", "exam", eid)
    return {"data": context | {"created": created, "written_candidates": len(body.assignments)}}


@router.delete("/teacher/exams/{exam_id}/candidates/{enrollment_id}")
def remove_candidate(exam_id: exam.ExamId, enrollment_id: exam.EnrollmentId, account: Account, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    sections = _teacher_scope(db, account, context["term_code"], context["course_code"])
    _mutable(db, context)
    if context["state"] != "DRAFT":
        raise HTTPException(409, "EXAM_DRAFT_REQUIRED")
    actual = roster.assigned(db, exam_id)
    candidate = next((row for row in actual if row["enrollment_id"] == enrollment_id), None)
    if candidate is None:
        raise HTTPException(404, "EXAM_CANDIDATE_NOT_FOUND")
    if candidate["section_id"] not in sections:
        raise HTTPException(403, "EXAM_CANDIDATE_NOT_OWN_STUDENT")
    if len(actual) == 1:
        raise HTTPException(409, "EXAM_ROSTER_EMPTY")
    db.execute("DELETE FROM exam_candidate WHERE exam_id=%s AND enrollment_id=%s", (exam_id, enrollment_id))
    resources.discard_unused_invigilators(db, exam_id)
    exam.audit(db, account, "EXAM_REMOVE_CANDIDATE", "exam", exam_id)
    return {"data": {"exam_id": exam_id, "enrollment_id": enrollment_id, "removed": True}}


@router.get("/admin/exams")
def all_exams(admin: exam.Admin, db: exam.ExamDB, term: Term,
              state: Literal["DRAFT", "PUBLISHED", "CANCELLED"] | None = None):
    db.execute("""SELECT DISTINCT x.*,s.term_code,s.course_code,c.course_name
                  FROM exam x JOIN exam_candidate k USING (exam_id) JOIN enrollment e USING (enrollment_id)
                  JOIN teaching_section s USING (section_id) JOIN course c USING (course_code)
                  WHERE s.term_code=%s AND (%s IS NULL OR x.state=%s) ORDER BY x.starts_at,x.exam_id""",
               (term, state, state))
    return {"data": db.fetchall()}


@router.get("/admin/exams/{exam_id}")
def exam_details(exam_id: exam.ExamId, admin: exam.Admin, db: exam.ExamDB):
    context = exam.get_exam(db, exam_id)
    return {"data": context | {"candidates": roster.assigned(db, exam_id), "invigilators": _invigilators(db, exam_id)}}


@router.put("/admin/exams/{exam_id}/invigilators")
def replace_invigilators(exam_id: exam.ExamId, body: InvigilationInput, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    _mutable(db, context)
    db.execute("DELETE FROM invigilation WHERE exam_id=%s", (exam_id,))
    if body.assignments:
        db.executemany("INSERT INTO invigilation(exam_id,teacher_no,room_code) VALUES (%s,%s,%s)",
                       [(exam_id, row.teacher_no, row.room_code) for row in body.assignments])
    resources.validate_resources(db, context, published=context["state"] == "PUBLISHED")
    exam.audit(db, admin, "EXAM_SAVE_INVIGILATION", "exam", exam_id)
    return {"data": {"exam_id": exam_id, "invigilators": _invigilators(db, exam_id)}}


@router.patch("/admin/exams/{exam_id}/time")
def reschedule(exam_id: exam.ExamId, body: TimeSlot, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    _mutable(db, context)
    context.update(body.model_dump())
    resources.validate_time(context, exam.course_scope(db, context["term_code"], context["course_code"]))
    published = context["state"] == "PUBLISHED"
    if published:
        _check_follow_up_correction_deadline(db, context)
    roster.validate_members(db, context, complete=published)
    resources.validate_resources(db, context, published=published)
    db.execute("UPDATE exam SET starts_at=%s,ends_at=%s WHERE exam_id=%s", (body.starts_at, body.ends_at, exam_id))
    exam.audit(db, admin, "EXAM_RESCHEDULE", "exam", exam_id)
    return {"data": context}


@router.post("/admin/exams/{exam_id}/publish")
def publish(exam_id: exam.ExamId, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    if context["state"] == "PUBLISHED":
        return {"data": context}
    _mutable(db, context)
    _check_follow_up_correction_deadline(db, context)
    resources.validate_time(context, exam.course_scope(db, context["term_code"], context["course_code"]))
    roster.validate_members(db, context, complete=True)
    resources.validate_resources(db, context, published=True)
    db.execute("UPDATE exam SET state='PUBLISHED' WHERE exam_id=%s", (exam_id,))
    exam.audit(db, admin, "EXAM_PUBLISH", "exam", exam_id)
    return {"data": context | {"state": "PUBLISHED"}}


@router.post("/admin/exams/{exam_id}/unpublish")
def unpublish(exam_id: exam.ExamId, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    _mutable(db, context)
    if context["state"] == "PUBLISHED":
        db.execute("UPDATE exam SET state='DRAFT' WHERE exam_id=%s", (exam_id,))
        exam.audit(db, admin, "EXAM_UNPUBLISH", "exam", exam_id)
    return {"data": context | {"state": "DRAFT"}}


@router.post("/admin/exams/{exam_id}/cancel")
def cancel(exam_id: exam.ExamId, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    context = exam.get_exam(db, exam_id, lock=True)
    if context["state"] == "CANCELLED":
        return {"data": context}
    _mutable(db, context)
    db.execute("UPDATE exam SET state='CANCELLED' WHERE exam_id=%s", (exam_id,))
    exam.audit(db, admin, "EXAM_CANCEL", "exam", exam_id)
    return {"data": context | {"state": "CANCELLED"}}
