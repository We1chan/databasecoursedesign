from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from . import exam_common as exam
from .auth import Account


router = APIRouter(tags=["考试"])

STUDENT_SCOPE = "e.student_no=%s"
INVIGILATOR_SCOPE = """EXISTS (
    SELECT 1 FROM invigilation i
    WHERE i.teacher_no=%s AND i.exam_id=k.exam_id AND i.room_code=k.room_code
)"""


class ScheduledExam(BaseModel):
    exam_id: int
    origin_term: str
    course_code: str
    course_name: str
    exam_period: exam.ExamPeriod
    attempt_kind: exam.AttemptKind
    starts_at: datetime
    ends_at: datetime
    campus_code: str
    campus_name: str
    building: str
    room_code: str
    room_name: str


class ExamSchedule(BaseModel):
    data: list[ScheduledExam]


def _published_schedule(db, scope, identity, term, exam_period):
    filters = ["x.state='PUBLISHED'", "e.state IN ('ENROLLED','COMPLETED')", scope]
    params = [identity]
    if term is not None:
        filters.append("s.term_code=%s")
        params.append(term)
    if exam_period is not None:
        filters.append("x.exam_period=%s")
        params.append(exam_period)

    db.execute(f"""SELECT DISTINCT x.exam_id,s.term_code AS origin_term,s.course_code,c.course_name,
                          x.exam_period,x.attempt_kind,x.starts_at,x.ends_at,
                          r.campus_code,cp.campus_name,r.building,r.room_code,r.room_name
                   FROM exam_candidate k JOIN exam x ON x.exam_id=k.exam_id
                   JOIN enrollment e ON e.enrollment_id=k.enrollment_id
                   JOIN section s ON s.section_id=e.section_id
                   JOIN course c ON c.course_code=s.course_code
                   JOIN classroom r ON r.room_code=k.room_code
                   JOIN campus cp ON cp.campus_code=r.campus_code
                   WHERE {' AND '.join(filters)}
                   ORDER BY x.starts_at,x.exam_id,r.room_code""", params)

    return {"data": db.fetchall()}


@router.get("/me/exams", response_model=ExamSchedule, summary="学生查询本人考试安排")
def student_exams(account: Account, db: exam.ExamDB, term: exam.TermFilter = None, exam_period: exam.ExamPeriod | None = None):
    student_no = exam.role_identity(db, account, "STUDENT", "student_no")
    return _published_schedule(db, STUDENT_SCOPE, student_no, term, exam_period)


@router.get("/teacher/invigilations", response_model=ExamSchedule, summary="教师查询本人监考安排")
def teacher_invigilations(account: Account, db: exam.ExamDB, term: exam.TermFilter = None, exam_period: exam.ExamPeriod | None = None):
    teacher_no = exam.role_identity(db, account, "TEACHER", "teacher_no")
    return _published_schedule(db, INVIGILATOR_SCOPE, teacher_no, term, exam_period)
