from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import exam_common as exam, exam_roster as roster
from .auth import Account
from .exam_grading_config import Mark


router = APIRouter(tags=["考试成绩"])
FLAGS = Literal["NORMAL", "ABSENT", "DEFERRED", "VIOLATION", "CHEATING", "INELIGIBLE"]
SCORE_AUTHORITY = """EXISTS (
    SELECT 1 FROM section_teacher scorer
    WHERE scorer.section_id=s.section_id AND scorer.teacher_no=%s
      AND scorer.can_enter_score AND scorer.role<>'SUBSTITUTE'
)"""


class SheetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scale_id: int = Field(gt=0, le=2**64 - 1)


class Score(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total_score: Mark | None = None
    level_code: str | None = Field(default=None, min_length=1, max_length=12)
    grade_flag: FLAGS = "NORMAL"

    @model_validator(mode="after")
    def consistent(self):
        sources = int(self.total_score is not None) + int(self.level_code is not None)
        if sources != (1 if self.grade_flag == "NORMAL" else 0):
            raise ValueError("正常成绩须填写一种分数，特殊状态无需填写分数")
        return self


class GradeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_id: int = Field(gt=0, le=2**64 - 1)
    score: Score


class GradeBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entries: list[GradeEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_candidates(self):
        if len({row.enrollment_id for row in self.entries}) != len(self.entries):
            raise ValueError("同一批次选课记录不得重复")
        return self


class SheetDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["PUBLISH", "RETURN"]
    opinion: str | None = Field(default=None, max_length=500)


def published_exam(db, exam_id, *, lock=False):
    context = exam.get_exam(db, exam_id, lock=lock)
    if context["state"] != "PUBLISHED":
        raise HTTPException(409, "EXAM_NOT_PUBLISHED")
    return context


def candidate(db, exam_id, enrollment_id, teacher):
    db.execute(f"""SELECT {roster.ENROLLMENT_FIELDS}
                   FROM {roster.ENROLLMENT_JOINS} JOIN exam_candidate k USING (enrollment_id)
                   JOIN section_teacher scorer ON scorer.section_id=s.section_id
                   WHERE k.exam_id=%s AND e.enrollment_id=%s AND {exam.EFFECTIVE}
                     AND scorer.teacher_no=%s AND scorer.can_enter_score AND scorer.role<>'SUBSTITUTE'
                   FOR SHARE OF scorer""", (exam_id, enrollment_id, teacher))
    person = db.fetchone()
    if not person:
        raise HTTPException(403, "EXAM_GRADE_NOT_OWN_STUDENT")
    return person


def ensure_teacher_has_candidates(db, exam_id, teacher):
    db.execute(f"""SELECT 1 FROM {roster.ENROLLMENT_JOINS} JOIN exam_candidate k USING (enrollment_id)
                   WHERE k.exam_id=%s AND {SCORE_AUTHORITY} AND {exam.EFFECTIVE} LIMIT 1""",
               (exam_id, teacher))
    if not db.fetchone():
        raise HTTPException(403, "EXAM_GRADE_NOT_OWN_STUDENT")


def get_sheet(db, exam_id, *, required=True, lock=False):
    db.execute("SELECT * FROM grade_sheet WHERE exam_id=%s" + (" FOR UPDATE" if lock else ""), (exam_id,))
    sheet = db.fetchone()
    if sheet is None and required:
        raise HTTPException(404, "EXAM_GRADE_SHEET_NOT_FOUND")
    return sheet


def get_grade(db, sheet_id, enrollment_id):
    db.execute("SELECT * FROM grade WHERE sheet_id=%s AND enrollment_id=%s", (sheet_id, enrollment_id))
    return db.fetchone()


def participation(db, context, enrollment_id):
    if context["attempt_kind"] == "REGULAR":
        return "REGULAR"
    db.execute("""SELECT 1 FROM deferral_req WHERE enrollment_id=%s AND exam_period=%s
                  AND state='APPROVED' AND reviewed_at<%s""",
               (enrollment_id, context["exam_period"], context["starts_at"]))
    return "DEFERRED" if db.fetchone() else "MAKEUP"


def score_view(db, context, grade):
    kind = participation(db, context, grade["enrollment_id"])
    return {"grade_id": grade["grade_id"], "enrollment_id": grade["enrollment_id"],
            "total_score": grade["total_score"], "level_code": grade["level_code"],
            "grade_flag": grade["grade_flag"], "participation_kind": kind,
            "score_mark": "MAKEUP" if kind == "MAKEUP" else grade["grade_flag"],
            "version_no": grade["version_no"]}


def grade_values(db, context, sheet, enrollment_id, body):
    regular_deferral = False
    if context["attempt_kind"] == "REGULAR":
        db.execute("""SELECT 1 FROM deferral_req WHERE enrollment_id=%s AND exam_period=%s
                      AND state='APPROVED'""", (enrollment_id, context["exam_period"]))
        regular_deferral = db.fetchone() is not None
    if regular_deferral != (body.grade_flag == "DEFERRED"):
        raise HTTPException(409, "EXAM_DEFERRAL_FLAG_MISMATCH")

    values = body.model_dump() | {"rule_id": None, "gpa_snapshot": None}
    if body.grade_flag != "NORMAL":
        return values

    if body.total_score is not None:
        db.execute("""SELECT r.rule_id,r.gpa FROM gpa_rule r JOIN grade_scale s USING (scale_id)
                      WHERE s.scale_id=%s AND s.value_kind='NUMERIC'
                        AND %s BETWEEN r.min_score AND r.max_score LIMIT 2""",
                   (sheet["scale_id"], body.total_score))
    else:
        db.execute("""SELECT r.rule_id,r.gpa,r.level_code FROM gpa_rule r JOIN grade_scale s USING (scale_id)
                      WHERE s.scale_id=%s AND s.value_kind='LEVEL' AND r.level_code=%s LIMIT 2""",
                   (sheet["scale_id"], body.level_code))
    matches = db.fetchall()
    if len(matches) != 1:
        raise HTTPException(422, "EXAM_GRADE_VALUE_OUTSIDE_SCALE")
    match = matches[0]
    return values | {"rule_id": match["rule_id"], "gpa_snapshot": match["gpa"],
                     "level_code": match.get("level_code")}


def check_window(db, context, sheet):
    db.execute("SELECT opens_at,closes_at FROM grade_input_window WHERE window_id=%s FOR SHARE",
               (sheet["window_id"],))
    window = db.fetchone()
    now = exam.now()
    if not window or not window["opens_at"] <= now < window["closes_at"]:
        raise HTTPException(409, "EXAM_GRADE_WINDOW_CLOSED")
    if now < context["ends_at"]:
        raise HTTPException(409, "EXAM_NOT_FINISHED")
    return now


def complete_sheet(db, exam_id, sheet_id):
    db.execute("""SELECT 1 FROM exam_candidate k LEFT JOIN grade g
                  ON g.sheet_id=%s AND g.enrollment_id=k.enrollment_id
                  WHERE k.exam_id=%s AND g.grade_id IS NULL LIMIT 1""", (sheet_id, exam_id))
    if db.fetchone():
        raise HTTPException(409, "EXAM_GRADES_INCOMPLETE")


def _sheet_log(db, sheet_id, account, action, when, opinion=None):
    db.execute("""INSERT INTO grade_sheet_log(sheet_id,actor_id,action_type,opinion,acted_at)
                  VALUES (%s,%s,%s,%s,%s)""", (sheet_id, account["account_id"], action, opinion, when))


def _grades_for_sheet(db, context, sheet, teacher=None):
    criteria = "" if teacher is None else f" AND {exam.EFFECTIVE} AND {SCORE_AUTHORITY}"
    params = (sheet["sheet_id"], context["exam_id"])
    if teacher is not None:
        params += (teacher,)
    db.execute(f"""SELECT e.enrollment_id,e.student_no,st.student_name,instructor.teacher_no,k.room_code,
                          g.grade_id,g.total_score,g.level_code,g.grade_flag,g.version_no,
                          CASE WHEN x.attempt_kind='REGULAR' THEN 'REGULAR'
                               WHEN d.enrollment_id IS NOT NULL THEN 'DEFERRED' ELSE 'MAKEUP' END AS participation_kind,
                          CASE WHEN g.grade_id IS NULL THEN NULL
                               WHEN x.attempt_kind='FOLLOW_UP' AND d.enrollment_id IS NULL THEN 'MAKEUP'
                               ELSE g.grade_flag END AS score_mark
                   FROM {roster.ENROLLMENT_JOINS} JOIN exam_candidate k USING (enrollment_id)
                   JOIN exam x USING (exam_id)
                   LEFT JOIN grade g ON g.enrollment_id=e.enrollment_id AND g.sheet_id=%s
                   LEFT JOIN deferral_req d ON d.enrollment_id=e.enrollment_id AND d.exam_period=x.exam_period
                        AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
                   WHERE k.exam_id=%s{criteria} ORDER BY e.enrollment_id""", params)
    return {"data": {"sheet": sheet, "grades": db.fetchall()}}


@router.put("/teacher/exams/{exam_id}/grade-sheet")
def open_sheet(exam_id: exam.ExamId, body: SheetInput, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = published_exam(db, exam_id, lock=True)
    ensure_teacher_has_candidates(db, exam_id, teacher)
    sheet = get_sheet(db, exam_id, required=False, lock=True)
    if sheet:
        if sheet["scale_id"] != body.scale_id:
            raise HTTPException(409, "EXAM_GRADE_SHEET_SCALE_ALREADY_SET")
        return {"data": sheet}
    roster.validate_members(db, context, complete=True)
    db.execute("SELECT window_id FROM grade_input_window WHERE term_code=%s AND attempt_kind=%s FOR SHARE",
               (context["term_code"], context["attempt_kind"]))
    window = db.fetchone()
    if not window:
        raise HTTPException(409, "EXAM_GRADE_WINDOW_NOT_CONFIGURED")
    db.execute("SELECT 1 FROM grade_scale WHERE scale_id=%s AND state='PUBLISHED' FOR SHARE", (body.scale_id,))
    if not db.fetchone():
        raise HTTPException(422, "EXAM_GRADE_SCALE_UNAVAILABLE")
    db.execute("""INSERT INTO grade_sheet(exam_id,window_id,scale_id,state) VALUES (%s,%s,%s,'DRAFT')""",
               (exam_id, window["window_id"], body.scale_id))
    exam.audit(db, account, "EXAM_GRADE_SHEET_OPEN", "grade_sheet", db.lastrowid)
    return {"data": get_sheet(db, exam_id)}


@router.get("/teacher/exams/{exam_id}/grade-sheet")
def teacher_sheet(exam_id: exam.ExamId, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = published_exam(db, exam_id)
    ensure_teacher_has_candidates(db, exam_id, teacher)
    return _grades_for_sheet(db, context, get_sheet(db, exam_id), teacher)


@router.get("/admin/exams/{exam_id}/grade-sheet")
def admin_sheet(exam_id: exam.ExamId, admin: exam.Admin, db: exam.ExamDB):
    return _grades_for_sheet(db, published_exam(db, exam_id), get_sheet(db, exam_id))


def editable_sheet(db, context):
    sheet = get_sheet(db, context["exam_id"], lock=True)
    if sheet["state"] != "DRAFT":
        raise HTTPException(409, "EXAM_GRADE_SHEET_NOT_EDITABLE")
    check_window(db, context, sheet)
    return sheet


def _save_grade(db, context, sheet, account, person, body):
    enrollment_id = person["enrollment_id"]
    values = grade_values(db, context, sheet, enrollment_id, body)
    grade = get_grade(db, sheet["sheet_id"], enrollment_id)
    if grade:
        if any(grade[key] != value for key, value in values.items()):
            raise HTTPException(409, "GRADE_CORRECTION_REQUIRED")
        outcome = "UNCHANGED"
    else:
        db.execute("""INSERT INTO grade(sheet_id,enrollment_id,total_score,level_code,grade_flag,rule_id,
                                        gpa_snapshot,credits_snapshot,hours_snapshot,nature_snapshot)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (sheet["sheet_id"], enrollment_id, values["total_score"], values["level_code"], values["grade_flag"],
                    values["rule_id"], values["gpa_snapshot"], person["offered_credits"], person["offered_hours"],
                    person["offered_nature"]))
        exam.audit(db, account, "EXAM_GRADE_INSERT", "grade", db.lastrowid)
        grade = get_grade(db, sheet["sheet_id"], enrollment_id)
        outcome = "INSERTED"
    return score_view(db, context, grade) | {"outcome": outcome}


@router.put("/teacher/exams/{exam_id}/grades/{enrollment_id}")
def write_grade(exam_id: exam.ExamId, enrollment_id: exam.EnrollmentId, body: Score, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = published_exam(db, exam_id, lock=True)
    person = candidate(db, exam_id, enrollment_id, teacher)
    sheet = editable_sheet(db, context)
    return {"data": _save_grade(db, context, sheet, account, person, body)}


@router.put("/teacher/exams/{exam_id}/grades")
def write_grade_batch(exam_id: exam.ExamId, body: GradeBatch, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = published_exam(db, exam_id, lock=True)
    people = [(candidate(db, exam_id, entry.enrollment_id, teacher), entry.score) for entry in body.entries]
    sheet = editable_sheet(db, context)
    return {"data": [_save_grade(db, context, sheet, account, person, score) for person, score in people]}


@router.post("/teacher/exams/{exam_id}/grade-sheet/submit")
def submit_sheet(exam_id: exam.ExamId, account: Account, db: exam.ExamDB):
    teacher = exam.role_identity(db, account, "TEACHER", "teacher_no")
    context = published_exam(db, exam_id, lock=True)
    ensure_teacher_has_candidates(db, exam_id, teacher)
    sheet = get_sheet(db, exam_id, lock=True)
    if sheet["state"] == "SUBMITTED":
        return {"data": sheet}
    if sheet["state"] != "DRAFT":
        raise HTTPException(409, "EXAM_GRADE_SHEET_NOT_EDITABLE")
    now = check_window(db, context, sheet)
    complete_sheet(db, exam_id, sheet["sheet_id"])
    db.execute("UPDATE grade_sheet SET state='SUBMITTED',submitted_at=%s WHERE sheet_id=%s",
               (now, sheet["sheet_id"]))
    _sheet_log(db, sheet["sheet_id"], account, "SUBMIT", now)
    return {"data": get_sheet(db, exam_id)}


@router.patch("/admin/exams/{exam_id}/grade-sheet")
def decision_on_sheet(exam_id: exam.ExamId, body: SheetDecision, admin: exam.Admin, db: exam.ExamDB):
    published_exam(db, exam_id, lock=True)
    sheet = get_sheet(db, exam_id, lock=True)
    if sheet["state"] != "SUBMITTED":
        raise HTTPException(409, "EXAM_GRADE_SHEET_NOT_SUBMITTED")
    now = exam.now()
    if body.action == "PUBLISH":
        complete_sheet(db, exam_id, sheet["sheet_id"])
        if now < sheet["submitted_at"]:
            raise HTTPException(409, "EXAM_GRADE_REVIEW_TIME_INVALID")
        db.execute("UPDATE grade_sheet SET state='PUBLISHED',published_at=%s WHERE sheet_id=%s",
                   (now, sheet["sheet_id"]))
    else:
        db.execute("UPDATE grade_sheet SET state='DRAFT',submitted_at=NULL WHERE sheet_id=%s", (sheet["sheet_id"],))
    _sheet_log(db, sheet["sheet_id"], admin, body.action, now, body.opinion)
    return {"data": get_sheet(db, exam_id)}


@router.get("/me/exam-grades")
def student_grades(account: Account, db: exam.ExamDB, term: exam.TermFilter = None):
    student_no = exam.role_identity(db, account, "STUDENT", "student_no")
    db.execute("""SELECT v.course_term AS origin_term,v.course_code,v.course_name,x.exam_id,x.exam_period,
                         x.attempt_kind,v.total_score,v.level_code,v.grade_flag,v.gpa_snapshot,v.published_at,
                         v.score_mark
                  FROM v_student_grade v JOIN grade g USING (grade_id) JOIN grade_sheet sh USING (sheet_id)
                  JOIN exam x ON x.exam_id=sh.exam_id
                  WHERE v.student_no=%s AND x.state='PUBLISHED' AND (%s IS NULL OR v.course_term=%s)
                  ORDER BY x.starts_at,x.exam_id""", (student_no, term, term))
    return {"data": db.fetchall()}
