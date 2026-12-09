"""Exercise the exam module in a disposable or dedicated local MySQL instance."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Barrier
import time
from uuid import uuid4


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BASE_REF = "8fe4961190cc6f609b4c89d9d2ed83786f284545"
TEST_DATABASE = "exam_module_test"
PREFLIGHT_DATABASE = "exam_preflight"
OLD_TABLES = ("exam_room", "exam_seat", "invigilation", "deferral_req", "exam")
INIT_FILES = ("sql/03-backend-access.sql", "sql/04-schedule-break.sql", "sql/05-campus-periods.sql")
GRADE_SHEET_SOURCE_DDL = """
ALTER TABLE grade_sheet MODIFY section_id BIGINT UNSIGNED NULL,
ADD CONSTRAINT ck_grade_sheet_source CHECK ((exam_id IS NULL) <> (section_id IS NULL));
"""
MYSQL_OPTIONS = {"encoding": "utf-8", "capture_output": True, "timeout": 40,
                 "creationflags": subprocess.CREATE_NO_WINDOW}


def read_at(repo, ref, path):
    return subprocess.check_output(["git", "-C", repo, "show", f"{ref}:{path}"]).decode("utf-8")


def compose_schema(base, draft):
    base = base.replace("\r\n", "\n")
    for table in OLD_TABLES:
        pattern = rf"^CREATE TABLE {table} \(\n.*?^\) ENGINE=InnoDB;\n"
        replacement = draft + "\n" if table == "exam" else ""
        base, count = re.subn(pattern, lambda _: replacement, base, flags=re.M | re.S)
        if count != 1:
            raise ValueError(f"Expected one legacy definition for {table}, found {count}")
    return base


def run_mysql_script(client, statement, **options):
    # On Windows, a regular input file avoids intermittent empty responses on piped SQL.
    with tempfile.TemporaryFile() as script:
        script.write((statement + "\n").encode("utf-8"))
        script.seek(0)
        return subprocess.run(client, stdin=script, **options)


def mysql_queries(client, schema):
    def sql(statement, database=schema, error=None):
        command = client + ([database] if database else [])
        result = run_mysql_script(command, statement, **MYSQL_OPTIONS)
        if error is not None:
            if result.returncode and f"ERROR {error} (" in result.stderr:
                return result.stderr.strip()
            raise AssertionError(f"Expected MySQL error {error}: {statement[:150]} {result.stderr}")
        if result.returncode:
            raise RuntimeError(f"MySQL statement failed: {statement[:150]}\n{result.stderr}")
        return result.stdout.strip()

    return sql


def pymysql_queries(profile, schema):
    import pymysql
    from pymysql.constants import CLIENT, FIELD_TYPE
    from pymysql.converters import conversions

    types = conversions.copy()
    for field in (FIELD_TYPE.DATETIME, FIELD_TYPE.TIMESTAMP, FIELD_TYPE.DATE, FIELD_TYPE.TIME):
        types[field] = str

    def sql(statement, database=schema, error=None):
        try:
            with pymysql.connect(
                host="127.0.0.1", read_default_file=str(profile), read_default_group="client",
                database=database, autocommit=True, charset="utf8mb4", conv=types,
                connect_timeout=8, read_timeout=40, write_timeout=40, client_flag=CLIENT.MULTI_STATEMENTS,
                ssl_ca=str(profile.parent / "data" / "ca.pem"), ssl_verify_cert=True, ssl_verify_identity=False,
            ) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(statement)
                    lines = []
                    while True:
                        if cursor.description:
                            for row in cursor.fetchall():
                                lines.append("\t".join("NULL" if value is None else str(value) for value in row))
                        if not cursor.nextset():
                            break
        except pymysql.MySQLError as failure:
            if error is not None and failure.args[0] == error:
                return str(failure)
            raise RuntimeError(f"MySQL statement failed: {statement[:150]}\n{failure}") from failure
        if error is not None:
            raise AssertionError(f"Expected MySQL error {error}: {statement[:150]}")
        return "\n".join(lines).strip()

    return sql


def dedicated_test_queries(profile, schema=TEST_DATABASE, *, use_pymysql=False):
    profile = profile.resolve(strict=True)
    if use_pymysql:
        sql = pymysql_queries(profile, schema)
    else:
        mysql = shutil.which("mysql")
        if mysql is None:
            raise RuntimeError("Put the mysql client on PATH")
        client = [mysql, f"--defaults-file={profile}", "--protocol=TCP", "--host=127.0.0.1",
                  "--default-character-set=utf8mb4", "-BN"]
        sql = mysql_queries(client, schema)
    bind_address, datadir = sql("SELECT @@bind_address, @@datadir", None).split("\t")
    if bind_address != "127.0.0.1" or Path(datadir).resolve() != profile.parent / "data":
        raise RuntimeError("The profile must point to the dedicated loopback instance beside its data directory")
    return sql


def create_database(sql, name):
    # The name is a command-owned constant or a generated scratch name.
    sql(f"CREATE DATABASE {name} CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci", None)


def load_database(sql, repo, commit, name=PREFLIGHT_DATABASE, *, create=True):
    base = read_at(repo, commit, "sql/02-schema.sql")
    draft = (REPO / "sql" / "exam-module" / "01-schema.sql").read_text(encoding="utf-8")
    fixture = (HERE / "fixtures.sql").read_text(encoding="utf-8")
    staged = compose_schema(base, draft)
    if create:
        create_database(sql, name)
    sql(staged)
    for path in INIT_FILES:
        sql(read_at(repo, commit, path))
    sql(fixture)
    return base.replace("\r\n", "\n")


def complete_sample_data(sql):
    sql("""
        START TRANSACTION;
        INSERT INTO invigilation (exam_id,teacher_no,room_code)
        SELECT fixture.exam_id,fixture.teacher_no,fixture.room_code
        FROM (
            SELECT 101 AS exam_id,'T-B' AS teacher_no,'A102' AS room_code
            UNION ALL SELECT 102,'T-C','A102'
            UNION ALL SELECT 103,'T-C','A102'
        ) AS fixture
        WHERE EXISTS (
            SELECT 1 FROM exam_candidate k WHERE k.exam_id=fixture.exam_id AND k.room_code=fixture.room_code
        ) AND NOT EXISTS (
            SELECT 1 FROM invigilation i WHERE i.exam_id=fixture.exam_id AND i.room_code=fixture.room_code
        );
        INSERT INTO grade (sheet_id,enrollment_id,grade_flag,credits_snapshot,hours_snapshot,nature_snapshot)
        SELECT sh.sheet_id,k.enrollment_id,'ABSENT',s.offered_credits,s.offered_hours,s.offered_nature
        FROM grade_sheet sh JOIN exam x USING (exam_id)
        JOIN exam_candidate k USING (exam_id) JOIN enrollment e USING (enrollment_id)
        JOIN section s ON s.section_id=e.section_id
        WHERE sh.state='PUBLISHED' AND x.exam_period='FINAL' AND x.attempt_kind='REGULAR'
          AND k.enrollment_id=4 AND e.student_no='S4'
          AND NOT EXISTS (SELECT 1 FROM grade g WHERE g.sheet_id=sh.sheet_id AND g.enrollment_id=k.enrollment_id);
        UPDATE section s SET enrolled_count=(
            SELECT COUNT(*) FROM enrollment e WHERE e.section_id=s.section_id AND e.state IN ('ENROLLED','COMPLETED')
        )
        WHERE s.section_id=2 AND s.offering_no='DB26-B';
        COMMIT;
    """)


@contextmanager
def isolated_mysql():
    programs = {name: shutil.which(name) for name in ("mysql", "mysqld", "mysqladmin")}
    if any(path is None for path in programs.values()):
        raise RuntimeError("Put mysql, mysqld, and mysqladmin from MySQL Server 8.0 on PATH")

    with tempfile.TemporaryDirectory(prefix="exam-preflight-") as directory:
        root = Path(directory).resolve()
        data = root / "data"
        error_log = root / "mysql-error.log"
        memory_name = "exam_" + uuid4().hex
        server_args = [programs["mysqld"], "--no-defaults", f"--datadir={data}", f"--log-error={error_log}"]
        initialized = subprocess.run(server_args + ["--initialize-insecure"], **MYSQL_OPTIONS)
        if initialized.returncode:
            detail = error_log.read_text(encoding="utf-8", errors="replace") if error_log.is_file() else initialized.stderr
            raise RuntimeError(f"MySQL initialization failed: {detail}")

        conn = ["--no-defaults", "--protocol=MEMORY", f"--shared-memory-base-name={memory_name}", "-uroot"]
        client = [programs["mysql"], *conn, "--default-character-set=utf8mb4", "-BN"]
        sql = mysql_queries(client, PREFLIGHT_DATABASE)

        server = subprocess.Popen(server_args + ["--skip-networking", "--mysqlx=OFF", "--shared-memory",
                                                  f"--shared-memory-base-name={memory_name}"],
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for _ in range(80):
                if server.poll() is not None:
                    break
                ready = subprocess.run(client + ["-e", "SELECT 1"], **MYSQL_OPTIONS)
                if ready.returncode == 0:
                    yield sql
                    return
                time.sleep(0.35)
            detail = error_log.read_text(encoding="utf-8", errors="replace") if error_log.is_file() else ""
            raise RuntimeError(f"Isolated MySQL did not start: {detail}")
        finally:
            if server.poll() is None:
                try:
                    subprocess.run([programs["mysqladmin"], *conn, "shutdown"], **MYSQL_OPTIONS, check=True)
                    server.wait(timeout=10)
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    if server.poll() is None:
                        server.kill()
                        server.wait(timeout=10)


def native_mysql_output(sql, statements, expected_errors=()):
    memory, port, database = sql("SELECT @@shared_memory_base_name,@@port,DATABASE()").split("\t")
    if port != "0" or not re.fullmatch(r"exam_[0-9a-f]{32}", memory):
        raise RuntimeError("Raw evidence requires the script-owned shared-memory instance")
    client = [
        "mysql", "--no-defaults", "--protocol=MEMORY",
        f"--shared-memory-base-name={memory}", "-uroot", "--default-character-set=utf8mb4",
        "--force", "--unbuffered", "-vvv", database,
    ]
    options = dict(MYSQL_OPTIONS, capture_output=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    result = run_mysql_script(client, statements, **options)
    errors = tuple(int(code) for code in re.findall(r"^ERROR (\d+) ", result.stdout, re.MULTILINE))
    if result.returncode or errors != expected_errors:
        raise AssertionError(f"Expected MySQL errors {expected_errors}, got {errors}\n{result.stdout}")
    return result.stdout.rstrip()


def verify_draft(sql, base, concurrency=2):
    count = 0

    def check(label, query, expected):
        nonlocal count
        actual = sql(query)
        if actual != expected:
            raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")
        count += 1
        print(f"通过 {label}", flush=True)

    def reject(label, query, error):
        nonlocal count
        sql(query, error=error)
        count += 1
        print(f"通过 {label}，MySQL {error}", flush=True)

    check("完整库只加载新版四张考试表", """
        SELECT GROUP_CONCAT(table_name ORDER BY table_name)
        FROM information_schema.tables
        WHERE table_schema = DATABASE() AND table_name IN
          ('exam','exam_room','exam_seat','exam_candidate','invigilation','deferral_req')
    """, "deferral_req,exam,exam_candidate,invigilation")
    check("考试四表不保存准考证号和座位号", """
        SELECT COUNT(*) FROM information_schema.columns
        WHERE table_schema = DATABASE()
          AND table_name IN ('exam','exam_candidate','invigilation','deferral_req')
          AND column_name IN ('ticket_no','seat_no')
    """, "0")
    reject("创建场次和首批考生时，外键错误会中断事务", """
        START TRANSACTION;
        INSERT INTO exam (exam_period,attempt_kind,starts_at,ends_at)
        VALUES ('MIDTERM','REGULAR','2026-11-12 09:00','2026-11-12 11:00');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES (LAST_INSERT_ID(),1,'MISSING');
        COMMIT;
    """, 1452)
    check("首批名单保存失败后无空场次残留", "SELECT COUNT(*) FROM exam", "0")

    eligible_selection = "assessment='EXAM' AND enrollment_state IN ('ENROLLED','COMPLETED')"
    check("选课过滤排除考查和退选记录", f"""
        SELECT GROUP_CONCAT(enrollment_id ORDER BY enrollment_id)
        FROM preflight_enrollment_result WHERE {eligible_selection}
    """, "1,2,3,6")
    check("同编号两组进入名单，排除异年同名课程", f"""
        SELECT GROUP_CONCAT(CONCAT(enrollment_id, ':', teaching_teacher) ORDER BY enrollment_id)
        FROM preflight_enrollment_result
        WHERE course_code='DB26' AND {eligible_selection}
    """, "1:T-A,2:T-A,3:T-B")
    check("按学期、课程和选课对应的老师汇总教学班名单", f"""
        SELECT origin_term,course_code,teaching_teacher,GROUP_CONCAT(student_no ORDER BY student_no)
        FROM preflight_enrollment_result
        WHERE course_code='DB26' AND {eligible_selection}
        GROUP BY origin_term,course_code,teaching_teacher
        ORDER BY teaching_teacher
    """, "2026-2027-1\tDB26\tT-A\tS1,S2\n2026-2027-1\tDB26\tT-B\tS3")

    correct_term = """SELECT COUNT(DISTINCT origin_term)=1 FROM preflight_enrollment_result
                      WHERE course_code='DB26'"""
    check("发现同一课程编号跨学期时，排考输入校验不通过", f"""
        START TRANSACTION;
        INSERT INTO section (section_id,offering_no,course_code,term_code,section_no,campus_code,
                             offered_credits,offered_hours,offered_nature,offered_assessment,capacity)
        VALUES (5,'DB26-WRONG','DB26','2025-2026-1','01','CP',3,48,'专业课','EXAM',30);
        INSERT INTO section_teacher (section_id,teacher_no,duty) VALUES (5,'T-A','LEAD');
        INSERT INTO round_section (round_id,section_id) VALUES (2,5);
        INSERT INTO enrollment (section_id,student_no,round_id,state) VALUES (5,'S6',2,'ENROLLED');
        {correct_term};
        ROLLBACK;
    """, "0")

    # 课程锁覆盖场次查重和第一组名单的写入。
    start = Barrier(concurrency)

    hold_seconds = 1.5 if concurrency > 2 else 0

    def create_final(teacher_no, starts_at, ends_at, *, keep=True, hold=0):
        finish = "COMMIT" if keep else "ROLLBACK"
        return sql(f"""
            SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED;
            START TRANSACTION;
            SELECT course_code FROM course WHERE course_code='DB26' FOR UPDATE;
            SET @slot_exists = EXISTS (
                SELECT 1 FROM exam x JOIN exam_candidate k USING (exam_id)
                JOIN preflight_enrollment_result n USING (enrollment_id)
                WHERE n.course_code='DB26'
                  AND x.exam_period='FINAL' AND x.attempt_kind='REGULAR' AND x.state<>'CANCELLED'
            );
            INSERT INTO exam (exam_period,attempt_kind,starts_at,ends_at,state)
            SELECT 'FINAL','REGULAR','{starts_at}','{ends_at}','DRAFT'
            WHERE @slot_exists=0 AND ({correct_term}) AND EXISTS (
                SELECT 1 FROM preflight_enrollment_result n JOIN term t ON t.term_code=n.origin_term
                WHERE n.course_code='DB26' AND {eligible_selection} AND teaching_teacher='{teacher_no}'
                  AND CAST('{starts_at}' AS DATETIME(3))>=DATE_ADD(DATE_SUB(t.starts_on,INTERVAL WEEKDAY(t.starts_on) DAY),INTERVAL 16 WEEK)
                  AND CAST('{ends_at}' AS DATETIME(3))<=DATE_ADD(DATE_SUB(t.starts_on,INTERVAL WEEKDAY(t.starts_on) DAY),INTERVAL 18 WEEK)
            );
            SET @created=ROW_COUNT(), @exam_id=LAST_INSERT_ID();
            INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
            SELECT @exam_id,enrollment_id,IF(teaching_teacher='T-A','A101','A102')
            FROM preflight_enrollment_result
            WHERE @created=1 AND course_code='DB26' AND {eligible_selection} AND teaching_teacher='{teacher_no}';
            DO IF(@created=1 AND {hold}>0,SLEEP({hold}),0);
            SELECT @created;
            {finish};
        """).rsplit("\n", 1)[-1]

    def create_final_concurrently(teacher_no):
        start.wait(timeout=20)
        return create_final(teacher_no, "2026-12-21 09:00:00", "2026-12-21 11:00:00", hold=hold_seconds)

    if create_final("T-C", "2026-12-21 09:00:00", "2026-12-21 11:00:00") != "0":
        raise AssertionError("A teacher without a teaching group was allowed to set exam time")
    check("监考老师身份不授予定时权限", "SELECT COUNT(*) FROM exam", "0")
    for date in ("2026-12-14", "2027-01-04"):
        if create_final("T-A", f"{date} 09:00:00", f"{date} 11:00:00") != "0":
            raise AssertionError(f"A final exam was allowed outside weeks 17 and 18: {date}")
    check("期末正考在第16周或第19周都无法创建", "SELECT COUNT(*) FROM exam", "0")
    term_edges = (
        ("2026-12-20 23:59:59.999", "2026-12-21 00:00:00.000", "0"),
        ("2026-12-21 00:00:00.000", "2026-12-21 00:00:00.001", "1"),
        ("2027-01-03 23:59:59.999", "2027-01-04 00:00:00.000", "1"),
        ("2027-01-03 23:59:59.999", "2027-01-04 00:00:00.001", "0"),
    )
    for begins, ends, expected in term_edges:
        if create_final("T-A", begins, ends, keep=False) != expected:
            raise AssertionError(f"Unexpected final exam boundary result: {begins} / {ends}")
    check("期末第17周起点、第18周终点和跨界1毫秒", "SELECT COUNT(*) FROM exam", "0")
    teachers = ("T-A", "T-B")
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        winners = sorted(pool.map(create_final_concurrently, (teachers[i % 2] for i in range(concurrency))))
    if winners != ["0"] * (concurrency - 1) + ["1"]:
        raise AssertionError(f"Unexpected concurrent result: {winners}")
    final = int(sql("SELECT exam_id FROM exam WHERE exam_period='FINAL'"))
    first_teacher = sql(f"""
        SELECT DISTINCT n.teaching_teacher FROM exam_candidate k
        JOIN preflight_enrollment_result n USING (enrollment_id) WHERE k.exam_id={final}
    """)
    if first_teacher not in {"T-A", "T-B"}:
        raise AssertionError(f"The first transaction must include exactly one teaching group: {first_teacher}")
    other_teacher = "T-B" if first_teacher == "T-A" else "T-A"

    def publish_final():
        return sql(f"""
            START TRANSACTION;
            SELECT course_code INTO @course FROM course WHERE course_code='DB26' FOR UPDATE;
            UPDATE exam x SET state='PUBLISHED'
            WHERE x.exam_id={final} AND x.state='DRAFT' AND EXISTS (
                SELECT 1 FROM preflight_enrollment_result WHERE course_code=@course AND {eligible_selection}
            ) AND NOT EXISTS (
                SELECT 1 FROM preflight_enrollment_result n WHERE n.course_code=@course AND {eligible_selection}
                AND NOT EXISTS (SELECT 1 FROM exam_candidate k WHERE k.exam_id=x.exam_id AND k.enrollment_id=n.enrollment_id)
            ) AND NOT EXISTS (
                SELECT 1 FROM exam_candidate k WHERE k.exam_id=x.exam_id AND NOT EXISTS (
                    SELECT 1 FROM preflight_enrollment_result n
                    WHERE n.enrollment_id=k.enrollment_id AND n.course_code=@course AND {eligible_selection}
                )
            );
            SELECT ROW_COUNT();
            COMMIT;
        """)

    if publish_final() != "0":
        raise AssertionError("The exam was published before both teaching groups were assigned")
    check("老师定时和第一组一起保存，另一组尚未分配时无法发布", f"""
        SELECT x.state,(SELECT COUNT(DISTINCT n.teaching_teacher) FROM exam_candidate k
                        JOIN preflight_enrollment_result n USING (enrollment_id) WHERE k.exam_id=x.exam_id)
        FROM exam x WHERE x.exam_id={final}
    """, "DRAFT\t1")
    if create_final(other_teacher, "2026-12-21 13:00:00", "2026-12-21 15:00:00") != "0":
        raise AssertionError("A second time was accepted for the same course and phase")
    sql(f"""
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
        SELECT {final},enrollment_id,IF(teaching_teacher='T-A','A101','A102')
        FROM preflight_enrollment_result
        WHERE course_code='DB26' AND {eligible_selection} AND teaching_teacher='{other_teacher}';
    """)
    for enrollment_id in (4, 5, 6):
        sql(f"INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES ({final},{enrollment_id},'A103')")
        if publish_final() != "0":
            raise AssertionError(f"The exam accepted an ineligible enrollment at publication: {enrollment_id}")
        sql(f"DELETE FROM exam_candidate WHERE exam_id={final} AND enrollment_id={enrollment_id}")
    check("退选、考查和异年同名课程混入草稿时不能发布",
          f"SELECT state FROM exam WHERE exam_id={final}", "DRAFT")
    if publish_final() != "1":
        raise AssertionError("The exam should be publishable after both teaching groups are assigned")
    check(f"{concurrency} 个并发创建请求只留一个期末场次，两间考场共用时间", """
        SELECT COUNT(DISTINCT x.exam_id), COUNT(DISTINCT k.room_code), TIME_FORMAT(MIN(x.starts_at),'%H:%i:%s'), COUNT(*)
        FROM exam x JOIN exam_candidate k USING (exam_id)
    """, "1\t2\t09:00:00\t3")
    check("同课程同阶段另填时间不会另建场次，A、B 两组仍共用原时间", """
        SELECT COUNT(DISTINCT n.teaching_teacher),COUNT(DISTINCT x.exam_id),
               TIME_FORMAT(MIN(x.starts_at),'%H:%i:%s'),TIME_FORMAT(MAX(x.ends_at),'%H:%i:%s')
        FROM exam x JOIN exam_candidate k USING (exam_id)
        JOIN preflight_enrollment_result n USING (enrollment_id)
        WHERE n.course_code='DB26' AND x.exam_period='FINAL' AND x.attempt_kind='REGULAR'
    """, "2\t1\t09:00:00\t11:00:00")
    check("期中教学周检查上课冲突，期末正考在第17周无正常上课冲突", """
        WITH plans AS (
            SELECT 'MIDTERM' AS exam_period,CAST('2026-11-02 09:15' AS DATETIME) AS starts_at,
                   CAST('2026-11-02 10:15' AS DATETIME) AS ends_at
            UNION ALL SELECT 'FINAL','2026-12-21 09:00','2026-12-21 11:00'
        ), school_times AS (
            SELECT p.*,t.term_code,
                   DATEDIFF(DATE(p.starts_at),DATE_SUB(t.starts_on,INTERVAL WEEKDAY(t.starts_on) DAY)) DIV 7 + 1 AS week_no
            FROM plans p JOIN term t ON t.term_code='2026-2027-1'
        )
        SELECT p.exam_period,p.week_no,
               COUNT(DISTINCT IF(s.room_code='A103',s.schedule_id,NULL)),
               COUNT(DISTINCT IF(st.teacher_no='T-A',s.schedule_id,NULL)),
               COUNT(DISTINCT IF(n.student_no='S1',s.schedule_id,NULL))
        FROM school_times p LEFT JOIN v_schedule_slot s ON s.term_code=p.term_code
            AND s.week_no=p.week_no AND s.week_no BETWEEN 1 AND 16
            AND s.day_of_week=WEEKDAY(p.starts_at)+1 AND s.starts_at<TIME(p.ends_at) AND s.ends_at>TIME(p.starts_at)
        LEFT JOIN schedule_teacher st USING (schedule_id)
        LEFT JOIN enrollment n ON n.section_id=s.section_id AND n.state IN ('ENROLLED','COMPLETED')
        GROUP BY p.exam_period,p.week_no ORDER BY p.week_no
    """, "MIDTERM\t10\t1\t1\t1\nFINAL\t17\t0\t0\t0")

    sql(f"""INSERT INTO invigilation (exam_id,teacher_no,room_code)
            VALUES ({final},'T-A','A101'),({final},'T-C','A101'),({final},'T-B','A102')""")
    check("同间考场允许多位监考老师，监考可由授课老师或他人承担", """
        SELECT DISTINCT n.teaching_teacher,i.teacher_no,i.room_code
        FROM invigilation i JOIN exam_candidate k USING (exam_id, room_code)
        JOIN preflight_enrollment_result n USING (enrollment_id) ORDER BY i.room_code,i.teacher_no
    """, "T-A\tT-A\tA101\nT-A\tT-C\tA101\nT-B\tT-B\tA102")
    check("实际使用的每间教室都可以检查出至少一位监考", f"""
        SELECT COUNT(DISTINCT k.room_code) FROM exam_candidate k
        WHERE k.exam_id={final} AND NOT EXISTS (
            SELECT 1 FROM invigilation i WHERE i.exam_id=k.exam_id AND i.room_code=k.room_code
        )
    """, "0")
    check("保存时可识别超过教室容量的请求", f"""
        SELECT (COUNT(*) + 1 > c.exam_capacity)
        FROM exam_candidate k JOIN classroom c USING (room_code)
        WHERE k.exam_id={final} AND k.room_code='A101' GROUP BY c.exam_capacity
    """, "1")
    sql("""
        INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at)
        VALUES (95,'MIDTERM','REGULAR','2026-11-04 09:00','2026-11-04 11:00');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES (95,2,'A103');
    """)
    room_race = Barrier(concurrency)

    def reserve_room(teacher_no, enrollment_id, *, hold=0):
        return sql(f"""
            SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED;
            START TRANSACTION;
            SELECT exam_capacity INTO @capacity FROM classroom WHERE room_code='A103' AND is_active FOR UPDATE;
            SET @occupants = (SELECT COUNT(*) FROM exam_candidate WHERE exam_id=95 AND room_code='A103');
            INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
            SELECT 95,enrollment_id,'A103' FROM preflight_enrollment_result
            WHERE enrollment_id={enrollment_id} AND teaching_teacher='{teacher_no}'
              AND course_code='DB26' AND {eligible_selection} AND @occupants<@capacity;
            SET @reserved=ROW_COUNT();
            DO IF(@reserved=1 AND {hold}>0,SLEEP({hold}),0);
            SELECT @reserved;
            COMMIT;
        """)

    for active, capacity in ((0, 2), (1, 0)):
        sql(f"UPDATE classroom SET is_active={active},exam_capacity={capacity} WHERE room_code='A103'")
        if reserve_room("T-A", 1) != "0":
            raise AssertionError(f"An inactive or zero-capacity room accepted an assignment: {active}/{capacity}")
    check("停用教室和考试容量为零的教室拒绝新增考生",
          "SELECT COUNT(*) FROM exam_candidate WHERE exam_id=95", "1")
    sql("UPDATE classroom SET is_active=1,exam_capacity=2 WHERE room_code='A103'")

    def claim_room(place):
        room_race.wait(timeout=20)
        return reserve_room(*place, hold=hold_seconds)

    requests = (("T-A", 1), ("T-B", 3))
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        claims = sorted(pool.map(claim_room, (requests[i % 2] for i in range(concurrency))))
    if claims != ["0"] * (concurrency - 1) + ["1"]:
        raise AssertionError(f"Unexpected room capacity race result: {claims}")
    check(f"{concurrency} 个并发请求争最后一席，实到人数等于考试容量", """
        SELECT COUNT(*),c.exam_capacity FROM exam_candidate k JOIN classroom c USING (room_code)
        WHERE k.exam_id=95 AND k.room_code='A103' GROUP BY c.exam_capacity
    """, "2\t2")
    sql("DELETE FROM exam_candidate WHERE exam_id=95; DELETE FROM exam WHERE exam_id=95;")
    check("不存在空考场记录，可检查错误的监考教室组合", f"""
        SELECT NOT EXISTS (SELECT 1 FROM exam_candidate WHERE exam_id={final} AND room_code='A103')
    """, "1")
    check("考试时间交叠按半开区间比较", f"""
        SELECT starts_at < '2026-12-21 11:30:00' AND ends_at > '2026-12-21 10:30:00',
               starts_at < '2026-12-21 12:00:00' AND ends_at > '2026-12-21 11:00:00'
        FROM exam WHERE exam_id={final}
    """, "1\t0")
    check("同场两个授课组可共用一间有余量的教室和同一监考", f"""
        START TRANSACTION;
        UPDATE classroom SET exam_capacity=3 WHERE room_code='A101';
        UPDATE exam_candidate SET room_code='A101' WHERE exam_id={final} AND enrollment_id=3;
        DELETE FROM invigilation WHERE exam_id={final} AND room_code='A102';
        SELECT COUNT(DISTINCT n.teaching_teacher), COUNT(DISTINCT k.room_code), COUNT(*) <= c.exam_capacity,
               (SELECT COUNT(*) FROM invigilation WHERE exam_id={final} AND room_code='A101' AND teacher_no='T-C')
        FROM exam_candidate k JOIN preflight_enrollment_result n USING (enrollment_id)
        JOIN classroom c USING (room_code) WHERE k.exam_id={final} GROUP BY c.exam_capacity;
        ROLLBACK;
    """, "2\t1\t1\t1")
    check("自己的场次不计冲突，其他同时间场次不能共用教室或监考", f"""
        START TRANSACTION;
        INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at)
        VALUES (100,'FINAL','REGULAR','2026-12-21 10:30','2026-12-21 11:45');
        SELECT p.exam_id,
               EXISTS (SELECT 1 FROM exam_candidate k JOIN exam x USING (exam_id)
                       WHERE k.room_code='A101' AND x.exam_id<>p.exam_id AND x.state='PUBLISHED'
                         AND x.starts_at<p.ends_at AND x.ends_at>p.starts_at),
               EXISTS (SELECT 1 FROM invigilation i JOIN exam x USING (exam_id)
                       WHERE i.teacher_no='T-C' AND x.exam_id<>p.exam_id AND x.state='PUBLISHED'
                         AND x.starts_at<p.ends_at AND x.ends_at>p.starts_at)
        FROM exam p WHERE p.exam_id IN ({final},100) ORDER BY p.exam_id;
        ROLLBACK;
    """, f"{final}\t0\t0\n100\t1\t1")

    reject("考试起止时间倒置", """
        INSERT INTO exam (exam_period,attempt_kind,starts_at,ends_at)
        VALUES ('FINAL','REGULAR','2026-12-21 11:00','2026-12-21 09:00')
    """, 3819)
    reject("考试开始时间和结束时间完全相等", """
        INSERT INTO exam (exam_period,attempt_kind,starts_at,ends_at)
        VALUES ('MIDTERM','REGULAR','2026-11-12 09:00:00.000','2026-11-12 09:00:00.000')
    """, 3819)
    check("考场交接精确到1毫秒，贴边可用和重叠必须区分", """
        SELECT
            TIMESTAMP('2026-11-12 11:00:00.000') < TIMESTAMP('2026-11-12 11:00:00.000'),
            TIMESTAMP('2026-11-12 10:59:59.999') < TIMESTAMP('2026-11-12 11:00:00.000')
    """, "0\t1")
    check("教室座位和考试容量可存 SMALLINT UNSIGNED 上限65535", """
        START TRANSACTION;
        UPDATE classroom SET seat_count=65535,exam_capacity=65535 WHERE room_code='A103';
        SELECT seat_count,exam_capacity FROM classroom WHERE room_code='A103';
        ROLLBACK;
    """, "65535\t65535")
    reject("教室容量超出 SMALLINT UNSIGNED 上限", """
        UPDATE classroom SET seat_count=65536 WHERE room_code='A103'
    """, 1264)
    check("正考和补缓考是场次性质，补考与缓考不分别建场次", """
        SELECT LOWER(column_type) FROM information_schema.columns WHERE table_schema=DATABASE()
        AND table_name='exam' AND column_name='attempt_kind'
    """, "enum('regular','follow_up')")
    reject("同一选课记录不能在同场分到另一间教室", f"""
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES ({final},1,'A102')
    """, 1062)
    reject("考生安排必须引用已存在的选课记录", f"""
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES ({final},999,'A101')
    """, 1452)
    reject("同一老师不能在同场监考两间教室", f"""
        INSERT INTO invigilation (exam_id,teacher_no,room_code) VALUES ({final},'T-C','A102')
    """, 1062)
    reject("分配考生时考场编号必须存在", f"""
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES ({final},6,'MISSING')
    """, 1452)
    reject("监考教师工号必须存在", f"""
        INSERT INTO invigilation (exam_id,teacher_no,room_code) VALUES ({final},'MISSING','A101')
    """, 1452)
    check("缓考理由500字和证明引用250字的长度上限可保存", """
        START TRANSACTION;
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING',REPEAT('因',500),REPEAT('证',250));
        SELECT CHAR_LENGTH(reason),CHAR_LENGTH(evidence_ref)
        FROM deferral_req WHERE enrollment_id=6 AND exam_period='BEGINNING';
        ROLLBACK;
    """, "500\t250")
    reject("缓考申请理由为空白", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING','   ','demo-proof')
    """, 3819)
    reject("缓考理由只有制表符和换行", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING',CHAR(9,10,13 USING utf8mb4),'demo-proof')
    """, 3819)
    reject("缓考证明引用只有全角空格和制表符", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING','样例原因',CONCAT('　',CHAR(9 USING utf8mb4)))
    """, 3819)
    reject("缓考理由超出500字", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING',REPEAT('因',501),'demo-proof')
    """, 1406)
    reject("缓考证明引用超出250字", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref)
        VALUES (6,'BEGINNING','样例原因',REPEAT('证',251))
    """, 1406)

    sql(f"""
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref,requested_at)
        SELECT k.enrollment_id,x.exam_period,'样例原因','demo-proof','2026-12-01 12:30:00'
        FROM exam_candidate k JOIN exam x USING (exam_id)
        WHERE x.exam_id={final} AND k.enrollment_id=1 AND x.attempt_kind='REGULAR' AND x.state='PUBLISHED'
          AND '2026-12-01 12:30:00'<x.starts_at;
    """)
    reject("审批通过需填写审核者和审核时间", "UPDATE deferral_req SET state='APPROVED' WHERE enrollment_id=1 AND exam_period='FINAL'", 3819)
    reject("同一选课结果同一考试阶段只能申请一次缓考", """
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref) VALUES (1,'FINAL','重复提交','demo-proof')
    """, 1062)

    def review_deferral(enrollment_id, period, decision, reviewed_at, *, hold=0):
        return sql(f"""
            START TRANSACTION;
            UPDATE deferral_req d JOIN exam_candidate k ON k.enrollment_id=d.enrollment_id
            JOIN exam x ON x.exam_id=k.exam_id AND x.exam_period=d.exam_period
            SET d.state='{decision}',d.reviewed_by=1,d.reviewed_at='{reviewed_at}'
            WHERE d.enrollment_id={enrollment_id} AND d.exam_period='{period}' AND d.state='PENDING'
              AND x.state='PUBLISHED' AND x.attempt_kind='REGULAR'
              AND CAST('{reviewed_at}' AS DATETIME(3))<x.starts_at;
            SET @reviewed=ROW_COUNT();
            DO IF(@reviewed=1 AND {hold}>0,SLEEP({hold}),0);
            SELECT @reviewed;
            COMMIT;
        """)

    at_open = review_deferral(1, "FINAL", "APPROVED", "2026-12-21 09:00:00.000")
    if at_open != "0":
        raise AssertionError(f"Expected no approval at the start of the original exam, got {at_open!r}")
    review_race = Barrier(concurrency)

    def review_concurrently(_):
        review_race.wait(timeout=20)
        return review_deferral(1, "FINAL", "APPROVED", "2026-12-21 08:59:59.999", hold=hold_seconds)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        decisions = sorted(pool.map(review_concurrently, range(concurrency)))
    if decisions != ["0"] * (concurrency - 1) + ["1"]:
        raise AssertionError(f"Unexpected concurrent review result: {decisions}")
    check(f"{concurrency} 个并发审批只允许一次生效", """
        SELECT COUNT(*) FROM deferral_req WHERE enrollment_id=1 AND exam_period='FINAL' AND state='APPROVED'
    """, "1")
    check("缓考审批在开考时拒绝，开考前1毫秒可生效", """
        SELECT reviewed_at FROM deferral_req WHERE enrollment_id=1 AND exam_period='FINAL'
    """, "2026-12-21 08:59:59.999")
    if review_deferral(1, "FINAL", "REJECTED", "2026-12-21 08:59:59.999") != "0":
        raise AssertionError("A finalized deferral decision was overwritten")
    check("已通过的缓考申请无法通过普通审核改成驳回", """
        SELECT state FROM deferral_req WHERE enrollment_id=1 AND exam_period='FINAL'
    """, "APPROVED")

    deferred_roster = """
        SELECT target.exam_id,k.enrollment_id,'A102' AS room_code
        FROM exam target JOIN exam original ON original.exam_period=target.exam_period
            AND original.attempt_kind='REGULAR' AND original.state='PUBLISHED' AND original.ends_at<=target.starts_at
        JOIN exam_candidate k ON k.exam_id=original.exam_id
        JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=original.exam_period
        JOIN preflight_enrollment_result n ON n.enrollment_id=k.enrollment_id
        WHERE target.exam_id IN (102,103) AND target.attempt_kind='FOLLOW_UP'
          AND n.course_code='DB26' AND d.state='APPROVED' AND d.reviewed_at<target.starts_at
    """
    sql(f"""
        INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at,state) VALUES
          (101,'MIDTERM','REGULAR','2026-11-04 09:00','2026-11-04 11:00','PUBLISHED'),
          (102,'FINAL','FOLLOW_UP','2027-03-02 09:00','2027-03-02 11:00','PUBLISHED'),
          (103,'MIDTERM','FOLLOW_UP','2026-11-11 09:00','2026-11-11 11:00','PUBLISHED');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES
          (101,1,'A101'),(101,2,'A101'),(101,3,'A102');
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref,requested_at,state,
                                  reviewed_by,reviewed_at)
        SELECT k.enrollment_id,'MIDTERM','样例原因','demo-proof','2026-11-01',
               CASE k.enrollment_id WHEN 2 THEN 'APPROVED' WHEN 3 THEN 'REJECTED' ELSE 'PENDING' END,
               IF(k.enrollment_id=1,NULL,1), IF(k.enrollment_id=1,NULL,'2026-11-02')
        FROM exam_candidate k WHERE k.exam_id=101;
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
        {deferred_roster};
    """)
    if review_deferral(1, "MIDTERM", "APPROVED", "2026-11-11 11:30:00") != "0":
        raise AssertionError("A late approval after the original exam was accepted")
    check("原正考开考后不再通过普通审批补进缓考", """
        SELECT state FROM deferral_req WHERE enrollment_id=1 AND exam_period='MIDTERM'
    """, "PENDING")
    check("期中与期末可以分别存在，缓考从已通过申请生成", """
        SELECT GROUP_CONCAT(DISTINCT CONCAT(x.exam_period,':',x.attempt_kind) ORDER BY x.exam_id)
        FROM exam x JOIN exam_candidate k USING (exam_id) WHERE k.enrollment_id=1
    """, "FINAL:REGULAR,MIDTERM:REGULAR,FINAL:FOLLOW_UP")
    check("期中和期末只取各自已通过的缓考，待审和驳回均排除", """
        SELECT x.exam_period,GROUP_CONCAT(k.enrollment_id ORDER BY k.enrollment_id)
        FROM exam x JOIN exam_candidate k USING (exam_id)
        WHERE x.attempt_kind='FOLLOW_UP' GROUP BY x.exam_period ORDER BY x.exam_period
    """, "MIDTERM\t2\nFINAL\t1")
    check("春季缓考归原选课学期，原正考缓考状态从申请得出", f"""
        SELECT (SELECT n.origin_term FROM exam_candidate k JOIN preflight_enrollment_result n USING (enrollment_id)
                WHERE k.exam_id=102),
               (SELECT IF(d.state='APPROVED','DEFERRED','SCHEDULED')
                FROM exam_candidate k JOIN exam x USING (exam_id)
                LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=x.exam_period
                WHERE k.exam_id={final} AND k.enrollment_id=1)
    """, "2026-2027-1\tDEFERRED")
    check("改期沿用同一考试编号，原考生、监考和获批申请继续关联", f"""
        START TRANSACTION;
        UPDATE exam SET starts_at='2026-12-22 09:00',ends_at='2026-12-22 11:00' WHERE exam_id={final};
        SELECT DATE(x.starts_at),(SELECT COUNT(*) FROM exam_candidate k WHERE k.exam_id=x.exam_id),
               (SELECT COUNT(*) FROM invigilation i WHERE i.exam_id=x.exam_id),
               (SELECT COUNT(*) FROM deferral_req d JOIN exam_candidate k USING (enrollment_id)
                WHERE k.exam_id=x.exam_id AND d.exam_period=x.exam_period AND d.state='APPROVED')
        FROM exam x WHERE x.exam_id={final};
        ROLLBACK;
    """, "2026-12-22\t3\t3\t1")
    check("取消原正考并用新编号重新排考，原期末缓考仍进入名单", f"""
        START TRANSACTION;
        UPDATE exam SET state='CANCELLED' WHERE exam_id={final};
        INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at,state)
        VALUES (104,'FINAL','REGULAR','2026-12-23 09:00','2026-12-23 11:00','PUBLISHED');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
        SELECT 104,enrollment_id,room_code FROM exam_candidate WHERE exam_id={final};
        SELECT exam_id,enrollment_id,room_code FROM ({deferred_roster}) r WHERE r.exam_id=102;
        ROLLBACK;
    """, "102\t1\tA102")

    sql("""
        INSERT INTO grade_input_window (window_id,term_code,attempt_kind,opens_at,closes_at)
        VALUES (1,'2026-2027-1','REGULAR','2026-12-22','2027-01-30');
    """)
    reject("旧登记单必须绑定一个授课组", f"""
        INSERT INTO grade_sheet (section_id,window_id,exam_id) VALUES (NULL,1,{final})
    """, 1048)
    sql(GRADE_SHEET_SOURCE_DDL)
    sql(f"""
        INSERT INTO grade_scale (scale_id,scale_code,version_no,scale_name,value_kind,state)
        VALUES (1,'NUM',1,'百分制','NUMERIC','PUBLISHED');
        INSERT INTO grade_sheet (sheet_id,window_id,exam_id,scale_id,state,submitted_at,published_at)
        VALUES (1,1,{final},1,'PUBLISHED','2026-12-22 09:00','2026-12-22 10:00');
        INSERT INTO grade (sheet_id,enrollment_id,total_score,grade_flag,credits_snapshot,hours_snapshot,nature_snapshot)
        SELECT 1,k.enrollment_id,IF(d.state='APPROVED',NULL,85),
               IF(d.state='APPROVED','DEFERRED','NORMAL'),3,48,'专业课'
        FROM exam_candidate k JOIN exam x USING (exam_id)
        LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=x.exam_period
        WHERE k.exam_id={final};
    """)
    check("统一登记单包含不同授课组各自的考生成绩", f"""
        SELECT COUNT(DISTINCT s.sheet_id),COUNT(DISTINCT n.teaching_teacher),COUNT(*)
        FROM grade_sheet s JOIN grade g USING (sheet_id)
        JOIN preflight_enrollment_result n USING (enrollment_id) WHERE s.exam_id={final}
    """, "1\t2\t3")
    reject("同场考试禁止建立第二张成绩登记单", f"""
        INSERT INTO grade_sheet (window_id,exam_id) VALUES (1,{final})
    """, 1062)
    check("复现旧成绩视图无法返回整场登记单", "SELECT COUNT(*) FROM v_student_grade", "0")
    grade_view = re.search(r"^CREATE VIEW v_student_grade AS\n.*?;", base, flags=re.M | re.S)
    if grade_view is None:
        raise RuntimeError("v_student_grade not found in the base schema")
    old_join = "JOIN section AS s ON s.section_id = sh.section_id AND s.section_id = e.section_id"
    old_state = "WHERE sh.state = 'PUBLISHED'"
    view = grade_view[0]
    if old_join not in view or old_state not in view:
        raise RuntimeError("The grade view's enrollment or status filter changed")
    sql(view.replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1).replace(old_join,
        "JOIN section AS s ON s.section_id = e.section_id AND (sh.exam_id IS NOT NULL OR sh.section_id = s.section_id)"
    ).replace(old_state, old_state + "\n  AND (sh.exam_id IS NULL OR EXISTS ("
        "SELECT 1 FROM exam_candidate k WHERE k.exam_id=sh.exam_id AND k.enrollment_id=g.enrollment_id))"))
    check("成绩视图按整场考生名单显示两个授课组的成绩", """
        SELECT GROUP_CONCAT(CONCAT(student_no,':',grade_flag) ORDER BY student_no) FROM v_student_grade
    """, "S1:DEFERRED,S2:NORMAL,S3:NORMAL")
    sql(f"""
        UPDATE classroom SET exam_capacity=3 WHERE room_code='A102';
        UPDATE enrollment SET state='ENROLLED' WHERE enrollment_id=4;
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES ({final},4,'A102');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
        WITH course_result AS (
            SELECT {final} AS origin_exam_id,1 AS enrollment_id,'DEFERRED' AS score_source,
                   'NORMAL' AS attendance,'FAIL' AS overall_result, CAST('2027-02-24' AS DATETIME) AS published_at
            UNION ALL SELECT {final},2,'REGULAR','NORMAL','FAIL','2026-12-24'
            UNION ALL SELECT {final},3,'REGULAR','ABSENT','FAIL','2026-12-24'
            UNION ALL SELECT {final},4,'REGULAR','ABSENT','PASS','2026-12-24'
            UNION ALL SELECT 101,3,'REGULAR','NORMAL','FAIL','2026-11-06'
        )
        SELECT target.exam_id,k.enrollment_id,'A102'
        FROM exam target JOIN exam origin ON origin.exam_period=target.exam_period
            AND origin.attempt_kind='REGULAR' AND origin.state='PUBLISHED'
        JOIN exam_candidate k ON k.exam_id=origin.exam_id
        JOIN preflight_enrollment_result n ON n.enrollment_id=k.enrollment_id
        JOIN course_result r ON r.origin_exam_id=origin.exam_id AND r.enrollment_id=k.enrollment_id
        LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=origin.exam_period AND d.state='APPROVED'
        WHERE target.exam_id IN (102,103) AND target.attempt_kind='FOLLOW_UP' AND target.exam_period='FINAL'
          AND n.course_code='DB26' AND {eligible_selection} AND r.overall_result='FAIL' AND r.score_source='REGULAR'
          AND r.attendance IN ('NORMAL','ABSENT') AND r.published_at<target.starts_at AND d.enrollment_id IS NULL;
    """)
    check("期末缺考且最终不合格可补考，缺考但合格及期中不合格均排除", """
        SELECT x.exam_period,GROUP_CONCAT(CONCAT(k.enrollment_id,':',IF(d.enrollment_id IS NULL,'MAKEUP','DEFERRED'))
               ORDER BY k.enrollment_id)
        FROM exam x JOIN exam_candidate k USING (exam_id)
        LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=x.exam_period
            AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
        WHERE x.exam_id IN (102,103) GROUP BY x.exam_period ORDER BY x.exam_period
    """, "MIDTERM\t2:DEFERRED\nFINAL\t1:DEFERRED,2:MAKEUP,3:MAKEUP")

    def enter_grade(sheet_id, teacher_no, enrollment_id, score, *, now="2027-01-15 09:00:00", hold=0):
        return sql(f"""
            SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED;
            START TRANSACTION;
            SELECT exam_id INTO @exam_id FROM grade_sheet
            WHERE sheet_id={sheet_id} AND state='DRAFT' FOR UPDATE;
            SET @allowed = EXISTS (
                SELECT 1 FROM exam_candidate k JOIN preflight_enrollment_result n USING (enrollment_id)
                JOIN grade_sheet sh ON sh.exam_id=k.exam_id AND sh.sheet_id={sheet_id}
                JOIN grade_input_window w ON w.window_id=sh.window_id
                WHERE k.exam_id=@exam_id AND k.enrollment_id={enrollment_id}
                  AND n.teaching_teacher='{teacher_no}'
                  AND w.opens_at<=CAST('{now}' AS DATETIME(3)) AND CAST('{now}' AS DATETIME(3))<w.closes_at
            );
            SET @previous = (
                SELECT CASE WHEN total_score={score} AND grade_flag='NORMAL' THEN 'UNCHANGED'
                            ELSE 'CHANGE_REQUEST_REQUIRED' END
                FROM grade WHERE @allowed=1 AND sheet_id={sheet_id} AND enrollment_id={enrollment_id}
            );
            INSERT INTO grade (sheet_id,enrollment_id,total_score,credits_snapshot,hours_snapshot,nature_snapshot)
            SELECT {sheet_id},n.enrollment_id,{score},s.offered_credits,s.offered_hours,s.offered_nature
            FROM enrollment n JOIN section s USING (section_id)
            WHERE n.enrollment_id={enrollment_id} AND @allowed=1 AND @previous IS NULL;
            SET @added=ROW_COUNT();
            DO IF(@added=1 AND {hold}>0,SLEEP({hold}),0);
            SELECT IF(@allowed=0,'FORBIDDEN',COALESCE(@previous,IF(@added=1,'INSERTED','NOT_SAVED')));
            COMMIT;
        """)

    sql("""
        ALTER TABLE grade_input_window MODIFY attempt_kind ENUM('REGULAR','FOLLOW_UP') NOT NULL;
        INSERT INTO grade_input_window (window_id,term_code,attempt_kind,opens_at,closes_at)
        VALUES (2,'2026-2027-1','FOLLOW_UP','2027-03-02 11:30','2027-03-12 18:00');
        INSERT INTO grade_sheet (sheet_id,window_id,exam_id,scale_id,state) VALUES (3,2,102,1,'DRAFT');
    """)
    for teacher_no, enrollment_id, score, expected in (
        ("T-B", 1, 55, "FORBIDDEN"), ("T-A", 3, 75, "FORBIDDEN"),
        ("T-A", 1, 55, "INSERTED"), ("T-A", 2, 75, "INSERTED"), ("T-B", 3, 75, "INSERTED"),
    ):
        actual = enter_grade(3, teacher_no, enrollment_id, score, now="2027-03-03 08:00:00")
        if actual != expected:
            raise AssertionError(f"Unexpected follow-up grade permission for {teacher_no}/{enrollment_id}: {actual}")
    check("次学期补缓考仍由原选课老师逐人录分", """
        SELECT GROUP_CONCAT(CONCAT(n.enrollment_id,':',n.teaching_teacher) ORDER BY n.enrollment_id)
        FROM grade g JOIN preflight_enrollment_result n USING (enrollment_id)
        WHERE g.sheet_id=3 AND n.origin_term='2026-2027-1'
    """, "1:T-A,2:T-A,3:T-B")
    sql("""
        UPDATE grade_sheet SET state='PUBLISHED',submitted_at='2027-03-03 09:00',published_at='2027-03-03 10:00'
        WHERE sheet_id=3;
    """)
    check("期末补缓考共用一个场次和一张成绩单，仅补考分数带标记", """
        SELECT COUNT(DISTINCT gs.sheet_id),COUNT(DISTINCT k.room_code),COUNT(*),
               GROUP_CONCAT(CONCAT(g.enrollment_id,':',IF(d.enrollment_id IS NULL,'MAKEUP','NORMAL'))
                            ORDER BY g.enrollment_id)
        FROM grade_sheet gs JOIN exam x USING (exam_id) JOIN grade g USING (sheet_id)
        JOIN exam_candidate k ON k.exam_id=x.exam_id AND k.enrollment_id=g.enrollment_id
        LEFT JOIN deferral_req d ON d.enrollment_id=g.enrollment_id AND d.exam_period=x.exam_period
            AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
        WHERE x.exam_id=102 AND x.attempt_kind='FOLLOW_UP';
    """, "1\t1\t3\t1:NORMAL,2:MAKEUP,3:MAKEUP")

    sql("""
        INSERT INTO grade_sheet (sheet_id,window_id,exam_id,scale_id,state) VALUES (2,1,101,1,'DRAFT');
        INSERT INTO invigilation (exam_id,teacher_no,room_code) VALUES (101,'T-C','A101');
        INSERT INTO teacher (teacher_no,teacher_name,department_code,source_system,synced_at)
        VALUES ('T-D','D老师','CS','fixture','2026-09-01');
        INSERT INTO section_teacher (section_id,teacher_no,duty) VALUES (1,'T-D','CO_LEAD');
    """)

    for teacher_no, enrollment_id in (("T-A", 3), ("T-B", 1), ("T-C", 1), ("T-D", 1), ("T-A", 6)):
        result = enter_grade(2, teacher_no, enrollment_id, 77)
        if result != "FORBIDDEN":
            raise AssertionError(f"Expected forbidden grade entry for {teacher_no}/{enrollment_id}, got {result}")
    for score in ("-0.01", "100.01"):
        reject(f"总分 {score} 超出百分制有效范围", f"""
            INSERT INTO grade (sheet_id,enrollment_id,total_score,credits_snapshot,hours_snapshot,nature_snapshot)
            VALUES (2,1,{score},3,48,'专业课')
        """, 3819)
    for now in ("2026-12-21 23:59:59.999", "2027-01-30 00:00:00.000"):
        if enter_grade(2, "T-A", 1, 0, now=now) != "FORBIDDEN":
            raise AssertionError(f"A grade was saved outside the input window: {now}")
    check("录分窗口开放前1毫秒和关闭时刻拒绝写入",
          "SELECT COUNT(*) FROM grade WHERE sheet_id=2", "0")
    if enter_grade(2, "T-A", 1, 0, now="2026-12-22 00:00:00.000") != "INSERTED":
        raise AssertionError("A grade of zero was rejected at the exact opening time")
    if enter_grade(2, "T-B", 3, 100, now="2027-01-29 23:59:59.999") != "INSERTED":
        raise AssertionError("A grade of 100 was rejected one millisecond before closing")
    check("录分窗口打开时和关闭前1毫秒可写入，接受0分和100分", """
        SELECT MIN(total_score),MAX(total_score) FROM grade WHERE sheet_id=2
    """, "0.00\t100.00")
    check("一场使用一张成绩单，逐条核对考生与选课记录对应的授课老师", """
        SELECT GROUP_CONCAT(CONCAT(enrollment_id, ':', total_score) ORDER BY enrollment_id)
        FROM grade WHERE sheet_id=2
    """, "1:0.00,3:100.00")

    grade_race = Barrier(concurrency)

    def enter_same_grade(score):
        grade_race.wait(timeout=20)
        return score, enter_grade(2, "T-A", 2, score, hold=hold_seconds)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        entries = list(pool.map(enter_same_grade, range(101 - concurrency, 101)))
    if sorted(result for _, result in entries) != ["CHANGE_REQUEST_REQUIRED"] * (concurrency - 1) + ["INSERTED"]:
        raise AssertionError(f"Unexpected duplicate score result: {entries}")
    recorded_score = next(score for score, result in entries if result == "INSERTED")
    retry_result = enter_grade(2, "T-A", 2, recorded_score)
    if retry_result != "UNCHANGED":
        raise AssertionError(f"Repeating score {recorded_score} should not modify it: {retry_result}")
    check(f"同一老师 {concurrency} 个并发录分仅接受首笔，同分重试保持原记录", """
        SELECT COUNT(*),MAX(total_score),MAX(version_no) FROM grade WHERE sheet_id=2 AND enrollment_id=2
    """, f"1\t{recorded_score}.00\t1")
    check("成绩更正申请待审期间保留原分数和版本", f"""
        START TRANSACTION;
        INSERT INTO user_account (account_id,login_name,password_hash,teacher_no)
        VALUES (2,'fixture-grade-teacher','fixture-only','T-A');
        INSERT INTO request (request_id,applicant_id,request_type,reason)
        VALUES (2,2,'GRADE_CORRECTION','样例更正');
        INSERT INTO correction_req (request_id,grade_id,expected_version,old_snapshot,proposed_snapshot)
        SELECT 2,grade_id,version_no,JSON_OBJECT('total_score',total_score),JSON_OBJECT('total_score',95)
        FROM grade WHERE sheet_id=2 AND enrollment_id=2;
        SELECT r.state,g.total_score,g.version_no,JSON_EXTRACT(c.proposed_snapshot,'$.total_score')
        FROM correction_req c JOIN request r USING (request_id) JOIN grade g USING (grade_id)
        WHERE r.request_id=2;
        ROLLBACK;
    """, f"PENDING\t{recorded_score}.00\t1\t95")
    complete_sample_data(sql)
    check("样例对账覆盖考场监考、已发布成绩和教学班人数", """
        SELECT (SELECT COUNT(*) FROM exam_candidate k WHERE NOT EXISTS (
                    SELECT 1 FROM invigilation i WHERE i.exam_id=k.exam_id AND i.room_code=k.room_code
                )),
               (SELECT COUNT(*) FROM grade_sheet sh JOIN exam_candidate k USING (exam_id)
                WHERE sh.state='PUBLISHED' AND NOT EXISTS (
                    SELECT 1 FROM grade g WHERE g.sheet_id=sh.sheet_id AND g.enrollment_id=k.enrollment_id
                )),
               (SELECT COUNT(*) FROM section s WHERE s.section_id IN (1,2) AND s.enrolled_count<>(
                    SELECT COUNT(*) FROM enrollment e WHERE e.section_id=s.section_id AND e.state IN ('ENROLLED','COMPLETED')
                ));
    """, "0\t0\t0")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=REPO)
    parser.add_argument("--ref", default=BASE_REF)
    parser.add_argument("--concurrency", type=int, default=2,
                        help="connections for each write race, from 2 to 64")
    parser.add_argument("--local-test-client", type=Path,
                        help="create and keep a fresh exam_module_test database on the dedicated loopback instance")
    parser.add_argument("--scratch", action="store_true",
                        help="run on a fresh disposable schema on the dedicated loopback instance")
    parser.add_argument("--pymysql", action="store_true", help="use PyMySQL for connections to the local instance")
    arguments = parser.parse_args()
    if not 2 <= arguments.concurrency <= 64:
        parser.error("--concurrency must be between 2 and 64")
    if arguments.scratch and not arguments.local_test_client:
        parser.error("--scratch requires --local-test-client")
    if arguments.pymysql and not arguments.local_test_client:
        parser.error("--pymysql requires --local-test-client")
    commit = subprocess.check_output(["git", "-C", arguments.repo, "rev-parse", f"{arguments.ref}^{{commit}}"],
                                     text=True).strip()
    if arguments.local_test_client:
        database = f"exam_preflight_{uuid4().hex}" if arguments.scratch else TEST_DATABASE
        connection = nullcontext(dedicated_test_queries(arguments.local_test_client, database,
                                                        use_pymysql=arguments.pymysql))
    else:
        connection = isolated_mysql()
        database = PREFLIGHT_DATABASE
    print(f"基线提交 {commit}，测试库 {database}", flush=True)
    with connection as sql:
        print(f"MySQL {sql('SELECT VERSION()', None)}", flush=True)
        if arguments.scratch:
            create_database(sql, database)
        try:
            base = load_database(sql, arguments.repo, commit, database, create=not arguments.scratch)
            checks = verify_draft(sql, base, arguments.concurrency)
            print(f"四表预检 {checks}/{checks} 项通过", flush=True)
        finally:
            if arguments.scratch:
                sql(f"DROP DATABASE {database}", None)
                print("本轮独立复验库已清理", flush=True)
    if arguments.local_test_client and not arguments.scratch:
        print(f"已保留本地测试库 {database} 和验证样例", flush=True)
    elif not arguments.scratch:
        print("隔离实例已关闭，临时数据已清理", flush=True)


if __name__ == "__main__":
    main()
