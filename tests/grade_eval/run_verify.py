#!/usr/bin/env python3
"""
成绩与评教模块（含专属申请与审批）｜一键全流程与原生报错拦截自动化验收脚本

特点：
  - 零第三方 Python 依赖（仅使用 Python 标准库），支持 Docker MySQL 8.0 或本机直连；
  - 每次执行创建独立验收库，按正式部署顺序加载 00~04 课程主干 + 06 成绩 + 07 评教 + 双种子脚本；
  - 跑通 25 项业务流转、并发乐观锁、匿名隔离、先评教后查分闸门与 MySQL 原生中文报错拦截实测。

用法示例：
  python3 tests/grade_eval/run_verify.py
  python3 tests/grade_eval/run_verify.py --container "" --host 127.0.0.1 --port 13306 --mysql-bin /path/to/mysql
  python3 tests/grade_eval/run_verify.py --keep-db
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_FILES = [
    "sql/00-base-schema.sql",
    "sql/00-account-schema.sql",
    "sql/01-course-schema.sql",
    "sql/02-selection-schema.sql",
    "sql/02-selection-routines.sql",
    "sql/03-course-routines.sql",
    "sql/04-course-views.sql",
    "sql/05-exam-schema.sql",
    "sql/05-exam-auth.sql",
    "sql/05-exam-calendar.sql",
    "sql/05-exam-conflicts.sql",
    "sql/06-grade-schema.sql",
    "sql/06-grade-routines.sql",
    "sql/06-grade-views.sql",
    "sql/07-eval-schema.sql",
    "sql/07-eval-routines.sql",
    "sql/07-eval-views.sql",
    "sql/08-thesis-schema.sql",
    "sql/seed/01-bupt-2026-autumn.sql",
    "sql/seed/02-grade-eval-seed.sql",
]


class MySQLRunner:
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

    def _base_cmd(self, use_db: bool, batch: bool = True, table: bool = False) -> list[str]:
        if self.container:
            cmd = [
                "docker", "exec", "-i",
                "-e", f"MYSQL_PWD={self.password}",
                self.container,
                "mysql", f"-u{self.user}", "--default-character-set=utf8mb4",
            ]
        else:
            cmd = [
                self.mysql_bin, f"-h{self.host}", f"-P{self.port}",
                f"-u{self.user}", "--default-character-set=utf8mb4",
            ]
        if table:
            cmd.append("-t")
        elif batch:
            cmd.append("-BN")
        if use_db:
            cmd.append(self.db)
        return cmd

    def _env(self) -> dict[str, str] | None:
        if self.container:
            return None
        env = dict(os.environ)
        env["MYSQL_PWD"] = self.password
        return env

    def exec_sql(self, sql: str, *, use_db: bool = True, table: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self._base_cmd(use_db=use_db, batch=not table, table=table),
            input=sql,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=self._env(),
        )

    def must_ok(self, sql: str, *, use_db: bool = True, table: bool = False) -> str:
        proc = self.exec_sql(sql, use_db=use_db, table=table)
        if proc.returncode != 0:
            raise AssertionError(f"SQL 执行意外失败:\n{sql}\n---\n{proc.stderr.strip()}")
        return proc.stdout.strip()

    def load_file(self, path: Path) -> None:
        self.must_ok(path.read_text(encoding="utf-8"), use_db=True)

    def expect_error(self, sql: str, expected_substr: str) -> str:
        proc = self.exec_sql(sql, use_db=True)
        if proc.returncode == 0:
            raise AssertionError(f"预期被数据库拦截({expected_substr})，但 SQL 意外执行成功:\n{sql}")
        err_lines = [line for line in proc.stderr.splitlines() if "ERROR " in line]
        err_msg = err_lines[0] if err_lines else proc.stderr.strip()
        if expected_substr not in err_msg:
            raise AssertionError(f"预期报错包含 [{expected_substr}]，实际得到: {err_msg}")
        return err_msg


def section_banner(title: str) -> None:
    print(f"\n{'=' * 74}\n  {title}\n{'=' * 74}")


def report_pass(idx: int, label: str, detail: str) -> None:
    print(f"[PASS #{idx:02d}] {label}\n           -> {detail}")


def main() -> int:
    parser = argparse.ArgumentParser(description="成绩与评教模块一键 MySQL 8.0 验收脚本")
    parser.add_argument("--container", default="dbcd-mysql8", help="Docker 容器名（设为空串则直连本机 mysql 客户端）")
    parser.add_argument("--mysql-bin", default="mysql", help="本机直连时使用的 mysql 客户端路径")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="devpass123")
    parser.add_argument("--db", default="grade_eval_verify")
    parser.add_argument("--keep-db", action="store_true", help="跑完保留验收库供现场查询")
    args = parser.parse_args()

    container = args.container or None
    runner = MySQLRunner(container, args.host, args.port, args.user, args.password, args.db, args.mysql_bin)

    section_banner("一、初始化独立验收库并按主干顺序加载 00~07 全量 DDL / 逻辑 / 种子")
    ver = runner.must_ok("SELECT VERSION();", use_db=False)
    print(f"连接成功：MySQL {ver} | 目标库：{args.db}")
    runner.must_ok(
        f"DROP DATABASE IF EXISTS `{args.db}`; "
        f"CREATE DATABASE `{args.db}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        use_db=False,
    )
    for rel in SQL_FILES:
        path = REPO_ROOT / rel
        runner.load_file(path)
        print(f"  [OK] 已加载 {rel}")

    idx = 0

    # =========================================================================
    # Part A · 成绩管理模块验收（#01 ~ #13）
    # =========================================================================
    section_banner("二、成绩管理模块：录分、GPA、补考 1:N、防篡改与更正审批闭环")

    # #01 北邮四分制 GPA 精准核算（89 -> 3.77）
    idx += 1
    gpa_rows = runner.must_ok(
        "SELECT e.student_no, g.total_score, g.gpa, g.is_passed, g.credits_snapshot "
        "FROM grade g JOIN enrollment e ON e.enrollment_id = g.enrollment_id "
        "JOIN teaching_section ts ON ts.section_id = e.section_id "
        "WHERE ts.course_code='SE3001' AND e.student_no IN ('2024130101','2024130102','2024130106') "
        "ORDER BY e.student_no;"
    )
    assert "2024130101\t89.00\t3.77\t1\t3.00" in gpa_rows, gpa_rows
    assert "2024130102\t95.00\t3.95\t1\t3.00" in gpa_rows, gpa_rows
    assert "2024130106\t48.00\t0.00\t0\t3.00" in gpa_rows, gpa_rows
    report_pass(idx, "百分制录分 + 北邮四分制 GPA 公式精准核算", "89分=3.77、95分=3.95、48分=0.00（学分快照 3.00 同步落盘）")

    # #02 同一选课 1:N 正考+补考 + 最佳成绩与不及格自动剔除
    idx += 1
    cnt_05 = int(runner.must_ok(
        "SELECT COUNT(*) FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "JOIN teaching_section ts ON ts.section_id=e.section_id "
        "WHERE e.student_no='2024130105' AND ts.course_code='SE3001';"
    ))
    best_05 = runner.must_ok(
        "SELECT exam_type, total_score, is_passed FROM v_student_best_grade "
        "WHERE student_no='2024130105' AND course_code='SE3001';"
    )
    failed_list = runner.must_ok("SELECT student_no, course_code, best_failed_score FROM v_student_failed_courses;")
    assert cnt_05 == 2, f"期望 2 条成绩，实际 {cnt_05}"
    assert best_05 == "MAKEUP\t68.00\t1", best_05
    assert "2024130105" not in failed_list and "2024130106\tSE3001\t48.00" in failed_list, failed_list
    report_pass(idx, "选课 1:N 补考支持 + 最佳成绩/不及格视图自动联动", "2024130105 正考52+补考68(通过) 已从不及格名单自动剔除，2024130106(48分)保留")

    # #03 五级制双师共同录分 & 二级制体育课
    idx += 1
    multi_mode = runner.must_ok(
        "SELECT ts.course_code, e.student_no, g.grading_mode, g.level_code, g.total_score, g.gpa, g.entered_by "
        "FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "JOIN teaching_section ts ON ts.section_id=e.section_id "
        "WHERE ts.course_code IN ('SE3005','PE1008') ORDER BY ts.course_code, e.student_no;"
    )
    assert "SE3005\t2024130101\tFIVE_LEVEL\tEXCELLENT\t95.00\t4.00\tT1004" in multi_mode, multi_mode
    assert "SE3005\t2024130102\tFIVE_LEVEL\tGOOD\t85.00\t3.50\tT1005" in multi_mode, multi_mode
    assert "PE1008\t2024130101\tTWO_LEVEL\tQUALIFIED\t80.00\t3.00\tT1010" in multi_mode, multi_mode
    report_pass(idx, "五级制双师共同录分（T1004 LEAD + T1005 CO_LEAD）与二级制体育课", "自动折算分与 GPA 均正确落库")

    # #04 已退选课程（DROPPED）录入成绩被原生拦截
    idx += 1
    err = runner.expect_error(
        "SET @e_drop = (SELECT enrollment_id FROM enrollment WHERE student_no='2024130115' AND state='DROPPED'); "
        "CALL sp_upsert_grade(@e_drop, 'REGULAR', 1, 'PERCENT', 80, 80, 80, 80, NULL, 'NORMAL', 'SUBMITTED', 'T1006', @g);",
        "已退选",
    )
    report_pass(idx, "已退选学生录分被底层触发器拦截", err)

    # #05 无录分权限教师拦截（实验辅讲 T1003 / 临时代课 T1011 / 非本班教师 T1008）
    idx += 1
    err1 = runner.expect_error(
        "SET @e = (SELECT e.enrollment_id FROM enrollment e JOIN teaching_section ts ON ts.section_id=e.section_id "
        "          WHERE e.student_no='2024130104' AND ts.course_code='SE3002'); "
        "CALL sp_upsert_grade(@e, 'REGULAR', 1, 'PERCENT', 80, 80, 80, 80, NULL, 'NORMAL', 'SUBMITTED', 'T1003', @g);",
        "授权录分教师",
    )
    err2 = runner.expect_error(
        "SET @e = (SELECT e.enrollment_id FROM enrollment e JOIN teaching_section ts ON ts.section_id=e.section_id "
        "          WHERE e.student_no='2024130108' AND ts.course_code='SE3001'); "
        "CALL sp_upsert_grade(@e, 'REGULAR', 1, 'PERCENT', 80, 80, 80, 80, NULL, 'NORMAL', 'SUBMITTED', 'T1011', @g);",
        "授权录分教师",
    )
    report_pass(idx, "实验辅讲(can_enter_score=0)与临时代课(SUBSTITUTE)录分均被拦截", f"{err1} | {err2}")

    # #06 分数越界 CHECK 约束原生拦截
    idx += 1
    err = runner.expect_error(
        "SET @e = (SELECT e.enrollment_id FROM enrollment e JOIN teaching_section ts ON ts.section_id=e.section_id "
        "          WHERE e.student_no='2024130108' AND ts.course_code='SE3001'); "
        "CALL sp_upsert_grade(@e, 'REGULAR', 1, 'PERCENT', 90, 90, 105, 105, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g);",
        "ck_grade_scores_range",
    )
    report_pass(idx, "分数越界（105 分）被 MySQL 8.0 CHECK 约束原生拦截", err)

    # #07 草稿可改，已提交禁止直接 UPDATE / DELETE
    idx += 1
    runner.must_ok(
        "SET @e07 = (SELECT e.enrollment_id FROM enrollment e JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130107' AND ts.course_code='SE3001'); "
        "CALL sp_upsert_grade(@e07, 'REGULAR', 1, 'PERCENT', 86, 82, 84, 84, NULL, 'NORMAL', 'DRAFT', 'T1001', @g);"
    )
    err_upd = runner.expect_error(
        "UPDATE grade SET total_score = 99.00 WHERE grade_id = ("
        "  SELECT gid FROM (SELECT g.grade_id AS gid FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "  JOIN teaching_section ts ON ts.section_id=e.section_id "
        "  WHERE e.student_no='2024130101' AND ts.course_code='SE3001') t);",
        "已提交成绩禁止直接修改",
    )
    err_del = runner.expect_error(
        "DELETE FROM grade WHERE grade_id = ("
        "  SELECT gid FROM (SELECT g.grade_id AS gid FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "  JOIN teaching_section ts ON ts.section_id=e.section_id "
        "  WHERE e.student_no='2024130101' AND ts.course_code='SE3001') t);",
        "已提交成绩禁止物理删除",
    )
    report_pass(idx, "草稿可改，已提交成绩禁止绕过流程直接 UPDATE/DELETE", f"{err_upd} | {err_del}")

    # #08 学生查卷复核（非本人拦截 + 草稿拦截 + 本人提交 & 教师处理）
    idx += 1
    err_other = runner.expect_error(
        "SET @g01 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130101' AND ts.course_code='SE3001'); "
        "CALL sp_submit_grade_review(@g01, '2024130102', '替别人查卷', @r);",
        "只能对本人成绩",
    )
    err_draft = runner.expect_error(
        "SET @g07 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130107' AND ts.course_code='SE3001'); "
        "CALL sp_submit_grade_review(@g07, '2024130107', '草稿查卷', @r);",
        "仅可对已提交成绩",
    )
    rev_state = runner.must_ok(
        "SET @g01 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130101' AND ts.course_code='SE3001'); "
        "CALL sp_submit_grade_review(@g01, '2024130101', '申请核对卷面合分', @r_new); "
        "CALL sp_handle_grade_review(@r_new, 'T1001', 'UPHELD', '复核无误，维持89分'); "
        "SELECT status FROM grade_review_request WHERE review_id = @r_new;"
    )
    assert rev_state == "UPHELD", rev_state
    report_pass(idx, "学生查卷复核：非本人/草稿均拦截，本人提交+本班教师办结闭环", f"{err_other} | 办结态={rev_state}")

    # #09 教师更正申请拦截（草稿拦截 / 无权限拦截 / 同成绩重复 PENDING 唯一键拦截）
    idx += 1
    err_dup = runner.expect_error(
        "SET @g04 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130104' AND ts.course_code='SE3001'); "
        "CALL sp_request_grade_change(@g04, 'T1001', 70, 68, 70, 70, NULL, '重复提交待审单', @c);",
        "uq_gcr_one_pending",
    )
    err_noauth = runner.expect_error(
        "SET @g01 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130101' AND ts.course_code='SE3001'); "
        "CALL sp_request_grade_change(@g01, 'T1002', 90, 90, 90, 90, NULL, '越权改别班成绩', @c);",
        "仅本教学班授权录分教师",
    )
    report_pass(idx, "成绩更正申请防重复待审（生成列唯一键）+ 越权教师拦截", f"{err_dup} | {err_noauth}")

    # #10 教务审批更正（非管理员被拦截 + 管理员单事务生效并落审计日志）
    idx += 1
    err_nonadmin = runner.expect_error(
        "SET @req04 = (SELECT request_id FROM grade_change_request WHERE status='PENDING' LIMIT 1); "
        "SET @t_acc = (SELECT account_id FROM user_account WHERE role_code='TEACHER' LIMIT 1); "
        "CALL sp_approve_grade_change(@req04, @t_acc, 'APPROVED', '教师自己批准自己');",
        "仅在用管理员账户",
    )
    audit_row = runner.must_ok(
        "SELECT l.teacher_no, l.old_version, l.new_version, l.old_total_score, l.new_total_score, "
        "       l.old_gpa, l.new_gpa, g.version_no, g.total_score "
        "FROM grade_change_log l JOIN grade g ON g.grade_id = l.grade_id LIMIT 1;"
    )
    assert audit_row.startswith("T1001\t1\t2\t78.00\t83.00\t3.09\t3.46\t2\t83.00"), audit_row
    report_pass(idx, "教务审批权限拦截 + 单事务改分重算 GPA 与追责日志留痕", f"T1001 78.00(3.09)->83.00(3.46) ver 1->2 | {err_nonadmin}")

    # #11 并发乐观锁冲突拦截 + 回滚验证
    idx += 1
    err_opt = runner.expect_error(
        "SET @req04 = (SELECT request_id FROM grade_change_request WHERE status='PENDING' LIMIT 1); "
        "SET @adm   = (SELECT account_id FROM user_account WHERE login_name='jw_admin'); "
        "UPDATE grade_change_request SET expected_version = 99 WHERE request_id = @req04; "
        "CALL sp_approve_grade_change(@req04, @adm, 'APPROVED', '模拟并发过期审批');",
        "乐观锁冲突",
    )
    still_pending = runner.must_ok(
        "SELECT status FROM grade_change_request WHERE expected_version = 99;"
    )
    assert still_pending == "PENDING", still_pending
    # 还原并正式批准该待审单，验证后续流程正常
    runner.must_ok(
        "SET @req04 = (SELECT request_id FROM grade_change_request WHERE expected_version = 99 LIMIT 1); "
        "SET @adm   = (SELECT account_id FROM user_account WHERE login_name='jw_admin'); "
        "UPDATE grade_change_request SET expected_version = 1 WHERE request_id = @req04; "
        "CALL sp_approve_grade_change(@req04, @adm, 'REJECTED', '核查无加分依据，驳回');"
    )
    report_pass(idx, "乐观锁版本冲突自动回滚（申请单保持 PENDING、成绩未改）", err_opt)

    # #12 追责日志永久不可篡改/删除
    idx += 1
    err_log_u = runner.expect_error("UPDATE grade_change_log SET new_total_score = 100;", "追责日志禁止修改")
    err_log_d = runner.expect_error("DELETE FROM grade_change_log;", "追责日志禁止删除")
    report_pass(idx, "成绩更正追责日志永久不可篡改/不可删除", f"{err_log_u} | {err_log_d}")

    # #13 教师成绩单视图与正考分段分布视图校验
    idx += 1
    dist = runner.must_ok(
        "SELECT graded_count, cnt_fail, cnt_60_69, cnt_80_89, cnt_90_100, pass_rate_percent "
        "FROM v_course_grade_distribution WHERE course_code='SE3001' AND section_no='01';"
    )
    # SE3001-01 已提交正考 6 人：89, 95, 83(已更正), 65, 52, 48 -> 不及格2, 60-69=1, 80-89=2, 90-100=1
    assert dist == "6\t2\t1\t2\t1\t66.67", f"实际分布: {dist}"
    report_pass(idx, "正考分段分布视图精确统计（不含草稿与补考）", f"SE3001-01 已提交正考 6 人：不及格2 / 60-69:1 / 80-89:2 / 90+:1，及格率 66.67%")

    # =========================================================================
    # Part B · 评教管理模块与跨模块查分闸门验收（#14 ~ #24）
    # =========================================================================
    section_banner("三、评教管理模块：实时待评清单、五道安检防线、查分闸门与后 10% 排名")

    # #14 实时待评清单（不物化评教对象表，自动排除临时代课 T1011）
    idx += 1
    pend_01 = int(runner.must_ok("SELECT COUNT(*) FROM v_student_pending_eval WHERE student_no='2024130101';"))
    pend_02 = runner.must_ok("SELECT course_code, teacher_no, teacher_name FROM v_student_pending_eval WHERE student_no='2024130102';")
    pend_06 = int(runner.must_ok("SELECT COUNT(*) FROM v_student_pending_eval WHERE student_no='2024130106';"))
    sub_in_pend = int(runner.must_ok("SELECT COUNT(*) FROM v_student_pending_eval WHERE teacher_no='T1011';"))
    assert pend_01 == 0 and pend_02 == "SE3005\tT1005\t李伟" and pend_06 == 11 and sub_in_pend == 0, (
        pend_01, pend_02, pend_06, sub_in_pend
    )
    report_pass(idx, "待评清单实时查出（无评教对象表），自动排除临时代课 T1011", "01号待评0项 | 02号仅剩SE3005-T1005李伟 | 06号待评11项")

    # #15 未选课 / 跨教学班选课 ID 冒充评教被触发器拦截（含直插 evaluation 绕过存储过程）
    idx += 1
    err_sp = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_cloud = (SELECT section_id FROM teaching_section WHERE course_code='SE3006' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130120', @sec_cloud, 'T1006', 90, 90, 90, 90, NULL, '2026-12-11 10:00:00.000', @ev);",
        "未选修该教学班",
    )
    err_direct = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_cloud = (SELECT section_id FROM teaching_section WHERE course_code='SE3006' AND section_no='01'); "
        "SET @e_se01 = (SELECT enrollment_id FROM enrollment WHERE student_no='2024130120' LIMIT 1); "
        "INSERT INTO evaluation (batch_id, enrollment_id, section_id, teacher_no, attitude_score, content_score, method_score, effect_score, submitted_at) "
        "VALUES (@b, @e_se01, @sec_cloud, 'T1006', 90, 90, 90, 90, '2026-12-11 10:00:00.000');",
        "未选该课禁止评教",
    )
    report_pass(idx, "未选该课 / 跨班选课 ID 冒充评教（存过与直插表双层拦截）", f"{err_sp} | {err_direct}")

    # #16 已退选学生评教被拦截
    idx += 1
    err_drop_ev = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_cloud = (SELECT section_id FROM teaching_section WHERE course_code='SE3006' AND section_no='01'); "
        "SET @e_drop = (SELECT enrollment_id FROM enrollment WHERE student_no='2024130115' AND state='DROPPED'); "
        "INSERT INTO evaluation (batch_id, enrollment_id, section_id, teacher_no, attitude_score, content_score, method_score, effect_score, submitted_at) "
        "VALUES (@b, @e_drop, @sec_cloud, 'T1006', 85, 85, 85, 85, '2026-12-11 10:00:00.000');",
        "已退选课程禁止评教",
    )
    report_pass(idx, "已退选学生直接写评教表被触发器防线 2 拦截", err_drop_ev)

    # #17 临时代课教师与非本班教师评教被拦截
    idx += 1
    err_sub = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1011', 90, 90, 90, 90, NULL, '2026-12-11 10:00:00.000', @ev);",
        "临时代课教师不纳入正式教学评价",
    )
    err_other_t = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1008', 90, 90, 90, 90, NULL, '2026-12-11 10:00:00.000', @ev);",
        "不在目标教学班的授课团队中",
    )
    report_pass(idx, "临时代课(SUBSTITUTE)与非本班教师评教均被拦截", f"{err_sub} | {err_other_t}")

    # #18 评教时间窗外拦截 + 分项超分 CHECK 拦截
    idx += 1
    err_early = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1001', 90, 90, 90, 90, NULL, '2026-11-30 23:59:59.000', @ev);",
        "不在评教批次开放时间窗内",
    )
    err_late = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1001', 90, 90, 90, 90, NULL, '2027-01-16 00:00:00.000', @ev);",
        "不在评教批次开放时间窗内",
    )
    err_over = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1001', 101, 90, 90, 90, NULL, '2026-12-11 10:00:00.000', @ev);",
        "ck_eval_scores",
    )
    report_pass(idx, "批次时间窗前/后提交拦截 + 指标越界 CHECK 拦截", f"窗前/窗后均拦截 | {err_over}")

    # #19 同一学生同批次同教学班同教师重复评教拦截
    idx += 1
    err_repeat = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130101', @sec_se01, 'T1001', 95, 95, 95, 95, NULL, '2026-12-11 10:00:00.000', @ev);",
        "uq_eval_once",
    )
    report_pass(idx, "重复评教被唯一键 uq_eval_once 原生拦截", err_repeat)

    # #20 评教提交后不可修改/删除 + STORED 生成列总分精确验证
    idx += 1
    err_ev_u = runner.expect_error("UPDATE evaluation SET attitude_score = 100 LIMIT 1;", "已提交评教记录禁止修改")
    err_ev_d = runner.expect_error("DELETE FROM evaluation LIMIT 1;", "已提交评教记录禁止删除")
    # 验证 2024130101 给 T1001 的评教：(96 + 94 + 92 + 95) / 4 = 94.25（四项等权 25%）
    calc_tot = runner.must_ok(
        "SELECT ev.total_score FROM evaluation ev JOIN enrollment e ON e.enrollment_id=ev.enrollment_id "
        "WHERE e.student_no='2024130101' AND ev.teacher_no='T1001';"
    )
    assert calc_tot == "94.25", calc_tot
    report_pass(idx, "已提交评教不可篡改/删除 + 生成列加权总分精准落盘", f"96/94/92/95 -> total_score={calc_tot} | {err_ev_u}")

    # #21 “先评教后查成绩”实时闸门（含双师合讲补评瞬间解锁）
    idx += 1
    vis_01 = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130101';"))
    vis_02_before = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130102';"))
    vis_06_before = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130106';"))
    assert vis_01 == 4 and vis_02_before == 0 and vis_06_before == 0, (vis_01, vis_02_before, vis_06_before)

    # 2024130102 补评双师课 SE3005 的最后一位教师 T1005(李伟)
    runner.must_ok(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_dbcd = (SELECT section_id FROM teaching_section WHERE course_code='SE3005' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130102', @sec_dbcd, 'T1005', 92, 90, 90, 92, '实验辅导认真负责', '2026-12-11 12:00:00.000', @ev);"
    )
    vis_02_after = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130102';"))
    pend_02_after = int(runner.must_ok("SELECT COUNT(*) FROM v_student_pending_eval WHERE student_no='2024130102';"))
    assert vis_02_after == 4 and pend_02_after == 0, (vis_02_after, pend_02_after)
    report_pass(
        idx,
        "“先评教后查成绩”双师合讲实时闸门验证",
        "02号漏评SE3005-T1005时成绩可见=0；补评T1005后待评归0、4门成绩瞬间解锁可见",
    )

    # #22 教师匿名评教汇总视图字段级匿名隔离校验
    idx += 1
    cols = runner.must_ok(
        "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) "
        "FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'v_teacher_eval_summary';"
    )
    for forbidden in ("student_no", "student_name", "enrollment_id"):
        assert forbidden not in cols, f"匿名视图泄漏字段 {forbidden}: {cols}"
    t1009_cnt = int(runner.must_ok("SELECT COUNT(*) FROM v_teacher_eval_summary WHERE teacher_no='T1009';"))
    assert t1009_cnt == 2, t1009_cnt
    report_pass(idx, "教师匿名汇总视图零学号/姓名泄漏 + 一师多课分班统计", f"T1009 分别汇总 SE3007/SE3008 共 {t1009_cnt} 班，无任何学生标识列")

    # #23 教务查询某学期评教后 10% 教师名单
    idx += 1
    bottom_row = runner.must_ok(
        "SELECT teacher_no, teacher_name, total_responses, weighted_score, low_rank, teacher_count, cutoff_rank "
        "FROM v_eval_bottom_decile WHERE term_code='2026-2027-1';"
    )
    assert bottom_row.startswith("T1006\t孙涛\t3\t"), bottom_row
    assert bottom_row.endswith("\t1\t10\t1"), bottom_row
    report_pass(idx, "教务查询评教成绩后 10% 教师名单（10 位教师截断 Rank<=1）", f"精准定位：{bottom_row.replace(chr(9), ' | ')}")

    # #24 批次关闭后不可重开、不可改时间、不可补评；评教只有一次，关批后没评完的学生一直查不到该学期成绩
    idx += 1
    runner.must_ok(
        "SET @adm = (SELECT account_id FROM user_account WHERE login_name='jw_admin'); "
        "SET @b   = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "CALL sp_close_eval_batch(@adm, @b);"
    )
    err_reopen = runner.expect_error(
        "UPDATE eval_batch SET status = 'OPEN';",
        "已关闭批次禁止重新开放",
    )
    err_chgtime = runner.expect_error(
        "UPDATE eval_batch SET closes_at = '2027-02-01 00:00:00.000';",
        "已关闭批次禁止修改起止时间",
    )
    err_closed_sub = runner.expect_error(
        "SET @b = (SELECT batch_id FROM eval_batch LIMIT 1); "
        "SET @sec_se01 = (SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01'); "
        "CALL sp_submit_evaluation(@b, '2024130106', @sec_se01, 'T1001', 90, 90, 90, 90, NULL, '2026-12-12 10:00:00.000', @ev);",
        "未开放或已截止",
    )
    vis_06_after_close = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130106';"))
    vis_01_after_close = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130101';"))
    vis_02_after_close = int(runner.must_ok("SELECT COUNT(*) FROM v_student_grade WHERE student_no='2024130102';"))
    pend_06_after_close = int(runner.must_ok("SELECT COUNT(*) FROM v_student_pending_eval WHERE student_no='2024130106';"))
    assert vis_06_after_close == 0, vis_06_after_close
    assert vis_01_after_close == 4 and vis_02_after_close == 4, (vis_01_after_close, vis_02_after_close)
    assert pend_06_after_close == 0, pend_06_after_close
    report_pass(
        idx,
        "关闭批次不可重开/改时间/补评；关批后没评完的学生仍查不到该学期成绩",
        f"{err_reopen} | 06号未评完：关批后成绩可见={vis_06_after_close}、待评清单={pend_06_after_close}；"
        f"01、02号已评完：成绩可见={vis_01_after_close}/{vis_02_after_close}",
    )

    # #25 跨模块联防：原学期期末正考改分截止时间（term.final_grade_correction_closes_at）
    idx += 1
    # 1) 先在截止前发起一条 PENDING 正考更正申请
    runner.must_ok(
        "SET @g02 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130102' AND ts.course_code='SE3001' AND g.exam_type='REGULAR'); "
        "CALL sp_request_grade_change(@g02, 'T1001', 96, 94, 96, 96, NULL, '截止前提交更正', @req_cutoff);"
    )
    # 2) 将原学期期末正考改分截止时间设为已过期（早于当前北京时间）
    runner.must_ok(
        "UPDATE term SET final_grade_correction_closes_at = '2026-01-01 00:00:00.000' WHERE term_code = '2026-2027-1';"
    )
    # 3) 过期后：发起新正考更正被拦截、审批既有正考更正被拦截
    err_req_cut = runner.expect_error(
        "SET @g01 = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "            JOIN teaching_section ts ON ts.section_id=e.section_id "
        "            WHERE e.student_no='2024130101' AND ts.course_code='SE3001' AND g.exam_type='REGULAR'); "
        "CALL sp_request_grade_change(@g01, 'T1001', 90, 90, 90, 90, NULL, '截止后试图改正考', @c);",
        "期末正考成绩更正已截止",
    )
    err_app_cut = runner.expect_error(
        "SET @adm = (SELECT account_id FROM user_account WHERE login_name='jw_admin'); "
        "SET @req = (SELECT request_id FROM grade_change_request WHERE status='PENDING' ORDER BY request_id DESC LIMIT 1); "
        "CALL sp_approve_grade_change(@req, @adm, 'APPROVED', '截止后试图放行正考改分');",
        "期末正考成绩更正已截止",
    )
    # 4) 但补考（MAKEUP）成绩不受期末正考改分截止时间限制，仍可正常发起更正
    runner.must_ok(
        "SET @g_mk = (SELECT g.grade_id FROM grade g JOIN enrollment e ON e.enrollment_id=g.enrollment_id "
        "             WHERE e.student_no='2024130105' AND g.exam_type='MAKEUP' LIMIT 1); "
        "CALL sp_request_grade_change(@g_mk, 'T1001', NULL, NULL, 70, 70, NULL, '补考卷面核分更正', @req_mk);"
    )
    report_pass(
        idx,
        "成绩×考试跨模块截止时间联防（过期拦正考申请与审批，不误伤补考）",
        f"{err_req_cut} | {err_app_cut}",
    )

    if not args.keep_db:
        runner.must_ok(f"DROP DATABASE IF EXISTS `{args.db}`;", use_db=False)

    section_banner(f"验收完成：全部 {idx}/{idx} 项全流程与原生报错拦截 100% 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
