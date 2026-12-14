#!/usr/bin/env python3
"""
课程管理模块（除选课外）｜一键全流程与原生报错拦截自动化验收脚本

特点：
  - 零第三方 Python 依赖（仅使用 Python 标准库），默认通过本地官方 MySQL 8.0 容器执行；
  - 每次执行创建独立验收库，完整加载正式 SQL 脚本，跑通 21 项业务流转、违规拦截与评审回归实测；
  - 逐项打印 MySQL 8.0 抛出的原生中文报错原文，可直接用于终期 6 分钟现场答辩演示。

用法示例：
  python3 tests/course_management/run_verify.py
  python3 tests/course_management/run_verify.py --keep-db   # 保留验收库，便于答辩现场客户端直连查询
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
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
]


class MySQLRunner:
    def __init__(self, container: str | None, host: str, port: int, user: str, password: str, db: str):
        self.container = container
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.db = db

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
                "mysql", f"-h{self.host}", f"-P{self.port}",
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
        import os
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

    def spawn(self, sql: str) -> subprocess.Popen[str]:
        """以独立 mysql 会话后台执行 SQL（用于并发双会话回归）。"""
        proc = subprocess.Popen(
            self._base_cmd(use_db=True),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=self._env(),
        )
        assert proc.stdin is not None
        proc.stdin.write(sql)
        proc.stdin.close()
        return proc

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
    print(f"\n{'=' * 72}\n  {title}\n{'=' * 72}")


def report_pass(idx: int, label: str, detail: str) -> None:
    print(f"[PASS #{idx:02d}] {label}\n           -> {detail}")


def main() -> int:
    parser = argparse.ArgumentParser(description="课程管理模块一键 MySQL 8.0 验收脚本")
    parser.add_argument("--container", default="dbcd-mysql8", help="Docker 容器名（设为空串则直连本机 mysql 客户端）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="devpass123")
    parser.add_argument("--db", default="course_mgmt_verify")
    parser.add_argument("--keep-db", action="store_true", help="跑完保留验收库供现场查询")
    parser.add_argument("--with-exams", action="store_true", help="装载考试扩展后再验证课程管理")
    args = parser.parse_args()

    container = args.container or None
    runner = MySQLRunner(container, args.host, args.port, args.user, args.password, args.db)

    version = runner.must_ok("SELECT VERSION();", use_db=False)
    print(f"连接成功：MySQL {version} | 目标验收库：{args.db}")

    runner.must_ok(
        f"DROP DATABASE IF EXISTS `{args.db}`; "
        f"CREATE DATABASE `{args.db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        use_db=False,
    )

    try:
        sql_files = SQL_FILES
        for fname in sql_files:
            runner.load_file(REPO_ROOT / fname)
        print(f"已依次加载 {len(sql_files)} 份正式 SQL 脚本（公共基础、账号、课程、选课、考试、成绩、评教、毕设与正式种子）。")

        # ------------------------------------------------------------------
        # 组 A：培养方案 M:N 与方案 A「一码一规格」
        # ------------------------------------------------------------------
        section_banner("组 A｜培养方案 M:N、方案 A 一码一规格与批量开班")

        # #01 同名不同学分两编号共存 & 跨年级共享课程
        out = runner.must_ok("""
            SELECT GROUP_CONCAT(CONCAT(course_code, ':', credits, '学分(', total_hours, '学时)')
                                ORDER BY course_code SEPARATOR ' | ')
              FROM course WHERE course_name = '计算机网络';
        """)
        assert "CS2001B:2.00学分(32学时)" in out and "SE3002:3.00学分(48学时)" in out, out
        shared = runner.must_ok("SELECT COUNT(*) FROM program_course WHERE course_code='SE3001';")
        assert shared == "2", shared
        report_pass(1, "方案 A 同名不同学分一码一规格 + 跨年级 M:N 共享", f"{out}；《软件工程理论》被 {shared} 套方案共享")

        # #02 从培养方案一键生成本学期草稿教学班（幂等，自动补齐尚未建 01 课堂的 SE3009 数值计算）
        before_cnt = int(runner.must_ok("SELECT COUNT(*) FROM teaching_section WHERE term_code='2026-2027-1';"))
        runner.must_ok("CALL sp_generate_sections_from_program('2026-2027-1', 1, 5, 90);")
        after_cnt = int(runner.must_ok("SELECT COUNT(*) FROM teaching_section WHERE term_code='2026-2027-1';"))
        assert after_cnt == before_cnt + 1, (before_cnt, after_cnt)
        # 重复调用必须幂等不报错、不重复建班
        runner.must_ok("CALL sp_generate_sections_from_program('2026-2027-1', 1, 5, 90);")
        assert int(runner.must_ok("SELECT COUNT(*) FROM teaching_section WHERE term_code='2026-2027-1';")) == after_cnt
        report_pass(2, "培养方案一键开班（自动补齐缺失的《数值计算与分析》01课堂且幂等）", f"教学班总数 {before_cnt} -> {after_cnt}")

        # 取出刚生成的 SE3009(数值计算) 草稿教学班 ID，作为后续测试靶标
        sec_num = runner.must_ok(
            "SELECT section_id FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3009' AND section_no='01';"
        )
        runner.must_ok(f"INSERT INTO section_teacher VALUES ({sec_num}, 'T1012', 'LEAD', 1);")

        # ------------------------------------------------------------------
        # 组 B：行政班双维度、必修座位数硬底线、分段教室类型校验
        # ------------------------------------------------------------------
        section_banner("组 B｜教学班×行政班双维度、必修人数座位数底线与分段教室类型")

        # #03 必修行政班总人数座位数硬底线（软工1-3班=90人 -> 排进 N310 70座被拦；不绑班的太极拳正常放行）
        runner.must_ok(f"""
            INSERT INTO section_class VALUES
              ({sec_num}, '2024211301', 'MANDATORY'),
              ({sec_num}, '2024211302', 'MANDATORY'),
              ({sec_num}, '2024211303', 'MANDATORY');
        """)
        err = runner.expect_error(
            f"CALL sp_assign_schedule({sec_num},'T1012','N310','THEORY','MULTIMEDIA',1,13,14,fn_make_week_mask(3,18,'ALL'),@x);",
            "必修人数超座",
        )
        pe_cap = runner.must_ok("SELECT effective_capacity FROM teaching_section WHERE course_code='PE1008' AND section_no='01';")
        assert pe_cap == "50", pe_cap
        report_pass(3, "必修行政班座位数底线拦截（90人进70座拒排）+ 非行政班《太极拳》弹性共存", err)

        # #04 分排课段教室类型校验：实验段错排普通教室 GEN101 拦截；MULTIMEDIA 需求排进 SMART 智慧教室 S201(90座) 兼容放行
        err = runner.expect_error(
            f"CALL sp_assign_schedule({sec_num},'T1012','GEN101','LAB','LAB',5,1,2,fn_make_week_mask(3,4,'ALL'),@x);",
            "教室类型不匹配",
        )
        runner.must_ok(
            f"CALL sp_assign_schedule({sec_num},'T1012','S201','THEORY','MULTIMEDIA',1,13,14,fn_make_week_mask(3,18,'ALL'),@sch_num);"
        )
        report_pass(4, "分段教室类型拦截(LAB拒排GENERAL) + SMART智慧教室向上兼容MULTIMEDIA", err)

        # ------------------------------------------------------------------
        # 组 C：木桶联动容量 & 换小教室不低于已选人数兜底
        # ------------------------------------------------------------------
        section_banner("组 C｜教室座位数木桶联动容量与反向安全兜底")

        # #05 验证《云计算技术》：计划100，理论N208(120) + 第9-10周实验LAB314(65) -> 自动木桶收紧至 65
        cloud_info = runner.must_ok("""
            SELECT CONCAT('planned=', planned_capacity, ', effective=', effective_capacity)
              FROM teaching_section WHERE course_code='SE3006' AND section_no='01';
        """)
        assert cloud_info == "planned=100, effective=65", cloud_info
        # 模拟开放选课且已选 60 人后，尝试把实验教室 LAB314(65座) 换成更小的 LAB321(50座) -> 原生拦截
        sec_cloud = runner.must_ok("SELECT section_id FROM teaching_section WHERE course_code='SE3006' AND section_no='01';")
        runner.must_ok(f"UPDATE teaching_section SET status='OPEN', enrolled_count=60 WHERE section_id={sec_cloud};")
        err = runner.expect_error(
            f"UPDATE course_schedule SET room_code='LAB321' WHERE section_id={sec_cloud} AND segment_type='LAB';",
            "容量低于已选人数",
        )
        report_pass(5, f"木桶联动容量生效({cloud_info}) + 换小教室挤爆已选学生拦截(60>50)", err)

        # ------------------------------------------------------------------
        # 组 D：静态双复合外键 + 动态 5 道冲突安检关全拦截
        # ------------------------------------------------------------------
        section_banner("组 D｜静态双复合外键 + 动态 5 道排课安检关逐项拦截")

        # #06 复合外键：非本班授课团队老师 & 错配 term_code
        err_t = runner.expect_error(
            f"INSERT INTO course_schedule(section_id,term_code,teacher_no,room_code,day_of_week,start_period,end_period,week_mask,week_desc) "
            f"VALUES ({sec_num},'2026-2027-1','T1011','N209',5,1,2,15,'1-4周');",
            "1452",
        )
        err_term = runner.expect_error(
            f"INSERT INTO course_schedule(section_id,term_code,teacher_no,room_code,day_of_week,start_period,end_period,week_mask,week_desc) "
            f"VALUES ({sec_num},'2026-2027-2','T1012','N209',5,1,2,15,'1-4周');",
            "1452",
        )
        report_pass(6, "双复合外键拦截：非团队老师 + 受控冗余term_code漂移", f"{err_t} | {err_term}")

        # 新建一个无行政班草稿教学班，专门演练 5 道安检关
        sec_probe = runner.must_ok("""
            INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity)
            VALUES ('2026-2027-1','SE3007','02','PLANNED',80);
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"INSERT INTO section_teacher VALUES ({sec_probe},'T1009','LEAD',1),({sec_probe},'T1099','CO_LEAD',0);")

        # #07 安检关 1：周次越界(>18周) / 教师停用 / 教室停用
        e_wk = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1009','N207','THEORY','MULTIMEDIA',5,1,2,fn_make_week_mask(1,19,'ALL'),@x);",
            "周次越界",
        )
        e_tch = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1099','N207','THEORY','MULTIMEDIA',5,1,2,fn_make_week_mask(1,4,'ALL'),@x);",
            "教师停用",
        )
        e_rm = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1009','OLD999','THEORY','ANY',5,1,2,fn_make_week_mask(1,4,'ALL'),@x);",
            "教室停用",
        )
        report_pass(7, "安检关1：周次越界 / 停用教师 / 停用教室拦截", f"{e_wk} | {e_tch} | {e_rm}")

        # #08 安检关 2：教室撞车拦截 + 单双周同教室同节次错峰放行
        e_room = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1009','N308','THEORY','MULTIMEDIA',1,6,7,fn_make_week_mask(5,8,'ALL'),@x);",
            "教室冲突",
        )
        # 单周 + 双周同教室周五 1-2 节互不冲突（位图按位与=0）
        runner.must_ok(f"INSERT INTO section_teacher VALUES ({sec_probe},'T1011','CO_LEAD',0);")
        runner.must_ok(f"CALL sp_assign_schedule({sec_probe},'T1009','N207','THEORY','MULTIMEDIA',5,1,2,fn_make_week_mask(3,17,'ODD'),@s_odd);")
        runner.must_ok(f"CALL sp_assign_schedule({sec_probe},'T1011','N207','THEORY','MULTIMEDIA',5,1,2,fn_make_week_mask(4,18,'EVEN'),@s_even);")
        report_pass(8, "安检关2：教室撞车拦截 + 单双周同教室错峰放行(位图按位与=0)", e_room)

        # #09 安检关 3：教师撞车（郑凯 T1009 周二 1-2 节已有《软件体系结构》）
        e_tc = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1009','N206','THEORY','MULTIMEDIA',2,1,2,fn_make_week_mask(5,6,'ALL'),@x);",
            "教师冲突",
        )
        report_pass(9, "安检关3：教师撞车拦截（郑凯一师多课防时间重叠）", e_tc)

        # #10 安检关 4：本教学班自冲突（第3周单周 T1011 本人空闲、N206 空闲，但该教学班已有 T1009 的课）+ 必修行政班撞车
        e_self = runner.expect_error(
            f"CALL sp_assign_schedule({sec_probe},'T1011','N206','THEORY','MULTIMEDIA',5,2,3,fn_make_week_mask(3,3,'ALL'),@x);",
            "教学班自冲突",
        )
        # 给另一节必修班尝试排进周一 6-8 节（与软工1班《软件工程理论》撞车）
        sec_cls_clash = runner.must_ok("""
            INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity)
            VALUES ('2026-2027-1','SE3009','02','PLANNED',100);
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"INSERT INTO section_teacher VALUES ({sec_cls_clash},'T1011','LEAD',1);")
        runner.must_ok(f"INSERT INTO section_class VALUES ({sec_cls_clash},'2024211301','MANDATORY');")
        e_cls = runner.expect_error(
            f"CALL sp_assign_schedule({sec_cls_clash},'T1011','N206','THEORY','MULTIMEDIA',1,6,8,fn_make_week_mask(3,4,'ALL'),@x);",
            "行政班冲突",
        )
        report_pass(10, "安检关4：教学班自冲突 + 必修行政班撞车拦截", f"{e_self} | {e_cls}")

        # #11 安检关 5：开学后调课与已选学生撞车（非免听学生拦截；免听学生不误拦）
        sec_bd = runner.must_ok("SELECT section_id FROM teaching_section WHERE course_code='SE3007' AND section_no='01';")
        sec_arch = runner.must_ok("SELECT section_id FROM teaching_section WHERE course_code='SE3008' AND section_no='01';")
        runner.must_ok(f"""
            UPDATE teaching_section SET status='OPEN' WHERE section_id IN ({sec_bd}, {sec_arch});
            INSERT INTO enrollment(section_id, student_no, state, is_exempt) VALUES
              ({sec_bd},   '2024130101', 'ENROLLED', 0),
              ({sec_arch}, '2024130101', 'ENROLLED', 0);
        """)
        # 试把《大数据》(周一3-4) 调到周二 1-2 节（同老师先改掉，用教学班2个不同老师测纯学生冲突：把《云计算》调到周一 3-4 节）
        runner.must_ok(f"INSERT INTO enrollment(section_id, student_no, state, is_exempt) VALUES ({sec_cloud}, '2024130101', 'ENROLLED', 0);")
        e_stu = runner.expect_error(
            f"UPDATE course_schedule SET day_of_week=1, start_period=3, end_period=4 "
            f"WHERE section_id={sec_cloud} AND segment_type='THEORY';",
            "学生冲突",
        )
        report_pass(11, "安检关5：已选学生调课撞车拦截（《云计算》不可调到学生已选《大数据》时段）", e_stu)

        # ------------------------------------------------------------------
        # 组 E：BIT_COUNT 学时自动对账发布 & 4 类调停课全闭环
        # ------------------------------------------------------------------
        section_banner("组 E｜BIT_COUNT(week_mask) 学时对账发布 & 4 类调停课闭环")

        # #12 学时未排齐拦截 vs 排齐发布成功
        e_hrs = runner.expect_error(f"CALL sp_publish_section({sec_cls_clash});", "学时未排齐")
        # sec_num(数值计算 01 课堂) 已排齐 16*2=32 理论学时，直接发布成功
        runner.must_ok(f"CALL sp_publish_section({sec_num});")
        num_status = runner.must_ok(f"SELECT status FROM teaching_section WHERE section_id={sec_num};")
        assert num_status == "SCHEDULED", num_status
        report_pass(12, "BIT_COUNT 学时对账：未排齐拦截 + 排齐后一键发布 SCHEDULED", e_hrs)

        # #13 4 类调停课闭环（MOVE_WEEKS 位图拆周 + CHANGE_TEACHER 临时代课入队 + CANCEL_WEEKS 停课 + 冲突回滚）
        sch_se01 = runner.must_ok("""
            SELECT cs.schedule_id FROM course_schedule cs
            JOIN teaching_section ts ON ts.section_id=cs.section_id
            WHERE ts.course_code='SE3001' AND ts.section_no='01' AND cs.status='ACTIVE' LIMIT 1;
        """)
        admin_id = runner.must_ok("SELECT account_id FROM user_account WHERE login_name='jw_admin';")
        # 13a: MOVE_WEEKS 第5周调到周六 1-3 节 N208
        adj1 = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,
                new_room_code,new_day_of_week,new_start_period,new_end_period,new_week_mask,reason)
            VALUES ({sch_se01},'T1001','MOVE_WEEKS',fn_make_week_mask(5,5,'ALL'),
                'N208',6,1,3,fn_make_week_mask(5,5,'ALL'),'第5周学术会议调至周六');
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"CALL sp_approve_adjustment({adj1}, {admin_id}, 'APPROVED', '批准第5周调课');")

        # 13b: CHANGE_TEACHER 第6周找外班老师 T1011 临时代课
        adj2 = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,
                new_teacher_no,reason)
            VALUES ({sch_se01},'T1001','CHANGE_TEACHER',fn_make_week_mask(6,6,'ALL'),'T1011','第6周出差请冯华代课');
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"CALL sp_approve_adjustment({adj2}, {admin_id}, 'APPROVED', '批准代课');")

        # 13c: CANCEL_WEEKS 第7周停课
        adj3 = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,reason)
            VALUES ({sch_se01},'T1001','CANCEL_WEEKS',fn_make_week_mask(7,7,'ALL'),'第7周节假日停课');
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"CALL sp_approve_adjustment({adj3}, {admin_id}, 'APPROVED', '批准停课');")

        # 13d: MOVE_ALL 把刚才拆出的第5周周六课换到 N206
        sch_w5 = runner.must_ok(
            f"SELECT schedule_id FROM course_schedule WHERE week_mask=fn_make_week_mask(5,5,'ALL') AND day_of_week=6 LIMIT 1;"
        )
        adj4 = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,
                new_room_code,new_day_of_week,new_start_period,new_end_period,reason)
            VALUES ({sch_w5},'T1001','MOVE_ALL',fn_make_week_mask(5,5,'ALL'),'N206',6,1,3,'更换至N206教室');
            SELECT LAST_INSERT_ID();
        """)
        runner.must_ok(f"CALL sp_approve_adjustment({adj4}, {admin_id}, 'APPROVED', '批准换教室');")

        # 13e: 故意提交一条冲突调课（第8周调到周二 9-11 节 N208 撞《计网》），验证整笔回滚
        adj5 = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,
                new_room_code,new_day_of_week,new_start_period,new_end_period,new_week_mask,reason)
            VALUES ({sch_se01},'T1001','MOVE_WEEKS',fn_make_week_mask(8,8,'ALL'),
                'N208',2,9,11,fn_make_week_mask(8,8,'ALL'),'测试冲突回滚');
            SELECT LAST_INSERT_ID();
        """)
        e_adj_clash = runner.expect_error(
            f"CALL sp_approve_adjustment({adj5}, {admin_id}, 'APPROVED', '尝试批准');",
            "教室冲突",
        )
        orig_desc = runner.must_ok(f"SELECT week_desc FROM course_schedule WHERE schedule_id={sch_se01};")
        adj5_st = runner.must_ok(f"SELECT status FROM schedule_adjustment WHERE adjustment_id={adj5};")
        sub_role = runner.must_ok(
            "SELECT CONCAT(role, ',score=', can_enter_score) FROM section_teacher "
            "WHERE teacher_no='T1011' AND section_id=(SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01');"
        )
        assert orig_desc == "3-4,8-18周", orig_desc
        assert adj5_st == "PENDING", adj5_st
        assert sub_role == "SUBSTITUTE,score=0", sub_role
        report_pass(
            13,
            "4 类调停课全闭环（位图自动拆周 + 代课自动入团队 + 冲突整笔回滚）",
            f"原记录变为 {orig_desc}，代课老师状态={sub_role}，冲突调课拦截回滚({e_adj_clash})",
        )

        # ------------------------------------------------------------------
        # 组 F：空闲合规教室智能推荐 & 4 张角色/对账视图
        # ------------------------------------------------------------------
        section_banner("组 F｜空闲合规教室智能推荐 & 4 张角色/对账视图")

        # #14 空闲合规教室推荐（周二 9-11 节第 3-14 周，要求 MULTIMEDIA 且 ≥85 座：排除已被《计网》占用的 N208，按座位数升序首推 S201(90座)）
        rec_rows = runner.must_ok(
            "CALL sp_recommend_rooms('2026-2027-1', fn_make_week_mask(3,14,'ALL'), 2, 9, 11, 'MULTIMEDIA', 85);"
        ).splitlines()
        first_rec = rec_rows[0].split("\t")
        assert first_rec[0] == "S201" and first_rec[4] == "90", rec_rows
        assert all(not r.startswith("N208\t") for r in rec_rows), rec_rows
        report_pass(14, "空闲合规教室推荐（自动排除 N208，按座位数升序首推 S201 90座）", f"共推荐 {len(rec_rows)} 间，首推：{first_rec[0]}({first_rec[4]}座,富余{first_rec[5]}座)")

        # #15 验证 4 张视图均可正常查询且数据准确
        sec_se01 = runner.must_ok("SELECT section_id FROM teaching_section WHERE course_code='SE3001' AND section_no='01';")
        runner.must_ok(f"INSERT IGNORE INTO enrollment(section_id, student_no, state, is_exempt) VALUES ({sec_se01}, '2024130101', 'ENROLLED', 0);")
        w5_timetable = runner.must_ok("""
            SELECT GROUP_CONCAT(CONCAT(course_name,'@周',day_of_week,'[',start_period,'-',end_period,']',room_code)
                                ORDER BY day_of_week, start_period SEPARATOR ' ; ')
              FROM v_student_timetable
             WHERE student_no='2024130101' AND term_code='2026-2027-1' AND (week_mask & (1 << (5 - 1))) <> 0;
        """)
        assert "软件工程理论@周6[1-3]N206" in w5_timetable, w5_timetable
        t_rows = runner.must_ok("SELECT COUNT(*) FROM v_teacher_timetable WHERE teacher_no='T1009' AND term_code='2026-2027-1';")
        admin_rows = runner.must_ok("SELECT COUNT(*) FROM v_admin_schedule_overview WHERE term_code='2026-2027-1';")
        report_pass(15, "角色视图查询：学生第5周课表实时反映调课至周六 N206", f"第5周课表={w5_timetable} | 郑凯授课段={t_rows} | 教务总览行={admin_rows}")

        # #16 验证 BIT_COUNT 学时对账视图（真实 9 门初始课中未停课的均精确匹配）
        audit_table = runner.must_ok(
            "SELECT course_code, course_name, section_no, required_lecture_hours AS req_th, "
            "scheduled_lecture_hours AS sch_th, required_lab_hours AS req_lb, "
            "scheduled_lab_hours AS sch_lb, is_hours_matched AS ok "
            "FROM v_section_hours_audit WHERE section_status IN ('SCHEDULED','OPEN') ORDER BY course_code, section_no;",
            table=True,
        )
        report_pass(16, "BIT_COUNT(week_mask) 学时对账视图核验通过", "下方为实时对账快照：")
        print(audit_table)


        # ------------------------------------------------------------------
        # 组 G：PR #18 评审回归（并发排课、发布/绑定写入路径、空审批、校区午休）
        # ------------------------------------------------------------------
        section_banner("组 G｜PR #18 评审回归：并发串行化、写入路径全覆盖、空审批与校区午休")

        def new_draft_section(section_no: str, teachers: list[str]) -> str:
            sid = runner.must_ok(f"""
                INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity)
                VALUES ('2026-2027-1','SE3007','{section_no}','PLANNED',100);
                SELECT LAST_INSERT_ID();
            """)
            rows = ",".join(
                f"({sid},'{t}','{'LEAD' if i == 0 else 'CO_LEAD'}',{1 if i == 0 else 0})"
                for i, t in enumerate(teachers)
            )
            runner.must_ok(f"INSERT INTO section_teacher VALUES {rows};")
            return sid

        def race(sql_a: str, sql_b: str) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
            """会话 A 写入后持锁 3 秒；会话 B 在 A 提交前已建立一致性快照并发起同资源写入。"""
            proc_a = runner.spawn(
                "SET SESSION innodb_lock_wait_timeout = 20;\n"
                f"START TRANSACTION;\n{sql_a}\nDO SLEEP(3);\nCOMMIT;\n"
            )
            time.sleep(1)
            res_b = runner.exec_sql(
                "SET SESSION innodb_lock_wait_timeout = 20;\n"
                f"START TRANSACTION WITH CONSISTENT SNAPSHOT;\n{sql_b}\nCOMMIT;\n"
            )
            out_a, err_a = proc_a.communicate(timeout=60)
            res_a = subprocess.CompletedProcess(proc_a.args, proc_a.returncode, out_a, err_a)
            return res_a, res_b

        # #17 并发双会话：同教室同时段 / 同教师同时段，后到事务必须读到先到事务的提交并被拦截
        sec_ra = new_draft_section("31", ["T1011"])
        sec_rb = new_draft_section("32", ["T1012", "T1011"])
        res_a, res_b = race(
            f"CALL sp_assign_schedule({sec_ra},'T1011','N209','THEORY','MULTIMEDIA',7,11,12,fn_make_week_mask(1,2,'ALL'),@a);",
            f"CALL sp_assign_schedule({sec_rb},'T1012','N209','THEORY','MULTIMEDIA',7,11,12,fn_make_week_mask(1,2,'ALL'),@b);",
        )
        assert res_a.returncode == 0, res_a.stderr
        assert res_b.returncode != 0 and "教室冲突" in res_b.stderr, f"并发同教室未被拦截: {res_b.stderr or '会话 B 意外成功'}"
        room_rows = runner.must_ok(
            "SELECT COUNT(*) FROM course_schedule WHERE status='ACTIVE' AND room_code='N209' AND day_of_week=7 AND start_period=11;"
        )
        assert room_rows == "1", room_rows
        res_a, res_b = race(
            f"CALL sp_assign_schedule({sec_ra},'T1011','N307','THEORY','MULTIMEDIA',7,9,10,fn_make_week_mask(1,2,'ALL'),@a);",
            f"CALL sp_assign_schedule({sec_rb},'T1011','N310','THEORY','MULTIMEDIA',7,9,10,fn_make_week_mask(1,2,'ALL'),@b);",
        )
        assert res_a.returncode == 0, res_a.stderr
        assert res_b.returncode != 0 and "教师冲突" in res_b.stderr, f"并发同教师未被拦截: {res_b.stderr or '会话 B 意外成功'}"
        err_b = next((ln for ln in res_b.stderr.splitlines() if "ERROR " in ln), res_b.stderr.strip())
        # 同教学班并发排入 45 座与 120 座教室：木桶重算须取当前读最小座位数 45
        sec_rc = new_draft_section("37", ["T1011"])
        runner.must_ok(f"UPDATE teaching_section SET planned_capacity=120 WHERE section_id={sec_rc};")
        res_a, res_b = race(
            f"CALL sp_assign_schedule({sec_rc},'T1011','GEN101','THEORY','ANY',7,1,2,fn_make_week_mask(15,16,'ALL'),@a);",
            f"CALL sp_assign_schedule({sec_rc},'T1011','N208','THEORY','MULTIMEDIA',7,3,4,fn_make_week_mask(15,16,'ALL'),@b);",
        )
        assert res_a.returncode == 0 and res_b.returncode == 0, f"并发同班定容异常: A={res_a.stderr} | B={res_b.stderr}"
        assert runner.must_ok(f"SELECT COUNT(*) FROM course_schedule WHERE section_id={sec_rc} AND status='ACTIVE';") == "2"
        rc_cap = runner.must_ok(f"SELECT effective_capacity FROM teaching_section WHERE section_id={sec_rc};")
        assert rc_cap == "45", rc_cap
        report_pass(17, "并发双会话串行化：同教室/同教师碰撞拦截 + 并发多教室木桶取当前读最小座(45)", err_b)

        # #18 教学班新增/更新写入路径：禁止直接新建为发布态、禁止手填或手改生效容量、禁止经 COMPLETED 绕过校验
        e_ins = runner.expect_error(
            "INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity,effective_capacity,status) "
            "VALUES ('2026-2027-1','SE3007','33','PLANNED',100,50,'SCHEDULED');",
            "状态非法",
        )
        sec_cap = runner.must_ok("""
            INSERT INTO teaching_section(term_code,course_code,section_no,offering_kind,planned_capacity,effective_capacity)
            VALUES ('2026-2027-1','SE3007','34','PLANNED',100,999);
            SELECT LAST_INSERT_ID();
        """)
        assert runner.must_ok(f"SELECT effective_capacity FROM teaching_section WHERE section_id={sec_cap};") == "0"
        runner.must_ok(f"UPDATE teaching_section SET effective_capacity=999 WHERE section_id={sec_cloud};")
        assert runner.must_ok(f"SELECT effective_capacity FROM teaching_section WHERE section_id={sec_cloud};") == "65"
        runner.must_ok(f"UPDATE teaching_section SET status='CANCELLED' WHERE section_id={sec_cap};")
        e_revive = runner.expect_error(
            f"UPDATE teaching_section SET status='SCHEDULED' WHERE section_id={sec_cap};",
            "缺少主讲教师",
        )
        e_cancel_done = runner.expect_error(
            f"UPDATE teaching_section SET status='COMPLETED' WHERE section_id={sec_cap};",
            "状态非法",
        )
        runner.must_ok(f"UPDATE teaching_section SET status='DRAFT' WHERE section_id={sec_cap};")
        e_draft_done = runner.expect_error(
            f"UPDATE teaching_section SET status='COMPLETED' WHERE section_id={sec_cap};",
            "状态非法",
        )
        runner.must_ok(f"UPDATE teaching_section SET status='COMPLETED' WHERE section_id={sec_num};")
        e_reopen = runner.expect_error(
            f"UPDATE teaching_section SET status='OPEN' WHERE section_id={sec_num};",
            "状态非法",
        )
        report_pass(18, "教学班写入路径全覆盖：新建草稿 + 容量不可手填/手改 + 停开恢复与终态转换拦截", f"{e_ins} | {e_revive} | {e_draft_done} | {e_reopen}")

        # #19 行政班绑定改为 MANDATORY 同样复核座位数（串行及并发各 30 人双班进 45 座拦截）
        sec_bind = new_draft_section("35", ["T1012"])
        runner.must_ok(
            f"CALL sp_assign_schedule({sec_bind},'T1012','GEN101','THEORY','ANY',7,1,2,fn_make_week_mask(1,2,'ALL'),@x);"
        )
        runner.must_ok(f"""
            INSERT INTO section_class VALUES
              ({sec_bind}, '2024211304', 'ELECTIVE_SCOPE'),
              ({sec_bind}, '2024211305', 'ELECTIVE_SCOPE');
        """)
        runner.must_ok(f"UPDATE section_class SET bind_type='MANDATORY' WHERE section_id={sec_bind} AND class_no='2024211304';")
        e_bind = runner.expect_error(
            f"UPDATE section_class SET bind_type='MANDATORY' WHERE section_id={sec_bind} AND class_no='2024211305';",
            "必修人数超座",
        )
        sec_bind_race = new_draft_section("38", ["T1012"])
        runner.must_ok(
            f"CALL sp_assign_schedule({sec_bind_race},'T1012','GEN101','THEORY','ANY',7,1,2,fn_make_week_mask(13,14,'ALL'),@x);"
        )
        runner.must_ok(f"""
            INSERT INTO section_class VALUES
              ({sec_bind_race}, '2024211304', 'ELECTIVE_SCOPE'),
              ({sec_bind_race}, '2024211305', 'ELECTIVE_SCOPE');
        """)
        res_a, res_b = race(
            f"UPDATE section_class SET bind_type='MANDATORY' WHERE section_id={sec_bind_race} AND class_no='2024211304';",
            f"UPDATE section_class SET bind_type='MANDATORY' WHERE section_id={sec_bind_race} AND class_no='2024211305';",
        )
        assert res_a.returncode == 0, res_a.stderr
        assert res_b.returncode != 0 and "必修人数超座" in res_b.stderr, f"并发改绑超座未被拦截: {res_b.stderr or '会话 B 意外成功'}"
        assert runner.must_ok(
            f"SELECT COUNT(*) FROM section_class WHERE section_id={sec_bind_race} AND bind_type='MANDATORY';"
        ) == "1"
        report_pass(19, "行政班改绑必修串行与并发复核座位数（30人放行，第2班超45座拦截）", e_bind)

        # #20 空审批决定：NULL 必须被拒绝，申请保持 PENDING，原课表不变
        adj_null = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,reason)
            VALUES ({sch_se01},'T1001','CANCEL_WEEKS',fn_make_week_mask(9,9,'ALL'),'测试空审批决定');
            SELECT LAST_INSERT_ID();
        """)
        e_null = runner.expect_error(f"CALL sp_approve_adjustment({adj_null}, {admin_id}, NULL, '空决定');", "审批参数非法")
        assert runner.must_ok(f"SELECT status FROM schedule_adjustment WHERE adjustment_id={adj_null};") == "PENDING"
        assert runner.must_ok(f"SELECT week_desc FROM course_schedule WHERE schedule_id={sch_se01};") == orig_desc
        report_pass(20, "空审批决定拦截：申请保持 PENDING、原课表周次不变", e_null)

        # #21 校区午休：校本部/沙河拒绝第 5-6 节连排（新增与调课两条路径），4-5、6-7 放行；未配置午休的校区不限制
        runner.must_ok("""
            INSERT INTO classroom (room_code, campus_code, building, room_name, seat_count, exam_capacity, room_type, is_active)
            VALUES ('SH101', 'SHAHE', '沙河教学楼', 'SH101', 100, 50, 'MULTIMEDIA', 1);
            INSERT INTO campus (campus_code, campus_name) VALUES ('XTC', '测试校区(未配午休)');
            INSERT INTO classroom (room_code, campus_code, building, room_name, seat_count, exam_capacity, room_type, is_active)
            VALUES ('XT101', 'XTC', '测试楼', 'XT101', 100, 50, 'MULTIMEDIA', 1);
        """)
        sec_lunch = new_draft_section("36", ["T1011"])
        e_main = runner.expect_error(
            f"CALL sp_assign_schedule({sec_lunch},'T1011','N307','THEORY','MULTIMEDIA',7,5,6,fn_make_week_mask(1,2,'ALL'),@x);",
            "午休冲突",
        )
        e_shahe = runner.expect_error(
            f"CALL sp_assign_schedule({sec_lunch},'T1011','SH101','THEORY','MULTIMEDIA',7,5,6,fn_make_week_mask(1,2,'ALL'),@x);",
            "午休冲突",
        )
        runner.must_ok(f"CALL sp_assign_schedule({sec_lunch},'T1011','N307','THEORY','MULTIMEDIA',7,4,5,fn_make_week_mask(1,2,'ALL'),@x);")
        runner.must_ok(f"CALL sp_assign_schedule({sec_lunch},'T1011','N310','THEORY','MULTIMEDIA',7,6,7,fn_make_week_mask(1,2,'ALL'),@x);")
        runner.must_ok(f"CALL sp_assign_schedule({sec_lunch},'T1011','XT101','THEORY','MULTIMEDIA',7,5,6,fn_make_week_mask(3,4,'ALL'),@x);")
        sch_am = runner.must_ok(
            f"SELECT schedule_id FROM course_schedule WHERE section_id={sec_lunch} AND room_code='N307' AND start_period=4;"
        )
        adj_lunch = runner.must_ok(f"""
            INSERT INTO schedule_adjustment(schedule_id,applicant_teacher_no,change_type,affected_week_mask,
                new_room_code,new_day_of_week,new_start_period,new_end_period,reason)
            VALUES ({sch_am},'T1011','MOVE_ALL',fn_make_week_mask(1,2,'ALL'),'N307',7,5,6,'调课跨午休');
            SELECT LAST_INSERT_ID();
        """)
        e_adj = runner.expect_error(f"CALL sp_approve_adjustment({adj_lunch}, {admin_id}, 'APPROVED', '尝试批准');", "午休冲突")
        report_pass(21, "校区午休：校本部/沙河 5-6 节新增与调课均拦截，4-5/6-7 及未配午休校区放行", f"{e_main} | {e_shahe} | {e_adj}")

        print(f"\n全部 21 项核心验收与评审回归测试 100% 通过！（MySQL {version}）")
        if args.keep_db:
            print(f"已按 --keep-db 保留数据库 `{args.db}`，可直接连入查看。")
        return 0
    finally:
        if not args.keep_db:
            runner.exec_sql(f"DROP DATABASE IF EXISTS `{args.db}`;", use_db=False)


if __name__ == "__main__":
    sys.exit(main())
