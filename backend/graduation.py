import json
import os
from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from redis import Redis

from .auth import require_role
from .db import DB

router = APIRouter(tags=["毕业设计"])
Student = Annotated[dict, Depends(require_role("STUDENT"))]
Teacher = Annotated[dict, Depends(require_role("TEACHER"))]
PENDING_TTL = 7 * 24 * 60 * 60
MATERIALS = ("task_doc", "proposal", "midterm_check", "defense_record", "thesis")
SELECTION_FIELDS = (
    "selection_id,student_no,topic_id,advisor_no,task_doc,proposal,midterm_check,"
    "defense_record,thesis,defense_score,confirmed_at"
)
CHANGE_FIELDS = (
    "change_id,selection_id,from_topic_id,to_topic_id,from_advisor_no,to_advisor_no,"
    "reason,state,from_vote,to_vote,from_voted_at,to_voted_at,requested_at,resolved_at,resolution_reason"
)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewTopic(Payload):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class NominationDecision(Payload):
    request_id: UUID
    decision: Literal["ACCEPT", "REJECT"]


Material = Annotated[str, Field(min_length=1, max_length=2048)]
Score = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]


class StudentMaterials(Payload):
    proposal: Material | None = None
    thesis: Material | None = None


class TeacherMaterials(Payload):
    task_doc: Material | None = None
    midterm_check: Material | None = None
    defense_record: Material | None = None
    defense_score: Score | None = None


class ChangeTopic(Payload):
    kind: Literal["TOPIC"]
    topic_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)


class ChangeAdvisor(Payload):
    kind: Literal["ADVISOR"]
    advisor_no: str = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=500)


class ChangeVote(Payload):
    decision: Literal["APPROVE", "REJECT"]


@lru_cache(maxsize=4)
def redis_client(url: str) -> Redis:
    return Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)


def pending_store() -> Redis:
    url = os.getenv("GRADUATION_REDIS_URL")
    if not url:
        raise HTTPException(503, "GRADUATION_PENDING_UNAVAILABLE")
    return redis_client(url)


def pending_prefix(teacher_no: str) -> str:
    return f"graduation:{os.environ['DB_NAME']}:{teacher_no.encode().hex()}:"


def pending_key(teacher_no: str, topic_id: int, student_no: str) -> str:
    return f"{pending_prefix(teacher_no)}{topic_id}:{student_no.encode().hex()}"


def topic(db, topic_id):
    db.execute("SELECT * FROM graduation_topic WHERE topic_id=%s", (topic_id,))
    row = db.fetchone()
    if row is None:
        raise HTTPException(404, "GRADUATION_TOPIC_NOT_FOUND")
    return row


def lock_student(db, student_no):
    db.execute("SELECT student_no FROM student WHERE student_no=%s FOR UPDATE", (student_no,))
    row = db.fetchone()
    if row is None:
        raise HTTPException(404, "STUDENT_NOT_FOUND")
    return row["student_no"]


def selection_for_student(db, student_no, *, lock=False):
    query = f"SELECT * FROM graduation_selection WHERE student_no=%s"
    db.execute(query + (" FOR UPDATE" if lock else ""), (student_no,))
    return db.fetchone()


def require_selection(row):
    if row is None:
        raise HTTPException(404, "GRADUATION_SELECTION_NOT_FOUND")
    return row


def selection_data(row):
    return {key: row[key] for key in SELECTION_FIELDS.split(",")}


@router.get("/graduation/topics")
def topics(account: Student, db: DB):
    db.execute("SELECT * FROM graduation_topic ORDER BY topic_id")
    return {"data": db.fetchall()}


@router.get("/teacher/graduation/topics")
def own_topics(account: Teacher, db: DB):
    db.execute("SELECT * FROM graduation_topic WHERE teacher_no=%s ORDER BY topic_id", (account["teacher_no"],))
    return {"data": db.fetchall()}


@router.post("/teacher/graduation/topics", status_code=201)
def create_topic(body: NewTopic, account: Teacher, db: DB):
    db.execute("INSERT INTO graduation_topic(teacher_no,title,description) VALUES (%s,%s,%s)",
               (account["teacher_no"], body.title, body.description))
    return {"data": topic(db, db.lastrowid)}


@router.put("/graduation/topics/{topic_id}/nomination")
def submit_nomination(topic_id: int, account: Student, db: DB):
    target = topic(db, topic_id)
    student_no = lock_student(db, account["student_no"])
    if selection_for_student(db, student_no):
        raise HTTPException(409, "GRADUATION_ALREADY_SELECTED")
    store = pending_store()
    key = pending_key(target["teacher_no"], topic_id, student_no)
    request_id = store.get(key)
    if request_id is None:
        request_id = str(uuid4())
        store.set(key, request_id, ex=PENDING_TTL)
    return {"data": {"request_id": request_id, "topic_id": topic_id}}


@router.get("/teacher/graduation/nominations")
def nominations(account: Teacher, db: DB):
    store = pending_store()
    prefix = pending_prefix(account["teacher_no"])
    keys = sorted(set(store.scan_iter(match=prefix + "*")))
    if not keys:
        return {"data": []}
    pending = []
    for key, request_id in zip(keys, store.mget(keys)):
        if request_id is None:
            continue
        topic_id, encoded_student = key[len(prefix):].split(":")
        pending.append({"request_id": request_id, "topic_id": int(topic_id),
                        "student_no": bytes.fromhex(encoded_student).decode()})
    if not pending:
        return {"data": []}
    student_nos = tuple({entry["student_no"] for entry in pending})
    db.execute("SELECT student_no FROM graduation_selection WHERE student_no IN %s", (student_nos,))
    selected = {row["student_no"] for row in db.fetchall()}
    return {"data": [entry for entry in pending if entry["student_no"] not in selected]}


@router.put("/teacher/graduation/topics/{topic_id}/nominations/{student_no}")
def decide_nomination(topic_id: int, student_no: str, body: NominationDecision, account: Teacher, db: DB):
    target = topic(db, topic_id)
    teacher_no = account["teacher_no"]
    if target["teacher_no"] != teacher_no:
        raise HTTPException(404, "GRADUATION_TOPIC_NOT_FOUND")
    student_no = lock_student(db, student_no)
    request_id = str(body.request_id)
    selected = selection_for_student(db, student_no)
    if selected:
        if (
            body.decision == "ACCEPT"
            and selected["confirmation_id"] == request_id
            and selected["topic_id"] == topic_id
        ):
            return {"data": {"selection_id": selected["selection_id"]}}
        raise HTTPException(409, "GRADUATION_ALREADY_SELECTED")

    store = pending_store()
    key = pending_key(teacher_no, topic_id, student_no)
    if store.get(key) != request_id:
        raise HTTPException(404, "GRADUATION_NOMINATION_NOT_FOUND")
    if body.decision == "REJECT":
        store.delete(key)
        return {"data": {"decision": "REJECT"}}

    # Leave the short-lived key until expiry so a failed SQL commit can be retried.
    # The teacher's list hides the key as soon as the successful selection commits.
    db.execute("""INSERT INTO graduation_selection(student_no,topic_id,advisor_no,confirmation_id)
                  VALUES (%s,%s,%s,%s)""", (student_no, topic_id, teacher_no, request_id))
    return {"data": {"selection_id": db.lastrowid}}


@router.get("/me/graduation")
def my_selection(account: Student, db: DB):
    row = selection_for_student(db, account["student_no"])
    return {"data": selection_data(row) if row else None}


@router.get("/teacher/graduation/selections")
def advisees(account: Teacher, db: DB):
    db.execute(f"SELECT {SELECTION_FIELDS} FROM graduation_selection WHERE advisor_no=%s ORDER BY selection_id",
               (account["teacher_no"],))
    return {"data": db.fetchall()}


def save_materials(db, row, fields):
    if fields:
        assignments = ",".join(f"{name}=%s" for name in fields)
        db.execute(f"UPDATE graduation_selection SET {assignments} WHERE selection_id=%s",
                   (*fields.values(), row["selection_id"]))
    return {"data": selection_data(row | fields)}


@router.patch("/me/graduation/materials")
def student_materials(body: StudentMaterials, account: Student, db: DB):
    row = require_selection(selection_for_student(db, account["student_no"], lock=True))
    return save_materials(db, row, body.model_dump(exclude_unset=True))


@router.patch("/teacher/graduation/selections/{selection_id}/materials")
def teacher_materials(selection_id: int, body: TeacherMaterials, account: Teacher, db: DB):
    db.execute("SELECT * FROM graduation_selection WHERE selection_id=%s AND advisor_no=%s FOR UPDATE",
               (selection_id, account["teacher_no"]))
    row = require_selection(db.fetchone())
    fields = body.model_dump(exclude_unset=True)
    if "defense_score" in fields:
        if fields["defense_score"] is None:
            raise HTTPException(422, "GRADUATION_SCORE_REQUIRED")
        db.execute("""UPDATE graduation_change SET state='CLOSED',resolved_at=UTC_TIMESTAMP(3),
                      resolution_reason='已完成答辩评分' WHERE pending_selection_id=%s""", (selection_id,))
    return save_materials(db, row, fields)


@router.post("/me/graduation/changes", status_code=201)
def submit_change(
    body: Annotated[ChangeTopic | ChangeAdvisor, Field(discriminator="kind")], account: Student, db: DB
):
    row = require_selection(selection_for_student(db, account["student_no"], lock=True))
    if row["defense_score"] is not None:
        raise HTTPException(409, "GRADUATION_ALREADY_SCORED")
    if isinstance(body, ChangeTopic):
        target = topic(db, body.topic_id)
        if target["topic_id"] == row["topic_id"]:
            raise HTTPException(409, "GRADUATION_CHANGE_NO_EFFECT")
        target_topic, target_advisor = target["topic_id"], target["teacher_no"]
    else:
        db.execute("SELECT teacher_no FROM teacher WHERE teacher_no=%s AND is_active=1", (body.advisor_no,))
        target = db.fetchone()
        if target is None:
            raise HTTPException(404, "TEACHER_NOT_FOUND")
        target_topic, target_advisor = row["topic_id"], target["teacher_no"]
        if target_advisor == row["advisor_no"]:
            raise HTTPException(409, "GRADUATION_CHANGE_NO_EFFECT")

    db.execute("SELECT change_id FROM graduation_change WHERE pending_selection_id=%s", (row["selection_id"],))
    if db.fetchone():
        raise HTTPException(409, "GRADUATION_CHANGE_PENDING")
    db.execute("""INSERT INTO graduation_change
                  (selection_id,from_topic_id,to_topic_id,from_advisor_no,to_advisor_no,reason)
                  VALUES (%s,%s,%s,%s,%s,%s)""",
               (row["selection_id"], row["topic_id"], target_topic, row["advisor_no"], target_advisor, body.reason))
    return {"data": {"change_id": db.lastrowid, "state": "PENDING"}}


@router.get("/me/graduation/changes")
def my_changes(account: Student, db: DB):
    row = selection_for_student(db, account["student_no"])
    if not row:
        return {"data": []}
    db.execute(f"""SELECT {CHANGE_FIELDS},archived_materials FROM graduation_change
                   WHERE selection_id=%s ORDER BY change_id DESC""", (row["selection_id"],))
    changes = db.fetchall()
    for change in changes:
        if change["archived_materials"] is not None:
            change["archived_materials"] = json.loads(change["archived_materials"])
    return {"data": changes}


@router.get("/teacher/graduation/changes")
def teacher_changes(account: Teacher, db: DB):
    teacher_no = account["teacher_no"]
    db.execute(f"""SELECT {CHANGE_FIELDS},student_no FROM graduation_change
                   JOIN graduation_selection USING (selection_id)
                   WHERE from_advisor_no=%s OR to_advisor_no=%s ORDER BY change_id DESC""", (teacher_no, teacher_no))
    return {"data": db.fetchall()}


def apply_change(db, selected, change):
    selection_id = selected["selection_id"]
    if change["from_topic_id"] == change["to_topic_id"]:
        db.execute("UPDATE graduation_selection SET advisor_no=%s WHERE selection_id=%s",
                   (change["to_advisor_no"], selection_id))
        return None
    archived = json.dumps({name: selected[name] for name in MATERIALS}, ensure_ascii=False)
    db.execute("""UPDATE graduation_selection SET topic_id=%s,advisor_no=%s,task_doc=NULL,
                  proposal=NULL,midterm_check=NULL,defense_record=NULL,thesis=NULL WHERE selection_id=%s""",
               (change["to_topic_id"], change["to_advisor_no"], selection_id))
    return archived


@router.put("/teacher/graduation/changes/{change_id}/decision")
def vote(change_id: int, body: ChangeVote, account: Teacher, db: DB):
    teacher_no = account["teacher_no"]
    db.execute("""SELECT selection_id FROM graduation_change WHERE change_id=%s
                  AND (from_advisor_no=%s OR to_advisor_no=%s)""", (change_id, teacher_no, teacher_no))
    request = db.fetchone()
    if not request:
        raise HTTPException(404, "GRADUATION_CHANGE_NOT_FOUND")
    # Scoring and all change decisions acquire the selection lock first.
    db.execute("SELECT * FROM graduation_selection WHERE selection_id=%s FOR UPDATE", (request["selection_id"],))
    selected = db.fetchone()
    db.execute("SELECT * FROM graduation_change WHERE change_id=%s FOR UPDATE", (change_id,))
    change = db.fetchone()
    is_source = change["from_advisor_no"] == teacher_no
    is_target = change["to_advisor_no"] == teacher_no
    previous_vote = change["from_vote"] if is_source else change["to_vote"]
    if previous_vote == body.decision:
        return {"data": {"change_id": change_id, "state": change["state"]}}
    if previous_vote or change["state"] != "PENDING" or selected["defense_score"] is not None:
        raise HTTPException(409, "GRADUATION_CHANGE_CLOSED")

    from_vote = body.decision if is_source else change["from_vote"]
    to_vote = body.decision if is_target else change["to_vote"]
    state, archived = "PENDING", None
    if body.decision == "REJECT":
        state = "REJECTED"
    elif from_vote == to_vote == "APPROVE":
        state = "APPROVED"
        archived = apply_change(db, selected, change)
    db.execute("""UPDATE graduation_change
                  SET from_vote=%s,to_vote=%s,
                      from_voted_at=IF(%s,UTC_TIMESTAMP(3),from_voted_at),
                      to_voted_at=IF(%s,UTC_TIMESTAMP(3),to_voted_at),
                      state=%s,archived_materials=%s,
                      resolved_at=CASE WHEN %s='PENDING' THEN NULL ELSE UTC_TIMESTAMP(3) END
                  WHERE change_id=%s""",
               (from_vote, to_vote, is_source, is_target, state, archived, state, change_id))
    return {"data": {"change_id": change_id, "state": state}}
