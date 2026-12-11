from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event

from backend import exam_corrections, exam_roster
from test_exam_writes import (
    API, TERM, apply, exam_sandbox, final_exam, grade, grade_setup, lab, monitors, ok,
    publish, rejects, review, sheet, slot, submit, write_schedule,
)


def correction_window(actor, start, end, *, term=TERM, period="FINAL"):
    return actor.put(f"{API}/admin/exam-grade-correction-windows/{term}/{period}",
                     json={"opens_at": start, "closes_at": end})


def correction_path(exam_id, enrollment_id):
    return f"{API}/teacher/exams/{exam_id}/grades/{enrollment_id}/corrections"


def correction_decision(admin, request_id, state="APPROVED"):
    return admin.patch(f"{API}/admin/exam-grade-corrections/{request_id}", json={"state": state})


def test_regular_correction_at_window_boundaries(lab):
    admin, teacher = lab.actor("exam-admin"), lab.actor("T-A")
    exam_id = final_exam(lab)
    scale = grade_setup(lab, final_corrections=False)
    lab.at("2026-12-22T09:00:00")
    grade_sheet = ok(sheet(teacher, exam_id, scale))
    for enrollment_id in (1, 2):
        ok(grade(teacher, exam_id, enrollment_id, total_score=60))
    body = {"score": {"total_score": 72}, "reason": "核对试卷后更正"}
    paths = [correction_path(exam_id, enrollment_id) for enrollment_id in (1, 2)]
    opens = "2026-12-22T09:00:00.001"
    closes = "2026-12-22T09:00:00.004"
    rejects(teacher.post(paths[0], json=body), 409, "EXAM_GRADE_CORRECTION_WINDOW_NOT_CONFIGURED")
    rejects(correction_window(teacher, opens, closes), 403, "FORBIDDEN")
    rejects(correction_window(admin, opens, opens), 422, "INVALID_INPUT")
    saved = ok(correction_window(admin, "2026-12-22T01:00:00.001+00:00", closes))
    assert datetime.fromisoformat(saved["opens_at"]) == datetime.fromisoformat(opens)
    assert ok(teacher.get(API + "/exam-grade-configuration"))["correction_windows"] == [saved]

    rejects(teacher.post(paths[0], json=body), 409, "EXAM_GRADE_CORRECTION_WINDOW_CLOSED")
    lab.at(opens)
    first = ok(teacher.post(paths[0], json=body), 201)
    lab.at("2026-12-22T09:00:00.003")
    second = ok(teacher.post(paths[1], json=body), 201)
    assert ok(correction_decision(admin, first["request_id"]))["grade"]["total_score"] == 72

    lab.at(closes)
    rejects(correction_decision(admin, second["request_id"]), 409, "EXAM_GRADE_CORRECTION_WINDOW_CLOSED")
    rejects(teacher.post(paths[0], json=body), 409, "EXAM_GRADE_CORRECTION_WINDOW_CLOSED")
    assert lab.sql("SELECT total_score,version_no FROM grade WHERE sheet_id=%s ORDER BY enrollment_id",
                   (grade_sheet["sheet_id"],)) == [(72, 2), (60, 1)]
    assert lab.sql("SELECT state FROM request WHERE request_id=%s", (second["request_id"],)) == [("PENDING",)]
    assert ok(correction_decision(admin, second["request_id"], "REJECTED"))["grade"]["total_score"] == 60


def prepare_final_follow_up(lab, when):
    admin, teacher, other, student = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B", "S1"))
    regular = final_exam(lab)
    scale = grade_setup(lab, final_corrections=False)
    ok(apply(student, regular), 201)
    ok(review(admin, 1, "FINAL"))
    lab.at("2026-12-22T09:00:00")
    ok(sheet(teacher, regular, scale))
    ok(grade(teacher, regular, 1, grade_flag="DEFERRED"))
    ok(grade(teacher, regular, 2, total_score=65))
    ok(grade(other, regular, 3, total_score=85))
    assert ok(submit(teacher, regular))["state"] == "PUBLISHED"
    lab.at("2027-02-25T09:00:00")
    follow_up = ok(write_schedule(teacher, [(1, "A101"), (2, "A101")],
                                  kind="FOLLOW_UP", when=when))["exam_id"]
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    return regular, follow_up


def test_final_follow_up_release_uses_origin_term_and_the_correction_cutoff(lab):
    admin = lab.actor("exam-admin")
    opens = "2026-12-22T00:00:00"
    cutoff = "2027-03-02T10:00:00"
    ends = "2027-03-02T11:00:00"
    _, follow_up = prepare_final_follow_up(lab, ("2027-03-02T09:00:00", ends))
    ok(correction_window(admin, opens, "2027-02-24T10:00:00", term="2026-2027-2"))
    rejects(publish(admin, follow_up), 409, "EXAM_GRADE_CORRECTION_WINDOW_NOT_CONFIGURED")
    ok(correction_window(admin, opens, cutoff))

    lab.at("2027-03-02T09:59:59.999")
    rejects(publish(admin, follow_up), 409, "ORIGINAL_CORRECTION_WINDOW_OPEN")
    lab.at(cutoff)
    rejects(publish(admin, follow_up), 409, "FOLLOW_UP_BEFORE_CORRECTION_WINDOW_END")
    ok(admin.patch(f"{API}/admin/exams/{follow_up}/time", json=slot(cutoff, ends)))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"
    rejects(admin.patch(f"{API}/admin/exams/{follow_up}/time", json=slot("2027-03-02T09:59:59.999", ends)),
            409, "FOLLOW_UP_BEFORE_CORRECTION_WINDOW_END")

    later = "2027-03-02T12:00:00"
    rejects(correction_window(admin, opens, later), 409, "EXAM_GRADE_CORRECTION_WINDOW_LOCKED")
    ok(admin.post(f"{API}/admin/exams/{follow_up}/unpublish"))
    rejects(correction_window(admin, opens, later), 409, "EXAM_GRADE_CORRECTION_WINDOW_LOCKED")


def test_final_follow_up_release_waits_for_an_in_progress_regular_correction(lab, monkeypatch):
    admin, teacher = lab.actor("exam-admin"), lab.actor("T-A")
    cutoff = "2027-02-25T09:30:00"
    regular, follow_up = prepare_final_follow_up(lab, ("2027-03-02T09:00:00", "2027-03-02T11:00:00"))
    ok(correction_window(admin, "2026-12-22T00:00:00", cutoff))
    proposed = {"score": {"total_score": 75}, "reason": "补登核对后的期末试卷分数"}
    request = ok(teacher.post(correction_path(regular, 2), json=proposed), 201)
    approving = Event()
    publishing = Event()
    finish_approval = Event()
    correction_time = exam_corrections._correction_time
    regular_exam = exam_roster.regular_exam

    def pause_approval(db, context):
        now = correction_time(db, context)
        approving.set()
        assert finish_approval.wait(10)
        return now

    def observe_publication(db, term, course, period, *, lock=False):
        if lock:
            publishing.set()
        return regular_exam(db, term, course, period, lock=lock)

    monkeypatch.setattr(exam_corrections, "_correction_time", pause_approval)
    monkeypatch.setattr(exam_roster, "regular_exam", observe_publication)
    with ThreadPoolExecutor(max_workers=2) as pool:
        approval = pool.submit(correction_decision, admin, request["request_id"])
        try:
            assert approving.wait(10)
            lab.at(cutoff)
            publication = pool.submit(publish, admin, follow_up)
            assert publishing.wait(10)
            assert not publication.done()
        finally:
            finish_approval.set()
        assert ok(approval.result(timeout=10))["grade"]["total_score"] == 75
        rejects(publication.result(timeout=10), 409, "EXAM_CANDIDATE_INELIGIBLE")

    ok(teacher.delete(f"{API}/teacher/exams/{follow_up}/candidates/2"))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"
