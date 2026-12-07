"""生成虚构的教务样例。目标库须先运行 sql/02 至 sql/06。"""

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import random


SEED = 20261207
TERMS = ("2025-2026-1", "2025-2026-2", "2026-2027-1")
STARTS = ("2025-09-01", "2026-03-02", "2026-09-07")
CAMPUSES = ("MAIN", "SHAHE", "HAINAN")
SAMPLE_PASSWORD = "fictional-course-demo"
COURSES = (
    "数据库原理", "数据可视化", "操作系统", "计算机网络", "程序设计实验", "信息检索",
    "数据结构", "算法设计", "软件工程", "离散数学", "通信实验", "工程伦理",
    "计算机组成", "数字信号处理", "信息安全", "机器学习导论", "网络实验", "科技写作",
    "人工智能", "推荐系统", "编译原理", "分布式系统", "嵌入式实验", "数字素养",
    "概率论", "知识图谱", "通信原理", "经济学基础", "数据分析实验", "统计思维",
    "计算机图形学", "运筹学", "微观经济学", "管理信息系统", "软件测试实验", "设计思维",
)


def account_hash(account_id):
    salt = account_id.to_bytes(16, "big")
    key = hashlib.scrypt(SAMPLE_PASSWORD.encode(), salt=salt, n=16384, r=8, p=1)
    return f"scrypt1${salt.hex()}${key.hex()}"


def rule_for(score):
    return (3, Decimal("4.00")) if score >= 85 else (2, Decimal("3.00")) if score >= 60 else (1, Decimal("0.00"))


def make_data(scale=1):
    """返回按外键依赖排序的 (表名, 列, 行) 批次，两种写入方式共用。"""
    if not 1 <= scale <= 100:
        raise ValueError("scale 必须在 1 至 100 之间")
    rng = random.Random(SEED)
    batches = []

    def add(table, columns, rows):
        batches.append((table, columns.split(), list(rows)))

    def teacher(number):
        return f"T{number:05d}"

    def course(number):
        return f"BUPT{number:04d}"

    def room(number):
        return f"{CAMPUSES[(number - 1) % 3]}-{number:03d}"

    def full_name():
        return rng.choice("陈周林赵吴许郑冯程梁何沈顾邵") + rng.choice("文景思沐清嘉若承星书知彦") + rng.choice("宁辰涵远安然昕禾悦航昱宇")

    room_types = ("GENERAL", "MULTIMEDIA", "LAB", "SMART")
    departments = ("CS", "SC", "EM")
    majors = ("SE", "DS", "CT", "IM")
    add("department", "department_code department_name", zip(departments, ("计算机学院", "信息与通信工程学院", "经济管理学院")))
    add("major", "major_code department_code major_name study_years", [
        ("SE", "CS", "软件工程", 4), ("DS", "CS", "数据科学与大数据技术", 4),
        ("CT", "SC", "通信工程", 4), ("IM", "EM", "信息管理与信息系统", 4),
    ])
    classes = [(f"{year}{major_index + 1:02d}{group + 1:02d}", major, year, f"{year}级{major}{group + 1}班")
               for year in (2023, 2024, 2025) for major_index, major in enumerate(majors) for group in range(2)]
    add("admin_class", "class_no major_code entry_year class_name", classes)
    add("term", "term_code starts_on week_count is_current",
        [(term, start, 18, term == TERMS[-1]) for term, start in zip(TERMS, STARTS)])
    add("teacher", "teacher_no teacher_name department_code source_system synced_at", [
        (teacher(number), full_name(), departments[(number - 1) // 10], "SEED", "2025-08-01 00:00:00")
        for number in range(1, 31)
    ])
    room_capacity = 80 * scale
    add("classroom", "room_code campus_code building room_name seat_count exam_capacity room_type has_multimedia source_system synced_at", [
        (room(number), CAMPUSES[(number - 1) % 3], "教一楼" if number <= 13 else "教学实验楼",
         f"{100 + number}", room_capacity, room_capacity // 2, room_types[(number - 1) % 4],
         (number - 1) % 4 != 0, "SEED", "2025-08-01 00:00:00")
        for number in range(1, 26)
    ])
    add("import_batch", "batch_id source_system source_batch_no content_sha256 created_at state", [
        (year - 2022, "SEED", f"FRESHMEN-{year}", hashlib.sha256(f"seed-{year}-{scale}".encode()).digest(),
         f"{year}-08-16 00:00:00", "IMPORTED") for year in (2023, 2024, 2025)
    ])
    students = []
    for year, count in zip((2023, 2024, 2025), (64, 68, 68)):
        for offset in range(count * scale):
            class_no = classes[(year - 2023) * 8 + offset % 8][0]
            students.append((f"{year}21{offset + 1001:04d}", class_no, year - 2022, full_name(),
                             f"{year}-09-01", "GRADUATED" if year == 2023 else "ACTIVE"))
    add("student", "student_no class_no batch_id student_name admitted_on academic_state", students)
    accounts = [(1, "seed.admin", None, None, "ADMIN"),
                (2, "seed.student", students[64 * scale][0], None, "STUDENT"),
                (3, "seed.deferred", "2023211007", None, "STUDENT")]
    accounts.extend((10 + number, f"seed.teacher{number:02d}", None, teacher(number), "TEACHER")
                    for number in (1, 2, 3, 6, 19, 30))
    add("user_account", "account_id login_name password_hash student_no teacher_no", [
        (account_id, login, account_hash(account_id), student_no, teacher_no)
        for account_id, login, student_no, teacher_no, _ in accounts
    ])
    add("user_role", "account_id role_code", [(row[0], row[-1]) for row in accounts])

    course_rows = []
    for number, name in enumerate(COURSES, 1):
        kind = number % 6
        nature = {0: "公共选修", 2: "专业选修", 5: "实验课"}.get(kind, "专业必修")
        course_rows.append((course(number), name, departments[(number - 1) % 3],
                            2 if kind in (0, 5) else 3, "ASSESSMENT" if kind in (0, 5) else "EXAM", nature))
    add("course", "course_code course_name department_code credits assessment course_nature", course_rows)
    programs = [(program_id, major, year, 150) for program_id, (year, major) in enumerate(
        ((year, major) for year in (2023, 2024, 2025) for major in majors), 1)]
    add("program", "program_id major_code entry_year required_credits", programs)
    add("program_course", "program_id course_code curriculum_group course_attribute suggested_term", [
        (program_id, code, nature, {"专业选修": "ELECTIVE", "公共选修": "FREE_ELECTIVE"}.get(nature, "REQUIRED"),
         5 if number <= 18 else 7)
        for program_id, *_ in programs for number, (code, _, _, _, _, nature) in enumerate(course_rows, 1)
    ])

    enrollments, students_by_section, represented_classes = [], defaultdict(list), defaultdict(set)
    for term_index, term in enumerate(TERMS):
        for index, (student_no, class_no, *_) in enumerate(students):
            if term_index == 2 and student_no.startswith("2023"):
                continue
            for choice in range(3):
                section_id = term_index * 18 + (index % 6) * 3 + choice + 1
                state = "COMPLETED" if term_index < 2 else "ENROLLED"
                if index > 6 and (index + choice * 19 + term_index * 23) % 43 == 0:
                    state = "DROPPED"
                study = "RETAKE" if term_index == 1 and choice == 1 and index % 24 == 0 else "FIRST"
                enrollment_id = len(enrollments) + 1
                enrollments.append((enrollment_id, section_id, student_no, term_index + 1, study, state,
                                    STARTS[term_index] + " 01:00:00"))
                represented_classes[section_id].add(class_no)
                if state != "DROPPED":
                    students_by_section[section_id].append((enrollment_id, student_no))

    sections, teachers, meetings = {}, {}, {}
    for section_id in range(1, 55):
        term_index, slot = divmod(section_id - 1, 18)
        course_index = slot + (18 if term_index == 2 else 0)
        code, _, _, credits, assessment, nature = course_rows[course_index]
        room_number = (section_id - 1) % 25 + 1
        room_code = room(room_number)
        public = nature == "公共选修"
        sections[section_id] = (section_id, f"{TERMS[term_index]}-{code}-01", code, TERMS[term_index], "01",
                                CAMPUSES[(room_number - 1) % 3], credits, credits * 16, nature, assessment,
                                "PUBLIC_ELECTIVE" if public else "PLANNED", 5 if public else None, room_capacity,
                                section_id % 2 == 0 and (room_number - 1) % 4 != 0, len(students_by_section[section_id]),
                                "COMPLETED" if term_index < 2 else "OPEN")
        lead = teacher((section_id - 1) % 30 + 1)
        teachers[section_id] = [lead, teacher(30)] if section_id in (1, 4, 19) else [lead]
        first = (1, 3, 7)[slot % 3]
        meetings[section_id] = (section_id, section_id, room_code, slot // 3 + 1, first, first + 1)
    add("section", "section_id offering_no course_code term_code section_no campus_code offered_credits offered_hours "
        "offered_nature offered_assessment offering_kind min_enrollment capacity requires_multimedia enrolled_count state",
        sections.values())
    add("section_teacher", "section_id teacher_no duty", [
        (section_id, number, "LEAD" if index == 0 else "CO_LEAD")
        for section_id, numbers in teachers.items() for index, number in enumerate(numbers)
    ])
    add("section_class", "section_id class_no", [
        (section_id, class_no) for section_id, row in sections.items() if row[10] == "PLANNED"
        for class_no in sorted(represented_classes[section_id])
    ])
    weeks = (1, 2, 3, 4, 6, 8, 10, 12, 14, 16)
    add("schedule", "schedule_id section_id room_code day_of_week first_period last_period", meetings.values())
    add("schedule_week", "schedule_id week_no", [(section_id, week) for section_id in sections for week in weeks])
    add("schedule_teacher", "schedule_id teacher_no",
        [(section_id, number) for section_id, numbers in teachers.items() for number in numbers])
    add("selection_round", "round_id term_code round_name round_kind starts_at ends_at credit_limit state", [
        (index + 1, term, "正选", "MAIN", start, str(date.fromisoformat(start) + timedelta(days=14)),
         24, "OPEN" if index == 2 else "CLOSED") for index, (term, start) in enumerate(zip(TERMS, STARTS))
    ])
    add("round_section", "round_id section_id", [(1 + (section_id - 1) // 18, section_id) for section_id in sections])
    add("enrollment", "enrollment_id section_id student_no round_id study_type state selected_at", enrollments)
    add("enroll_log", "enrollment_id round_id actor_id old_state new_state action_type reason acted_at", [
        (row[0], row[3], 1, "ENROLLED", "DROPPED", "DROP", "选课调整样例", row[6])
        for row in enrollments if row[5] == "DROPPED"
    ])

    exam_ids = [section_id for section_id in range(1, 37) if sections[section_id][9] == "EXAM"]
    deferred_enrollment = students_by_section[1][1][0]
    makeup_enrollment = students_by_section[3][1][0]
    exams, exam_rooms, seats, monitors = [], [], [], []
    deferred_seat = None
    exam_sections = [(section_id, section_id, students_by_section[section_id]) for section_id in exam_ids]
    exam_sections.append((101, 3, [students_by_section[3][1]]))
    for exam_id, section_id, candidates in exam_sections:
        makeup = exam_id == 101
        term_index = 1 if makeup else (section_id - 1) // 18
        exam_day = "2026-03-06" if makeup else f"{('2026-01', '2026-07')[term_index]}-{(section_id - 1) % 18 + 5:02d}"
        room_code = "MAIN-001" if makeup else meetings[section_id][2]
        exams.append((exam_id, section_id, TERMS[term_index], "BEGINNING" if makeup else "FINAL",
                      "MAKEUP" if makeup else "REGULAR", exam_day + " 01:00:00", exam_day + " 03:00:00", "闭卷", "PUBLISHED"))
        exam_rooms.append((exam_id, room_code, room_capacity // 2))
        monitors.append((exam_id, room_code, teachers[section_id][0], "LEAD"))
        for seat_no, (enrollment_id, _) in enumerate(candidates, 1):
            seat_id = len(seats) + 1
            deferred = exam_id == 1 and enrollment_id == deferred_enrollment
            seats.append((seat_id, exam_id, enrollment_id, room_code, seat_no, f"ZK{exam_id:03d}{seat_no:05d}",
                          "DEFERRED" if deferred else "SCHEDULED"))
            if deferred:
                deferred_seat = seat_id
    add("exam", "exam_id section_id scheduled_term_code exam_period attempt_kind starts_at ends_at exam_method state", exams)
    add("exam_room", "exam_id room_code capacity_snapshot", exam_rooms)
    add("exam_seat", "exam_seat_id exam_id enrollment_id room_code seat_no ticket_no candidate_state", seats)
    add("invigilation", "exam_id room_code teacher_no duty", monitors)
    add("grade_scale", "scale_id scale_code version_no scale_name value_kind state", [(1, "PERCENT", 1, "百分制", "NUMERIC", "PUBLISHED")])
    add("gpa_rule", "rule_id scale_id min_score max_score gpa passed", [
        (1, 1, 0, Decimal("59.99"), 0, False), (2, 1, 60, Decimal("84.99"), 3, True), (3, 1, 85, 100, 4, True)
    ])
    add("grade_input_window", "window_id term_code attempt_kind opens_at closes_at", [
        (1, TERMS[0], "REGULAR", "2026-01-01", "2026-02-01"), (2, TERMS[1], "REGULAR", "2026-07-01", "2026-08-01"),
        (3, TERMS[1], "MAKEUP", "2026-03-01", "2026-04-01"),
    ])
    sheets, components, grades, items = [], [], [], []
    for sheet_id in (*range(1, 37), 101):
        makeup = sheet_id == 101
        section_id = 3 if makeup else sheet_id
        term_index = (section_id - 1) // 18
        exam_id = sheet_id if sheet_id in exam_ids or makeup else None
        in_draft = sheet_id == 36
        recorded = "2026-03-07" if makeup else ("2026-01-28", "2026-07-27")[term_index]
        sheets.append((sheet_id, section_id, 3 if makeup else term_index + 1, exam_id, 1,
                       "DRAFT" if in_draft else "PUBLISHED", None if in_draft else recorded, None if in_draft else recorded))
        components.extend([(sheet_id * 2 - 1, sheet_id, "平时成绩", 40, 1), (sheet_id * 2, sheet_id, "期末成绩", 60, 2)])
        candidates = [(makeup_enrollment, "")] if makeup else students_by_section[section_id]
        for enrollment_id, student_no in candidates:
            score = rng.randint(46, 100)
            if student_no == "2023211001":
                score = {1: 95, 2: 86, 3: 52, 19: 84, 20: 88, 21: 54}.get(sheet_id, score)
            elif makeup or enrollment_id == makeup_enrollment:
                score = 68 if makeup else 51
            deferred = section_id == 1 and enrollment_id == deferred_enrollment
            grade_id = len(grades) + 1
            rule, gpa = (None, None) if deferred else rule_for(score)
            grades.append((grade_id, sheet_id, enrollment_id, None if deferred else score, "DEFERRED" if deferred else "NORMAL",
                           rule, gpa, sections[section_id][6], sections[section_id][7], sections[section_id][8],
                           2 if grade_id == 1 else 1))
            if not deferred:
                items.extend([(grade_id, sheet_id * 2 - 1, score), (grade_id, sheet_id * 2, score)])
    add("grade_sheet", "sheet_id section_id window_id exam_id scale_id state submitted_at published_at", sheets)
    add("grade_component", "component_id sheet_id component_name weight_percent order_no", components)
    add("grade", "grade_id sheet_id enrollment_id total_score grade_flag rule_id gpa_snapshot credits_snapshot hours_snapshot "
        "nature_snapshot version_no", grades)
    add("grade_item", "grade_id component_id item_score", items)

    requests, approvals, changes = [], [], []
    for request_id, section_id in enumerate((1, 2, 3, 19), 1):
        ready = request_id <= 2
        mid, _, room_code, day, first, last = meetings[section_id]
        meeting = dict(room_code=room_code, day_of_week=day, first_period=first, last_period=last,
                       weeks=weeks, teacher_nos=teachers[section_id])
        stamp = STARTS[(section_id - 1) // 18] + " 04:00:00"
        requests.append((request_id, (11, 12, 13, 29)[request_id - 1], "RESCHEDULE", "APPROVED" if ready else "PENDING",
                         "教学活动时间调整", stamp))
        if ready:
            approvals.append((request_id, 1, "APPROVE", "教室与人员时段已核对", stamp))
        original, proposed = (meeting | {"day_of_week": 7}, meeting) if ready else (meeting, meeting | {"day_of_week": 7})
        changes.append((request_id, mid, "MOVE_ALL", json.dumps(original), json.dumps(proposed)))
    requests.extend([(5, 11, "GRADE_CORRECTION", "APPROVED", "复核期末成绩录入", "2026-01-29 04:00:00"),
                     (6, 3, "DEFERRAL", "APPROVED", "身体原因申请缓考", "2026-01-04 04:00:00")])
    approvals.extend([(5, 1, "APPROVE", "原始记录已核对", "2026-01-29 05:00:00"),
                      (6, 1, "APPROVE", "缓考证明已核对", "2026-01-04 05:00:00")])
    previous = json.dumps(dict(total_score=91, items={"1": 91, "2": 91}))
    current = json.dumps(dict(total_score=95, items={"1": 95, "2": 95}))
    add("request", "request_id applicant_id request_type state reason requested_at", requests)
    add("approval_log", "request_id actor_id action_type opinion acted_at", approvals)
    add("reschedule_req", "request_id schedule_id change_type original_schedule proposed_schedule", changes)
    add("deferral_req", "request_id exam_seat_id evidence_ref", [(6, deferred_seat, "SEED-DEFERRAL-01")])
    add("correction_req", "request_id grade_id expected_version old_snapshot proposed_snapshot", [(5, 1, 1, previous, current)])
    add("grade_log", "grade_id correction_request_id actor_id old_version new_version old_snapshot new_snapshot acted_at", [
        (1, 5, 1, 1, 2, previous, current, "2026-01-29 05:00:00")
    ])

    add("eval_scheme", "scheme_id scheme_code version_no scheme_name", [(1, "STANDARD", 1, "课堂教学质量")])
    add("eval_indicator", "indicator_id scheme_id indicator_text weight_percent max_score order_no", [
        (1, 1, "教学内容清晰", 60, 100, 1), (2, 1, "课堂互动充分", 40, 100, 2)
    ])
    add("eval_batch", "batch_id term_code scheme_id batch_name category opens_at closes_at state", [
        (1, TERMS[0], 1, "学末评教", "教学质量", "2026-01-01", "2026-01-21", "AGGREGATED"),
        (2, TERMS[1], 1, "学末评教", "教学质量", "2026-06-01", "2026-08-01", "OPEN"),
    ])
    targets, assignments, evaluations, answers, results, score_results = [], [], [], [], [], []
    eligible = Counter()
    for section_id in range(1, 37):
        batch_id = 1 + (section_id - 1) // 18
        for number in teachers[section_id]:
            target_id = len(targets) + 1
            targets.append((target_id, batch_id, section_id, number))
            scores = []
            for enrollment_id, student_no in students_by_section[section_id]:
                assignment_id = len(assignments) + 1
                assignments.append((assignment_id, target_id, enrollment_id))
                eligible[target_id] += 1
                if batch_id == 2 and (student_no == "2023211001" and section_id == 19
                                      or student_no != "2023211001" and int(student_no[-4:]) % 2 == 0):
                    continue
                if batch_id == 1:
                    score = {teacher(1): 65, teacher(2): 68, teacher(3): 68}.get(number, 80 + int(number[-2:]) % 17)
                    if section_id == 4 and number == teacher(30):
                        score = 97
                else:
                    score = rng.randint(71, 100)
                stamp = "2026-01-09 05:00:00" if batch_id == 1 else "2026-06-15 05:00:00"
                scores.append(score)
                evaluations.append((assignment_id, score, stamp))
                answers.extend([(assignment_id, 1, score), (assignment_id, 2, score)])
            if batch_id == 1:
                average = Decimal(sum(scores)) / len(scores)
                results.append((target_id, eligible[target_id], len(scores), average))
                score_results.extend([(target_id, 1, average), (target_id, 2, average)])
    add("eval_target", "target_id batch_id section_id teacher_no", targets)
    add("eval_assignment", "assignment_id target_id enrollment_id", assignments)
    add("evaluation", "assignment_id total_score submitted_at", evaluations)
    add("eval_answer", "assignment_id indicator_id score", answers)
    add("eval_result", "target_id eligible_count response_count average_score", results)
    add("eval_indicator_result", "target_id indicator_id average_score", score_results)
    return batches


def insert_sql(table, columns):
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES"


def sql_value(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, bytes):
        return f"X'{value.hex()}'"
    if isinstance(value, str):
        return "'" + value.replace("'", "''").replace("\\", "\\\\") + "'"
    return str(value)


def dump_sql(output, batches, scale):
    with Path(output).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(f"-- 虚构教务样例。固定随机种子 {SEED}，规模 {scale}。\n"
                     "-- 在已执行 02-schema.sql 至 05-campus-periods.sql 的空业务库中导入一次。\n"
                     "SET NAMES utf8mb4;\nSTART TRANSACTION;\n")
        for table, columns, rows in batches:
            for offset in range(0, len(rows), 250):
                values = [f"({','.join(map(sql_value, row))})" for row in rows[offset:offset + 250]]
                stream.write(insert_sql(table, columns) + "\n" + ",\n".join(values) + ";\n")
        stream.write("COMMIT;\n")


def load_data(connection, batches):
    """在指定连接的单一事务中注入样例数据。"""
    connection.begin()
    try:
        with connection.cursor() as cursor:
            for table, columns, rows in batches:
                if rows:
                    placeholders = ", ".join(["%s"] * len(columns))
                    cursor.executemany(f"{insert_sql(table, columns)} ({placeholders})", rows)
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="直连模式从 DB_PASSWORD 读取数据库口令。")
    parser.add_argument("--dump-sql", type=Path, help="将样例写入指定 SQL 文件")
    parser.add_argument("--scale", type=int, default=1, help="数据规模倍数，默认 1")
    parser.add_argument("--database", default=os.getenv("DB_NAME"), help="直连模式的数据库名，亦可设置 DB_NAME")
    parser.add_argument("--host", default=os.getenv("DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=os.getenv("DB_PORT", "3306"))
    parser.add_argument("--user", default=os.getenv("DB_USER"))
    args = parser.parse_args()
    if not 1 <= args.scale <= 100:
        parser.error("--scale 必须在 1 至 100 之间")
    if not args.dump_sql and not (args.database and args.user):
        parser.error("直连模式需要 --database 和 --user，或设置 DB_NAME 和 DB_USER")
    batches = make_data(args.scale)
    if args.dump_sql:
        dump_sql(args.dump_sql, batches, args.scale)
    else:
        import pymysql

        with pymysql.connect(host=args.host, port=args.port, user=args.user, database=args.database,
                             password=os.getenv("DB_PASSWORD", ""), charset="utf8mb4") as connection:
            load_data(connection, batches)


if __name__ == "__main__":
    main()
