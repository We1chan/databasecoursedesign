from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pymysql
import pytest

from backend.db import transaction
from backend.graduation import pending_key


API = "/api/v1"
ME = API + "/me/graduation"
TOPICS = API + "/graduation/topics"
TEACHER = API + "/teacher/graduation"


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


def submit(student, topic_id):
    return data(student.put(f"{TOPICS}/{topic_id}/nomination"))["request_id"]


def decide(teacher, request_id, topic_id=1, student_no="S1", decision="ACCEPT"):
    return teacher.put(f"{TEACHER}/topics/{topic_id}/nominations/{student_no}",
                       json={"request_id": request_id, "decision": decision})


def selection_count():
    with transaction() as db:
        db.execute("SELECT COUNT(*) AS n FROM graduation_selection")
        return db.fetchone()["n"]


def apply(student, **target):
    return student.post(ME + "/changes", json={"reason": "调整毕设计划", **target})


def vote(teacher, change_id, decision="APPROVE"):
    return teacher.put(f"{TEACHER}/changes/{change_id}/decision", json={"decision": decision})


def update(teacher, selection_id, **fields):
    return teacher.patch(f"{TEACHER}/selections/{selection_id}/materials", json=fields)


def test_mutual_selection_and_database_constraints(redis_store, client):
    student, first, second = client("S1"), client("T1"), client("T2")
    created = data(first.post(TEACHER + "/topics", json={"title": "实验室预约"}), 201)
    assert created["teacher_no"] == "T1"
    assert len([row for row in data(student.get(TOPICS)) if row["teacher_no"] == "T1"]) == 3
    assert len(data(first.get(TEACHER + "/topics"))) == 3
    assert student.post(TEACHER + "/topics", json={"title": "越权出题"}).status_code == 403

    rejected = submit(student, 1)
    assert submit(student, 1) == rejected
    assert data(first.get(TEACHER + "/nominations")) == [
        {"request_id": rejected, "topic_id": 1, "student_no": "S1"}
    ]
    assert data(second.get(TEACHER + "/nominations")) == []
    assert decide(second, rejected).status_code == 404
    assert selection_count() == 0
    print("首次提交待确认，MySQL 选题记录 = 0")
    assert data(decide(first, rejected, decision="REJECT"))["decision"] == "REJECT"
    assert data(first.get(TEACHER + "/nominations")) == []
    assert selection_count() == 0
    print("教师拒绝，MySQL 选题记录 = 0")
    assert decide(first, rejected).status_code == 404

    expired = submit(student, 2)
    assert redis_store.expire(pending_key("T1", 2, "S1"), 0)
    assert decide(first, expired, topic_id=2).status_code == 404
    assert selection_count() == 0

    request_id = submit(student, 1)
    assert request_id != rejected
    accepted = data(decide(first, request_id))
    assert data(decide(first, request_id)) == accepted
    assert decide(first, request_id, topic_id=2).status_code == 409
    assert data(first.get(TEACHER + "/nominations")) == []
    assert selection_count() == 1
    print("教师接受并重复确认，MySQL 选题记录 = 1")
    assert student.put(f"{TOPICS}/2/nomination").status_code == 409
    with transaction() as db:
        with pytest.raises(pymysql.IntegrityError) as duplicate:
            db.execute("""INSERT INTO graduation_selection(student_no,topic_id,advisor_no,confirmation_id)
                          VALUES ('S1',2,'T1',%s)""", (str(uuid4()),))
        assert duplicate.value.args[0] == 1062
        with pytest.raises(pymysql.OperationalError) as invalid_score:
            db.execute("UPDATE graduation_selection SET defense_score=101")
        assert invalid_score.value.args[0] == 3819
        print(f"MySQL 拒绝重复学生和越界评分，错误号 {duplicate.value.args[0]}、{invalid_score.value.args[0]}")


def test_material_roles_and_advisor_handover(redis_store, client):
    student, first, second, other = (client(identity) for identity in ("S1", "T1", "T2", "T3"))
    selection_id = data(decide(first, submit(student, 1)))["selection_id"]
    assert student.patch(ME + "/materials", json={"defense_score": 90}).status_code == 422
    assert update(first, selection_id, thesis="wrong.pdf").status_code == 422
    data(student.patch(ME + "/materials", json={"proposal": "proposal.pdf", "thesis": "thesis.pdf"}))
    data(update(first, selection_id, task_doc="task.pdf", midterm_check="midterm.pdf", defense_record="defense.pdf"))
    assert update(second, selection_id, task_doc="wrong.pdf").status_code == 404
    assert data(client("S2").get(ME)) is None

    change_id = data(apply(student, kind="ADVISOR", advisor_no="T2"), 201)["change_id"]
    assert apply(student, kind="TOPIC", topic_id=2).status_code == 409
    teacher_request, = data(second.get(TEACHER + "/changes"))
    assert (teacher_request["change_id"], teacher_request["student_no"]) == (change_id, "S1")
    assert data(other.get(TEACHER + "/changes")) == []
    assert vote(other, change_id).status_code == 404
    assert data(vote(second, change_id))["state"] == "PENDING"
    pending, = data(student.get(ME + "/changes"))
    assert pending["from_voted_at"] is None
    assert pending["to_vote"] == "APPROVE"
    assert pending["to_voted_at"] is not None
    assert pending["resolved_at"] is None
    assert data(vote(second, change_id))["state"] == "PENDING"
    assert data(student.get(ME + "/changes"))[0]["to_voted_at"] == pending["to_voted_at"]
    assert data(student.get(ME))["advisor_no"] == "T1"
    assert data(vote(first, change_id))["state"] == "APPROVED"
    approved, = data(student.get(ME + "/changes"))
    assert approved["from_vote"] == "APPROVE"
    assert approved["from_voted_at"] == approved["resolved_at"]
    assert approved["to_voted_at"] == pending["to_voted_at"]
    selected = data(student.get(ME))
    assert (selected["topic_id"], selected["advisor_no"]) == (1, "T2")
    for field in ("task_doc", "proposal", "midterm_check", "defense_record", "thesis"):
        assert selected[field].endswith(".pdf")
    assert update(first, selection_id, defense_score=85).status_code == 404
    assert data(first.get(TEACHER + "/selections")) == []
    assert data(update(second, selection_id, defense_score=0))["defense_score"] == 0
    assert data(student.get(ME))["defense_score"] == 0
    assert apply(student, kind="TOPIC", topic_id=2).status_code == 409


def test_topic_change_rejection_archive_and_single_approval(redis_store, client):
    student, first, second = (client(identity) for identity in ("S1", "T1", "T2"))
    selected = data(decide(first, submit(student, 1)))["selection_id"]
    data(student.patch(ME + "/materials", json={"proposal": "old.pdf"}))
    data(update(first, selected, task_doc="old-task.pdf"))

    rejected = data(apply(student, kind="TOPIC", topic_id=3), 201)["change_id"]
    assert data(vote(first, rejected))["state"] == "PENDING"
    assert data(vote(second, rejected, "REJECT"))["state"] == "REJECTED"
    assert data(student.get(ME))["proposal"] == "old.pdf"

    cross = data(apply(student, kind="TOPIC", topic_id=3), 201)["change_id"]
    assert data(vote(first, cross))["state"] == "PENDING"
    assert data(vote(second, cross))["state"] == "APPROVED"
    current = data(student.get(ME))
    assert (current["selection_id"], current["topic_id"], current["advisor_no"]) == (selected, 3, "T2")
    assert current["proposal"] is None and current["task_doc"] is None
    archived = data(student.get(ME + "/changes"))[0]["archived_materials"]
    assert archived["proposal"] == "old.pdf" and archived["task_doc"] == "old-task.pdf"
    print("换题后，原题材料可查，新题材料为空，学生仍只有 1 条当前选题")

    own = data(apply(student, kind="TOPIC", topic_id=2), 201)["change_id"]
    assert data(vote(second, own))["state"] == "PENDING"
    assert data(vote(first, own))["state"] == "APPROVED"
    same_teacher = data(apply(student, kind="TOPIC", topic_id=1), 201)["change_id"]
    assert data(vote(first, same_teacher))["state"] == "APPROVED"
    latest = data(student.get(ME + "/changes"))[0]
    assert latest["from_voted_at"] == latest["to_voted_at"] == latest["resolved_at"]
    assert latest["resolved_at"] is not None
    assert selection_count() == 1


def test_concurrent_confirmations_and_scoring(redis_store, client):
    student, first, second = (client(identity) for identity in ("S1", "T1", "T2"))
    first_request, second_request = submit(student, 1), submit(student, 3)
    gate = Barrier(2)

    def confirm(arguments):
        gate.wait(timeout=5)
        teacher, request_id, topic_id = arguments
        return decide(teacher, request_id, topic_id=topic_id)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(confirm, [(first, first_request, 1), (second, second_request, 3)]))
    assert sorted(result.status_code for result in results) == [200, 409]
    assert selection_count() == 1

    row = data(student.get(ME))
    current, incoming = (first, second) if row["advisor_no"] == "T1" else (second, first)
    new_advisor = "T2" if row["advisor_no"] == "T1" else "T1"
    change_id = data(apply(student, kind="ADVISOR", advisor_no=new_advisor), 201)["change_id"]
    assert data(vote(current, change_id))["state"] == "PENDING"
    gate.reset()

    def score():
        gate.wait(timeout=5)
        return update(current, row["selection_id"], defense_score="85.50")

    def approve():
        gate.wait(timeout=5)
        return vote(incoming, change_id)

    with ThreadPoolExecutor(2) as pool:
        score_future = pool.submit(score)
        approval_future = pool.submit(approve)
        scoring, approval = score_future.result(), approval_future.result()

    final = data(student.get(ME))
    change = data(student.get(ME + "/changes"))[0]
    if scoring.status_code == 200:
        assert approval.status_code == 409
        assert (final["advisor_no"], final["defense_score"]) == (row["advisor_no"], 85.5)
        assert (change["state"], change["resolution_reason"]) == ("CLOSED", "已完成答辩评分")
        assert apply(student, kind="ADVISOR", advisor_no=new_advisor).status_code == 409
    else:
        assert scoring.status_code == 404
        assert data(approval)["state"] == "APPROVED"
        assert (final["advisor_no"], final["defense_score"]) == (new_advisor, None)


def test_scoring_closes_pending_change(redis_store, client):
    student, first, second = (client(identity) for identity in ("S1", "T1", "T2"))
    selection_id = data(decide(first, submit(student, 1)))["selection_id"]
    change_id = data(apply(student, kind="TOPIC", topic_id=3), 201)["change_id"]
    assert data(vote(first, change_id))["state"] == "PENDING"
    pending, = data(student.get(ME + "/changes"))
    assert pending["from_voted_at"] is not None
    assert update(first, selection_id, defense_score=101).status_code == 422
    assert data(update(first, selection_id, defense_score=85))["defense_score"] == 85
    assert update(first, selection_id, defense_score=None).status_code == 422
    assert vote(second, change_id).status_code == 409
    row = data(student.get(ME))
    assert (row["topic_id"], row["advisor_no"], row["defense_score"]) == (1, "T1", 85)
    change = data(student.get(ME + "/changes"))[0]
    assert (change["state"], change["resolution_reason"]) == ("CLOSED", "已完成答辩评分")
    assert change["from_voted_at"] == pending["from_voted_at"]
    assert change["to_voted_at"] is None
