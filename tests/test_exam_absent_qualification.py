from test_exam_writes import (
    API, COURSE, TERM, exam_sandbox, final_exam, grade_setup, lab, monitors, ok, publish,
    rejects, write_schedule,
)


def publish_result_fixture(lab, scale_id, published_at, results, *, exam_id=None, section_id=None):
    sheet_id = lab.sql(
        """INSERT INTO grade_sheet(exam_id,section_id,window_id,scale_id,state,submitted_at,published_at)
           SELECT %s,%s,window_id,%s,'PUBLISHED',%s,%s
           FROM grade_input_window WHERE term_code=%s AND attempt_kind='REGULAR'""",
        (exam_id, section_id, scale_id, published_at, published_at, TERM),
    )
    for enrollment_id, flag, score in results:
        lab.sql(
            """INSERT INTO grade(sheet_id,enrollment_id,grade_flag,total_score,rule_id,gpa_snapshot,
                                 credits_snapshot,hours_snapshot,nature_snapshot)
               SELECT %s,e.enrollment_id,%s,%s,r.rule_id,r.gpa,c.credits,c.total_hours,c.course_category
               FROM enrollment e JOIN teaching_section s USING (section_id) JOIN course c USING (course_code)
               LEFT JOIN gpa_rule r ON r.scale_id=%s AND %s BETWEEN r.min_score AND r.max_score
               WHERE e.enrollment_id=%s""",
            (sheet_id, flag, score, scale_id, score, enrollment_id),
        )


def follow_up_roster(teacher, period):
    return [
        (candidate["enrollment_id"], candidate["participation_kind"])
        for candidate in ok(teacher.get(
            f"{API}/teacher/exam-courses/{COURSE}/roster",
            params={"term": TERM, "exam_period": period, "attempt_kind": "FOLLOW_UP"},
        ))["candidates"]
    ]


def test_final_absence_uses_the_published_course_outcome(lab):
    admin, teacher_a, teacher_b = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B"))
    regular = final_exam(lab)
    scale_id = grade_setup(lab)
    publish_result_fixture(lab, scale_id, "2026-12-22 09:00:00",
                           [(1, "ABSENT", None), (2, "ABSENT", None), (3, "ABSENT", None)],
                           exam_id=regular)
    publish_result_fixture(lab, scale_id, "2027-02-24 09:00:00",
                           [(1, "ABSENT", None), (2, "NORMAL", 86)], section_id=1)

    lab.at("2027-02-25T09:30:00")
    assert follow_up_roster(teacher_a, "FINAL") == [(1, "MAKEUP")]
    assert follow_up_roster(teacher_b, "FINAL") == []
    when = ("2027-03-02T09:00:00", "2027-03-02T11:00:00")
    follow_up = ok(write_schedule(teacher_a, [(1, "A101")], kind="FOLLOW_UP", when=when))["exam_id"]
    rejects(write_schedule(teacher_a, [(2, "A101")], kind="FOLLOW_UP"), 409, "EXAM_CANDIDATE_INELIGIBLE")
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    rejects(publish(admin, follow_up), 409, "FINAL_COURSE_RESULTS_PENDING")

    publish_result_fixture(lab, scale_id, "2027-02-25 09:30:00", [(3, "NORMAL", 65)], section_id=2)
    assert follow_up_roster(teacher_b, "FINAL") == [(3, "MAKEUP")]
    assert ok(write_schedule(teacher_b, [(3, "A102")], kind="FOLLOW_UP"))["exam_id"] == follow_up
    ok(monitors(admin, follow_up, [("T-C", "A101"), ("T-B", "A102")]))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"


def test_midterm_absence_does_not_enter_the_follow_up_roster(lab):
    admin, teacher_a, teacher_b = (lab.actor(role) for role in ("exam-admin", "T-A", "T-B"))
    lab.at("2026-11-03T09:00:00")
    when = ("2026-11-04T09:00:00", "2026-11-04T11:00:00")
    regular = ok(write_schedule(teacher_a, [(1, "A101"), (2, "A101")],
                                period="MIDTERM", when=when))["exam_id"]
    ok(write_schedule(teacher_b, [(3, "A102")], period="MIDTERM"))
    ok(monitors(admin, regular, [("T-C", "A101"), ("T-B", "A102")]))
    ok(publish(admin, regular))
    lab.sql(
        """INSERT INTO deferral_req(enrollment_id,exam_period,reason,evidence_ref,requested_at,
                                    state,reviewed_by,reviewed_at)
           VALUES (1,'MIDTERM','Fixture reason','fixture/proof','2026-11-03 09:00',
                   'APPROVED',1,'2026-11-03 09:01')""",
    )

    scale_id = grade_setup(lab, final_corrections=False)
    ok(admin.put(f"{API}/admin/exam-grade-windows/{TERM}/REGULAR", json={
        "opens_at": "2026-11-04T11:00:00", "closes_at": "2026-11-06T18:00:00",
    }))
    publish_result_fixture(lab, scale_id, "2026-11-05 09:00:00",
                           [(1, "DEFERRED", None), (2, "ABSENT", None), (3, "NORMAL", 65)],
                           exam_id=regular)
    lab.at("2026-11-05T10:00:00")
    assert follow_up_roster(teacher_a, "MIDTERM") == [(1, "DEFERRED")]
    assert follow_up_roster(teacher_b, "MIDTERM") == []
    when = ("2026-11-11T09:00:00", "2026-11-11T11:00:00")
    follow_up = ok(write_schedule(teacher_a, [(1, "A101")], period="MIDTERM",
                                  kind="FOLLOW_UP", when=when))["exam_id"]
    rejects(write_schedule(teacher_a, [(2, "A101")], period="MIDTERM", kind="FOLLOW_UP"),
            409, "EXAM_CANDIDATE_INELIGIBLE")
    ok(monitors(admin, follow_up, [("T-C", "A101")]))
    assert ok(publish(admin, follow_up))["state"] == "PUBLISHED"
