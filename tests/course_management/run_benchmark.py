#!/usr/bin/env python3
"""
课程管理模块（除选课外）｜1 万条仿真排课数据 EXPLAIN ANALYZE 查询优化实测脚本

实验设计（同一台 MySQL 8.0 实例、同一批 10,000 条有效排课数据）：
  对比三种物理查询方案在同一批数据上的扫描行数、执行计划与中位/P95 延迟：
    - 方案 1（传统拆表基线）：将周次拆出为 schedule_week 子表（约 140,000 行）+ JOIN teaching_section
    - 方案 2（纯 3NF 无复合索引）：保留位图合表，但删除冗余 term_code 的复合覆盖索引，通过 JOIN teaching_section 过滤学期
    - 方案 3（本模块优化方案）：受控反范式 term_code（配复合外键锁死一致性）+ 复合覆盖索引 + week_mask 位运算

所有对比方案均会校验返回结果集合 100% 一致，确保优化等价无损。

用法示例：
  python3 tests/course_management/run_benchmark.py --rows 10000 --repeats 30
"""

from __future__ import annotations

import argparse
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


class BenchMySQL:
    def __init__(self, container: str | None, host: str, port: int, user: str, password: str, db: str):
        self.container = container
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.db = db

    def _cmd(self, use_db: bool) -> list[str]:
        if self.container:
            cmd = [
                "docker", "exec", "-i",
                "-e", f"MYSQL_PWD={self.password}",
                self.container,
                "mysql", f"-u{self.user}", "--default-character-set=utf8mb4", "-BN",
            ]
        else:
            cmd = [
                "mysql", f"-h{self.host}", f"-P{self.port}",
                f"-u{self.user}", "--default-character-set=utf8mb4", "-BN",
            ]
        if use_db:
            cmd.append(self.db)
        return cmd

    def _env(self) -> dict[str, str] | None:
        if self.container:
            return None
        import os
        env = dict(os.environ)
        env["MYSQL_PWD"] = self.password
        return env

    def run(self, sql: str, *, use_db: bool = True) -> str:
        proc = subprocess.run(
            self._cmd(use_db),
            input=sql,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self._env(),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"SQL 失败:\n{sql[:300]}\n---\n{proc.stderr.strip()}")
        return proc.stdout.strip()


def parse_explain_top_metrics(plan_text: str) -> tuple[float | None, int | None, str]:
    """从 MySQL 8.0 EXPLAIN ANALYZE 文本中提取顶层耗时(ms)、叶子节点实际扫描总行数与首行算子。"""
    expanded = plan_text.replace("\\n", "\n")
    lines = [line.strip() for line in expanded.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    m_time = re.search(r"actual time=[\d.]+\.\.([\d.]+)", first)
    top_ms = float(m_time.group(1)) if m_time else None

    # 汇总执行计划中所有叶子扫描节点（排除 <temporary>）的实际扫描总行数（rows * loops）
    leaf_rows = 0.0
    found_leaf = False
    for line in lines:
        if "<temporary>" in line or "(never executed)" in line:
            continue
        if any(k in line for k in ("Table scan", "Index scan", "Index lookup", "Covering index", "Index range scan", "Single-row index")):
            m_r = re.search(r"actual time=[\d.]+\.\.[\d.]+\s+rows=([\d.]+)\s+loops=(\d+)", line)
            if m_r:
                leaf_rows += float(m_r.group(1)) * int(m_r.group(2))
                found_leaf = True
    return top_ms, (round(leaf_rows) if found_leaf else None), first


def measure_query(db: BenchMySQL, query: str, warmup: int, repeats: int) -> dict:
    """用单次 SQL 批跑预热 + repeats 次 EXPLAIN ANALYZE，直接提取服务端真实执行耗时(ms)，剔除进程启动开销。"""
    for _ in range(warmup):
        db.run(query)

    # 先拿到准确结果集与完整 EXPLAIN ANALYZE 计划
    result_set = db.run(query)
    plan_sample = db.run(f"EXPLAIN ANALYZE {query}")
    _, leaf_rows, top_op = parse_explain_top_metrics(plan_sample)

    # 在同一连接内连续执行 repeats 次 EXPLAIN ANALYZE，读取 MySQL 服务端精确微秒级 actual time
    batch_sql = "\n".join(f"EXPLAIN ANALYZE {query};" for _ in range(repeats))
    t0 = time.perf_counter()
    raw = db.run(batch_sql)
    wall_total_ms = (time.perf_counter() - t0) * 1000.0

    # 每次 EXPLAIN ANALYZE 输出块的首行以 "-> " 开头（无前导空格）
    # mysql -BN 会把换行替换成字面 \n，先拆出每条 EXPLAIN 文本
    times_ms: list[float] = []
    for block in raw.splitlines():
        expanded = block.replace("\\n", "\n")
        ms, _, _ = parse_explain_top_metrics(expanded)
        if ms is not None:
            times_ms.append(ms)

    if not times_ms:
        raise RuntimeError(f"未能从 EXPLAIN ANALYZE 解析出耗时: {raw[:300]}")

    times_sorted = sorted(times_ms)
    p95_idx = min(len(times_sorted) - 1, int(len(times_sorted) * 0.95))
    return {
        "result": result_set,
        "median_ms": statistics.median(times_sorted),
        "p95_ms": times_sorted[p95_idx],
        "leaf_rows": leaf_rows,
        "plan": plan_sample.replace("\\n", "\n"),
        "top_op": top_op,
        "wall_avg_ms": wall_total_ms / repeats,
    }


def seed_benchmark_data(db: BenchMySQL, total_rows: int) -> tuple[int, int]:
    """快速灌入 total_rows 条仿真排课数据及对应展开的 legacy_schedule_week 子表（不触发器逐行校验以加速造数）。"""
    # 4 个学期 × 100 教室 × 400 教师 × total_rows 条排课段
    sql = f"""
SET SESSION cte_max_recursion_depth = {max(total_rows + 100, 20000)};

INSERT INTO department VALUES ('CS','计算机学院');
INSERT INTO major VALUES ('SE','CS','软件工程',4);

INSERT INTO term(term_code,term_name,start_date,week_count,is_current) VALUES
  ('2025-2026-1','2025秋','2025-09-01',18,0),
  ('2025-2026-2','2026春','2026-02-23',18,0),
  ('2026-2027-1','2026秋','2026-08-31',18,1),
  ('2026-2027-2','2027春','2027-02-22',18,0);

INSERT INTO period_time(period_no,start_time,end_time,day_part)
WITH RECURSIVE p(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM p WHERE n<14)
SELECT n, SEC_TO_TIME(28800 + (n-1)*3300), SEC_TO_TIME(28800 + (n-1)*3300 + 2700),
       IF(n<=5,'MORNING',IF(n<=11,'AFTERNOON','EVENING'))
FROM p;

INSERT INTO teacher(teacher_no,teacher_name,department_code,job_title,is_active)
WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t WHERE n<400)
SELECT CONCAT('T', LPAD(n,4,'0')), CONCAT('教师', n), 'CS', '副教授', 1 FROM t;

INSERT INTO campus(campus_code,campus_name) VALUES ('MAIN','海淀校本部');

INSERT INTO classroom(room_code,campus_code,building,room_name,seat_count,exam_capacity,room_type,is_active)
WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r WHERE n<100)
SELECT CONCAT('R', LPAD(n,3,'0')), 'MAIN', '教综楼', CONCAT('R', LPAD(n,3,'0')),
       40 + (n MOD 10)*10, 20 + (n MOD 10)*5,
       IF(n MOD 4 = 0, 'LAB', 'MULTIMEDIA'), 1
FROM r;

INSERT INTO course(course_code,course_name,department_code,credits,lecture_hours,lab_hours,assessment_type,course_category)
WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c WHERE n<200)
SELECT CONCAT('C', LPAD(n,4,'0')), CONCAT('仿真课程', n), 'CS', 3.00, 32, 16, 'EXAM', '专业核心' FROM c;

-- 生成 5,000 个教学班（每个教学班平均 2 条排课段 = 10,000 条）
INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity,effective_capacity,status)
WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM s WHERE n<{total_rows // 2})
SELECT ELT(1 + (((n - 1) DIV 200) MOD 4), '2025-2026-1','2025-2026-2','2026-2027-1','2026-2027-2'),
       CONCAT('C', LPAD(1 + ((n - 1) MOD 200), 4, '0')),
       LPAD(1 + ((n - 1) DIV 800), 2, '0'),
       'PLANNED', 100, 80, 'SCHEDULED'
FROM s;

INSERT INTO section_teacher(section_id,teacher_no,role,can_enter_score)
SELECT section_id, CONCAT('T', LPAD(1 + (section_id MOD 400), 4, '0')), 'LEAD', 1
FROM teaching_section;

-- 灌入 {total_rows} 条排课记录（每段覆盖 14 周，如 3-16 周 = 65532 或 1-14 周 = 16383）
INSERT INTO course_schedule(
    section_id, term_code, teacher_no, room_code, segment_type, required_room_type,
    day_of_week, start_period, end_period, week_mask, week_desc, status
)
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<{total_rows})
SELECT ts.section_id,
       ts.term_code,
       st.teacher_no,
       CONCAT('R', LPAD(1 + (seq.n MOD 100), 3, '0')),
       IF(seq.n MOD 4 = 0, 'LAB', 'THEORY'),
       IF(seq.n MOD 4 = 0, 'LAB', 'MULTIMEDIA'),
       1 + (seq.n MOD 7),
       1 + ((seq.n MOD 5) * 2),
       2 + ((seq.n MOD 5) * 2),
       IF(seq.n MOD 3 = 0, 16383, 65532),
       IF(seq.n MOD 3 = 0, '1-14周', '3-16周'),
       'ACTIVE'
  FROM seq
  JOIN teaching_section ts ON ts.section_id = 1 + ((seq.n - 1) MOD {total_rows // 2})
  JOIN section_teacher  st ON st.section_id = ts.section_id;

-- 构造传统拆表对照组 legacy_schedule_week（按原方案把每条排课展开成 14 周子表行，共约 140,000 行）
CREATE TABLE legacy_schedule_week (
    schedule_id BIGINT UNSIGNED NOT NULL,
    week_no     TINYINT UNSIGNED NOT NULL,
    PRIMARY KEY (schedule_id, week_no),
    KEY ix_lsw_week (week_no, schedule_id)
) ENGINE=InnoDB;

INSERT INTO legacy_schedule_week(schedule_id, week_no)
WITH RECURSIVE w(k) AS (SELECT 1 UNION ALL SELECT k+1 FROM w WHERE k<18)
SELECT cs.schedule_id, w.k
  FROM course_schedule cs
  JOIN w ON (cs.week_mask & (1 << (w.k - 1))) <> 0;

ANALYZE TABLE teaching_section, section_teacher, course_schedule, legacy_schedule_week, classroom;
"""
    db.run(sql)
    cs_cnt = int(db.run("SELECT COUNT(*) FROM course_schedule;"))
    wk_cnt = int(db.run("SELECT COUNT(*) FROM legacy_schedule_week;"))
    return cs_cnt, wk_cnt


def main() -> int:
    parser = argparse.ArgumentParser(description="1 万条排课数据 EXPLAIN ANALYZE 优化实测脚本")
    parser.add_argument("--container", default="dbcd-mysql8")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="devpass123")
    parser.add_argument("--db", default="course_mgmt_bench")
    parser.add_argument("--rows", type=int, default=10000, help="仿真排课段行数（偶数）")
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=30)
    parser.add_argument("--save-report", default="", help="可选：将完整结果写入指定文本文件")
    args = parser.parse_args()

    container = args.container or None
    db = BenchMySQL(container, args.host, args.port, args.user, args.password, args.db)
    version = db.run("SELECT VERSION();", use_db=False)

    db.run(
        f"DROP DATABASE IF EXISTS `{args.db}`; "
        f"CREATE DATABASE `{args.db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        use_db=False,
    )

    try:
        # 只建表（不装触发器，方便高速灌入 10,000 条仿真数据）
        for fname in (
            "sql/00-base-schema.sql",
            "sql/01-course-schema.sql",
            "sql/02-selection-placeholder.sql",
        ):
            db.run((REPO_ROOT / fname).read_text(encoding="utf-8"))

        cs_cnt, wk_cnt = seed_benchmark_data(db, args.rows)
        output_lines: list[str] = []
        output_lines.append(f"MySQL 版本: {version}")
        output_lines.append(f"仿真规模: course_schedule = {cs_cnt:,} 行 | 传统拆表 legacy_schedule_week = {wk_cnt:,} 行 | 重复测试 = {args.repeats} 次")
        output_lines.append("")

        # 待测目标参数：2026-2027-1 学期，周三第 3-4 节，周次 3-10 周 (mask = 1020)
        target_weeks_in = "3,4,5,6,7,8,9,10"
        target_mask = sum(1 << (w - 1) for w in range(3, 11))  # 1020

        # ------------------------------------------------------------------
        # 实验 1：教室冲突检测（单教室高频查撞车）
        # ------------------------------------------------------------------
        q1_legacy_split = f"""
            SELECT DISTINCT cs.schedule_id
              FROM course_schedule cs
              JOIN teaching_section ts ON ts.section_id = cs.section_id
              JOIN legacy_schedule_week lw ON lw.schedule_id = cs.schedule_id
             WHERE ts.term_code = '2026-2027-1'
               AND cs.status = 'ACTIVE'
               AND cs.room_code = 'R025'
               AND cs.day_of_week = 3
               AND cs.start_period <= 4 AND 3 <= cs.end_period
               AND lw.week_no IN ({target_weeks_in})
             ORDER BY cs.schedule_id
        """
        q1_3nf_no_comp = f"""
            SELECT cs.schedule_id
              FROM course_schedule cs
              JOIN teaching_section ts ON ts.section_id = cs.section_id
             WHERE ts.term_code = '2026-2027-1'
               AND cs.status = 'ACTIVE'
               AND cs.room_code = 'R025'
               AND cs.day_of_week = 3
               AND cs.start_period <= 4 AND 3 <= cs.end_period
               AND (cs.week_mask & {target_mask}) <> 0
             ORDER BY cs.schedule_id
        """
        q1_optimized = f"""
            SELECT cs.schedule_id
              FROM course_schedule cs
             WHERE cs.term_code = '2026-2027-1'
               AND cs.status = 'ACTIVE'
               AND cs.room_code = 'R025'
               AND cs.day_of_week = 3
               AND cs.start_period <= 4 AND 3 <= cs.end_period
               AND (cs.week_mask & {target_mask}) <> 0
             ORDER BY cs.schedule_id
        """

        # ------------------------------------------------------------------
        # 实验 2：教师冲突检测（单教师高频查撞车）
        # ------------------------------------------------------------------
        q2_legacy_split = f"""
            SELECT DISTINCT cs.schedule_id
              FROM course_schedule cs
              JOIN teaching_section ts ON ts.section_id = cs.section_id
              JOIN legacy_schedule_week lw ON lw.schedule_id = cs.schedule_id
             WHERE ts.term_code = '2026-2027-1'
               AND cs.status = 'ACTIVE'
               AND cs.teacher_no = 'T0025'
               AND cs.day_of_week = 3
               AND cs.start_period <= 4 AND 3 <= cs.end_period
               AND lw.week_no IN ({target_weeks_in})
             ORDER BY cs.schedule_id
        """
        q2_optimized = f"""
            SELECT cs.schedule_id
              FROM course_schedule cs
             WHERE cs.term_code = '2026-2027-1'
               AND cs.status = 'ACTIVE'
               AND cs.teacher_no = 'T0025'
               AND cs.day_of_week = 3
               AND cs.start_period <= 4 AND 3 <= cs.end_period
               AND (cs.week_mask & {target_mask}) <> 0
             ORDER BY cs.schedule_id
        """

        # ------------------------------------------------------------------
        # 实验 3：空闲合规教室推荐（过滤 100 间教室中的全部无撞车空房）
        # ------------------------------------------------------------------
        q3_legacy_split = f"""
            SELECT r.room_code, r.seat_count
              FROM classroom r
             WHERE r.is_active = 1 AND r.seat_count >= 70 AND r.room_type = 'MULTIMEDIA'
               AND NOT EXISTS (
                   SELECT 1 FROM course_schedule cs
                   JOIN teaching_section ts ON ts.section_id = cs.section_id
                   JOIN legacy_schedule_week lw ON lw.schedule_id = cs.schedule_id
                  WHERE ts.term_code = '2026-2027-1' AND cs.status = 'ACTIVE'
                    AND cs.room_code = r.room_code AND cs.day_of_week = 3
                    AND cs.start_period <= 4 AND 3 <= cs.end_period
                    AND lw.week_no IN ({target_weeks_in})
               )
             ORDER BY r.seat_count ASC, r.room_code ASC
        """
        q3_optimized = f"""
            SELECT r.room_code, r.seat_count
              FROM classroom r
             WHERE r.is_active = 1 AND r.seat_count >= 70 AND r.room_type = 'MULTIMEDIA'
               AND NOT EXISTS (
                   SELECT 1 FROM course_schedule cs
                  WHERE cs.term_code = '2026-2027-1' AND cs.status = 'ACTIVE'
                    AND cs.room_code = r.room_code AND cs.day_of_week = 3
                    AND cs.start_period <= 4 AND 3 <= cs.end_period
                    AND (cs.week_mask & {target_mask}) <> 0
               )
             ORDER BY r.seat_count ASC, r.room_code ASC
        """

        # 先删掉两条复合覆盖索引，测【优化前】基线
        db.run("ALTER TABLE course_schedule DROP INDEX ix_cs_room_lookup, DROP INDEX ix_cs_teacher_lookup;")
        db.run("ANALYZE TABLE course_schedule, teaching_section, legacy_schedule_week, classroom;")

        m1_legacy = measure_query(db, q1_legacy_split, args.warmup, args.repeats)
        m1_3nf    = measure_query(db, q1_3nf_no_comp,  args.warmup, args.repeats)
        m2_legacy = measure_query(db, q2_legacy_split, args.warmup, args.repeats)
        m3_legacy = measure_query(db, q3_legacy_split, args.warmup, args.repeats)

        # 恢复两条复合覆盖索引，测【优化后】
        db.run("""
            ALTER TABLE course_schedule
              ADD KEY ix_cs_room_lookup (term_code, status, room_code, day_of_week, start_period, end_period, week_mask),
              ADD KEY ix_cs_teacher_lookup (term_code, status, teacher_no, day_of_week, start_period, end_period, week_mask);
            ANALYZE TABLE course_schedule, teaching_section, legacy_schedule_week, classroom;
        """)

        m1_opt = measure_query(db, q1_optimized, args.warmup, args.repeats)
        m2_opt = measure_query(db, q2_optimized, args.warmup, args.repeats)
        m3_opt = measure_query(db, q3_optimized, args.warmup, args.repeats)

        # 严格校验结果集 100% 等价
        assert m1_legacy["result"] == m1_3nf["result"] == m1_opt["result"], "实验1结果不一致!"
        assert m2_legacy["result"] == m2_opt["result"], "实验2结果不一致!"
        assert m3_legacy["result"] == m3_opt["result"], "实验3结果不一致!"

        def fmt_row(name: str, m: dict, base_ms: float) -> str:
            speedup = base_ms / m["median_ms"] if m["median_ms"] > 0 else float("inf")
            rows_str = str(m["leaf_rows"]) if m["leaf_rows"] is not None else "N/A"
            return f"| {name} | {m['median_ms']:.3f} ms | {m['p95_ms']:.3f} ms | {rows_str} | {speedup:.1f}x |"

        output_lines.append("| 对比实验 | 中位耗时 | P95 耗时 | 引擎扫描行数 | 相对提速 |")
        output_lines.append("|---|---:|---:|---:|---:|")
        output_lines.append(fmt_row("实验1A · 教室冲突（传统拆表 schedule_week + 3NF JOIN）", m1_legacy, m1_legacy["median_ms"]))
        output_lines.append(fmt_row("实验1B · 教室冲突（位图合表 + 3NF JOIN，无复合索引）",  m1_3nf,    m1_legacy["median_ms"]))
        output_lines.append(fmt_row("实验1C · 教室冲突（受控冗余 term_code + 覆盖复合索引 + 位图）", m1_opt, m1_legacy["median_ms"]))
        output_lines.append(fmt_row("实验2A · 教师冲突（传统拆表 schedule_week + 3NF JOIN）", m2_legacy, m2_legacy["median_ms"]))
        output_lines.append(fmt_row("实验2B · 教师冲突（受控冗余 term_code + 覆盖复合索引 + 位图）", m2_opt, m2_legacy["median_ms"]))
        output_lines.append(fmt_row("实验3A · 空闲教室推荐（传统拆表 + 3NF JOIN）",          m3_legacy, m3_legacy["median_ms"]))
        output_lines.append(fmt_row("实验3B · 空闲教室推荐（受控冗余 + 覆盖复合索引 + 位图）", m3_opt,   m3_legacy["median_ms"]))
        output_lines.append("")
        output_lines.append("结果等价校验：3 组实验优化前后返回记录集 100% 一致。")
        output_lines.append("")
        output_lines.append("=== 实验 1A（优化前 · 传统拆表）EXPLAIN ANALYZE ===")
        output_lines.append(m1_legacy["plan"])
        output_lines.append("")
        output_lines.append("=== 实验 1C（优化后 · 受控反范式 + 覆盖复合索引 + 位图）EXPLAIN ANALYZE ===")
        output_lines.append(m1_opt["plan"])
        output_lines.append("")
        output_lines.append("=== 实验 2A（优化前 · 违背最左前缀触发全表扫描）EXPLAIN ANALYZE ===")
        output_lines.append(m2_legacy["plan"])
        output_lines.append("")
        output_lines.append("=== 实验 2B（优化后 · 走 ix_cs_teacher_lookup 覆盖索引）EXPLAIN ANALYZE ===")
        output_lines.append(m2_opt["plan"])
        output_lines.append("")
        output_lines.append("=== 实验 3B（优化后 · 空闲教室推荐全程免回表）EXPLAIN ANALYZE ===")
        output_lines.append(m3_opt["plan"])

        report_text = "\n".join(output_lines)
        print(report_text)
        if args.save_report:
            Path(args.save_report).write_text(report_text.rstrip() + "\n", encoding="utf-8")
            print(f"\n完整实测日志已保存至：{args.save_report}")
        return 0
    finally:
        db.run(f"DROP DATABASE IF EXISTS `{args.db}`;", use_db=False)


if __name__ == "__main__":
    sys.exit(main())
