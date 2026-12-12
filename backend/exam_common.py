from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Path, Query
from pymysql import ProgrammingError
from pymysql.constants import ER
from pymysql.cursors import DictCursor

from .auth import Account
from .db import DB


CAMPUS_TZ = timezone(timedelta(hours=8))
ExamPeriod = Literal["BEGINNING", "MIDTERM", "FINAL"]
AttemptKind = Literal["REGULAR", "FOLLOW_UP"]
ExamId = Annotated[int, Path(gt=0, le=2**64 - 1)]
EnrollmentId = Annotated[int, Path(gt=0, le=2**64 - 1)]
TermFilter = Annotated[str | None, Query(min_length=1, max_length=11, description="原开课学期")]
EXAM_FIELDS = "x.exam_id,x.term_code,x.course_code,x.exam_period,x.attempt_kind,x.starts_at,x.ends_at,x.state"
EXAM_COURSE = "c.assessment_type='EXAM' AND s.status<>'CANCELLED'"
EFFECTIVE = f"e.state IN ('ENROLLED','COMPLETED') AND {EXAM_COURSE}"


def now():
    local = datetime.now(CAMPUS_TZ)
    return local.replace(tzinfo=None, microsecond=(local.microsecond // 1000) * 1000)


def local_time(value):
    if value.tzinfo is not None:
        try:
            value = value.astimezone(CAMPUS_TZ).replace(tzinfo=None)
        except (OverflowError, ValueError) as error:
            raise ValueError("考试时间超出数据库支持的日期范围") from error
    if value.year < 1000 or value.microsecond % 1000:
        raise ValueError("Use a MySQL date with at most millisecond precision")
    return value


def exam_db(db: DB):
    try:
        db.execute("""SELECT x.term_code,x.course_code,x.active_guard
                      FROM exam x JOIN exam_candidate k USING (exam_id)
                      JOIN enrollment e USING (enrollment_id)
                      JOIN teaching_section s USING (section_id) LIMIT 0""")
    except ProgrammingError as error:
        if error.args[0] not in (ER.NO_SUCH_TABLE, ER.BAD_FIELD_ERROR):
            raise
        raise HTTPException(503, "EXAM_SCHEMA_UNAVAILABLE") from error
    return db


ExamDB = Annotated[DictCursor, Depends(exam_db)]


def has_role(db, account, role):
    db.execute("""SELECT 1 FROM user_account
                  WHERE account_id=%s AND role_code=%s AND account_state='ACTIVE'""",
               (account["account_id"], role))
    return db.fetchone() is not None


def role_identity(db, account, role, field):
    identity = account[field]
    if identity:
        table, column = {"STUDENT": ("student", "student_no"), "TEACHER": ("teacher", "teacher_no")}[role]
        active = " AND x.is_active" if role == "TEACHER" else ""
        db.execute(f"""SELECT x.{column} FROM user_account a
                       JOIN {table} x ON x.{column}=a.{column}
                       WHERE a.account_id=%s AND a.role_code=%s AND a.account_state='ACTIVE'
                         AND x.{column}=%s{active}""", (account["account_id"], role, identity))
        record = db.fetchone()
        if record:
            return record[column]
    raise HTTPException(403, "FORBIDDEN")


def exam_admin(account: Account, db: DB):
    if not has_role(db, account, "ADMIN"):
        raise HTTPException(403, "FORBIDDEN")
    return account


Admin = Annotated[dict, Depends(exam_admin)]


def lock_calendar(db):
    # Exam writes share the term locks with the v2 scheduling and enrollment guards.
    # A later exam can use the same resources, so acquire terms in primary-key order.
    db.execute("SELECT term_code FROM term ORDER BY term_code FOR UPDATE")
    db.fetchall()


def audit(db, actor, action, target, ref):
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,%s,%s,%s,'OK')""", (actor["account_id"], action, target, str(ref)))


def get_exam(db, exam_id, *, lock=False):
    query = f"SELECT {EXAM_FIELDS} FROM exam x WHERE x.exam_id=%s"
    db.execute(query + (" FOR UPDATE" if lock else ""), (exam_id,))
    result = db.fetchone()
    if result is None:
        raise HTTPException(404, "EXAM_NOT_FOUND")
    return result


def active_exam(db, term, course, period, kind):
    db.execute(f"""SELECT {EXAM_FIELDS} FROM exam x
                   WHERE x.term_code=%s AND x.course_code=%s AND x.exam_period=%s AND x.attempt_kind=%s
                     AND x.active_guard=1""", (term, course, period, kind))
    return db.fetchone()


def course_scope(db, term, course):
    db.execute("""SELECT t.term_code,c.course_code,t.start_date AS starts_on,t.week_count,
                         w.opens_at AS final_opens_at,w.closes_at AS final_closes_at
                  FROM term t JOIN v_final_exam_window w USING (term_code)
                  JOIN course c ON c.course_code=%s
                  WHERE t.term_code=%s AND EXISTS (
                      SELECT 1 FROM teaching_section s
                      WHERE s.term_code=t.term_code AND s.course_code=c.course_code
                  )""", (course, term))
    scope = db.fetchone()
    if scope is None:
        raise HTTPException(404, "EXAM_COURSE_NOT_FOUND")
    return scope


def prevent_regular_changes_after_follow_up(db, exam):
    if exam["attempt_kind"] == "REGULAR" and active_exam(
        db, exam["term_code"], exam["course_code"], exam["exam_period"], "FOLLOW_UP",
    ):
        raise HTTPException(409, "EXAM_HAS_ACTIVE_FOLLOW_UP")
