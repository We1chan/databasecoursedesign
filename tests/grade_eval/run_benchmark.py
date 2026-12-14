#!/usr/bin/env python3
"""
成绩与评教模块｜万级规模 EXPLAIN ANALYZE 查询性能对比压测脚本

实验设计（零第三方依赖，直接基于本地/容器 MySQL 8.0 实测）：
  构建 1,500 名学生 × 8 门课 = 12,000 条选课 / 12,000 条成绩 / 12,000 条评教，
  以及按传统拆表方式展开的 48,000 行 legacy_eval_answer 指标明细表，对比 3 组高频场景：
    实验 1：全校教师评教均分汇总与后 10% 统计（传统拆明细表 48,000 行 JOIN vs 合并表 + STORED total_score + 覆盖索引 ix_eval_batch_teacher）
    实验 2：“先评教后查成绩”实时闸门查个人成绩单（无索引全表扫描 vs 复合索引 ix_eval_enroll_batch + ix_grade_enroll_status）
    实验 3：单教学班正考分段分布统计（全表扫描 vs 覆盖索引 ix_grade_enroll_status）

用法示例：
  python3 tests/grade_eval/run_benchmark.py --save-report tests/grade_eval/benchmark_result.txt
"""

from __future__ import annotations

import argparse
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DDL_FILES = [
    "sql/00-base-schema.sql",
    "sql/00-account-schema.sql",
    "sql/01-course-schema.sql",
    "sql/02-selection-schema.sql",
    "sql/06-grade-schema.sql",
    "sql/07-eval-schema.sql",
    "sql/08-thesis-schema.sql",
]
ROUTINE_AND_VIEW_FILES = [
    "sql/02-selection-routines.sql",
    "sql/03-course-routines.sql",
    "sql/04-course-views.sql",
    "sql/05-exam-schema.sql",
    "sql/05-exam-auth.sql",
    "sql/05-exam-calendar.sql",
    "sql/05-exam-conflicts.sql",
    "sql/06-grade-routines.sql",
    "sql/06-grade-views.sql",
    "sql/07-eval-routines.sql",
    "sql/07-eval-views.sql",
]


class MySQLBenchRunner:
    def __init__(
        self,
        container: str | None,
        host: str,
        port: int,
        user: str,
        password: str,
        db: str,
        mysql_bin: str = "mysql",
    ):
        self.container = container
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.db = db
        self.mysql_bin = mysql_bin

    def _base_cmd(self, use_db: bool) -> list[str]:
        if self.container:
            cmd = [
                "docker", "exec", "-i",
                "-e", f"MYSQL_PWD={self.password}",
                self.container,
                "mysql", f"-u{self.user}", "--default-character-set=utf8mb4", "-BN",
            ]
        else:
            cmd = [
                self.mysql_bin, f"-h{self.host}", f"-P{self.port}",
                f"-u{self.user}", "--default-character-set=utf8mb4", "-BN",
            ]
        if use_db:
            cmd.append(self.db)
        return cmd

    def _env(self) -> dict[str, str] | None:
        if self.container:
            return None
        env = dict(os.environ)
        env["MYSQL_PWD"] = self.password
        return env

    def must_ok(self, sql: str, *, use_db: bool = True) -> str:
        proc = subprocess.run(
            self._base_cmd(use_db=use_db),
            input=sql,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self._env(),
        )
        if proc.returncode != 0:
            raise AssertionError(f"SQL 执行失败:\n{sql[:400]}\n---\n{proc.stderr.strip()}")
        return proc.stdout.strip()

    def load_file(self, path: Path) -> None:
        self.must_ok(path.read_text(encoding="utf-8"), use_db=True)


TIME_RE = re.compile(r"actual time=([0-9.]+)\.\.([0-9.]+)\s+rows=([0-9.]+)\s+loops=([0-9.]+)")


def parse_top_metrics(plan_text: str) -> tuple[float, int]:
    """解析 EXPLAIN ANALYZE 顶层总耗时(ms)与叶子节点累计扫描行数。"""
    clean_plan = plan_text.replace("\\n", "\n")
    lines = [ln for ln in clean_plan.splitlines() if ln.strip()]
    top_ms = 0.0
    if lines:
        m = TIME_RE.search(lines[0])
        if m:
            top_ms = float(m.group(2))
    leaf_rows = 0
    for ln in lines:
        if any(k in ln for k in ("Table scan on", "Index scan on", "Index lookup on", "Covering index", "Index range scan", "Single-row index")):
            if "<temporary>" in ln or "<derived" in ln:
                continue
            m = TIME_RE.search(ln)
            if m:
                leaf_rows += int(round(float(m.group(3)) * float(m.group(4))))
    return top_ms, leaf_rows


def bench_query(runner: MySQLBenchRunner, sql: str, rounds: int) -> tuple[float, float, int, str]:
    # 预热 2 次消除首次冷缓存抖动
    for _ in range(2):
        runner.must_ok(f"EXPLAIN ANALYZE {sql}")
    times: list[float] = []
    last_plan = ""
    last_rows = 0
    for _ in range(rounds):
        raw_plan = runner.must_ok(f"EXPLAIN ANALYZE {sql}")
        plan = raw_plan.replace("\\n", "\n")
        ms, rows = parse_top_metrics(plan)
        times.append(ms)
        last_plan = plan
        last_rows = rows
    times.sort()
    median_ms = statistics.median(times)
    p95_idx = min(len(times) - 1, int(len(times) * 0.95))
    p95_ms = times[p95_idx]
    return median_ms, p95_ms, last_rows, last_plan


SEED_BENCH_SQL = """
SET SESSION cte_max_recursion_depth = 20000;

INSERT INTO department (department_code, department_name) VALUES ('CS', '计算机学院');
INSERT INTO major (major_code, department_code, major_name, study_years) VALUES ('SE', 'CS', '软件工程', 4);
INSERT INTO admin_class (class_no, major_code, entry_year, class_name) VALUES ('2024211301', 'SE', 2024, '软工2401班');
INSERT INTO term (term_code, term_name, start_date, week_count, is_current) VALUES ('2026-2027-1', '2026秋', '2026-08-31', 18, 1);

-- 1,500 名学生
INSERT INTO student (student_no, class_no, student_name, academic_state)
WITH RECURSIVE seq(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 1500
)
SELECT CONCAT('2024', LPAD(n, 6, '0')), '2024211301', CONCAT('学生', n), 'ACTIVE' FROM seq;

-- 30 位教师
INSERT INTO teacher (teacher_no, teacher_name, department_code, job_title, is_active)
WITH RECURSIVE seq(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 30
)
SELECT CONCAT('T', LPAD(n, 4, '0')), CONCAT('教师', n), 'CS', '副教授', 1 FROM seq;

-- 60 门课程与 60 个教学班（每位教师带 2 个教学班）
INSERT INTO course (course_code, course_name, department_code, credits, lecture_hours, lab_hours, assessment_type, course_category)
WITH RECURSIVE seq(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 60
)
SELECT CONCAT('C', LPAD(n, 4, '0')), CONCAT('课程', n), 'CS', 3.00, 48, 0, 'EXAM', '专业核心' FROM seq;

INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity, effective_capacity, status)
WITH RECURSIVE seq(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 60
)
SELECT '2026-2027-1', CONCAT('C', LPAD(n, 4, '0')), '01', 'PLANNED', 300, 300, 'OPEN' FROM seq;

INSERT INTO section_teacher (section_id, teacher_no, role, can_enter_score)
SELECT ts.section_id, CONCAT('T', LPAD(((ts.section_id - 1) MOD 30) + 1, 4, '0')), 'LEAD', 1
  FROM teaching_section ts;

-- 1,500 名学生每人选 8 门课 = 12,000 条选课记录（每教学班 200 人）
INSERT INTO enrollment (section_id, student_no, state, is_exempt)
WITH RECURSIVE k(i) AS (
    SELECT 0 UNION ALL SELECT i + 1 FROM k WHERE i < 7
)
SELECT (((CAST(RIGHT(s.student_no, 6) AS UNSIGNED) - 1) * 8 + k.i) MOD 60) + 1 AS section_id,
       s.student_no,
       'ENROLLED',
       0
  FROM student s
  CROSS JOIN k;

-- 开放 1 个评教批次
INSERT INTO eval_batch (term_code, batch_name, opens_at, closes_at, status)
VALUES ('2026-2027-1', '2026秋期末教学评价', '2026-12-01 00:00:00.000', '2027-01-15 23:59:59.000', 'OPEN');

-- 批量灌入 12,000 条成绩（每条选课 1 条已提交正考成绩）
INSERT INTO grade (
    enrollment_id, exam_type, attempt_no, grading_mode,
    regular_score, midterm_score, final_score, total_score,
    grade_flag, gpa, is_passed, credits_snapshot, status, entered_by, submitted_at
)
SELECT e.enrollment_id,
       'REGULAR',
       1,
       'PERCENT',
       70 + (e.enrollment_id MOD 30),
       65 + (e.enrollment_id MOD 35),
       50 + (e.enrollment_id MOD 50),
       50 + (e.enrollment_id MOD 50),
       'NORMAL',
       IF((50 + (e.enrollment_id MOD 50)) >= 60,
          ROUND(4.00 - 3.0 * POW(100.00 - (50 + (e.enrollment_id MOD 50)), 2) / 1600.0, 2),
          0.00),
       IF((50 + (e.enrollment_id MOD 50)) >= 60, 1, 0),
       3.00,
       'SUBMITTED',
       st.teacher_no,
       '2026-12-20 12:00:00.000'
  FROM enrollment e
  JOIN section_teacher st ON st.section_id = e.section_id;

-- 批量灌入 12,000 条评教记录
INSERT INTO evaluation (
    batch_id, enrollment_id, section_id, teacher_no,
    attitude_score, content_score, method_score, effect_score, submitted_at
)
SELECT 1,
       e.enrollment_id,
       e.section_id,
       st.teacher_no,
       70 + ((e.enrollment_id + e.section_id) MOD 30),
       68 + ((e.enrollment_id * 3) MOD 32),
       72 + ((e.enrollment_id * 5) MOD 28),
       69 + ((e.enrollment_id * 7) MOD 31),
       '2026-12-10 10:00:00.000'
  FROM enrollment e
  JOIN section_teacher st ON st.section_id = e.section_id;

-- 构造传统拆表对照组：legacy_eval_head(12,000行) + legacy_eval_answer(48,000行，4指标拆行存储，无汇总覆盖索引)
CREATE TABLE legacy_eval_head (
    eval_id       BIGINT UNSIGNED PRIMARY KEY,
    batch_id      BIGINT UNSIGNED NOT NULL,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    section_id    BIGINT UNSIGNED NOT NULL,
    teacher_no    VARCHAR(20)     NOT NULL,
    submitted_at  DATETIME(3)     NOT NULL
) ENGINE=InnoDB;

CREATE TABLE legacy_eval_answer (
    answer_id     BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    eval_id       BIGINT UNSIGNED NOT NULL,
    indicator_no  TINYINT         NOT NULL,
    score         DECIMAL(5,2)    NOT NULL,
    KEY ix_lea_eval (eval_id)
) ENGINE=InnoDB;

INSERT INTO legacy_eval_head (eval_id, batch_id, enrollment_id, section_id, teacher_no, submitted_at)
SELECT eval_id, batch_id, enrollment_id, section_id, teacher_no, submitted_at FROM evaluation;

INSERT INTO legacy_eval_answer (eval_id, indicator_no, score)
SELECT eval_id, 1, attitude_score FROM evaluation
UNION ALL
SELECT eval_id, 2, content_score  FROM evaluation
UNION ALL
SELECT eval_id, 3, method_score   FROM evaluation
UNION ALL
SELECT eval_id, 4, effect_score   FROM evaluation;

-- 构造无二级索引的成绩/评教镜像表，用于精准对比索引加速效果
CREATE TABLE grade_noindex AS SELECT * FROM grade;
CREATE TABLE evaluation_noindex AS SELECT * FROM evaluation;

ANALYZE TABLE enrollment, grade, evaluation, legacy_eval_head, legacy_eval_answer, grade_noindex, evaluation_noindex;
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="成绩与评教模块万级 EXPLAIN ANALYZE 压测脚本")
    parser.add_argument("--container", default="dbcd-mysql8")
    parser.add_argument("--mysql-bin", default="mysql")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="devpass123")
    parser.add_argument("--db", default="grade_eval_bench")
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--save-report", default="")
    args = parser.parse_args()

    container = args.container or None
    runner = MySQLBenchRunner(container, args.host, args.port, args.user, args.password, args.db, args.mysql_bin)
    ver = runner.must_ok("SELECT VERSION();", use_db=False)

    runner.must_ok(
        f"DROP DATABASE IF EXISTS `{args.db}`; "
        f"CREATE DATABASE `{args.db}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        use_db=False,
    )
    for rel in DDL_FILES:
        runner.load_file(REPO_ROOT / rel)
    runner.must_ok(SEED_BENCH_SQL)
    for rel in ROUTINE_AND_VIEW_FILES:
        runner.load_file(REPO_ROOT / rel)

    # 实验 1A：传统拆表（12,000 头表 JOIN 48,000 指标明细表聚合 30 位教师均分）
    q1a = """
    SELECT h.teacher_no,
           COUNT(DISTINCT h.eval_id) AS resp_cnt,
           ROUND(AVG(a.score), 2)    AS avg_score
      FROM legacy_eval_head h
      JOIN legacy_eval_answer a ON a.eval_id = h.eval_id
     WHERE h.batch_id = 1
     GROUP BY h.teacher_no
     ORDER BY avg_score ASC, h.teacher_no ASC
    """
    # 实验 1B：合表 + STORED total_score + 覆盖索引 ix_eval_batch_teacher
    q1b = """
    SELECT ev.teacher_no,
           COUNT(ev.eval_id)             AS resp_cnt,
           ROUND(AVG(ev.total_score), 2) AS avg_score
      FROM evaluation ev
     WHERE ev.batch_id = 1
     GROUP BY ev.teacher_no
     ORDER BY avg_score ASC, ev.teacher_no ASC
    """

    # 实验 2A：先评教后查成绩（无索引全表扫描）
    q2a = """
    SELECT e.student_no, ts.course_code, g.total_score, g.gpa
      FROM grade_noindex g
      JOIN enrollment e        ON e.enrollment_id = g.enrollment_id
      JOIN teaching_section ts ON ts.section_id   = e.section_id
     WHERE e.student_no = '2024000750'
       AND g.status = 'SUBMITTED'
       AND NOT EXISTS (
           SELECT 1
             FROM eval_batch b
             JOIN teaching_section ts2 ON ts2.term_code = b.term_code
             JOIN enrollment e2        ON e2.section_id = ts2.section_id
                                      AND e2.student_no = e.student_no
                                      AND e2.state IN ('ENROLLED', 'COMPLETED')
             JOIN section_teacher st2  ON st2.section_id = ts2.section_id
                                      AND st2.role <> 'SUBSTITUTE'
            WHERE b.term_code = ts.term_code
              AND b.status IN ('OPEN', 'CLOSED')
              AND NOT EXISTS (
                  SELECT 1 FROM evaluation_noindex ev
                   WHERE ev.batch_id = b.batch_id
                     AND ev.enrollment_id = e2.enrollment_id
                     AND ev.teacher_no = st2.teacher_no
              )
       )
     ORDER BY ts.course_code
    """
    # 实验 2B：先评教后查成绩（走 ix_grade_enroll_status + ix_eval_enroll_batch 复合索引）
    q2b = """
    SELECT student_no, course_code, total_score, gpa
      FROM v_student_grade
     WHERE student_no = '2024000750'
     ORDER BY course_code
    """

    # 实验 3A：单教学班正考分段统计（无索引全表扫描）
    q3a = """
    SELECT COUNT(g.grade_id) AS cnt,
           SUM(CASE WHEN g.total_score < 60 THEN 1 ELSE 0 END) AS fail_cnt,
           ROUND(AVG(g.total_score), 2) AS avg_score
      FROM enrollment e
      JOIN grade_noindex g ON g.enrollment_id = e.enrollment_id
                          AND g.status = 'SUBMITTED'
                          AND g.exam_type = 'REGULAR'
     WHERE e.section_id = 15
    """
    # 实验 3B：单教学班正考分段统计（走 ix_enroll_section_state + 覆盖索引 ix_grade_enroll_status）
    q3b = """
    SELECT COUNT(g.grade_id) AS cnt,
           SUM(CASE WHEN g.total_score < 60 THEN 1 ELSE 0 END) AS fail_cnt,
           ROUND(AVG(g.total_score), 2) AS avg_score
      FROM enrollment e
      JOIN grade g ON g.enrollment_id = e.enrollment_id
                  AND g.status = 'SUBMITTED'
                  AND g.exam_type = 'REGULAR'
     WHERE e.section_id = 15
    """

    # 100% 结果等价性校验
    for name, qa, qb in [("实验1", q1a, q1b), ("实验2", q2a, q2b), ("实验3", q3a, q3b)]:
        ra = runner.must_ok(qa)
        rb = runner.must_ok(qb)
        assert ra == rb, f"{name} 优化前后结果不一致!\nA:\n{ra}\nB:\n{rb}"

    experiments = [
        ("实验1A · 教师评教汇总（传统拆表 legacy_eval_answer 48,000 行 JOIN）", q1a, None),
        ("实验1B · 教师评教汇总（合表 + STORED total_score + 覆盖索引 ix_eval_batch_teacher）", q1b, 0),
        ("实验2A · 先评教后查成绩（无二级索引，全表扫描 12,000 行）", q2a, None),
        ("实验2B · 先评教后查成绩（v_student_grade + 复合索引 ix_eval_enroll_batch）", q2b, 2),
        ("实验3A · 单教学班正考分段统计（无二级索引全表扫描）", q3a, None),
        ("实验3B · 单教学班正考分段统计（覆盖索引 ix_grade_enroll_status）", q3b, 4),
    ]

    results = []
    for label, sql, base_idx in experiments:
        med, p95, rows, plan = bench_query(runner, sql, args.rounds)
        results.append((label, med, p95, rows, plan, base_idx))

    lines: list[str] = []
    lines.append(f"MySQL 版本: {ver}")
    lines.append(
        f"仿真规模: enrollment = 12,000 行 | grade = 12,000 行 | evaluation = 12,000 行 | "
        f"传统拆表 legacy_eval_answer = 48,000 行 | 重复测试 = {args.rounds} 次"
    )
    lines.append("")
    lines.append("| 对比实验 | 中位耗时 | P95 耗时 | 引擎扫描行数 | 相对提速 |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, med, p95, rows, _plan, base_idx in results:
        if base_idx is None:
            speedup = "1.0x"
        else:
            base_med = results[base_idx][1]
            ratio = (base_med / med) if med > 0 else 0.0
            speedup = f"{ratio:.1f}x"
        lines.append(f"| {label} | {med:.3f} ms | {p95:.3f} ms | {rows} | {speedup} |")

    lines.append("")
    lines.append("结果等价校验：3 组实验优化前后返回记录集 100% 一致。")
    lines.append("")
    for idx_i, (label, _med, _p95, _rows, plan, _base) in enumerate(results):
        lines.append(f"=== {label} EXPLAIN ANALYZE ===")
        lines.append(plan)
        lines.append("")

    report = "\n".join(lines).rstrip() + "\n"
    print(report)

    if args.save_report:
        out_path = Path(args.save_report)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        print(f"已保存压测报告至: {out_path}")

    runner.must_ok(f"DROP DATABASE IF EXISTS `{args.db}`;", use_db=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
