from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require
from .db import DB
from .exam_resources import guard_meeting_change

router = APIRouter()
Scheduler = Annotated[dict, Depends(require("schedule.manage"))]

# Compare the actual periods covered by each meeting, including periods inside a block.
def occupies(slot, boundary):
    column = {"morning_end": "ends_at", "afternoon_start": "starts_at"}[boundary]
    return f"""EXISTS (SELECT 1 FROM period_time pt JOIN timetable_break br USING(campus_code)
               WHERE pt.campus_code={slot}.campus_code
               AND pt.period_no BETWEEN {slot}.first_period AND {slot}.last_period
               AND pt.{column}=br.{boundary})"""


def lunch_pair(first, second):
    return f"""(({occupies(first, "morning_end")} AND {occupies(second, "afternoon_start")})
               OR ({occupies(second, "morning_end")} AND {occupies(first, "afternoon_start")}))"""


SAME_DAY = "a.term_code=b.term_code AND a.week_no=b.week_no AND a.day_of_week=b.day_of_week"
OVERLAP = "a.starts_at<b.ends_at AND b.starts_at<a.ends_at"
PERSON_CONFLICT = f"(({OVERLAP}) OR {lunch_pair('a', 'b')})"


def lock_term(db, sid, *, exclusive):
    # Scheduling can change either side of a student's conflict. Selections share
    # this lock with one another, while schedule changes need exclusive access.
    mode = "UPDATE" if exclusive else "SHARE"
    db.execute(f"""SELECT t.week_count FROM term t JOIN section s USING(term_code)
                   WHERE s.section_id=%s FOR {mode} OF t""", (sid,))
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "SECTION_NOT_FOUND")
    return row["week_count"]


class Meeting(BaseModel):
    room_code: str = Field(min_length=1, max_length=24)
    day_of_week: int = Field(ge=1, le=7)
    first_period: int = Field(ge=1, le=14)
    last_period: int = Field(ge=1, le=14)
    weeks: set[Annotated[int, Field(ge=1, le=30)]] = Field(min_length=1)
    teacher_nos: set[Annotated[str, Field(min_length=1, max_length=20)]] = Field(min_length=1)


def save(db, section_id, mid, body, actor):
    max_week = lock_term(db, section_id, exclusive=True)
    if max(body.weeks) > max_week or body.last_period < body.first_period:
        raise HTTPException(422, "INVALID_MEETING_RANGE")
    db.execute("""SELECT COUNT(*) AS periods FROM classroom c JOIN period_time p USING(campus_code)
                  JOIN section s ON s.section_id=%s WHERE c.room_code=%s AND c.is_active
                  AND c.seat_count>=s.capacity AND (NOT s.requires_multimedia OR c.has_multimedia)
                  AND p.period_no BETWEEN %s AND %s""",
               (section_id, body.room_code, body.first_period, body.last_period))
    if db.fetchone()["periods"] != body.last_period - body.first_period + 1:
        raise HTTPException(409, "INVALID_ROOM_OR_PERIOD")
    db.execute("SELECT teacher_no FROM section_teacher WHERE section_id=%s", (section_id,))
    if not body.teacher_nos <= {r["teacher_no"] for r in db.fetchall()}:
        raise HTTPException(409, "INVALID_MEETING_TEACHER")
    fields = (body.room_code, body.day_of_week, body.first_period, body.last_period)
    if mid is None:
        db.execute("""INSERT INTO schedule(room_code,day_of_week,first_period,last_period,section_id)
                      VALUES (%s,%s,%s,%s,%s)""", (*fields, section_id))
        mid = db.lastrowid
    else:
        db.execute("SELECT 1 FROM schedule WHERE schedule_id=%s AND section_id=%s AND active", (mid, section_id))
        if not db.fetchone():
            raise HTTPException(404, "MEETING_NOT_FOUND")
        db.execute("""UPDATE schedule SET room_code=%s,day_of_week=%s,first_period=%s,last_period=%s
                      WHERE schedule_id=%s""", (*fields, mid))
        db.execute("DELETE FROM schedule_week WHERE schedule_id=%s", (mid,))
        db.execute("DELETE FROM schedule_teacher WHERE schedule_id=%s", (mid,))
    db.executemany("INSERT INTO schedule_week VALUES (%s,%s)", [(mid,w) for w in sorted(body.weeks)])
    db.executemany("INSERT INTO schedule_teacher VALUES (%s,%s)", [(mid,t) for t in sorted(body.teacher_nos)])
    db.execute(f"""SELECT 1 FROM v_schedule_slot a WHERE a.schedule_id=%s AND {lunch_pair('a','a')}
                   LIMIT 1""", (mid,))
    if db.fetchone():
        raise HTTPException(409, "LUNCH_BREAK_CONFLICT")
    db.execute(f"""SELECT 1 FROM v_schedule_slot a JOIN v_schedule_slot b ON {SAME_DAY}
                   WHERE a.schedule_id=%s AND b.schedule_id<>a.schedule_id AND (
                     (a.room_code=b.room_code AND {OVERLAP}) OR ({PERSON_CONFLICT} AND (
                       a.section_id=b.section_id OR EXISTS (
                         SELECT 1 FROM section_class x JOIN section_class y USING(class_no)
                         WHERE x.section_id=a.section_id AND y.section_id=b.section_id)
                       OR EXISTS (SELECT 1 FROM schedule_teacher x JOIN schedule_teacher y USING(teacher_no)
                                  WHERE x.schedule_id=a.schedule_id AND y.schedule_id=b.schedule_id)
                       OR EXISTS (SELECT 1 FROM enrollment x JOIN enrollment y USING(student_no)
                                  WHERE x.section_id=a.section_id AND y.section_id=b.section_id
                                  AND x.state='ENROLLED' AND y.state='ENROLLED'
                                  AND NOT x.is_exempt AND NOT y.is_exempt)))) LIMIT 1""", (mid,))
    if db.fetchone():
        raise HTTPException(409, "TIMETABLE_CONFLICT")
    guard_meeting_change(db, mid)
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,'SAVE_MEETING','schedule',%s,'OK')""", (actor["account_id"], str(mid)))
    return {"data": {"schedule_id": mid}}


@router.post("/admin/sections/{section_id}/meetings", status_code=201)
def create(section_id: int, body: Meeting, admin: Scheduler, db: DB):
    return save(db, section_id, None, body, admin)


@router.put("/admin/sections/{section_id}/meetings/{schedule_id}")
def replace(section_id: int, schedule_id: int, body: Meeting, admin: Scheduler, db: DB):
    return save(db, section_id, schedule_id, body, admin)
