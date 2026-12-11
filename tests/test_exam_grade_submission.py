from datetime import datetime

from test_exam_writes import API, exam_sandbox, final_exam, grade, grade_setup, lab, ok, rejects, sheet, submit


def test_cannot_open_sheet_before_exam_end(lab):
    exam_id = final_exam(lab)
    teacher, admin = lab.actor("T-A"), lab.actor("exam-admin")
    scale = grade_setup(lab)

    lab.at("2026-12-21T10:59:59.999")
    rejects(sheet(teacher, exam_id, scale), 409, "EXAM_NOT_FINISHED")
    assert lab.sql("SELECT COUNT(*) FROM grade_sheet WHERE exam_id=%s", (exam_id,)) == [(0,)]

    ok(admin.patch(f"{API}/admin/exams/{exam_id}/time", json={
        "starts_at": "2026-12-21T09:00:00", "ends_at": "2026-12-21T11:30:00",
    }))
    lab.at("2026-12-21T11:29:59.999")
    rejects(sheet(teacher, exam_id, scale), 409, "EXAM_NOT_FINISHED")
    lab.at("2026-12-21T11:30:00")
    assert ok(sheet(teacher, exam_id, scale))["state"] == "DRAFT"


def enter_scores(lab, exam_id):
    a, b = lab.actor("T-A"), lab.actor("T-B")
    for teacher, enrollment_id, score in ((a, 1, 81), (a, 2, 92), (b, 3, 73)):
        ok(grade(teacher, exam_id, enrollment_id, total_score=score))


def test_teacher_submits_without_administrator_review(lab):
    exam_id = final_exam(lab)
    a, b, student = lab.actor("T-A"), lab.actor("T-B"), lab.actor("S1")
    scale = grade_setup(lab)
    lab.at("2026-12-22T09:00:00")
    sheet_id = ok(sheet(a, exam_id, scale))["sheet_id"]

    rejects(submit(a, exam_id), 409, "EXAM_GRADES_INCOMPLETE")
    enter_scores(lab, exam_id)
    assert ok(student.get(API + "/me/exam-grades")) == []
    saved = ok(submit(b, exam_id))
    assert saved["state"] == "PUBLISHED"
    assert datetime.fromisoformat(saved["published_at"]) == datetime.fromisoformat(saved["submitted_at"])
    assert [(row["exam_id"], row["total_score"]) for row in ok(student.get(API + "/me/exam-grades"))] == [
        (exam_id, 81),
    ]

    lab.at("2026-12-27T18:00:00")
    assert ok(submit(a, exam_id)) == saved
    assert lab.sql("SELECT action_type FROM grade_sheet_log WHERE sheet_id=%s ORDER BY log_id", (sheet_id,)) == [
        ("SUBMIT",), ("PUBLISH",),
    ]
    assert lab.actor("exam-admin").patch(f"{API}/admin/exams/{exam_id}/grade-sheet",
                                        json={"action": "RETURN"}).status_code == 405
    rejects(grade(a, exam_id, 1, total_score=82), 409, "EXAM_GRADE_SHEET_NOT_EDITABLE")


def test_teacher_can_complete_publication_of_a_legacy_submission(lab):
    exam_id = final_exam(lab)
    teacher, admin, student = lab.actor("T-A"), lab.actor("exam-admin"), lab.actor("S1")
    scale = grade_setup(lab)
    lab.at("2026-12-22T09:00:00")
    sheet_id = ok(sheet(teacher, exam_id, scale))["sheet_id"]
    enter_scores(lab, exam_id)

    legacy_submission = datetime(2026, 12, 22, 10)
    lab.sql("UPDATE grade_sheet SET state='SUBMITTED',submitted_at=%s WHERE sheet_id=%s",
            (legacy_submission, sheet_id))
    lab.sql("""INSERT INTO grade_sheet_log(sheet_id,actor_id,action_type,acted_at)
               SELECT %s,account_id,'SUBMIT',%s FROM user_account WHERE login_name='T-A'""",
            (sheet_id, legacy_submission))
    assert ok(student.get(API + "/me/exam-grades")) == []
    lab.at("2026-12-28T09:00:00")
    assert ok(admin.get(f"{API}/admin/exams/{exam_id}/grade-sheet"))["sheet"]["state"] == "SUBMITTED"
    saved = ok(submit(teacher, exam_id))
    assert saved["state"] == "PUBLISHED"
    assert datetime.fromisoformat(saved["submitted_at"]) == legacy_submission
    assert ok(student.get(API + "/me/exam-grades"))[0]["total_score"] == 81
    assert lab.sql("SELECT action_type FROM grade_sheet_log WHERE sheet_id=%s ORDER BY log_id", (sheet_id,)) == [
        ("SUBMIT",), ("PUBLISH",),
    ]
