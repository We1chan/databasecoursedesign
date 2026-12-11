from datetime import timedelta

from fastapi import HTTPException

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
    # The section-based published result, when present, is the authoritative
    # course overall. Otherwise a scored regular exam sheet can supply it.
    db.execute(f"""SELECT {ENROLLMENT_FIELDS},
                          CASE
                              WHEN d.enrollment_id IS NOT NULL THEN 'DEFERRED'
                              WHEN %s<>'FINAL' THEN NULL
                              WHEN attendance.grade_flag IS NULL THEN 'UNDECIDED'
                              WHEN attendance.grade_flag IN ('NORMAL','ABSENT') THEN CASE
                                  WHEN IF(overall.present=1,overall.passed,exam_result.passed) IS NULL THEN 'UNDECIDED'
                                  WHEN IF(overall.present=1,overall.passed,exam_result.passed)=0 THEN 'MAKEUP'
                              END
                          END AS participation_kind
                   FROM {ENROLLMENT_JOINS}
                   JOIN exam_candidate origin ON origin.enrollment_id=e.enrollment_id AND origin.exam_id=%s
                   LEFT JOIN deferral_req d ON d.enrollment_id=e.enrollment_id AND d.exam_period=%s
                        AND d.state='APPROVED' AND d.reviewed_at<=%s
                   LEFT JOIN grade_sheet regular ON regular.exam_id=origin.exam_id AND regular.state='PUBLISHED'
                        AND regular.published_at<=%s
                   LEFT JOIN grade attendance ON attendance.sheet_id=regular.sheet_id
                        AND attendance.enrollment_id=e.enrollment_id
                   LEFT JOIN gpa_rule exam_result ON exam_result.rule_id=attendance.rule_id
                        AND exam_result.scale_id=regular.scale_id
                   LEFT JOIN LATERAL (
                       SELECT 1 AS present,CASE WHEN g.grade_flag='ABSENT' THEN 0 ELSE rule.passed END AS passed
                       FROM grade g JOIN grade_sheet sh USING (sheet_id) JOIN grade_input_window wi USING (window_id)
                       LEFT JOIN gpa_rule rule ON rule.rule_id=g.rule_id AND rule.scale_id=sh.scale_id
                       WHERE g.enrollment_id=e.enrollment_id AND sh.section_id=s.section_id
                         AND sh.exam_id IS NULL AND sh.state='PUBLISHED' AND sh.published_at<=%s
                         AND wi.term_code=s.term_code AND wi.attempt_kind='REGULAR'
                       ORDER BY sh.published_at DESC,sh.sheet_id DESC LIMIT 1
                   ) AS overall ON TRUE
                   WHERE s.term_code=%s AND s.course_code=%s AND {exam.EFFECTIVE}
                   ORDER BY e.enrollment_id""",
               (period, original["exam_id"], period, as_of, as_of, as_of, term, course))
    decisions = db.fetchall()
    if for_publication and any(row["participation_kind"] == "UNDECIDED" for row in decisions):
        raise HTTPException(409, "FINAL_COURSE_RESULTS_PENDING")
    return [row for row in decisions if row["participation_kind"] in ("DEFERRED", "MAKEUP")]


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
