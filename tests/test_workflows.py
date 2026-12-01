"""Integration tests for the five modules in the second-stage design."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from decimal import Decimal
import json
from threading import Barrier
import unittest

from mysql.connector import Error

from accounts import add_student_account, authenticate, change_password, lock_account, set_role
from academic import (
    add_academic_unit, add_course, add_period, add_term, adjust_selection, apply_phone_change,
    assign_co_lead, change_selection, close_main_round, create_offering, import_students,
    open_round, record_academic_change, replace_plan_courses, request_phone_change,
    schedule_section, student_profile, student_selections, student_timetable, teacher_roster, teacher_timetable,
)
from database import Rejected, connect, rows, sandbox, value
from evaluations import (
    finish_evaluation, open_evaluation, pending_evaluations, submit_evaluation, teacher_results,
)
from exams import approve_deferral, publish_exam, request_deferral, student_exams, teacher_invigilation
from fixtures import (
    ADD_DROP_TIME, ADMIN, ADMITTED_ON, AFTER_EVAL, ALICE, BOB, CHEN, EVAL_TIME,
    GRADE_TIME, MAIN_TIME, NEXT_TERM, OTHER_TEACHER, TEACHER, TERM, THIRD_TEACHER,
    admission_rows, seed_reference, seed_sections, student_accounts, student_no,
)
from grades import (
    approve_correction, configure_grades, open_grade_sheet, program_plan, program_progress, published_grades,
    request_correction, review_sheet, save_grades, submit_grades, teacher_grades,
)


MAIN_START = datetime(2026, 9, 3)
MAIN_END = datetime(2026, 9, 10)
ADD_DROP_START = datetime(2026, 9, 17)
ADD_DROP_END = datetime(2026, 9, 22)
EXAM_START = datetime(2027, 1, 4, 1)
EXAM_END = datetime(2027, 1, 4, 3)
GRADE_OPEN = datetime(2027, 1, 5)
GRADE_CLOSE = datetime(2027, 1, 15)
EVAL_OPEN = datetime(2026, 12, 5)
EVAL_CLOSE = datetime(2026, 12, 20)


def numeric(enrollment_id, regular, final):
    return enrollment_id, {"平时": regular, "期末": final}, None, "NORMAL"


class Workflows(unittest.TestCase):
    def setUp(self):
        self.cn = self.enterContext(sandbox())
        seed_reference(self.cn)
        self.fixture = admission_rows()
        self.batch, self.is_new_batch = import_students(self.cn, ADMIN, "ADMISSION-2026", self.fixture)
        student_accounts(self.cn)
        seed_sections(self.cn)

    def data(self, sql, args=()):
        with self.cn.cursor(dictionary=True, buffered=True) as cur:
            return rows(cur, sql, args)

    def scalar(self, sql, args=()):
        with self.cn.cursor(dictionary=True, buffered=True) as cur:
            return value(cur, sql, args)

    def execute(self, sql, args=()):
        with self.cn.cursor() as cur:
            cur.execute(sql, args)

    def reject(self, code, operation, *args, **kwargs):
        with self.assertRaisesRegex(Rejected, f"^{code}$"):
            operation(self.cn, *args, **kwargs)

    def schedule(self, section, room, day, periods=(1, 1), weeks=frozenset({1, 2, 3})):
        return schedule_section(self.cn, ADMIN, section, room, day, periods, weeks)

    def standard_schedules(self, *, coincident=False):
        self.schedule(1, "R1", 1)
        self.schedule(2, "R2", 1 if coincident else 2)
        self.schedule(3, "R2", 4)
        self.schedule(4, "R2", 3, (2, 2))
        self.schedule(5, "R2", 5)
        self.schedule(8, "R3", 1, (2, 2))

    def main_round(self, sections, **kwargs):
        return open_round(self.cn, ADMIN, TERM, "正选", "MAIN", MAIN_START,
                          MAIN_END, sections, **kwargs)

    def choose(self, account, round_id, section, **kwargs):
        return change_selection(self.cn, account, round_id, section, MAIN_TIME, **kwargs)[0]

    def program_credits(self, account):
        plan = program_progress(self.cn, account)
        return plan["earned_credits"], plan["required_credits"]

    def section_count(self, section_id):
        counters = self.data(
            """SELECT s.enrolled_count,COUNT(e.enrollment_id) AS actual FROM section s
               LEFT JOIN enrollment e ON e.section_id=s.section_id AND e.state IN ('ENROLLED','COMPLETED')
               WHERE s.section_id=%s GROUP BY s.section_id""",
            (section_id,),
        )[0]
        self.assertEqual(counters["enrolled_count"], counters["actual"])
        return counters["actual"]

    def parallel_choices(self, requests, round_id):
        barrier = Barrier(len(requests), timeout=15)

        # Resolve the schema once before opening concurrent independent connections.
        database = self.cn.database

        def worker(entry):
            account, section = entry
            with connect(database) as cn:
                barrier.wait()
                try:
                    return change_selection(cn, account, round_id, section, MAIN_TIME)[1]
                except Rejected as error:
                    return str(error)

        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            return list(pool.map(worker, requests))

    def test_s_admission_replay_and_atomic_failure(self):
        """S06 | 新生导入幂等、同批异内容冲突、外键错误整批回滚"""
        self.assertTrue(self.is_new_batch)
        self.assertEqual(import_students(self.cn, ADMIN, "ADMISSION-2026", list(reversed(self.fixture))),
                         (self.batch, False))
        self.reject("IMPORT_CONTENT_CHANGED", import_students, ADMIN, "ADMISSION-2026", self.fixture[:-1])
        self.reject("DUPLICATE_IMPORT_STUDENT", import_students, ADMIN, "duplicate", self.fixture[:1] * 2)
        with self.assertRaises(Error) as invalid:
            import_students(self.cn, ADMIN, "invalid", [
                ("2026000061", "虚构学生甲", "2026010004", ADMITTED_ON),
                ("2026000062", "虚构学生乙", "9999999999", ADMITTED_ON),
            ], classes=[("2026010004", "CS01", 2026, "虚构新班")])
        self.assertEqual(invalid.exception.errno, 1452)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM student"), 20)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM admin_class WHERE class_no='2026010004'"), 0)
        self.assertEqual(self.scalar("SELECT state FROM import_batch WHERE source_batch_no='invalid'"), "FAILED")
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM import_batch"), 2)
        self.assertEqual(
            [r["result_code"] for r in self.data(
                "SELECT result_code FROM operation_log WHERE action_code='IMPORT_STUDENTS' ORDER BY log_id")],
            ["OK", "SQL_1452"],
        )
        new_student = [("2026000061", "虚构学生甲", "2026010004", ADMITTED_ON)]
        new_class = [("2026010004", "CS01", 2026, "虚构新班")]
        class_batch, created = import_students(self.cn, ADMIN, "NEW-CLASS", new_student, classes=new_class)
        self.assertTrue(created)
        self.assertEqual(import_students(self.cn, ADMIN, "NEW-CLASS", new_student, classes=new_class),
                         (class_batch, False))
        self.assertEqual(self.scalar("""SELECT c.class_name FROM student s JOIN admin_class c
                                        ON c.class_no=s.class_no WHERE s.student_no='2026000061'"""),
                         "虚构新班")

    def test_s_profile_scope_staleness_and_history(self):
        """S01/S02/S05/S07 | 本人学籍、资料审批和管理员直接办理异动"""
        self.assertEqual(student_profile(self.cn, ALICE)["student_no"], student_no(ALICE))
        self.assertEqual(student_profile(self.cn, ALICE)["changes"], [])
        self.reject("FORBIDDEN", student_profile, OTHER_TEACHER)
        first = request_phone_change(self.cn, ALICE, b"fixture-sealed-first")
        stale = request_phone_change(self.cn, ALICE, b"fixture-sealed-stale")
        self.reject("FORBIDDEN", apply_phone_change, OTHER_TEACHER, first)
        self.assertIsNone(self.scalar("SELECT phone_cipher FROM student WHERE student_no=%s",
                                      (student_no(ALICE),)))
        self.assertTrue(apply_phone_change(self.cn, ADMIN, first))
        self.assertFalse(apply_phone_change(self.cn, ADMIN, first))
        self.reject("STALE_PROFILE", apply_phone_change, ADMIN, stale)
        self.assertEqual(student_profile(self.cn, ALICE)["phone_cipher"], b"fixture-sealed-first")
        self.assertIsNone(student_profile(self.cn, BOB)["phone_cipher"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM approval_log"), 1)
        effective_on = MAIN_TIME.date()
        change = (student_no(ALICE), "SUSPEND", effective_on, "2026010001", "SUSPENDED", "虚构休学")
        self.reject("FORBIDDEN", record_academic_change, ALICE, *change)
        record_academic_change(self.cn, ADMIN, *change)
        card = student_profile(self.cn, ALICE)
        self.assertEqual(card["academic_state"], "SUSPENDED")
        self.assertEqual(card["changes"], [{"change_type": "SUSPEND", "effective_on": effective_on,
                                             "old_class_no": "2026010001", "new_class_no": "2026010001",
                                             "old_state": "ACTIVE", "new_state": "SUSPENDED"}])
        self.assertEqual(student_profile(self.cn, BOB)["changes"], [])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM request"), 2)

    def test_a_account_password_role_and_lock(self):
        """C01/A01/A02 | 密码哈希、身份校验、角色授予撤回和锁定"""
        import_students(self.cn, ADMIN, "ACCOUNT-TEST",
                        [("2026000050", "账户样例", "2026010001", ADMITTED_ON)])
        login, initial, updated = "fake-account", "fixture-pass-old", "fixture-pass-new"
        self.reject("FORBIDDEN", add_student_account, ALICE, login, "2026000050", initial)
        account = add_student_account(self.cn, ADMIN, login, "2026000050", initial)
        self.assertNotEqual(self.scalar("SELECT password_hash FROM user_account WHERE account_id=%s",
                                        (account,)), initial)
        self.assertEqual(authenticate(self.cn, login, initial, MAIN_TIME), account)
        self.reject("FORBIDDEN", student_profile, account)
        self.reject("FORBIDDEN", set_role, account, account, "student", enabled=True)
        set_role(self.cn, ADMIN, account, "student", enabled=True)
        set_role(self.cn, ADMIN, account, "student", enabled=True)
        self.assertEqual(student_profile(self.cn, account)["student_no"], "2026000050")
        change_password(self.cn, account, initial, updated)
        self.reject("INVALID_CREDENTIALS", authenticate, login, initial, MAIN_TIME)
        self.assertEqual(authenticate(self.cn, login, updated, MAIN_TIME), account)
        set_role(self.cn, ADMIN, account, "student", enabled=False)
        self.reject("FORBIDDEN", student_profile, account)
        lock_account(self.cn, ADMIN, account)
        self.reject("INVALID_CREDENTIALS", authenticate, login, updated, MAIN_TIME)
        self.assertEqual(self.scalar("SELECT last_login_at FROM user_account WHERE account_id=%s",
                                     (account,)), MAIN_TIME)

    def test_k_catalog_and_course_plan_replacement(self):
        """K01–K04 | 学期、院系专业、节次、课程和本人执行计划"""
        small_term = "2026-2027-3"
        add_term(self.cn, ADMIN, small_term, datetime(2027, 7, 1).date(), 4, is_current=True)
        self.assertEqual(self.scalar("SELECT term_code FROM term WHERE is_current"), small_term)
        add_academic_unit(self.cn, ADMIN, "DS", "虚构数据学院", "DS01", "数据科学", 4)
        self.assertEqual(self.scalar("SELECT department_code FROM major WHERE major_code='DS01'"), "DS")
        add_period(self.cn, ADMIN, "N", 5, time(13, 0), time(13, 45))
        self.assertEqual(self.scalar("SELECT ends_at FROM period_time WHERE campus_code='N' AND period_no=5"),
                         timedelta(hours=13, minutes=45))
        self.reject("FORBIDDEN", add_course, ALICE, "AI", "人工智能", "CS", 3, 48, "EXAM", "专业课")
        add_course(self.cn, ADMIN, "AI", "人工智能", "CS", 3, 48, "EXAM", "专业课")
        replace_plan_courses(self.cn, ADMIN, 1, [("AI", "专业基础", "ELECTIVE", 3)])
        with self.assertRaises(Error) as error:
            replace_plan_courses(self.cn, ADMIN, 1, [("UNKNOWN", "专业基础", "REQUIRED", 1)])
        self.assertEqual(error.exception.errno, 1452)
        self.assertEqual(self.data("SELECT course_code,course_attribute,suggested_term FROM program_course"),
                         [{"course_code": "AI", "course_attribute": "ELECTIVE", "suggested_term": 3}])
        plan = program_plan(self.cn, ALICE)
        self.assertEqual(plan["required_credits"], 8)
        self.assertEqual([(r["course_name"], r["suggested_term"]) for r in plan["courses"]],
                         [("人工智能", 3)])
        self.reject("FORBIDDEN", program_plan, TEACHER)

    def test_k_create_offering_from_program_and_teacher_roster(self):
        """K06/K07/K16/K18 | 培养方案开班、主讲与合讲、分段课表和名单"""
        self.reject("COURSE_NOT_IN_PLANNED_TERM", create_offering, ADMIN, TERM, "2026010001",
                    2, "DB", "03", "FIXTURE-9", "N", 4, "T01")
        section = create_offering(self.cn, ADMIN, TERM, "2026010001", 1, "DB", "03",
                                  "FIXTURE-9", "N", 4, "T01")
        self.assertEqual(self.scalar("SELECT class_no FROM section_class WHERE section_id=%s", (section,)),
                         "2026010001")
        self.execute("UPDATE course SET credits=4 WHERE course_code='DB'")
        self.assertEqual(self.scalar("SELECT offered_credits FROM section WHERE section_id=%s", (section,)), 3)
        assign_co_lead(self.cn, ADMIN, section, "T02")
        self.reject("SCHEDULE_WRONG_TEACHERS", schedule_section, ADMIN, section, "R1", 1, (1, 1), {1},
                    teachers=["T03"])
        schedule_section(self.cn, ADMIN, section, "R1", 1, (1, 1), {1}, teachers=["T01"])
        schedule_section(self.cn, ADMIN, section, "R1", 1, (1, 1), {2}, teachers=["T02"])
        round_id = self.main_round([section], credit_limit=3)
        enrollment = self.choose(ALICE, round_id, section)
        self.execute("UPDATE enrollment SET is_exempt=1 WHERE enrollment_id=%s", (enrollment,))
        roster = teacher_roster(self.cn, TEACHER, section)
        self.assertEqual([r["student_no"] for r in roster], [student_no(ALICE)])
        self.assertEqual(set(roster[0]), {"student_no", "student_name", "class_no", "study_type", "is_exempt"})
        self.assertEqual(roster[0]["is_exempt"], 1)
        self.assertEqual(teacher_roster(self.cn, OTHER_TEACHER, section), roster)
        self.assertEqual(teacher_roster(self.cn, THIRD_TEACHER, section), [])
        self.assertEqual([r["section_id"] for r in teacher_timetable(self.cn, TEACHER, TERM, 1)], [section])
        self.assertEqual(teacher_timetable(self.cn, TEACHER, TERM, 2), [])
        self.assertEqual([r["section_id"] for r in teacher_timetable(self.cn, OTHER_TEACHER, TERM, 2)],
                         [section])
        self.assertEqual([r["section_id"] for r in student_timetable(self.cn, ALICE, TERM, 2)], [section])

    def test_k_scheduling_and_conflicts(self):
        """K06–K08a | 教室、教师、行政班、容量及周次边界"""
        first = self.schedule(1, "R1", 1, weeks={1, 3})
        self.reject("ROOM_CONFLICT", schedule_section, ADMIN, 2, "R1", 1, (1, 1), {3})
        self.reject("TEACHER_CONFLICT", schedule_section, ADMIN, 7, "R2", 1, (1, 1), {3})
        self.reject("CLASS_CONFLICT", schedule_section, ADMIN, 5, "R2", 1, (1, 1), {3})
        self.reject("CLASSROOM_CAPACITY", schedule_section, ADMIN, 7, "SMALL", 2, (2, 2), {1})
        self.reject("INVALID_WEEK", schedule_section, ADMIN, 2, "R2", 2, (1, 1), {21})
        second = self.schedule(2, "R1", 1, weeks={2})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM schedule"), 2)
        self.assertEqual(self.data("SELECT schedule_id,week_no FROM schedule_week ORDER BY schedule_id,week_no"),
                         [{"schedule_id": first, "week_no": 1},
                          {"schedule_id": first, "week_no": 3},
                          {"schedule_id": second, "week_no": 2}])

    def test_k_main_rules_drop_reselect_and_timetable(self):
        """K09/K10/K12/K16 | 轮次准入、跨校区冲突、学分上限、退选与课表"""
        self.standard_schedules()
        self.reject("ROUND_WRONG_TERM", open_round, ADMIN, TERM, "错误学期", "MAIN",
                    MAIN_START, MAIN_END, [6])
        round_id = self.main_round([1, 2, 3, 4, 8], credit_limit=5, classes=["2026010001"])
        self.reject("ROUND_OVERLAP", open_round, ADMIN, TERM, "重叠时段", "MAIN",
                    MAIN_START, MAIN_END, [1])
        self.reject("ROUND_CLOSED", change_selection, ALICE, round_id, 1, MAIN_END)
        self.reject("CLASS_OUTSIDE_ROUND", change_selection, 115, round_id, 1, MAIN_TIME)
        self.reject("SECTION_NOT_OPEN", change_selection, ALICE, round_id, 5, MAIN_TIME)
        self.execute("UPDATE student SET academic_state='SUSPENDED' WHERE student_no=%s",
                     (student_no(105),))
        self.reject("STUDENT_NOT_ACTIVE", change_selection, 105, round_id, 1, MAIN_TIME)
        selected = self.choose(ALICE, round_id, 1)
        self.assertEqual(self.choose(ALICE, round_id, 1), selected)
        self.reject("DUPLICATE_COURSE", change_selection, ALICE, round_id, 3, MAIN_TIME)
        self.reject("CREDIT_LIMIT", change_selection, ALICE, round_id, 2, MAIN_TIME)
        self.reject("TIMETABLE_CONFLICT", change_selection, ALICE, round_id, 8, MAIN_TIME)
        self.assertEqual([r["section_id"] for r in student_timetable(self.cn, ALICE, TERM, 1)], [1])
        self.assertEqual(student_timetable(self.cn, BOB, TERM, 1), [])
        choices = student_selections(self.cn, ALICE, TERM)
        self.assertEqual([(r["course_code"], r["instructors"], r["offered_credits"]) for r in choices],
                         [("DB", "虚构教师甲", 3)])
        self.assertEqual(student_selections(self.cn, BOB, TERM), [])
        self.assertEqual(self.choose(ALICE, round_id, 1, drop=True), selected)
        self.assertEqual(self.choose(ALICE, round_id, 1, drop=True), selected)
        self.assertEqual(self.section_count(1), 0)
        self.assertEqual(student_timetable(self.cn, ALICE, TERM, 1), [])
        self.assertEqual(student_selections(self.cn, ALICE, TERM), [])
        self.assertEqual(self.choose(ALICE, round_id, 1), selected)
        self.assertEqual(self.section_count(1), 1)
        self.assertEqual([r["action_type"] for r in self.data("SELECT action_type FROM enroll_log ORDER BY log_id")],
                         ["SELECT", "DROP", "SELECT"])

    def test_k_concurrent_last_seat(self):
        """K10a | 12 个独立连接争抢 1 个名额，失败请求无明细"""
        self.schedule(4, "R2", 3)
        round_id = self.main_round([4])
        outcomes = self.parallel_choices([(account, 4) for account in range(101, 113)], round_id)
        self.assertCountEqual(outcomes, ["ENROLLED"] + ["FULL"] * 11)
        self.assertEqual(self.section_count(4), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM enroll_log"), 1)

    def test_k_concurrent_same_student(self):
        """K10a | 同一学生两个冲突教学班的并发提交"""
        self.standard_schedules(coincident=True)
        round_id = self.main_round([1, 2])
        outcomes = self.parallel_choices([(ALICE, 1), (ALICE, 2)], round_id)
        self.assertCountEqual(outcomes, ["ENROLLED", "TIMETABLE_CONFLICT"])
        self.assertEqual(self.section_count(1) + self.section_count(2), 1)

    def test_k_add_drop_and_public_elective_cancellation(self):
        """K09–K12 | 正选结束停开公共选修，退补选先到先得并复用原记录"""
        public = create_offering(self.cn, ADMIN, TERM, None, None, "NET", "02",
                                 "PUBLIC-LOW", "N", 3, "T02", min_enrollment=2)
        retained = create_offering(self.cn, ADMIN, TERM, None, None, "NET", "03",
                                   "PUBLIC-ENOUGH", "N", 3, "T03", min_enrollment=1)
        self.schedule(public, "R2", 2)
        self.schedule(retained, "R2", 3)
        self.schedule(4, "R2", 4)
        self.schedule(1, "R1", 1)
        main = self.main_round([public, retained, 4, 1])
        cancelled = self.choose(ALICE, main, public)
        kept = self.choose(CHEN, main, retained)
        plan_enrollment = self.choose(BOB, main, 4)
        self.reject("MAIN_STILL_OPEN", close_main_round, ADMIN, main, MAIN_TIME)
        self.assertEqual(close_main_round(self.cn, ADMIN, main, MAIN_END), [public])
        self.assertEqual(close_main_round(self.cn, ADMIN, main, MAIN_END), [])
        self.assertEqual(self.scalar("SELECT state FROM section WHERE section_id=%s", (public,)), "CANCELLED")
        self.assertEqual(self.section_count(public), 0)
        self.assertEqual(self.section_count(retained), 1)
        self.assertEqual(self.section_count(4), 1)
        self.assertEqual(self.data(
            """SELECT old_state,new_state,actor_id,round_id,reason FROM enroll_log
               WHERE enrollment_id=%s AND action_type='ADJUST'""", (cancelled,)),
            [{"old_state": "ENROLLED", "new_state": "DROPPED", "actor_id": ADMIN,
              "round_id": main, "reason": "公共选修课未达到开课人数"}],
        )
        self.assertEqual(self.scalar("SELECT state FROM enrollment WHERE enrollment_id=%s", (kept,)),
                         "ENROLLED")
        self.assertEqual(student_selections(self.cn, ALICE, TERM), [])
        self.reject("ROUND_CLOSED", change_selection, ALICE, main, 1, ADD_DROP_TIME)
        self.reject("SECTION_NOT_SCHEDULED", open_round, ADMIN, TERM, "误开已停班", "ADD_DROP",
                    ADD_DROP_START, ADD_DROP_END, [public])
        add_drop = open_round(self.cn, ADMIN, TERM, "退补选", "ADD_DROP", ADD_DROP_START, ADD_DROP_END,
                              [4, 1])
        self.assertEqual(self.scalar("SELECT round_kind FROM selection_round WHERE round_id=%s", (add_drop,)),
                         "ADD_DROP")
        self.reject("FULL", change_selection, ALICE, add_drop, 4, ADD_DROP_TIME)
        self.assertEqual(change_selection(self.cn, BOB, add_drop, 4, ADD_DROP_TIME, drop=True),
                         (plan_enrollment, "DROPPED"))
        self.assertEqual(change_selection(self.cn, BOB, add_drop, 4, ADD_DROP_TIME),
                         (plan_enrollment, "ENROLLED"))
        self.reject("FULL", change_selection, ALICE, add_drop, 4, ADD_DROP_TIME)
        self.assertEqual(self.section_count(4), 1)
        self.assertEqual(change_selection(self.cn, ALICE, add_drop, 1, ADD_DROP_TIME)[1], "ENROLLED")
        self.assertEqual([row["section_id"] for row in student_selections(self.cn, ALICE, TERM)], [1])

    def test_k_admin_adjustment_uses_capacity_and_audit(self):
        """K11 | 管理员手工补退沿用容量校验且审计可查"""
        self.schedule(4, "R2", 3)
        round_id = self.main_round([4])
        self.choose(ALICE, round_id, 4)
        self.reject("FORBIDDEN", adjust_selection, OTHER_TEACHER, round_id, student_no(ALICE), 4,
                    MAIN_END, drop=True, reason="教务调整")
        self.reject("FULL", adjust_selection, ADMIN, round_id, student_no(BOB), 4,
                    MAIN_END, drop=False, reason="重新核对后补选")
        adjust_selection(self.cn, ADMIN, round_id, student_no(ALICE), 4,
                         MAIN_END, drop=True, reason="教务退选")
        adjust_selection(self.cn, ADMIN, round_id, student_no(BOB), 4,
                         MAIN_END, drop=False, reason="教务补选")
        self.assertEqual(self.section_count(4), 1)
        self.assertEqual(
            [(r["actor_id"], r["new_state"], r["reason"]) for r in self.data(
                "SELECT actor_id,new_state,reason FROM enroll_log WHERE action_type='ADJUST' ORDER BY log_id")],
            [(ADMIN, "DROPPED", "教务退选"), (ADMIN, "ENROLLED", "教务补选")],
        )

    def test_e_exam_publication_conflicts_and_deferral(self):
        """E01–E06 | 多考场、占用/考生/监考冲突、本人查询和跨学期缓考"""
        self.standard_schedules()
        round_id = self.main_round([1, 2, 4])
        alice_enrollment = self.choose(ALICE, round_id, 1)
        bob_enrollment = self.choose(BOB, round_id, 1)
        self.choose(ALICE, round_id, 2)
        self.choose(CHEN, round_id, 4)
        self.reject("EXAM_CAPACITY", publish_exam, ADMIN, 1, TERM, "FINAL", "REGULAR",
                    EXAM_START, EXAM_END, ["SMALL"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM exam"), 0)
        first_exam = publish_exam(self.cn, ADMIN, 1, TERM, "FINAL", "REGULAR",
                                  EXAM_START, EXAM_END, ["SMALL", "R1"],
                                  invigilators={"SMALL": "T01", "R1": "T03"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM exam_room WHERE exam_id=%s", (first_exam,)), 2)
        self.reject("EXAM_ROOM_CONFLICT", publish_exam, ADMIN, 2, TERM, "FINAL", "REGULAR",
                    EXAM_START, EXAM_END, ["R1"])
        self.reject("EXAM_STUDENT_CONFLICT", publish_exam, ADMIN, 2, TERM, "FINAL", "REGULAR",
                    EXAM_START, EXAM_END, ["R2"])
        self.reject("INVIGILATOR_CONFLICT", publish_exam, ADMIN, 4, TERM, "FINAL", "REGULAR",
                    EXAM_START, EXAM_END, ["R2"], invigilators={"R2": "T01"})
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM exam"), 1)
        self.execute("UPDATE exam SET state='DRAFT' WHERE exam_id=%s", (first_exam,))
        self.assertEqual(student_exams(self.cn, ALICE, TERM, "FINAL"), [])
        self.execute("UPDATE exam SET state='PUBLISHED' WHERE exam_id=%s", (first_exam,))
        alice_seats = student_exams(self.cn, ALICE, TERM, "FINAL")
        self.assertEqual([(r["exam_id"], r["room_code"], r["seat_no"]) for r in alice_seats],
                         [(first_exam, "SMALL", 1)])
        self.assertEqual((alice_seats[0]["starts_at"], alice_seats[0]["campus_code"],
                          alice_seats[0]["room_name"], alice_seats[0]["ticket_no"]),
                         (EXAM_START, "N", "小教室", f"T{first_exam}-1"))
        self.assertEqual(student_exams(self.cn, ALICE, TERM, "MIDTERM"), [])
        self.assertEqual(student_exams(self.cn, CHEN, TERM), [])
        self.assertEqual([r["room_code"] for r in teacher_invigilation(self.cn, TEACHER, TERM)],
                         ["SMALL"])
        self.assertEqual(teacher_invigilation(self.cn, OTHER_TEACHER, TERM), [])
        self.reject("FORBIDDEN", request_deferral, BOB, alice_seats[0]["exam_seat_id"], "sealed-ref",
                    datetime(2027, 1, 1))
        request = request_deferral(self.cn, ALICE, alice_seats[0]["exam_seat_id"], "sealed-ref",
                                   datetime(2027, 1, 1))
        self.assertTrue(approve_deferral(self.cn, ADMIN, request, datetime(2027, 1, 2)))
        self.assertFalse(approve_deferral(self.cn, ADMIN, request, datetime(2027, 1, 2)))
        self.assertEqual(student_exams(self.cn, ALICE, TERM)[0]["candidate_state"], "DEFERRED")
        followup = publish_exam(self.cn, ADMIN, 1, NEXT_TERM, "BEGINNING", "DEFERRED",
                                datetime(2027, 3, 2, 1), datetime(2027, 3, 2, 3), ["R1"])
        self.assertEqual([r["exam_id"] for r in student_exams(self.cn, ALICE, NEXT_TERM)], [followup])
        self.assertEqual(student_exams(self.cn, BOB, NEXT_TERM), [])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM approval_log"), 1)
        sheet = open_grade_sheet(self.cn, ADMIN, 1, TERM, "REGULAR", GRADE_OPEN, GRADE_CLOSE, first_exam)
        configure_grades(self.cn, TEACHER, sheet, 1, {"期末": 100}, GRADE_TIME)
        self.reject("GRADE_DEFERRAL_MISMATCH", save_grades, TEACHER, sheet,
                    [(alice_enrollment, {"期末": 80}, None, "NORMAL")], GRADE_TIME)
        save_grades(self.cn, TEACHER, sheet,
                    [(alice_enrollment, {}, None, "DEFERRED"),
                     (bob_enrollment, {"期末": 85}, None, "NORMAL")], GRADE_TIME)
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, True, GRADE_TIME)
        deferred = published_grades(self.cn, ALICE)[0]
        self.assertEqual(deferred["grade_flag"], "DEFERRED")
        self.assertIsNone(deferred["total_score"])

    def test_g_grades_visibility_correction_makeup_and_credits(self):
        """G01–G06/G09–G10、K05 | 批量回滚、发布可见、改分、补考与培养学分"""
        self.schedule(1, "R1", 1)
        round_id = self.main_round([1])
        alice_enrollment = self.choose(ALICE, round_id, 1)
        bob_enrollment = self.choose(BOB, round_id, 1)
        exam = publish_exam(self.cn, ADMIN, 1, TERM, "FINAL", "REGULAR",
                            EXAM_START, EXAM_END, ["R1"])
        self.reject("FORBIDDEN", open_grade_sheet, TEACHER, 1, TERM,
                    "REGULAR", GRADE_OPEN, GRADE_CLOSE, exam)
        sheet = open_grade_sheet(self.cn, ADMIN, 1, TERM, "REGULAR", GRADE_OPEN, GRADE_CLOSE, exam)
        self.assertEqual(self.scalar("SELECT state FROM grade_sheet WHERE sheet_id=%s", (sheet,)), "EMPTY")
        self.reject("FORBIDDEN", configure_grades, OTHER_TEACHER, sheet, 1, {"期末": 100}, GRADE_TIME)
        self.reject("GRADE_WINDOW_CLOSED", configure_grades, TEACHER, sheet, 1, {"期末": 100}, GRADE_CLOSE)
        self.reject("GRADE_WEIGHTS", configure_grades, TEACHER, sheet, 1, {"平时": 20, "期末": 70}, GRADE_TIME)
        configure_grades(self.cn, TEACHER, sheet, 1, {"平时": 30, "期末": 70}, GRADE_TIME)
        self.reject("GRADE_SCORE_RANGE", save_grades, TEACHER, sheet,
                    [numeric(alice_enrollment, 80, 90), numeric(bob_enrollment, 20, 101)], GRADE_TIME)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_item"), 0)
        alice_grade = save_grades(self.cn, TEACHER, sheet, [numeric(alice_enrollment, 80, 90)],
                                  GRADE_TIME)[alice_enrollment]
        self.reject("GRADE_INCOMPLETE", submit_grades, TEACHER, sheet, GRADE_TIME)
        save_grades(self.cn, TEACHER, sheet, [numeric(bob_enrollment, 50, 50)], GRADE_TIME)
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        self.assertEqual(published_grades(self.cn, ALICE), [])
        self.reject("GRADE_SHEET_LOCKED", save_grades, TEACHER, sheet,
                    [numeric(alice_enrollment, 99, 99)], GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, False, GRADE_TIME, "核对后重新提交")
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, True, GRADE_TIME)
        self.assertEqual(published_grades(self.cn, ALICE)[0]["total_score"], Decimal("87.00"))
        self.assertEqual(published_grades(self.cn, BOB)[0]["total_score"], Decimal("50.00"))
        self.assertEqual(published_grades(self.cn, CHEN), [])
        self.assertEqual(self.program_credits(ALICE), (3, 8))
        self.assertEqual(self.program_credits(BOB), (0, 8))
        first = request_correction(self.cn, TEACHER, alice_grade, {"平时": 90, "期末": 100}, "复核分项")
        stale = request_correction(self.cn, TEACHER, alice_grade, {"平时": 99, "期末": 100}, "同期申请")
        self.assertTrue(approve_correction(self.cn, ADMIN, first))
        self.assertFalse(approve_correction(self.cn, ADMIN, first))
        self.reject("STALE_GRADE_VERSION", approve_correction, ADMIN, stale)
        self.assertEqual(published_grades(self.cn, ALICE)[0]["total_score"], Decimal("97.00"))
        log = self.data("SELECT old_snapshot,new_snapshot FROM grade_log")[0]
        self.assertEqual(json.loads(log["old_snapshot"])["total"], "87.00")
        self.assertEqual(json.loads(log["new_snapshot"])["gpa"], "4.00")
        self.assertEqual([r["action_type"] for r in self.data(
            "SELECT action_type FROM grade_sheet_log ORDER BY log_id")], ["SUBMIT", "RETURN", "SUBMIT", "PUBLISH"])

        makeup = publish_exam(self.cn, ADMIN, 1, NEXT_TERM, "BEGINNING", "MAKEUP",
                              datetime(2027, 3, 3, 1), datetime(2027, 3, 3, 3), ["R1"])
        self.assertEqual(student_exams(self.cn, ALICE, NEXT_TERM), [])
        self.assertEqual([r["exam_id"] for r in student_exams(self.cn, BOB, NEXT_TERM)], [makeup])
        makeup_at = datetime(2027, 3, 5, 1)
        makeup_sheet = open_grade_sheet(self.cn, ADMIN, 1, NEXT_TERM, "MAKEUP",
                                        datetime(2027, 3, 4), datetime(2027, 3, 10), makeup)
        configure_grades(self.cn, TEACHER, makeup_sheet, 2, {}, makeup_at)
        self.reject("GRADE_STUDENT_NOT_IN_ROSTER", save_grades, TEACHER, makeup_sheet,
                    [(alice_enrollment, {}, "GOOD", "NORMAL")], makeup_at)
        save_grades(self.cn, TEACHER, makeup_sheet, [(bob_enrollment, {}, "GOOD", "NORMAL")], makeup_at)
        submit_grades(self.cn, TEACHER, makeup_sheet, makeup_at)
        review_sheet(self.cn, ADMIN, makeup_sheet, True, makeup_at)
        self.assertEqual(len(published_grades(self.cn, BOB)), 2)
        self.assertEqual([r["level_code"] for r in published_grades(self.cn, BOB, best=True)], ["GOOD"])
        self.assertEqual([r["attempt_kind"] for r in published_grades(self.cn, BOB, term=NEXT_TERM)],
                         ["MAKEUP"])
        self.assertEqual(self.program_credits(BOB), (3, 8))
        self.assertEqual([(r["course_code"], r["completed"], r["earned_credits"])
                          for r in program_progress(self.cn, BOB)["courses"]],
                         [("DB", True, 3), ("NET", False, 0), ("OS", False, 0)])

    def test_g_co_lead_and_term_evaluation_gate(self):
        """G02–G06/G09、P02–P03 | 合讲只读、按学期评完才可查成绩"""
        assign_co_lead(self.cn, ADMIN, 7, "T02")
        self.schedule(7, "R1", 6)
        self.schedule(1, "R1", 1)
        self.schedule(6, "R2", 3)
        main = self.main_round([1, 7])
        alice_project = self.choose(ALICE, main, 7)
        self.choose(ALICE, main, 1)
        bob_project = self.choose(BOB, main, 7)
        next_main = open_round(self.cn, ADMIN, NEXT_TERM, "春季正选", "MAIN",
                               datetime(2027, 3, 1), datetime(2027, 3, 7), [6])
        change_selection(self.cn, ALICE, next_main, 6, datetime(2027, 3, 2))
        criteria = [("课堂组织", 100, 10)]
        open_evaluation(self.cn, ADMIN, NEXT_TERM, datetime(2027, 5, 1), datetime(2027, 5, 20), criteria)
        batch = open_evaluation(self.cn, ADMIN, TERM, GRADE_OPEN, GRADE_CLOSE, criteria)
        evaluate_at = GRADE_TIME + timedelta(days=1)
        self.assertEqual(len(pending_evaluations(self.cn, ALICE, NEXT_TERM)), 1)

        sheet = open_grade_sheet(self.cn, ADMIN, 7, TERM, "REGULAR", GRADE_OPEN, GRADE_CLOSE)
        weights = {"平时": 50, "期末": 50}
        self.reject("FORBIDDEN", configure_grades, OTHER_TEACHER, sheet, 1, weights, GRADE_TIME)
        configure_grades(self.cn, TEACHER, sheet, 1, weights, GRADE_TIME)
        self.reject("FORBIDDEN", save_grades, OTHER_TEACHER, sheet,
                    [numeric(alice_project, 80, 90)], GRADE_TIME)
        grades = save_grades(self.cn, TEACHER, sheet,
                            [numeric(alice_project, 80, 90), numeric(bob_project, 70, 90)], GRADE_TIME)
        self.assertEqual([row["total_score"] for row in teacher_grades(self.cn, OTHER_TEACHER, sheet)],
                         [85, 80])
        self.assertEqual(teacher_grades(self.cn, THIRD_TEACHER, sheet), [])
        self.reject("FORBIDDEN", submit_grades, OTHER_TEACHER, sheet, GRADE_TIME)
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        self.reject("FORBIDDEN", review_sheet, OTHER_TEACHER, sheet, True, GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, True, GRADE_TIME)
        self.reject("FORBIDDEN", request_correction, OTHER_TEACHER, grades[alice_project],
                    {"平时": 90, "期末": 90}, "虚构更正")

        pending = pending_evaluations(self.cn, ALICE, TERM)
        self.assertEqual([(row["course_name"], row["teacher_no"]) for row in pending],
                         [("数据库", "T01"), ("课程项目", "T01"), ("课程项目", "T02")])
        self.assertEqual(published_grades(self.cn, ALICE, term=TERM), [])
        # A draft can have a prepared roster. It does not gate released grades.
        self.execute("UPDATE eval_batch SET state='DRAFT' WHERE batch_id=%s", (batch,))
        self.assertEqual(published_grades(self.cn, ALICE, term=TERM)[0]["total_score"], 85)
        self.assertEqual(pending_evaluations(self.cn, ALICE, TERM), [])
        self.execute("UPDATE eval_batch SET state='OPEN' WHERE batch_id=%s", (batch,))
        mark = self.scalar("""SELECT i.indicator_id FROM eval_indicator i JOIN eval_batch b
                              ON b.scheme_id=i.scheme_id WHERE b.batch_id=%s""", (batch,))
        for item in pending[1:]:
            submit_evaluation(self.cn, ALICE, batch, item["assignment_id"], {mark: 9}, evaluate_at)
            self.assertEqual(published_grades(self.cn, ALICE, term=TERM), [])
        self.assertEqual([row["course_name"] for row in pending_evaluations(self.cn, ALICE, TERM)],
                         ["数据库"])
        submit_evaluation(self.cn, ALICE, batch, pending[0]["assignment_id"], {mark: 9}, evaluate_at)
        self.assertEqual(pending_evaluations(self.cn, ALICE, TERM), [])
        self.assertEqual(published_grades(self.cn, ALICE, term=TERM, nature="实践课")[0]["total_score"], 85)
        self.assertEqual(published_grades(self.cn, ALICE, term=TERM, nature="专业课"), [])
        self.assertEqual(published_grades(self.cn, BOB, term=TERM), [])
        self.execute("UPDATE eval_batch SET state='CLOSED' WHERE batch_id=%s", (batch,))
        self.assertEqual(published_grades(self.cn, BOB, term=TERM), [])
        self.assertTrue(finish_evaluation(self.cn, ADMIN, batch, GRADE_CLOSE))
        self.assertEqual(published_grades(self.cn, BOB, term=TERM), [])

    def test_grades_returned_after_deadline_can_be_resubmitted(self):
        self.schedule(7, "R1", 6)
        round_id = self.main_round([7])
        alice = self.choose(ALICE, round_id, 7)
        sheet = open_grade_sheet(self.cn, ADMIN, 7, TERM, "REGULAR", GRADE_OPEN, GRADE_CLOSE)
        configure_grades(self.cn, TEACHER, sheet, 1, {"平时": 30, "期末": 70}, GRADE_TIME)
        save_grades(self.cn, TEACHER, sheet, [numeric(alice, 80, 90)], GRADE_TIME)
        self.reject("GRADE_WINDOW_CLOSED", submit_grades, TEACHER, sheet, GRADE_CLOSE)
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, False, GRADE_CLOSE, "修正分项")
        self.reject("FORBIDDEN", save_grades, OTHER_TEACHER, sheet,
                    [numeric(alice, 90, 100)], GRADE_CLOSE)
        save_grades(self.cn, TEACHER, sheet, [numeric(alice, 90, 100)], GRADE_CLOSE)
        submit_grades(self.cn, TEACHER, sheet, GRADE_CLOSE)
        review_sheet(self.cn, ADMIN, sheet, True, GRADE_CLOSE)
        self.assertEqual(published_grades(self.cn, ALICE)[0]["total_score"], Decimal("97.00"))

    def test_assessment_submits_after_a_graded_student_drops(self):
        self.schedule(7, "R1", 6)
        round_id = self.main_round([7])
        alice = self.choose(ALICE, round_id, 7)
        bob = self.choose(BOB, round_id, 7)
        sheet = open_grade_sheet(self.cn, ADMIN, 7, TERM, "REGULAR", GRADE_OPEN, GRADE_CLOSE)
        configure_grades(self.cn, TEACHER, sheet, 1, {"平时": 30, "期末": 70}, GRADE_TIME)
        obsolete = save_grades(self.cn, TEACHER, sheet, [numeric(bob, 70, 80)], GRADE_TIME)[bob]
        adjust_selection(self.cn, ADMIN, round_id, student_no(BOB), 7, GRADE_TIME,
                         drop=True, reason="考查课退选")
        self.reject("GRADE_INCOMPLETE", submit_grades, TEACHER, sheet, GRADE_TIME)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_item WHERE grade_id=%s", (obsolete,)), 2)
        save_grades(self.cn, TEACHER, sheet, [numeric(alice, 80, 90)], GRADE_TIME)
        submit_grades(self.cn, TEACHER, sheet, GRADE_TIME)
        review_sheet(self.cn, ADMIN, sheet, True, GRADE_TIME)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade_item WHERE grade_id=%s", (obsolete,)), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM grade WHERE grade_id=%s", (obsolete,)), 0)
        self.assertEqual(published_grades(self.cn, ALICE)[0]["total_score"], Decimal("87.00"))
        self.assertEqual(published_grades(self.cn, BOB), [])

    def test_p_evaluation_scope_boundaries_and_frozen_aggregate(self):
        """P01–P05 | 待评资格、防重复、时间窗、得分与教师汇总"""
        self.schedule(1, "R1", 1)
        self.schedule(4, "R2", 3)
        round_id = self.main_round([1, 4])
        alice_enrollment = self.choose(ALICE, round_id, 1)
        self.choose(BOB, round_id, 1)
        self.choose(CHEN, round_id, 4)
        self.reject("EVAL_WEIGHTS", open_evaluation, ADMIN, TERM, EVAL_OPEN, EVAL_CLOSE,
                    [("课堂组织", 80, 10)])
        batch = open_evaluation(self.cn, ADMIN, TERM, EVAL_OPEN, EVAL_CLOSE,
                                [("课堂组织", 60, 10), ("反馈", 40, 20)])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM eval_assignment"), 3)
        assignment = self.scalar("SELECT assignment_id FROM eval_assignment WHERE enrollment_id=%s",
                                 (alice_enrollment,))
        indicators = [r["indicator_id"] for r in self.data("SELECT indicator_id FROM eval_indicator ORDER BY order_no")]
        scores = dict(zip(indicators, [8, 15]))
        self.reject("FORBIDDEN", submit_evaluation, BOB, batch, assignment, scores, EVAL_TIME)
        self.reject("EVAL_WRONG_INDICATORS", submit_evaluation, ALICE, batch, assignment,
                    {indicators[0]: 8}, EVAL_TIME)
        self.reject("EVAL_SCORE_RANGE", submit_evaluation, ALICE, batch, assignment,
                    dict(zip(indicators, [11, 15])), EVAL_TIME)
        self.reject("EVAL_CLOSED", submit_evaluation, ALICE, batch, assignment, scores, EVAL_CLOSE)
        self.assertEqual(submit_evaluation(self.cn, ALICE, batch, assignment, scores, EVAL_TIME,
                                           "虚构评语"), Decimal("78.00"))
        self.reject("EVAL_ALREADY_SUBMITTED", submit_evaluation, ALICE, batch, assignment, scores, EVAL_TIME)
        self.assertEqual(teacher_results(self.cn, TEACHER, batch, 1), [])
        self.reject("EVAL_STILL_OPEN", finish_evaluation, ADMIN, batch, EVAL_TIME)
        self.assertTrue(finish_evaluation(self.cn, ADMIN, batch, AFTER_EVAL))
        self.assertFalse(finish_evaluation(self.cn, ADMIN, batch, AFTER_EVAL))
        self.assertEqual(teacher_results(self.cn, TEACHER, batch, 2), [])
        self.assertEqual(teacher_results(self.cn, OTHER_TEACHER, batch, 1), [])
        results = teacher_results(self.cn, TEACHER, batch, 1)
        self.assertEqual([r["indicator_average"] for r in results], [8, 15])
        self.assertTrue(all((r["eligible_count"], r["response_count"], r["average_score"]) == (2, 1, 78)
                            for r in results))
        self.assertFalse({"student_no", "comment_text", "assignment_id"} & results[0].keys())

    def test_p_rejects_mismatched_evaluation_assignments(self):
        """P02/P03 | 待评名单按同学期同排课生成，提交拒绝错配的历史行"""
        self.schedule(1, "R1", 1)
        self.schedule(4, "R2", 3)
        self.schedule(6, "R2", 3)
        main = self.main_round([1, 4])
        self.choose(ALICE, main, 1)
        other_section = self.choose(ALICE, main, 4)
        next_main = open_round(self.cn, ADMIN, NEXT_TERM, "春季正选", "MAIN",
                               datetime(2027, 3, 1), datetime(2027, 3, 7), [6])
        other_term, _ = change_selection(self.cn, ALICE, next_main, 6, datetime(2027, 3, 2))
        batch = open_evaluation(self.cn, ADMIN, TERM, EVAL_OPEN, EVAL_CLOSE, [("课堂组织", 100, 10)])
        generated = self.data("""SELECT t.section_id,e.section_id AS enrollment_section,s.term_code
                              FROM eval_target t JOIN eval_assignment a ON a.target_id=t.target_id
                              JOIN enrollment e ON e.enrollment_id=a.enrollment_id
                              JOIN section s ON s.section_id=t.section_id WHERE t.batch_id=%s
                              ORDER BY t.section_id""", (batch,))
        self.assertEqual([(r["section_id"], r["enrollment_section"], r["term_code"])
                          for r in generated], [(1, 1, TERM), (4, 4, TERM)])

        # These artificial legacy rows satisfy the individual foreign keys.
        first_target = self.scalar("SELECT target_id FROM eval_target WHERE batch_id=%s AND section_id=1",
                                   (batch,))
        self.execute("INSERT INTO eval_assignment (target_id,enrollment_id) VALUES (%s,%s)",
                     (first_target, other_section))
        self.execute("INSERT INTO eval_target (batch_id,section_id,teacher_no) VALUES (%s,6,'T01')", (batch,))
        wrong_term_target = self.scalar("SELECT target_id FROM eval_target WHERE batch_id=%s AND section_id=6",
                                        (batch,))
        self.execute("INSERT INTO eval_assignment (target_id,enrollment_id) VALUES (%s,%s)",
                     (wrong_term_target, other_term))
        mark = self.scalar("SELECT indicator_id FROM eval_indicator")
        for target, enrollment in [(first_target, other_section), (wrong_term_target, other_term)]:
            with self.subTest(target=target, enrollment=enrollment):
                assignment = self.scalar("""SELECT assignment_id FROM eval_assignment
                                            WHERE target_id=%s AND enrollment_id=%s""", (target, enrollment))
                self.reject("FORBIDDEN", submit_evaluation, ALICE, batch, assignment, {mark: 9}, EVAL_TIME)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM evaluation"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM eval_answer"), 0)
        self.assertEqual(len(pending_evaluations(self.cn, ALICE, TERM)), 2)

    def test_db_constraints_and_index_migration(self):
        """DDL | CHECK、外键和唯一键拒绝非法写入"""
        self.schedule(4, "R2", 3)
        round_id = self.main_round([4])
        self.choose(ALICE, round_id, 4)
        for sql, errno in [
            ("UPDATE section SET enrolled_count=2 WHERE section_id=4", 3819),
            ("UPDATE section SET offering_kind='PUBLIC_ELECTIVE' WHERE section_id=4", 3819),
            ("INSERT INTO section_teacher (section_id,teacher_no,duty) VALUES (4,'T01','LEAD')", 1062),
            ("INSERT INTO round_section VALUES (1,999)", 1452),
            ("INSERT INTO enrollment (section_id,student_no,round_id,state)"
             " VALUES (4,'2026000001',1,'ENROLLED')", 1062),
        ]:
            with self.subTest(error=errno), self.assertRaises(Error) as error:
                self.execute(sql)
            self.assertEqual(error.exception.errno, errno)
        self.assertEqual(self.section_count(4), 1)
        self.assertEqual(self.scalar("""SELECT COUNT(*) FROM information_schema.tables
                                       WHERE table_schema=DATABASE() AND ENGINE='InnoDB'"""), 63)
        with sandbox(optimized=True) as optimized:
            with optimized.cursor(dictionary=True, buffered=True) as cur:
                columns = rows(cur, """SELECT column_name AS index_column FROM information_schema.statistics
                                       WHERE table_schema=DATABASE() AND table_name='request'
                                         AND index_name='ix_request_queue_time' ORDER BY seq_in_index""")
        self.assertEqual([column["index_column"] for column in columns],
                         ["state", "requested_at", "request_id"])



if __name__ == "__main__":
    unittest.main(verbosity=2)
