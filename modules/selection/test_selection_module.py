"""模块 3｜选课模块独立 MySQL 8.0 集成测试与并发抢课验证。

运行方式（在仓库根目录）：
    $env:DB_TEST_HOST = '127.0.0.1'
    $env:DB_TEST_PORT = '3306'
    $env:DB_TEST_USER = 'root'
    $env:DB_TEST_PASSWORD = '你的密码'
    python -m unittest modules/selection/test_selection_module.py -v

说明：
- 兼容 pymysql 或 mysql-connector-python 任一驱动，同时兼容 DB_TEST_* 与 TEST_DB_* 环境变量。
- 每个用例自动创建隔离临时库 selection_mod_test_*，加载 01~04 脚本并验证，结束自动删除。
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
from threading import Barrier
import unittest
from uuid import uuid4

MODULE_DIR = Path(__file__).resolve().parent


def load_driver():
    try:
        import pymysql  # type: ignore
        return "pymysql", pymysql
    except ImportError:
        pass
    try:
        import mysql.connector  # type: ignore
        return "mysql-connector", mysql.connector
    except ImportError as exc:
        raise RuntimeError(
            "未安装 MySQL Python 驱动，请安装 pymysql 或 mysql-connector-python"
        ) from exc


def db_config():
    keys = ("USER", "PASSWORD", "HOST", "PORT", "SOCKET")
    legacy = any("TEST_DB_" + k in os.environ for k in keys)
    canonical = any("DB_TEST_" + k in os.environ for k in keys)
    if not legacy and not canonical:
        return None
    prefix = "TEST_DB_" if legacy and not canonical else "DB_TEST_"
    cfg = {
        "user": os.environ[prefix + "USER"],
        "password": os.environ.get(prefix + "PASSWORD", ""),
    }
    sock = os.environ.get(prefix + "SOCKET")
    if sock:
        cfg["unix_socket"] = sock
    else:
        cfg["host"] = os.environ.get(prefix + "HOST", "127.0.0.1")
        cfg["port"] = int(os.environ.get(prefix + "PORT", "3306"))
    return cfg


def open_connection(cfg, database=None, *, autocommit=True):
    driver_name, driver = load_driver()
    if driver_name == "pymysql":
        kwargs = {
            "user": cfg["user"],
            "password": cfg["password"],
            "charset": "utf8mb4",
            "autocommit": autocommit,
            "cursorclass": driver.cursors.DictCursor,
            "init_command": "SET time_zone = '+00:00', SESSION transaction_isolation = 'READ-COMMITTED'",
        }
        if "unix_socket" in cfg:
            kwargs["unix_socket"] = cfg["unix_socket"]
        else:
            kwargs["host"] = cfg["host"]
            kwargs["port"] = cfg["port"]
        if database:
            kwargs["database"] = database
        return driver_name, driver.connect(**kwargs)

    kwargs = {
        "user": cfg["user"],
        "password": cfg["password"],
        "charset": "utf8mb4",
        "collation": "utf8mb4_0900_ai_ci",
        "autocommit": autocommit,
    }
    if "unix_socket" in cfg:
        kwargs["unix_socket"] = cfg["unix_socket"]
    else:
        kwargs["host"] = cfg["host"]
        kwargs["port"] = cfg["port"]
    if database:
        kwargs["database"] = database
    cn = driver.connect(**kwargs)
    with cn.cursor() as cur:
        cur.execute("SET time_zone = '+00:00', SESSION transaction_isolation = 'READ-COMMITTED'")
    return driver_name, cn


def make_cursor(driver_name, cn):
    if driver_name == "pymysql":
        return cn.cursor()
    return cn.cursor(dictionary=True, buffered=True)


def split_sql_script(sql_text):
    """按 MySQL DELIMITER 指令切分脚本，支持触发器与存储过程。"""
    delimiter = ";"
    statements = []
    buffer = []
    for raw_line in sql_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        if stripped.upper().startswith("DELIMITER "):
            if buffer:
                stmt = "\n".join(buffer).strip()
                if stmt:
                    statements.append(stmt)
                buffer = []
            delimiter = stripped.split(None, 1)[1].strip()
            continue
        buffer.append(raw_line)
        joined = "\n".join(buffer)
        if joined.rstrip().endswith(delimiter):
            body = joined.rstrip()[: -len(delimiter)].strip()
            if body:
                statements.append(body)
            buffer = []
    if buffer:
        tail = "\n".join(buffer).strip()
        if tail:
            statements.append(tail)
    return statements


def execute_script(driver_name, cn, path):
    statements = split_sql_script(path.read_text(encoding="utf-8"))
    with make_cursor(driver_name, cn) as cur:
        for stmt in statements:
            cur.execute(stmt)
            # 消费存储过程返回的多结果集，避免后续语句出现 Commands out of sync
            if driver_name == "pymysql":
                while cur.nextset():
                    cur.fetchall()
            else:
                if cur.with_rows:
                    cur.fetchall()
                while cur.nextset():
                    if cur.with_rows:
                        cur.fetchall()


def call_proc(driver_name, cn, sql, params=()):
    """执行带 CALL 的语句并返回最后一个结果集的行列表。"""
    last_rows = []
    with make_cursor(driver_name, cn) as cur:
        cur.execute(sql, params)
        if driver_name == "pymysql":
            if cur.description:
                last_rows = cur.fetchall()
            while cur.nextset():
                if cur.description:
                    last_rows = cur.fetchall()
        else:
            if cur.with_rows:
                last_rows = cur.fetchall()
            while cur.nextset():
                if cur.with_rows:
                    last_rows = cur.fetchall()
    return last_rows


def extract_error(exc):
    errno = getattr(exc, "errno", None)
    if errno is None and getattr(exc, "args", None):
        errno = exc.args[0] if isinstance(exc.args[0], int) else None
    msg = getattr(exc, "msg", None)
    if msg is None and getattr(exc, "args", None):
        msg = str(exc.args[1]) if len(exc.args) > 1 else str(exc.args[0])
    return errno, str(msg)


@contextmanager
def selection_sandbox(cfg, *, load_seed=True):
    db_name = "selection_mod_test_" + uuid4().hex[:16]
    driver_name, admin = open_connection(cfg, autocommit=True)
    try:
        with make_cursor(driver_name, admin) as cur:
            cur.execute(
                f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
            )
        driver_name, cn = open_connection(cfg, database=db_name, autocommit=True)
        try:
            files = [
                "01-upstream-stubs.sql",
                "02-selection-schema.sql",
                "03-selection-routines.sql",
            ]
            if load_seed:
                files.append("04-seed.sql")
            for name in files:
                execute_script(driver_name, cn, MODULE_DIR / name)
            yield driver_name, cn, db_name
        finally:
            cn.close()
    finally:
        with make_cursor(driver_name, admin) as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
        admin.close()


class SelectionModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = db_config()
        if cls.cfg is None:
            raise unittest.SkipTest("未设置 DB_TEST_USER / TEST_DB_USER，跳过真实 MySQL 测试")

    def test_schema_objects_and_ddl_constraints(self):
        """校验 5 张新表、5 个视图、2 个触发器、11 个存储过程及静态 CHECK/UNIQUE/FK 约束。"""
        with selection_sandbox(self.cfg, load_seed=True) as (drv, cn, db_name):
            with make_cursor(drv, cn) as cur:
                cur.execute(
                    """SELECT table_name FROM information_schema.tables
                       WHERE table_schema = %s AND table_type = 'BASE TABLE'
                         AND table_name IN (
                             'selection_round','retake_application','enrollment',
                             'enroll_log','exempt_application'
                         )""",
                    (db_name,),
                )
                self.assertEqual(len(cur.fetchall()), 5)

                cur.execute(
                    """SELECT table_name FROM information_schema.views
                       WHERE table_schema = %s""",
                    (db_name,),
                )
                self.assertEqual(len(cur.fetchall()), 5)

                cur.execute(
                    """SELECT trigger_name FROM information_schema.triggers
                       WHERE trigger_schema = %s""",
                    (db_name,),
                )
                self.assertEqual(len(cur.fetchall()), 2)

                cur.execute(
                    """SELECT routine_name FROM information_schema.routines
                       WHERE routine_schema = %s AND routine_type = 'PROCEDURE'""",
                    (db_name,),
                )
                self.assertEqual(len(cur.fetchall()), 11)

                # CHECK: 轮次结束时间早于开始时间被拒（3819）
                with self.assertRaises(Exception) as ctx:
                    cur.execute(
                        """INSERT INTO selection_round
                           (term_code,round_name,round_kind,starts_at,ends_at,state)
                           VALUES ('2026-2027-1','非法轮次','MAIN',
                                   '2026-09-10 00:00:00','2026-09-09 00:00:00','OPEN')"""
                    )
                self.assertEqual(extract_error(ctx.exception)[0], 3819)

                # CHECK: 学生自选不允许 round_id 为 NULL（3819）
                with self.assertRaises(Exception) as ctx:
                    cur.execute(
                        """INSERT INTO enrollment
                           (student_no,section_id,round_id,enroll_source,study_type,state)
                           VALUES ('2024211001',7,NULL,'STUDENT_SELECT','FIRST','ENROLLED')"""
                    )
                self.assertEqual(extract_error(ctx.exception)[0], 3819)

                # CHECK: 重修申请已缴费但流水为空被拒（3819）
                with self.assertRaises(Exception) as ctx:
                    cur.execute(
                        """INSERT INTO retake_application
                           (student_no,course_code,term_code,study_type,reason,payment_state,payment_ref)
                           VALUES ('2023211001','CS101','2026-2027-1','RETAKE','重修','PAID',NULL)"""
                    )
                self.assertEqual(extract_error(ctx.exception)[0], 3819)

                # FK: 选课引用不存在的教学班触发标准 1452
                with self.assertRaises(Exception) as ctx:
                    cur.execute(
                        """INSERT INTO enrollment
                           (student_no,section_id,round_id,enroll_source,study_type,state)
                           VALUES ('2024211001',99999,NULL,'AUTO_REQUIRED','FIRST','ENROLLED')"""
                    )
                self.assertEqual(extract_error(ctx.exception)[0], 1452)

    def test_pure_sql_16_case_selftest(self):
        """执行 05-demo-tests.sql 的 16 项纯 MySQL 自测并断言全部 PASS。"""
        with selection_sandbox(self.cfg, load_seed=True) as (drv, cn, _):
            execute_script(drv, cn, MODULE_DIR / "05-demo-tests.sql")
            with make_cursor(drv, cn) as cur:
                cur.execute(
                    "SELECT case_no, case_name, result, detail FROM tmp_selection_test_report ORDER BY case_no"
                )
                report = cur.fetchall()
            self.assertEqual(len(report), 16)
            failed = [row for row in report if row["result"] != "PASS"]
            self.assertEqual(failed, [], f"以下自测项未通过: {failed}")

    def test_capacity_fallback_when_unscheduled(self):
        """未排教室时有效容量回退到 section.capacity（支持“先选后排”场景）。"""
        with selection_sandbox(self.cfg, load_seed=True) as (drv, cn, _):
            with make_cursor(drv, cn) as cur:
                cur.execute(
                    """INSERT INTO section
                       (section_id,offering_no,course_code,term_code,section_no,campus_code,
                        offered_credits,offered_hours,offered_nature,offered_assessment,
                        offering_kind,min_enrollment,capacity,enrolled_count,state)
                       VALUES (99,'2026-GE102-99','GE102','2026-2027-1','99','MAIN',
                               2.00,32,'公共选修','ASSESSMENT','PUBLIC_ELECTIVE',1,1,0,'OPEN')"""
                )
                cur.execute(
                    "SELECT planned_capacity, min_room_seats, effective_capacity "
                    "FROM v_section_effective_capacity WHERE section_id = 99"
                )
                row = cur.fetchone()
                self.assertEqual(row["planned_capacity"], 1)
                self.assertIsNone(row["min_room_seats"])
                self.assertEqual(row["effective_capacity"], 1)

            call_proc(
                drv, cn,
                "CALL sp_open_selection_round(1,'2026-2027-1','正选','MAIN','2026-09-01 00:00:00','2026-09-08 00:00:00',NULL)",
            )
            call_proc(
                drv, cn,
                "CALL sp_select_course(2,'2024211001',1,99,'FIRST',NULL,'2026-09-02 10:00:00')",
            )
            with self.assertRaises(Exception) as ctx:
                call_proc(
                    drv, cn,
                    "CALL sp_select_course(3,'2024211002',1,99,'FIRST',NULL,'2026-09-02 10:00:01')",
                )
            errno, msg = extract_error(ctx.exception)
            self.assertEqual(errno, 1644)
            self.assertIn("名额已满", msg)

    def test_concurrent_20_students_last_seat_race(self):
        """20 个独立连接同时抢最后 1 个教室座位：严格 1 人成功、19 人满员被拒、计数零差异。"""
        with selection_sandbox(self.cfg, load_seed=True) as (drv, cn, db_name):
            with make_cursor(drv, cn) as cur:
                # 新增 1 座位小教室与教学班（计划容量 50，教室座位 1 → 有效上限 1）
                cur.execute(
                    "INSERT INTO classroom VALUES ('M-ONE','MAIN','教三楼','3-1座',1,1,1)"
                )
                cur.execute(
                    """INSERT INTO section
                       (section_id,offering_no,course_code,term_code,section_no,campus_code,
                        offered_credits,offered_hours,offered_nature,offered_assessment,
                        offering_kind,min_enrollment,capacity,enrolled_count,state)
                       VALUES (50,'2026-GE102-RACE','GE102','2026-2027-1','50','MAIN',
                               2.00,32,'公共选修','ASSESSMENT','PUBLIC_ELECTIVE',1,50,0,'OPEN')"""
                )
                cur.execute(
                    "INSERT INTO schedule (schedule_id,section_id,room_code,day_of_week,first_period,last_period,active) "
                    "VALUES (50,50,'M-ONE',5,1,2,1)"
                )
                cur.execute("INSERT INTO schedule_week VALUES (50,1)")

                students = []
                for i in range(1, 21):
                    sno = f"202499{i:04d}"
                    aid = 100 + i
                    cur.execute(
                        "INSERT INTO student (student_no,class_no,student_name,academic_state) "
                        "VALUES (%s,'2024211101',%s,'ACTIVE')",
                        (sno, f"压测生{i}"),
                    )
                    cur.execute(
                        "INSERT INTO user_account (account_id,login_name,student_no,account_state) "
                        "VALUES (%s,%s,%s,'ACTIVE')",
                        (aid, sno, sno),
                    )
                    students.append((aid, sno))

            call_proc(
                drv, cn,
                "CALL sp_open_selection_round(1,'2026-2027-1','并发正选','MAIN','2026-09-01 00:00:00','2026-09-08 00:00:00',NULL)",
            )

            barrier = Barrier(len(students))

            def attempt(pair):
                aid, sno = pair
                dname, conn = open_connection(self.cfg, database=db_name, autocommit=True)
                try:
                    barrier.wait(timeout=15)
                    call_proc(
                        dname, conn,
                        "CALL sp_select_course(%s,%s,1,50,'FIRST',NULL,'2026-09-02 10:00:00')",
                        (aid, sno),
                    )
                    return ("OK", "")
                except Exception as exc:
                    errno, msg = extract_error(exc)
                    return (f"ERR_{errno}", msg)
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=len(students)) as pool:
                outcomes = list(pool.map(attempt, students))

            winners = [o for o in outcomes if o[0] == "OK"]
            full_rejects = [o for o in outcomes if o[0] == "ERR_1644" and "名额已满" in o[1]]
            self.assertEqual(len(winners), 1, f"期望 1 人成功，实际结果: {outcomes}")
            self.assertEqual(len(full_rejects), 19, f"期望 19 人满员被拒，实际结果: {outcomes}")

            with make_cursor(drv, cn) as cur:
                cur.execute("SELECT enrolled_count FROM section WHERE section_id = 50")
                self.assertEqual(cur.fetchone()["enrolled_count"], 1)
                cur.execute("SELECT COUNT(*) AS n FROM enrollment WHERE section_id = 50 AND state = 'ENROLLED'")
                self.assertEqual(cur.fetchone()["n"], 1)
                cur.execute(
                    """SELECT COUNT(*) AS n FROM enroll_log l
                       JOIN enrollment e ON e.enrollment_id = l.enrollment_id
                       WHERE e.section_id = 50 AND l.action_type = 'SELECT'"""
                )
                self.assertEqual(cur.fetchone()["n"], 1)

    def test_concurrent_same_student_conflicting_sections(self):
        """同一学生并发提交两门时间完全重叠的教学班（section 3 与 section 4）：严格 1 成 1 拒。"""
        with selection_sandbox(self.cfg, load_seed=True) as (drv, cn, db_name):
            call_proc(
                drv, cn,
                "CALL sp_open_selection_round(1,'2026-2027-1','并发正选','MAIN','2026-09-01 00:00:00','2026-09-08 00:00:00',NULL)",
            )
            barrier = Barrier(2)

            def attempt(section_id):
                dname, conn = open_connection(self.cfg, database=db_name, autocommit=True)
                try:
                    barrier.wait(timeout=10)
                    call_proc(
                        dname, conn,
                        "CALL sp_select_course(2,'2024211001',1,%s,'FIRST',NULL,'2026-09-02 10:00:00')",
                        (section_id,),
                    )
                    return ("OK", "")
                except Exception as exc:
                    errno, msg = extract_error(exc)
                    return (f"ERR_{errno}", msg)
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(attempt, [3, 4]))

            ok_cnt = sum(1 for code, _ in outcomes if code == "OK")
            clash_cnt = sum(1 for code, msg in outcomes if code == "ERR_1644" and "冲突" in msg)
            self.assertEqual((ok_cnt, clash_cnt), (1, 1), f"意外并发结果: {outcomes}")


if __name__ == "__main__":
    unittest.main()
