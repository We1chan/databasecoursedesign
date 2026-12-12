from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import exam_common as exam
from .auth import Account


router = APIRouter(tags=["缓考"])
DeferralState = Literal["PENDING", "APPROVED", "REJECTED"]


class DeferralInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)
    evidence_ref: str = Field(min_length=1, max_length=250)

    @field_validator("reason", "evidence_ref")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("必须包含非空白内容")
        return value


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["APPROVED", "REJECTED"]
    opinion: str | None = Field(default=None, max_length=500)


def _regular_exam_starts(db, enrollment_id, period):
    db.execute("""SELECT x.starts_at FROM exam_candidate k JOIN exam x USING (exam_id)
                  WHERE k.enrollment_id=%s AND x.exam_period=%s AND x.attempt_kind='REGULAR'
                    AND x.state='PUBLISHED' ORDER BY x.exam_id LIMIT 2""", (enrollment_id, period))
    rows = db.fetchall()
    if len(rows) != 1:
        raise HTTPException(409, "ORIGINAL_EXAM_NOT_PUBLISHED")
    return rows[0]["starts_at"]


def _deferral_list(db, term, state, student_no=None):
    parts = ["(%s IS NULL OR s.term_code=%s)", "(%s IS NULL OR d.state=%s)"]
    params = [term, term, state, state]
    if student_no is not None:
        parts.append("e.student_no=%s")
        params.append(student_no)
    db.execute(f"""SELECT d.*,e.student_no,s.term_code AS origin_term,s.course_code,c.course_name
                   FROM deferral_req d JOIN enrollment e USING (enrollment_id)
                   JOIN teaching_section s USING (section_id) JOIN course c USING (course_code)
                   WHERE {' AND '.join(parts)}
                   ORDER BY d.requested_at DESC,d.enrollment_id,d.exam_period""", params)
    return {"data": db.fetchall()}


@router.post("/me/exams/{exam_id}/deferrals", status_code=201)
def apply_for_deferral(exam_id: exam.ExamId, body: DeferralInput, account: Account, db: exam.ExamDB):
    student = exam.role_identity(db, account, "STUDENT", "student_no")
    exam.lock_calendar(db)
    db.execute(f"""SELECT e.enrollment_id,x.exam_period,x.starts_at
                   FROM exam x JOIN exam_candidate k USING (exam_id) JOIN enrollment e USING (enrollment_id)
                   JOIN teaching_section s USING (section_id) JOIN course c ON c.course_code=x.course_code
                   WHERE x.exam_id=%s AND e.student_no=%s AND x.attempt_kind='REGULAR'
                     AND x.state='PUBLISHED' AND {exam.EFFECTIVE} LIMIT 2""", (exam_id, student))
    assignments = db.fetchall()
    if len(assignments) != 1:
        raise HTTPException(404, "DEFERRAL_EXAM_NOT_FOUND")
    assignment = assignments[0]
    enrollment_id, period = assignment["enrollment_id"], assignment["exam_period"]
    requested_at = exam.now()
    if requested_at >= assignment["starts_at"]:
        raise HTTPException(409, "DEFERRAL_DEADLINE_PASSED")
    db.execute("SELECT 1 FROM deferral_req WHERE enrollment_id=%s AND exam_period=%s", (enrollment_id, period))
    if db.fetchone():
        raise HTTPException(409, "DEFERRAL_ALREADY_EXISTS")
    db.execute("""INSERT INTO deferral_req(enrollment_id,exam_period,reason,evidence_ref,requested_at)
                  VALUES (%s,%s,%s,%s,%s)""", (enrollment_id, period, body.reason, body.evidence_ref, requested_at))
    exam.audit(db, account, "EXAM_DEFERRAL_REQUEST", "deferral_req", f"{enrollment_id}:{period}")
    return {"data": {"enrollment_id": enrollment_id, "exam_period": period, "state": "PENDING",
                     "requested_at": requested_at}}


@router.get("/me/exam-deferrals")
def my_deferrals(account: Account, db: exam.ExamDB, term: exam.TermFilter = None):
    student = exam.role_identity(db, account, "STUDENT", "student_no")
    return _deferral_list(db, term, None, student_no=student)


@router.get("/admin/exam-deferrals")
def admin_deferrals(admin: exam.Admin, db: exam.ExamDB, term: exam.TermFilter = None, state: DeferralState | None = None):
    return _deferral_list(db, term, state)


@router.patch("/admin/exam-deferrals/{enrollment_id}/{exam_period}")
def review_deferral(enrollment_id: exam.EnrollmentId, exam_period: exam.ExamPeriod,
                    body: Decision, admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    db.execute(f"""SELECT d.state,d.requested_at FROM deferral_req d JOIN enrollment e USING (enrollment_id)
                   JOIN teaching_section s USING (section_id) JOIN course c USING (course_code)
                   WHERE d.enrollment_id=%s AND d.exam_period=%s AND {exam.EFFECTIVE} FOR UPDATE OF d""",
               (enrollment_id, exam_period))
    request = db.fetchone()
    if request is None:
        raise HTTPException(404, "DEFERRAL_NOT_FOUND")
    if request["state"] != "PENDING":
        raise HTTPException(409, "DEFERRAL_ALREADY_REVIEWED")
    starts = _regular_exam_starts(db, enrollment_id, exam_period)
    reviewed_at = exam.now()
    if reviewed_at >= starts:
        raise HTTPException(409, "DEFERRAL_DEADLINE_PASSED")
    if reviewed_at < request["requested_at"]:
        raise HTTPException(409, "INVALID_REVIEW_TIME")
    db.execute("""UPDATE deferral_req SET state=%s,reviewed_by=%s,reviewed_at=%s,review_opinion=%s
                  WHERE enrollment_id=%s AND exam_period=%s AND state='PENDING'""",
               (body.state, admin["account_id"], reviewed_at, body.opinion, enrollment_id, exam_period))
    if db.rowcount != 1:
        raise HTTPException(409, "DEFERRAL_ALREADY_REVIEWED")
    exam.audit(db, admin, "EXAM_DEFERRAL_REVIEW", "deferral_req", f"{enrollment_id}:{exam_period}")
    return {"data": {"enrollment_id": enrollment_id, "exam_period": exam_period,
                     "state": body.state, "reviewed_at": reviewed_at}}
