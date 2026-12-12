from datetime import timedelta, timezone

from fastapi import HTTPException
from pymysql import ProgrammingError
from pymysql.constants import ER

from . import exam_common as exam


ENROLLMENT_FIELDS = """e.enrollment_id,e.student_no,st.student_name,s.section_id,
                       instructor.teacher_no,c.credits AS offered_credits,c.total_hours AS offered_hours,
                       c.course_category AS offered_nature"""
ENROLLMENT_JOINS = """enrollment e JOIN student st USING (student_no)
                      JOIN teaching_section s USING (section_id) JOIN course c USING (course_code)
                      LEFT JOIN (
                          SELECT t.section_id,MIN(t.teacher_no) AS teacher_no
                          FROM section_teacher t JOIN teacher u USING (teacher_no)
                          WHERE t.role='LEAD' AND u.is_active GROUP BY t.section_id
                      ) AS instructor ON instructor.section_id=s.section_id"""


def regular_exam(db, term, course, period, *, lock=False):
    original = exam.active_exam(db, term, course, period, "REGULAR")
    if original and lock:
        original = exam.get_exam(db, original["exam_id"], lock=True)
    if not original or original["state"] != "PUBLISHED":
        raise HTTPException(409, "ORIGINAL_EXAM_NOT_PUBLISHED")
    return original


def _final_regular_results(db, exam_id, as_of):
    as_of_utc = as_of.replace(tzinfo=exam.CAMPUS_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    try:
        db.execute("""SELECT g.enrollment_id,
                             CASE
                                 WHEN g.grade_flag='ABSENT' THEN 'MAKEUP'
                                 WHEN g.grade_flag<>'NORMAL' THEN 'INELIGIBLE'
                                 WHEN g.total_score IS NULL AND g.level_code IS NULL THEN 'UNDECIDED'
                                 WHEN g.is_passed=0 THEN 'MAKEUP'
                                 ELSE 'INELIGIBLE'
                             END AS participation_kind
                      FROM grade g JOIN exam_candidate k ON k.enrollment_id=g.enrollment_id
                      WHERE k.exam_id=%s AND g.exam_type='REGULAR' AND g.attempt_no=1
                        AND g.status='SUBMITTED' AND g.submitted_at<=%s""", (exam_id, as_of_utc))
    except ProgrammingError as error:
        if error.args[0] != ER.NO_SUCH_TABLE:
            raise
        return {}
    return {row["enrollment_id"]: row["participation_kind"] for row in db.fetchall()}


def eligible(db, term, course, period, kind, starts_at=None, *, for_publication=False):
    if kind == "REGULAR":
        db.execute(f"""SELECT {ENROLLMENT_FIELDS},'REGULAR' AS participation_kind
                       FROM {ENROLLMENT_JOINS}
                       WHERE s.term_code=%s AND s.course_code=%s AND {exam.EFFECTIVE}
                       ORDER BY e.enrollment_id""", (term, course))
        return db.fetchall()

    original = regular_exam(db, term, course, period)
    if starts_at is not None and starts_at < original["ends_at"]:
        raise HTTPException(409, "FOLLOW_UP_BEFORE_ORIGINAL_END")
    now = exam.now()
    if for_publication and now < original["starts_at"]:
        raise HTTPException(409, "ORIGINAL_DEFERRAL_WINDOW_OPEN")
    as_of = min(now, starts_at - timedelta(milliseconds=1)) if starts_at is not None else now
    db.execute(f"""SELECT {ENROLLMENT_FIELDS}, d.enrollment_id IS NOT NULL AS has_deferral
                   FROM {ENROLLMENT_JOINS}
                   JOIN exam_candidate origin ON origin.enrollment_id=e.enrollment_id AND origin.exam_id=%s
                   LEFT JOIN deferral_req d ON d.enrollment_id=e.enrollment_id AND d.exam_period=%s
                        AND d.state='APPROVED' AND d.reviewed_at<=%s
                   WHERE s.term_code=%s AND s.course_code=%s AND {exam.EFFECTIVE}
                   ORDER BY e.enrollment_id""",
               (original["exam_id"], period, as_of, term, course))
    candidates = db.fetchall()
    final_results = _final_regular_results(db, original["exam_id"], as_of) if period == "FINAL" else {}
    eligible_candidates = []
    for candidate in candidates:
        participation = ("DEFERRED" if candidate.pop("has_deferral")
                         else final_results.get(candidate["enrollment_id"], "UNDECIDED"))
        if for_publication and period == "FINAL" and participation == "UNDECIDED":
            raise HTTPException(409, "FINAL_COURSE_RESULTS_PENDING")
        if participation in ("DEFERRED", "MAKEUP"):
            eligible_candidates.append(candidate | {"participation_kind": participation})
    return eligible_candidates


def assigned(db, exam_id):
    db.execute(f"""SELECT {ENROLLMENT_FIELDS},k.room_code
                   FROM {ENROLLMENT_JOINS} JOIN exam_candidate k USING (enrollment_id)
                   WHERE k.exam_id=%s ORDER BY e.enrollment_id""", (exam_id,))
    return db.fetchall()


def validate_members(db, context, *, complete=False):
    expected = eligible(db, context["term_code"], context["course_code"],
                        context["exam_period"], context["attempt_kind"], context["starts_at"],
                        for_publication=complete)
    by_id = {row["enrollment_id"]: row for row in expected}
    actual = assigned(db, context["exam_id"])
    if not actual:
        raise HTTPException(409, "EXAM_ROSTER_EMPTY")
    ids = {row["enrollment_id"] for row in actual}
    if not ids <= by_id.keys():
        raise HTTPException(409, "EXAM_CANDIDATE_INELIGIBLE")
    if len({row["student_no"] for row in actual}) != len(actual):
        raise HTTPException(409, "EXAM_STUDENT_ASSIGNED_TWICE")
    if complete:
        if any(not row["teacher_no"] for row in expected):
            raise HTTPException(409, "EXAM_ROSTER_MISSING_TEACHER")
        if ids != by_id.keys():
            raise HTTPException(409, "EXAM_ROSTER_INCOMPLETE")
    return actual
