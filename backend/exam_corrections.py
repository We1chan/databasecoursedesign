import json
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import exam_common as exam, exam_grades as grades
from .auth import Account
from .exam_grading_config import correction_window


router = APIRouter(tags=["考试成绩更正"])
RequestId = Annotated[int, Path(gt=0, le=2**64 - 1)]
RequestState = Literal["PENDING", "APPROVED", "REJECTED"]
SCORE_FIELDS = ("total_score", "level_code", "grade_flag", "rule_id", "gpa_snapshot")


class CorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: grades.Score
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("更正原因须包含非空白内容")
        return value


class CorrectionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["APPROVED", "REJECTED"]
    opinion: str | None = Field(default=None, max_length=500)


def _snapshot(values, version):
    return json.dumps({field: values[field] for field in SCORE_FIELDS} | {"version_no": version},
                      default=str, ensure_ascii=False)


def _correction_time(db, context):
    if context["attempt_kind"] != "REGULAR":
        return exam.now()
    window = correction_window(db, context)
    now = exam.now()
    if not window["opens_at"] <= now < window["closes_at"]:
        raise HTTPException(409, "EXAM_GRADE_CORRECTION_WINDOW_CLOSED")
    return now


def _list(db, where, args):
    db.execute(f"""SELECT r.request_id,r.applicant_id,r.requested_at,r.reason,r.state,k.grade_id,k.expected_version,
                          k.old_snapshot,k.proposed_snapshot,g.enrollment_id,sh.exam_id,s.term_code AS origin_term,
                          s.course_code,g.version_no AS current_version
                   FROM request r JOIN correction_req k USING (request_id) JOIN grade g USING (grade_id)
                   JOIN grade_sheet sh USING (sheet_id) JOIN enrollment e USING (enrollment_id)
                   JOIN teaching_section s ON s.section_id=e.section_id
                   JOIN exam_candidate a ON a.exam_id=sh.exam_id AND a.enrollment_id=g.enrollment_id
                   WHERE r.request_type='GRADE_CORRECTION' AND sh.exam_id IS NOT NULL AND {where}
                   ORDER BY r.requested_at,r.request_id""", args)
    rows = db.fetchall()
    for row in rows:
        row["old_snapshot"] = json.loads(row["old_snapshot"])
        row["proposed_snapshot"] = json.loads(row["proposed_snapshot"])
    return {"data": rows}


@router.post("/teacher/exams/{exam_id}/grades/{enrollment_id}/corrections", status_code=201)
def request_correction(exam_id: exam.ExamId, enrollment_id: exam.EnrollmentId, body: CorrectionInput,
                       account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = grades.published_exam(db, exam_id, lock=True)
    grades.candidate(db, exam_id, enrollment_id, teacher)
    sheet = grades.get_sheet(db, exam_id, lock=True)
    grade = grades.get_grade(db, sheet["sheet_id"], enrollment_id)
    if grade is None:
        raise HTTPException(404, "EXAM_GRADE_NOT_FOUND")

    now = _correction_time(db, context)
    updated = grades.grade_values(db, context, sheet, enrollment_id, body.score)
    if all(grade[key] == value for key, value in updated.items()):
        raise HTTPException(422, "GRADE_CORRECTION_NO_CHANGE")
    db.execute("""SELECT 1 FROM correction_req k JOIN request r USING (request_id)
                  WHERE k.grade_id=%s AND r.state IN ('PENDING','IN_REVIEW') LIMIT 1""", (grade["grade_id"],))
    if db.fetchone():
        raise HTTPException(409, "GRADE_CORRECTION_PENDING")

    db.execute("""INSERT INTO request(applicant_id,request_type,reason,requested_at)
                  VALUES (%s,'GRADE_CORRECTION',%s,%s)""", (account["account_id"], body.reason, now))
    rid = db.lastrowid
    version = grade["version_no"]
    db.execute("""INSERT INTO correction_req(request_id,grade_id,expected_version,old_snapshot,proposed_snapshot)
                  VALUES (%s,%s,%s,%s,%s)""",
               (rid, grade["grade_id"], version, _snapshot(grade, version), _snapshot(updated, version + 1)))
    return {"data": {"request_id": rid, "grade_id": grade["grade_id"], "state": "PENDING",
                     "expected_version": version}}


@router.get("/teacher/exams/{exam_id}/grade-corrections")
def own_corrections(exam_id: exam.ExamId, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    grades.published_exam(db, exam_id)
    grades.ensure_teacher_has_candidates(db, exam_id, teacher)
    return _list(db, f"sh.exam_id=%s AND {grades.SCORE_AUTHORITY}", (exam_id, teacher))


@router.get("/admin/exam-grade-corrections")
def corrections(admin: exam.Admin, db: exam.ExamDB, state: RequestState | None = None):
    return _list(db, "(%s IS NULL OR r.state=%s)", (state, state))


@router.patch("/admin/exam-grade-corrections/{request_id}")
def review_correction(request_id: RequestId, body: CorrectionDecision, admin: exam.Admin, db: exam.ExamDB):
    db.execute("""SELECT sh.exam_id,g.enrollment_id FROM request r JOIN correction_req k USING (request_id)
                  JOIN grade g USING (grade_id) JOIN grade_sheet sh USING (sheet_id)
                  WHERE r.request_id=%s AND r.request_type='GRADE_CORRECTION' AND sh.exam_id IS NOT NULL""",
               (request_id,))
    target = db.fetchone()
    if not target:
        raise HTTPException(404, "EXAM_GRADE_CORRECTION_NOT_FOUND")
    context = grades.published_exam(db, target["exam_id"], lock=True)
    sheet = grades.get_sheet(db, target["exam_id"], lock=True)
    db.execute("""SELECT r.state,r.requested_at,k.grade_id,k.expected_version,k.proposed_snapshot FROM request r
                  JOIN correction_req k USING (request_id) WHERE r.request_id=%s FOR UPDATE""", (request_id,))
    correction = db.fetchone()
    if correction["state"] != "PENDING":
        raise HTTPException(409, "GRADE_CORRECTION_ALREADY_REVIEWED")
    now = _correction_time(db, context) if body.state == "APPROVED" else exam.now()
    if now < correction["requested_at"]:
        raise HTTPException(409, "INVALID_REVIEW_TIME")

    grade = grades.get_grade(db, sheet["sheet_id"], target["enrollment_id"])
    if body.state == "APPROVED":
        version = correction["expected_version"]
        if not grade or grade["grade_id"] != correction["grade_id"] or grade["version_no"] != version:
            raise HTTPException(409, "GRADE_CORRECTION_STALE")
        proposed = json.loads(correction["proposed_snapshot"])
        body_score = grades.Score.model_validate({key: proposed[key]
                                                 for key in ("total_score", "level_code", "grade_flag")})
        updated = grades.grade_values(db, context, sheet, grade["enrollment_id"], body_score)
        db.execute("""UPDATE grade SET total_score=%s,level_code=%s,grade_flag=%s,rule_id=%s,
                      gpa_snapshot=%s,version_no=version_no+1 WHERE grade_id=%s AND version_no=%s""",
                   (*(updated[field] for field in SCORE_FIELDS), grade["grade_id"], version))
        if db.rowcount != 1:
            raise HTTPException(409, "GRADE_CORRECTION_STALE")
        db.execute("""INSERT INTO grade_log(grade_id,correction_request_id,actor_id,old_version,new_version,
                                            old_snapshot,new_snapshot,acted_at)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (grade["grade_id"], request_id, admin["account_id"], version, version + 1,
                    _snapshot(grade, version), _snapshot(updated, version + 1), now))
        grade = grades.get_grade(db, sheet["sheet_id"], target["enrollment_id"])

    db.execute("UPDATE request SET state=%s WHERE request_id=%s AND state='PENDING'", (body.state, request_id))
    if db.rowcount != 1:
        raise HTTPException(409, "GRADE_CORRECTION_ALREADY_REVIEWED")
    db.execute("""INSERT INTO approval_log(request_id,actor_id,action_type,opinion,acted_at)
                  VALUES (%s,%s,%s,%s,%s)""",
               (request_id, admin["account_id"], "APPROVE" if body.state == "APPROVED" else "REJECT",
                body.opinion, now))
    return {"data": {"request_id": request_id, "state": body.state,
                     "grade": grades.score_view(db, context, grade) if grade else None}}
