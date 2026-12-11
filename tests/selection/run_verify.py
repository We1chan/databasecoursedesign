#!/usr/bin/env python3
"""
选课模块｜一键部署与数据库层拦截验收脚本

  - 零第三方依赖，沿用课程管理验收脚本的 MySQLRunner（Docker 容器或本机 mysql 客户端）；
  - 每次新建独立验收库，按正式顺序加载 sql/ 全部脚本 + 2026 秋仿真数据 + 本目录夹具；
  - 按真实教务顺序跑 17 项：设轮次 → 必修置入 → 正选 → 关闭正选停开公选 → 退补选 → 免听 / 补修 → 直接写库兜底；
  - 逐项打印 MySQL 原生中文报错，可直接用于答辩演示。

用法：
  python3 tests/selection/run_verify.py
  python3 tests/selection/run_verify.py --container "" --port 3306 --password xxx --keep-db
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_FILES = [
    "sql/00-base-schema.sql",
    "sql/01-course-schema.sql",
    "sql/02-selection-schema.sql",
    "sql/02-selection-routines.sql",
    "sql/03-course-routines.sql",
    "sql/04-course-views.sql",
    "sql/seed/01-bupt-2026-autumn.sql",
    "tests/selection/fixtures.sql",
]

_spec = importlib.util.spec_from_file_location(
    "course_management_verify", REPO_ROOT / "tests/course_management/run_verify.py"
)
_cm = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_cm)
MySQLRunner = _cm.MySQLRunner
section_banner = _cm.section_banner
report_pass = _cm.report_pass

TERM = "2026-2027-1"
T_PREP = "2026-08-20 09:00:00"         # 教务准备（开学前两周）
T_BEFORE = "2026-08-23 20:00:00"       # 正选开放前一晚
T_MAIN = "2026-08-24 10:00:00"         # 正选期间
T_CLOSE_EARLY = "2026-08-28 12:00:00"  # 正选还没结束
T_MAIN_END = "2026-08-28 18:00:00"     # 正选结束
T_ADD = "2026-09-01 10:00:00"          # 退补选期间（第 1 周，课从第 3 周开始）


def q(v: str | int | None) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, int):
        return str(v)
    return "'" + v.replace("'", "''") + "'"


def main() -> int:
    parser = argparse.ArgumentParser(description="选课模块一键 MySQL 8.0 验收脚本")
    parser.add_argument("--container", default="dbcd-mysql8", help="Docker 容器名（设为空串则直连本机 mysql 客户端）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=13306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="devpass123")
    parser.add_argument("--db", default="selection_verify")
    parser.add_argument("--keep-db", action="store_true", help="跑完保留验收库供现场查询")
    args = parser.parse_args()

    db = MySQLRunner(args.container or None, args.host, args.port, args.user, args.password, args.db)
    version = db.must_ok("SELECT VERSION();", use_db=False)
    print(f"连接成功：MySQL {version} | 目标验收库：{args.db}")
    db.must_ok(
        f"DROP DATABASE IF EXISTS `{args.db}`; "
        f"CREATE DATABASE `{args.db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;",
        use_db=False,
    )

    try:
        for fname in SQL_FILES:
            db.load_file(REPO_ROOT / fname)
        print(f"已依次加载 {len(SQL_FILES)} 份脚本（公共基础、课程管理、选课、2026 秋仿真数据、选课夹具）。")

        def one(sql: str) -> str:
            return db.must_ok(sql)

        def sec(course: str, no: str = "01") -> int:
            return int(one(f"SELECT section_id FROM teaching_section WHERE term_code='{TERM}' "
                           f"AND course_code='{course}' AND section_no='{no}';"))

        se01, se02, cloud, bd, arch, pe = (sec("SE3001"), sec("SE3001", "02"), sec("SE3006"),
                                           sec("SE3007"), sec("SE3008"), sec("PE1008"))
        num1, num2 = sec("SE3009"), sec("SE3009", "02")
        admin = int(one("SELECT account_id FROM user_account WHERE login_name='jw_admin';"))
        teacher = int(one("SELECT account_id FROM user_account WHERE login_name='t_chen';"))
        acc = dict(
            line.split("\t") for line in one(
                "SELECT student_no, account_id FROM user_account WHERE role_code='STUDENT';"
            ).splitlines()
        )

        def cnt(section_id: int) -> int:
            return int(one(f"SELECT enrolled_count FROM teaching_section WHERE section_id={section_id};"))

        def real(section_id: int) -> int:
            return int(one(f"SELECT COUNT(*) FROM enrollment WHERE section_id={section_id} "
                           f"AND state IN ('ENROLLED','COMPLETED');"))

        def eid(sno: str, section_id: int) -> int:
            return int(one(f"SELECT enrollment_id FROM enrollment WHERE student_no='{sno}' AND section_id={section_id};"))

        def sel(sno: str, section_id: int, rnd: int, now: str, app: int | None = None, actor: str | None = None) -> str:
            return (f"CALL sp_select_course({acc[actor or sno]}, '{sno}', {rnd}, {section_id}, "
                    f"{q(app)}, '{now}');")

        def drop(sno: str, section_id: int, rnd: int, now: str) -> str:
            return f"CALL sp_drop_course({acc[sno]}, '{sno}', {rnd}, {section_id}, '{now}');"

        def adjust(sno: str, section_id: int, action: str | None, reason: str | None) -> str:
            return (f"CALL sp_admin_adjust_selection({admin}, '{sno}', {section_id}, {q(action)}, "
                    f"{q(reason)}, '{T_MAIN}');")

        def open_round(actor: int, name: str, kind: str, start: str, end: str) -> str:
            return (f"CALL sp_open_selection_round({actor}, '{TERM}', '{name}', '{kind}', "
                    f"'{start}', '{end}', 16.0);")

        # ------------------------------------------------------------------
        section_banner("组 A｜选课轮次与必修置入")

        # #01 退补选必须排在正选之后（评审第 5 条）
        e_none = db.expect_error(
            open_round(admin, "退补选", "ADD_DROP", "2026-08-31 09:00:00", "2026-09-11 18:00:00"), "还没有正选轮次")
        e_role = db.expect_error(
            open_round(teacher, "正选", "MAIN", "2026-08-24 09:00:00", "2026-08-28 18:00:00"), "只有在用的管理员账号")
        main_round = int(one(open_round(admin, "正选", "MAIN", "2026-08-24 09:00:00", T_MAIN_END)).split("\t")[0])
        e_early = db.expect_error(
            open_round(admin, "退补选", "ADD_DROP", "2026-08-27 09:00:00", "2026-09-11 18:00:00"), "退补选必须在正选结束")
        add_round = int(one(open_round(admin, "退补选", "ADD_DROP", "2026-08-31 09:00:00", "2026-09-11 18:00:00"))
                        .split("\t")[0])
        e_extend = db.expect_error(
            f"UPDATE selection_round SET ends_at='2026-09-02 18:00:00' WHERE round_id={main_round};", "正选必须在退补选开始")
        e_del_main = db.expect_error(
            f"DELETE FROM selection_round WHERE round_id={main_round};", "不能移除最后一个正选轮次")
        e_move_main = db.expect_error(
            f"UPDATE selection_round SET term_code='2026-2027-2' WHERE round_id={main_round};", "不能移除最后一个正选轮次")
        report_pass(1, "轮次先后：无正选不能设退补选，退补选不能早于正选结束，正选不能延长/删除/跨学期移走，教师不能设轮次",
                    f"{e_none} | {e_early} | {e_extend} | {e_del_main} | {e_move_main} | {e_role}")

        # #02 必修按行政班自动置入，人数由触发器同步，可重复执行
        expected = int(one(f"""
            SELECT COUNT(*) FROM section_class sc
              JOIN teaching_section s ON s.section_id = sc.section_id AND s.term_code = '{TERM}'
              JOIN student st ON st.class_no = sc.class_no AND st.academic_state = 'ACTIVE'
             WHERE sc.bind_type = 'MANDATORY';"""))
        added = one(f"CALL sp_auto_enroll_required({admin}, '{TERM}', '{T_PREP}');").split("\t")[1]
        again = one(f"CALL sp_auto_enroll_required({admin}, '{TERM}', '{T_PREP}');").split("\t")[1]
        auto_logs = int(one("SELECT COUNT(*) FROM enroll_log WHERE action_type='AUTO_ENROLL';"))
        assert int(added) == expected == auto_logs and again == "0", (added, expected, auto_logs, again)
        assert cnt(se01) == real(se01) == 90 and cnt(se02) == real(se02) == 60, (cnt(se01), cnt(se02))
        report_pass(2, "必修自动置入：按 MANDATORY 行政班置入在读学生，已选人数同步，重复执行不重复置入",
                    f"置入 {added} 条（应为 {expected}）| 再执行新增 {again} | 软工理论 01/02 已选 {cnt(se01)}/{cnt(se02)}")

        # ------------------------------------------------------------------
        section_banner("组 B｜正选：时间窗、本人操作、必修不能退、选课范围、学分上限")

        # #03 时间窗外与冒用账号
        e_time = db.expect_error(sel("2024130101", bd, main_round, T_BEFORE), "当前不在选课时间内")
        e_actor = db.expect_error(sel("2024130101", bd, main_round, T_MAIN, actor="2024130102"), "本人的在用账号")
        report_pass(3, "正选开放前一晚选课被拒；用同学账号替别人选课被拒", f"{e_time} | {e_actor}")

        # #04 必修不能退：走存储过程和直接 UPDATE 都拦
        e_drop = db.expect_error(drop("2024130101", se01, main_round, T_MAIN), "是必修课，学生不能退选")
        e_sql = db.expect_error(
            f"UPDATE enrollment SET state='DROPPED' WHERE student_no='2024130101' AND section_id={se01};", "是必修课")
        assert cnt(se01) == 90
        report_pass(4, "必修课学生退不掉：sp_drop_course 与直接 UPDATE 均被触发器拦截", f"{e_drop} | {e_sql}")

        # #05 限班选修：只面向绑定的行政班
        e_scope = db.expect_error(sel("2024130401", cloud, main_round, T_MAIN), "只面向指定行政班")
        one(sel("2024130101", cloud, main_round, T_MAIN))
        report_pass(5, "《云计算技术》限软工 1-3 班：4 班学生被拒，1 班学生选上", e_scope)

        # #06 学分上限（含必修 12 学分，本学期上限 16）
        one(sel("2024130101", bd, main_round, T_MAIN))
        again_out = one(sel("2024130101", bd, main_round, T_MAIN)).split("\t")
        e_credit = db.expect_error(sel("2024130101", arch, main_round, T_MAIN), "超出本学期学分上限")
        assert again_out[2] == "1", again_out
        report_pass(6, "学分上限：必修 12 + 云计算 2 + 大数据 2 = 16 后再选体系结构被拒；重复提交幂等返回", e_credit)

        # ------------------------------------------------------------------
        section_banner("组 C｜重复课程、时间冲突、名额与并发")

        # #07 同一门课只能选一个教学班
        one(sel("2024130102", num1, main_round, T_MAIN))
        e_dup = db.expect_error(sel("2024130102", num2, main_round, T_MAIN), "同一门课不能再选其他教学班")
        report_pass(7, "重复选课：已选《数值计算与分析》01，再选 02 被拒", e_dup)

        # #08 上课时间冲突（周次位图相交 + 节次重叠）
        e_conf = db.expect_error(sel("2024130103", num2, main_round, T_MAIN), "上课时间冲突")
        assert "周1 第 6-7 节" in e_conf, e_conf
        report_pass(8, "时间冲突：《数值计算与分析》02 周一 6-7 节与必修《软件工程理论》01 周一 6-8 节撞车", e_conf)

        # #09 名额已满：上限 = min(计划人数, 最小教室座位)
        one(sel("2024130104", num1, main_round, T_MAIN))
        e_full = db.expect_error(sel("2024130105", num1, main_round, T_MAIN), "名额已满")
        assert "已选 2 / 上限 2" in e_full and cnt(num1) == real(num1) == 2, e_full
        report_pass(9, "名额已满：计划 2 人、教室 GEN101 45 座，木桶上限 2，第 3 人被拒", e_full)

        # #10 并发：20 人同时抢小班 5 个名额
        rivals = [f"20241302{n:02d}" for n in range(1, 21)]
        procs = [db.spawn("SET SESSION innodb_lock_wait_timeout = 30;\n" + sel(s, arch, main_round, T_MAIN))
                 for s in rivals]
        results = [p.communicate(timeout=120) for p in procs]
        won = sum(1 for p in procs if p.returncode == 0)
        others = [err for p, (_, err) in zip(procs, results) if p.returncode != 0 and "名额已满" not in err]
        assert not others, others
        assert won == 5 and cnt(arch) == real(arch) == 5, (won, cnt(arch), real(arch))
        report_pass(10, "并发抢课：20 个会话同时选《软件体系结构》（上限 5），恰好 5 人选上，其余均报名额已满",
                    f"成功 {won} | 已选人数 {cnt(arch)} | 选课记录 {real(arch)}")

        # ------------------------------------------------------------------
        section_banner("组 D｜教务调整（评审第 2、3 条）与正选结束停开公选课")

        # #11 教务调整：动作为空先拒、必须写事由、补选同样查冲突和名额
        total_before = one("SELECT COUNT(*) FROM enrollment;")
        e_null = db.expect_error(adjust("2024130103", num2, None, "学院同意补选"), "调整动作只能是 ADD")
        e_reason = db.expect_error(adjust("2024130401", cloud, "ADD", "  "), "必须填写调整事由")
        e_aconf = db.expect_error(adjust("2024130103", num2, "ADD", "学院同意补选"), "上课时间冲突")
        e_afull = db.expect_error(adjust("2024130105", num1, "ADD", "学院同意超额补选"), "名额已满")
        assert one("SELECT COUNT(*) FROM enrollment;") == total_before
        one(adjust("2024130401", cloud, "ADD", "学院批准跨班选修《云计算技术》"))
        adj_log = one(f"""SELECT CONCAT(action_type, '/', actor_id, '/', reason) FROM enroll_log
                           WHERE enrollment_id = {eid('2024130401', cloud)};""")
        assert adj_log == f"ADJUST/{admin}/学院批准跨班选修《云计算技术》", adj_log
        report_pass(11, "教务调整：空动作、无事由直接拒绝；补选照样查时间冲突和名额；跨班补选写日志",
                    f"{e_null} | {e_reason} | {e_aconf} | {e_afull} | 日志 {adj_log}")

        # #12 正选结束：停开人数不足的公共选修课
        for s in [f"20241302{n:02d}" for n in range(1, 6)]:
            one(sel(s, pe, main_round, T_MAIN))
        e_close = db.expect_error(
            f"CALL sp_close_selection_round({admin}, {main_round}, '{T_CLOSE_EARLY}');", "不能提前结算")
        closed = one(f"CALL sp_close_selection_round({admin}, {main_round}, '{T_MAIN_END}');").split("\t")
        pe_state = one(f"SELECT CONCAT(status, '/', enrolled_count) FROM teaching_section WHERE section_id={pe};")
        cancel_logs = one("SELECT COUNT(*) FROM enroll_log WHERE action_type='CANCEL_SECTION' AND reason LIKE '%最低开课人数 15%';")
        e_after = db.expect_error(sel("2024130206", bd, main_round, T_MAIN), "当前不在选课时间内")
        e_pe = db.expect_error(sel("2024130201", pe, add_round, T_ADD), "CANCELLED")
        assert closed[1:3] == ["1", "5"] and pe_state == "CANCELLED/0" and cancel_logs == "5", (closed, pe_state)
        report_pass(12, "正选结束结算：《太极拳》仅 5 人（最低 15）停开，5 条选课改为退选并留痕；结算后正选关闭",
                    f"{e_close} | 停开 {closed[1]} 班、退选 {closed[2]} 人、状态 {pe_state} | {e_after} | {e_pe}")

        # ------------------------------------------------------------------
        section_banner("组 E｜退补选、免听与补修")

        # #13 退选释放名额，重选复用原记录
        rec = eid("2024130104", num1)
        one(drop("2024130104", num1, add_round, T_ADD))
        freed = cnt(num1)
        one(sel("2024130105", num1, add_round, T_ADD))
        e_full2 = db.expect_error(sel("2024130104", num1, add_round, T_ADD), "名额已满")
        one(drop("2024130105", num1, add_round, T_ADD))
        back = one(sel("2024130104", num1, add_round, T_ADD)).split("\t")[0]
        trail = one(f"""SELECT GROUP_CONCAT(action_type ORDER BY log_id SEPARATOR '>') FROM enroll_log
                         WHERE enrollment_id={rec};""")
        assert freed == 1 and int(back) == rec and trail == "SELECT>DROP>SELECT" and cnt(num1) == real(num1) == 2
        report_pass(13, "退补选：退选后名额立即释放给他人，满员时重选被拒，再有空位时重选复用原记录",
                    f"退选后已选 {freed} | {e_full2} | 记录 {rec} 轨迹 {trail}")

        # #14 免听：通过后该课不再占课表时间；取消免听会重新查冲突
        se01_rec = eid("2024130103", se01)
        e_other = db.expect_error(
            f"CALL sp_submit_exempt_application({acc['2024130102']}, {se01_rec}, '替同学申请', '{T_ADD}');",
            "本人的在用账号")
        app = one(f"CALL sp_submit_exempt_application({acc['2024130103']}, {se01_rec}, "
                  f"'已在交换学校修完同等内容，申请免听只参加考试', '{T_ADD}');").split("\t")[0]
        one(f"CALL sp_review_exempt_application({admin}, {app}, 'APPROVED', '同意免听', '{T_ADD}');")
        one(sel("2024130103", num2, add_round, T_ADD))
        e_revert = db.expect_error(f"UPDATE enrollment SET is_exempt=0 WHERE enrollment_id={se01_rec};", "上课时间冲突")
        # 退选自动清除免听标记，防止直接 UPDATE 重选继承旧免听跳过撞课检查
        one(f"INSERT INTO enrollment (section_id, student_no, state, is_exempt) VALUES ({num2}, '2024130303', 'ENROLLED', 1);")
        one(drop("2024130303", num2, add_round, T_ADD))
        assert one(f"SELECT is_exempt FROM enrollment WHERE student_no='2024130303' AND section_id={num2};") == "0"
        e_re_exempt = db.expect_error(
            f"UPDATE enrollment SET state='ENROLLED' WHERE student_no='2024130303' AND section_id={num2};", "上课时间冲突")
        report_pass(14, "免听：替别人申请被拒；通过后可选同时段课，取消免听被拦；退选自动清免听，重选不继承旧免听",
                    f"{e_other} | {e_revert} | {e_re_exempt}")

        # #15 补修 / 重修：凭审批通过且已缴费的申请跨班选课；直接写库校验申请；同一替代申请不能双选两门课
        sno = "2024140101"
        e_cross = db.expect_error(sel(sno, se02, add_round, T_ADD), "只面向指定行政班")
        rapp = one(f"CALL sp_submit_retake_application({acc[sno]}, '{sno}', 'SE3001', '{TERM}', NULL, 'MAKEUP_STUDY', 1, "
                   f"'转专业前未修，按新培养方案补修', '{T_ADD}');").split("\t")[0]
        one(f"CALL sp_review_retake_application({admin}, {rapp}, 'APPROVED', '同意补修', '{T_ADD}');")
        e_unpaid = db.expect_error(sel(sno, se02, add_round, T_ADD, app=int(rapp)), "未缴费")
        one(f"CALL sp_confirm_retake_payment({rapp}, 'FIN20260901001');")
        idem = one(f"CALL sp_confirm_retake_payment({rapp}, 'FIN20260901001');").split("\t")[2]
        one(sel(sno, se02, add_round, T_ADD, app=int(rapp)))
        study = one(f"SELECT study_type FROM enrollment WHERE student_no='{sno}' AND section_id={se02};")
        assert idem == "1" and study == "MAKEUP_STUDY", (idem, study)
        # 带替代课程的重修申请：未批直接写库被拦；通过后选了原课不能再用同一申请选替代课
        sno2 = "2024140102"
        rapp2 = one(f"CALL sp_submit_retake_application({acc[sno2]}, '{sno2}', 'SE3007', '{TERM}', 'SE3006', 'RETAKE', 0, "
                    f"'原课与替代课二选一重修', '{T_ADD}');").split("\t")[0]
        e_retake_sql = db.expect_error(
            f"INSERT INTO enrollment (section_id, student_no, state, study_type, retake_app_id) "
            f"VALUES ({bd}, '{sno2}', 'ENROLLED', 'RETAKE', {rapp2});",
            "重修 / 补修申请未通过")
        one(f"CALL sp_review_retake_application({admin}, {rapp2}, 'APPROVED', '同意重修', '{T_ADD}');")
        one(sel(sno2, bd, add_round, T_ADD, app=int(rapp2)))
        e_retake_dup = db.expect_error(sel(sno2, cloud, add_round, T_ADD, app=int(rapp2)), "不能重复使用")
        report_pass(15, "补修/重修：跨班未申请与未缴费被拒，财务回写幂等；未批直接写库及同一替代申请双选均被触发器拦截",
                    f"{e_cross} | {e_unpaid} | 修读类型 {study} | {e_retake_sql} | {e_retake_dup}")

        # ------------------------------------------------------------------
        section_banner("组 F｜直接写库也走同一套规则（评审第 4 条）与结果视图")

        # #16 直接 INSERT / UPDATE / DELETE 及状态机防绕过
        base = cnt(bd)
        one(f"INSERT INTO enrollment (section_id, student_no, state, is_exempt) VALUES ({bd}, '2024130301', 'ENROLLED', 0);")
        direct = eid("2024130301", bd)
        after_insert = cnt(bd)
        one(drop("2024130301", bd, add_round, T_ADD))
        trail = one(f"""SELECT GROUP_CONCAT(CONCAT(action_type, ':', COALESCE(actor_id, '-')) ORDER BY log_id SEPARATOR ' > ')
                          FROM enroll_log WHERE enrollment_id={direct};""")
        e_ins = db.expect_error(
            f"INSERT INTO enrollment (section_id, student_no, state, is_exempt) VALUES ({num1}, '2024130302', 'ENROLLED', 0);",
            "名额已满")
        e_comp_ins = db.expect_error(
            f"INSERT INTO enrollment (section_id, student_no, state, is_exempt) VALUES ({pe}, '2024130302', 'COMPLETED', 0);",
            "不能直接新增已结课")
        e_drop_comp = db.expect_error(
            f"UPDATE enrollment SET state='COMPLETED' WHERE enrollment_id={direct};",
            "不能直接改为已结课")
        e_drop_ex = db.expect_error(
            f"INSERT INTO enrollment (section_id, student_no, state, is_exempt) VALUES ({bd}, '2024130302', 'DROPPED', 1);",
            "只能给在读的选课记录设置免听")
        e_del = db.expect_error(f"DELETE FROM enrollment WHERE enrollment_id={direct};", "不能删除")
        e_move = db.expect_error(f"UPDATE enrollment SET section_id={num2} WHERE enrollment_id={rec};", "不能修改")
        after_drop = cnt(bd)
        assert after_insert == base + 1 and after_drop == base == real(bd), (base, after_insert, after_drop)
        assert trail == f"DIRECT_SQL:- > DROP:{acc['2024130301']}", trail
        # 教务退选学生自选记录时，enroll_log.round_id 应为 NULL 而非沿用原选课轮次
        one(adjust(sno2, bd, "DROP", "教务核查退选"))
        adj_drop_log = one(f"""SELECT CONCAT(action_type, '/', COALESCE(round_id, 'NULL'))
                                 FROM enroll_log WHERE enrollment_id={eid(sno2, bd)} ORDER BY log_id DESC LIMIT 1;""")
        assert adj_drop_log == "ADJUST/NULL", adj_drop_log
        report_pass(16, "直接写库与状态机：INSERT 占名额留痕且可正常退选；满员/直插结课/退选改结课/删改记录均被拦；教务退选不沿用旧轮次",
                    f"大数据 {base}->{after_insert}->{after_drop} | 轨迹 {trail} | 教务退选日志 {adj_drop_log} | "
                    f"{e_ins} | {e_comp_ins} | {e_drop_comp} | {e_drop_ex} | {e_del} | {e_move}")

        # #17 全库一致性与结果视图
        mismatch = one("""
            SELECT COUNT(*) FROM teaching_section s
             WHERE s.enrolled_count <> (SELECT COUNT(*) FROM enrollment e
                                         WHERE e.section_id = s.section_id AND e.state IN ('ENROLLED','COMPLETED'));""")
        no_log = one("SELECT COUNT(*) FROM enrollment e WHERE NOT EXISTS (SELECT 1 FROM enroll_log l WHERE l.enrollment_id = e.enrollment_id);")
        seat = one(f"""SELECT CONCAT('计划', planned_capacity, '/教室', min_room_seats, '/上限', effective_capacity,
                                     '/已选', enrolled_count, '/余', remaining)
                         FROM v_section_seat WHERE section_id={num1};""")
        mine = one("""SELECT GROUP_CONCAT(CONCAT(course_name, IF(is_exempt, '(免听)', ''), '-', teachers)
                                         ORDER BY course_code SEPARATOR '；')
                        FROM v_student_enrollment WHERE student_no='2024130103' AND state='ENROLLED';""")
        roster = one(f"SELECT COUNT(*) FROM v_section_roster WHERE teacher_no='T1012' AND section_id={num1};")
        assert mismatch == "0" and no_log == "0" and seat == "计划2/教室45/上限2/已选2/余0" and roster == "2"
        assert "软件工程理论(免听)" in mine, mine
        report_pass(17, "全库已选人数与选课记录逐班一致、每条记录都有日志；名额、学生选课结果、教师名单视图可查",
                    f"不一致班级 {mismatch} | 无日志记录 {no_log} | 《数值计算与分析》01 {seat} | 2024130103：{mine}")

        print(f"\n全部 17 项选课验收通过（MySQL {version}）")
        if args.keep_db:
            print(f"已按 --keep-db 保留数据库 `{args.db}`。")
        return 0
    finally:
        if not args.keep_db:
            db.exec_sql(f"DROP DATABASE IF EXISTS `{args.db}`;", use_db=False)


if __name__ == "__main__":
    sys.exit(main())
