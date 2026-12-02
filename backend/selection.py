import json
from datetime import timezone
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from .auth import require
from .db import DB
from .scheduling import PERSON_CONFLICT, SAME_DAY, lock_term, lunch_pair

router = APIRouter()
Student = Annotated[dict, Depends(require("selection.self"))]
Teacher = Annotated[dict, Depends(require("roster.own"))]
Admin = Annotated[dict, Depends(require("selection.manage"))]

ROUND_SCOPE = """(NOT EXISTS (SELECT 1 FROM round_class rc WHERE rc.round_id=r.round_id)
                 OR EXISTS (SELECT 1 FROM round_class rc WHERE rc.round_id=r.round_id AND rc.class_no=%s))"""
SECTION_SCOPE = """(NOT EXISTS (SELECT 1 FROM section_class sc WHERE sc.section_id=s.section_id)
                   OR EXISTS (SELECT 1 FROM section_class sc WHERE sc.section_id=s.section_id AND sc.class_no=%s))"""


class RoundInput(BaseModel):
    term_code: str = Field(min_length=1, max_length=11)
    round_name: str = Field(min_length=1, max_length=80)
    round_kind: Literal["MAIN", "ADD_DROP"]
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    credit_limit: Decimal | None = Field(default=None, gt=0, max_digits=5, decimal_places=2)
    section_ids: set[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=1000)
    class_nos: set[Annotated[str, Field(min_length=1, max_length=10)]] = Field(default_factory=set, max_length=1000)

    @model_validator(mode="after")
    def valid_window(self):
        if self.starts_at >= self.ends_at:
            raise ValueError("结束时间须晚于开始时间")
        return self


@router.post("/admin/selection-rounds", status_code=201)
def publish_round(body: RoundInput, admin: Admin, db: DB):
    ids = sorted(body.section_ids)
    placeholders = ",".join(["%s"] * len(ids))
    db.execute(f"""SELECT section_id FROM section WHERE section_id IN ({placeholders})
                   AND term_code=%s AND state='OPEN' ORDER BY section_id FOR SHARE""", (*ids, body.term_code))
    if len(db.fetchall()) != len(ids):
        raise HTTPException(409, "INVALID_ROUND_SECTION")
    db.execute("""INSERT INTO selection_round(term_code,round_name,round_kind,starts_at,ends_at,credit_limit,state)
                  VALUES (%s,%s,%s,%s,%s,%s,'OPEN')""",
               (body.term_code, body.round_name, body.round_kind, body.starts_at.astimezone(timezone.utc).replace(tzinfo=None),
                body.ends_at.astimezone(timezone.utc).replace(tzinfo=None), body.credit_limit))
    rid = db.lastrowid
    db.executemany("INSERT INTO round_section VALUES (%s,%s)", [(rid, sid) for sid in ids])
    if body.class_nos:
        db.executemany("INSERT INTO round_class VALUES (%s,%s)", [(rid, c) for c in sorted(body.class_nos)])
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,'PUBLISH_ROUND','selection_round',%s,'OK')""", (admin["account_id"], str(rid)))
    return {"data": {"round_id": rid}}


def student_record(db, student, lock=False):
    sql = "SELECT class_no, academic_state FROM student WHERE student_no=%s"
    db.execute(sql + (" FOR UPDATE" if lock else ""), (student["student_no"],))
    row = db.fetchone()
    if not row:
        raise HTTPException(403, "STUDENT_REQUIRED")
    return row


@router.get("/selection/rounds")
def rounds(student: Student, db: DB, term: str):
    profile = student_record(db, student)
    db.execute(f"""SELECT r.round_id,r.round_name,r.round_kind,r.term_code,r.starts_at,r.ends_at,r.credit_limit,
                          (r.state='OPEN' AND r.starts_at<=UTC_TIMESTAMP(3) AND UTC_TIMESTAMP(3)<r.ends_at) AS is_open
                   FROM selection_round r WHERE r.term_code=%s AND r.state<>'DRAFT' AND {ROUND_SCOPE}
                   ORDER BY r.starts_at,r.round_id""", (term, profile["class_no"]))
    return {"data": db.fetchall()}


@router.get("/selection/rounds/{round_id}/sections")
def available(round_id: int, student: Student, db: DB):
    profile = student_record(db, student)
    db.execute(f"""SELECT s.section_id,s.offering_no,s.course_code,c.course_name,s.offered_credits,
                          s.capacity,s.enrolled_count,e.state AS enrollment_state
                   FROM selection_round r JOIN round_section rs USING(round_id)
                   JOIN section s ON s.section_id=rs.section_id AND s.term_code=r.term_code
                   JOIN course c ON c.course_code=s.course_code
                   LEFT JOIN enrollment e ON e.section_id=s.section_id AND e.student_no=%s
                   WHERE r.round_id=%s AND r.state<>'DRAFT' AND s.state='OPEN'
                   AND {ROUND_SCOPE} AND {SECTION_SCOPE} ORDER BY s.offering_no""",
               (student["student_no"], round_id, profile["class_no"], profile["class_no"]))
    return {"data": db.fetchall()}


# 以教室所在校区的节次时间比较，跨校区的相同节号可能对应不同时间。
CONFLICT = f"""SELECT 1 FROM v_schedule_slot a JOIN v_schedule_slot b ON {SAME_DAY}
    JOIN enrollment e ON e.section_id=b.section_id
    WHERE a.section_id=%s AND e.student_no=%s AND e.state='ENROLLED'
      AND NOT e.is_exempt AND {PERSON_CONFLICT} LIMIT 1"""

# Existing timetables may already contain the forbidden pair within one section.
INTERNAL_LUNCH = f"""SELECT 1 FROM v_schedule_slot a JOIN v_schedule_slot b ON {SAME_DAY}
    AND a.section_id=b.section_id WHERE a.section_id=%s AND {lunch_pair("a","b")} LIMIT 1"""


class Change(BaseModel):
    action: Literal["SELECT", "DROP"]


@router.put("/selection/rounds/{round_id}/sections/{section_id}/enrollment")
def change(round_id: int, section_id: int, body: Change, student: Student, db: DB):
    sno = student["student_no"]
    lock_term(db, section_id, exclusive=False)
    profile = student_record(db, student, lock=True)
    if profile["academic_state"] != "ACTIVE":
        raise HTTPException(409, "STUDENT_INACTIVE")
    db.execute("SELECT section_id FROM section WHERE section_id=%s FOR UPDATE", (section_id,))
    if not db.fetchone():
        raise HTTPException(404, "SECTION_NOT_FOUND")
    db.execute(f"""SELECT r.term_code,r.credit_limit,s.course_code,s.offered_credits
                   FROM selection_round r JOIN round_section rs USING(round_id)
                   JOIN section s ON s.section_id=rs.section_id AND s.term_code=r.term_code
                   WHERE r.round_id=%s AND s.section_id=%s AND r.state='OPEN' AND s.state='OPEN'
                   AND r.starts_at<=UTC_TIMESTAMP(3) AND UTC_TIMESTAMP(3)<r.ends_at
                   AND {ROUND_SCOPE} AND {SECTION_SCOPE} FOR SHARE""",
               (round_id, section_id, profile["class_no"], profile["class_no"]))
    rules = db.fetchone()
    if not rules:
        raise HTTPException(409, "SELECTION_UNAVAILABLE")
    db.execute("SELECT enrollment_id,state FROM enrollment WHERE student_no=%s AND section_id=%s", (sno, section_id))
    old = db.fetchone()
    select = body.action == "SELECT"
    state = "ENROLLED" if select else "DROPPED"
    if old and old["state"] == state:
        return {"data": old}
    if (not old and not select) or (old and old["state"] == "COMPLETED"):
        raise HTTPException(409, "INVALID_ENROLLMENT_STATE")
    if select:
        db.execute("""SELECT SUM(s.offered_credits) AS credits,MAX(s.course_code=%s) AS duplicate_course
                      FROM enrollment e JOIN section s USING(section_id)
                      WHERE e.student_no=%s AND s.term_code=%s AND e.state IN ('ENROLLED','COMPLETED')""",
                   (rules["course_code"], sno, rules["term_code"]))
        load = db.fetchone()
        if load["duplicate_course"]:
            raise HTTPException(409, "DUPLICATE_COURSE")
        if rules["credit_limit"] is not None and (load["credits"] or 0) + rules["offered_credits"] > rules["credit_limit"]:
            raise HTTPException(409, "CREDIT_LIMIT")
        db.execute(INTERNAL_LUNCH, (section_id,))
        if db.fetchone():
            raise HTTPException(409, "LUNCH_BREAK_CONFLICT")
        db.execute(CONFLICT, (section_id, sno))
        if db.fetchone():
            raise HTTPException(409, "TIMETABLE_CONFLICT")
        db.execute("""UPDATE section SET enrolled_count=enrolled_count+1
                      WHERE section_id=%s AND enrolled_count<capacity""", (section_id,))
        if db.rowcount != 1:
            raise HTTPException(409, "SECTION_FULL")
    else:
        db.execute("UPDATE section SET enrolled_count=enrolled_count-1 WHERE section_id=%s AND enrolled_count>0", (section_id,))
        if db.rowcount != 1:
            raise HTTPException(409, "COUNT_INCONSISTENT")
    if old:
        eid = old["enrollment_id"]
        db.execute("UPDATE enrollment SET state=%s,round_id=%s,selected_at=UTC_TIMESTAMP(3) WHERE enrollment_id=%s",
                   (state, round_id, eid))
    else:
        db.execute("INSERT INTO enrollment(student_no,section_id,round_id,state) VALUES (%s,%s,%s,%s)",
                   (sno, section_id, round_id, state))
        eid = db.lastrowid
    db.execute("""INSERT INTO enroll_log(enrollment_id,round_id,actor_id,old_state,new_state,action_type)
                  VALUES (%s,%s,%s,%s,%s,%s)""",
               (eid, round_id, student["account_id"], old["state"] if old else None, state, body.action))
    return {"data": {"enrollment_id": eid, "state": state}}


@router.get("/me/selections")
def selections(term: str, student: Student, db: DB):
    db.execute("""SELECT e.enrollment_id,e.state,e.study_type,e.is_exempt,s.section_id,s.offering_no,
                         s.course_code,c.course_name,s.offered_credits,
                         (SELECT GROUP_CONCAT(t.teacher_name ORDER BY st.duty,st.teacher_no SEPARATOR '、')
                          FROM section_teacher st JOIN teacher t USING(teacher_no)
                          WHERE st.section_id=s.section_id) AS teachers
                  FROM enrollment e JOIN section s USING(section_id) JOIN course c USING(course_code)
                  WHERE e.student_no=%s AND s.term_code=%s AND e.state<>'DROPPED' ORDER BY s.offering_no""",
               (student["student_no"], term))
    return {"data": db.fetchall()}


@router.get("/me/study-profile")
def study_profile(student: Student, db: DB):
    db.execute("""SELECT st.student_no,st.student_name,st.academic_state,ac.class_name,
                         ac.entry_year,m.major_name,d.department_name
                  FROM student st JOIN admin_class ac USING(class_no)
                  JOIN major m USING(major_code) JOIN department d USING(department_code)
                  WHERE st.student_no=%s""", (student["student_no"],))
    return {"data": db.fetchone()}


@router.get("/me/timetable")
def timetable(term: str, week: Annotated[int, Query(ge=1, le=30)], student: Student, db: DB):
    db.execute("""SELECT s.section_id,s.course_code,c.course_name,m.day_of_week,m.first_period,m.last_period,
                         r.campus_code,cp.campus_name,r.building,r.room_name,s.offered_credits,
                         COALESCE(pc.course_attribute,IF(s.offering_kind='PUBLIC_ELECTIVE','FREE_ELECTIVE',NULL))
                             AS course_attribute,
                         (SELECT JSON_ARRAYAGG(sc.class_no) FROM section_class sc
                          WHERE sc.section_id=s.section_id) AS class_nos,
                         (SELECT JSON_ARRAYAGG(sw.week_no) FROM schedule_week sw
                          WHERE sw.schedule_id=m.schedule_id) AS weeks
                  FROM enrollment e JOIN section s USING(section_id) JOIN course c USING(course_code)
                  JOIN schedule m ON m.section_id=s.section_id AND m.active JOIN schedule_week w USING(schedule_id)
                  JOIN classroom r ON r.room_code=m.room_code
                  JOIN campus cp ON cp.campus_code=r.campus_code
                  JOIN student st ON st.student_no=e.student_no JOIN admin_class ac ON ac.class_no=st.class_no
                  LEFT JOIN program pr ON pr.major_code=ac.major_code AND pr.entry_year=ac.entry_year
                  LEFT JOIN program_course pc ON pc.program_id=pr.program_id AND pc.course_code=s.course_code
                  WHERE e.student_no=%s AND e.state IN ('ENROLLED','COMPLETED') AND NOT e.is_exempt
                    AND s.term_code=%s AND w.week_no=%s
                  ORDER BY m.day_of_week,m.first_period,s.section_id""", (student["student_no"], term, week))
    meetings = db.fetchall()
    for meeting in meetings:
        meeting["class_nos"] = sorted(json.loads(meeting["class_nos"] or "[]"))
        meeting["weeks"] = sorted(json.loads(meeting["weeks"]))
    return {"data": meetings}


@router.get("/teacher/sections")
def teaching(term: str, teacher: Teacher, db: DB):
    db.execute("""SELECT s.section_id,s.offering_no,s.course_code,c.course_name,t.duty
                  FROM section_teacher t JOIN section s USING(section_id) JOIN course c USING(course_code)
                  WHERE t.teacher_no=%s AND s.term_code=%s ORDER BY s.offering_no""", (teacher["teacher_no"], term))
    return {"data": db.fetchall()}


@router.get("/teacher/sections/{section_id}/roster")
def roster(section_id: int, teacher: Teacher, db: DB):
    key = (teacher["teacher_no"], section_id)
    db.execute("SELECT 1 FROM section_teacher WHERE teacher_no=%s AND section_id=%s", key)
    if not db.fetchone():
        raise HTTPException(404, "TEACHING_SECTION_NOT_FOUND")
    db.execute("""SELECT r.student_no,r.student_name,r.class_no,r.study_type,e.is_exempt
                  FROM v_teacher_roster r JOIN enrollment e USING(section_id,student_no)
                  WHERE r.teacher_no=%s AND r.section_id=%s ORDER BY r.student_no""", key)
    return {"data": db.fetchall()}
