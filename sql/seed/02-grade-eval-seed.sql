-- ============================================================================
-- 教务系统 v2 正式主干｜06 成绩与 07 评教模块仿真数据集（2026 秋季学期）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
-- 前置依赖：00~04 课程主干 + 06-grade-* + 07-eval-* + seed/01-bupt-2026-autumn.sql
--
-- 场景覆盖：
--   1. 在 SE3001-01 补入 1 名临时代课教师 T1011(SUBSTITUTE)，用于验证“临时代课不录分、不评教”。
--   2. 12 名软工 2401 班学生选修 9 个在开教学班（涵盖 T1001~T1010 共 10 位正式授课教师），
--      另含 1 条退选记录（DROPPED）及 1 名未选 SE3006 的对照学生。
--   3. 成绩覆盖百分制（含正考+补考 1:N、草稿态、89分=3.77 GPA）、五级制（双师共同录分）、二级制。
--   4. 完整落地 1 笔“学生查卷复核 -> 教师更正申请 -> 教务审批生效 + 追责日志留痕”闭环，
--      以及 1 笔待审更正申请。
--   5. 开放 1 个 2026 秋期末评教批次：
--      - 2024130101 已完成全部 11 项评教 -> v_student_grade 实时解锁可见；
--      - 2024130102 在双师合讲课 SE3005 仅评了王芳(T1004)未评李伟(T1005) -> 仍被闸门拦住；
--      - 2024130106 尚未评教 -> 待评清单满项、成绩隐藏；
--      - 10 位教师均有有效评教样本，用于演示教务查后 10% 教师名单 v_eval_bottom_decile。
-- ============================================================================

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 1. 动态解析上游 01-bupt-2026-autumn.sql 生成的教学班 ID（避免硬编码自增 ID）
-- ----------------------------------------------------------------------------
SELECT section_id INTO @sec_se01  FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3001' AND section_no='01';
SELECT section_id INTO @sec_net01 FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3002' AND section_no='01';
SELECT section_id INTO @sec_ooad  FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3003' AND section_no='01';
SELECT section_id INTO @sec_comp  FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3004' AND section_no='01';
SELECT section_id INTO @sec_dbcd  FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3005' AND section_no='01';
SELECT section_id INTO @sec_cloud FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3006' AND section_no='01';
SELECT section_id INTO @sec_bd    FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3007' AND section_no='01';
SELECT section_id INTO @sec_arch  FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='SE3008' AND section_no='01';
SELECT section_id INTO @sec_pe    FROM teaching_section WHERE term_code='2026-2027-1' AND course_code='PE1008' AND section_no='01';

SELECT account_id INTO @admin_id  FROM user_account WHERE login_name = 'jw_admin';

-- 为 SE3001-01 补充 1 位临时代课教师 T1011（role='SUBSTITUTE', can_enter_score=0）
INSERT IGNORE INTO section_teacher (section_id, teacher_no, role, can_enter_score)
VALUES (@sec_se01, 'T1011', 'SUBSTITUTE', 0);

-- ----------------------------------------------------------------------------
-- 2. 生成仿真选课记录（软工 2401 班前 10 人选全 9 门教学班 + 退选/未选对照）
--    注意：不在此 INSERT 语句内直接查询 teaching_section，避免与 02 选课触发器占座更新冲突（MySQL 1442）；
--    teaching_section.enrolled_count 由选课触发器自动维护，无需手工 UPDATE。
-- ----------------------------------------------------------------------------
INSERT INTO enrollment (section_id, student_no, state, is_exempt)
SELECT sec.section_id, s.student_no, 'ENROLLED', 0
  FROM student s
  CROSS JOIN (
      SELECT @sec_se01  AS section_id UNION ALL
      SELECT @sec_net01 UNION ALL
      SELECT @sec_ooad  UNION ALL
      SELECT @sec_comp  UNION ALL
      SELECT @sec_dbcd  UNION ALL
      SELECT @sec_cloud UNION ALL
      SELECT @sec_bd    UNION ALL
      SELECT @sec_arch  UNION ALL
      SELECT @sec_pe
  ) sec
 WHERE s.student_no BETWEEN '2024130101' AND '2024130110';

-- 2024130115 退选 SE3006（用于验证已退选禁止录分、禁止评教）
INSERT INTO enrollment (section_id, student_no, state, is_exempt)
VALUES (@sec_cloud, '2024130115', 'DROPPED', 0);

-- 2024130120 仅选 SE3001，未选 SE3006（用于验证跨班选课记录冒充评教被拦截）
INSERT INTO enrollment (section_id, student_no, state, is_exempt)
VALUES (@sec_se01, '2024130120', 'ENROLLED', 0);

-- ----------------------------------------------------------------------------
-- 3. 成绩录入（百分制正考/补考/草稿、五级制双师合录、二级制体育）
-- ----------------------------------------------------------------------------
-- 解析常用选课 ID
SELECT enrollment_id INTO @e_01_se01 FROM enrollment WHERE student_no='2024130101' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_02_se01 FROM enrollment WHERE student_no='2024130102' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_03_se01 FROM enrollment WHERE student_no='2024130103' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_04_se01 FROM enrollment WHERE student_no='2024130104' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_05_se01 FROM enrollment WHERE student_no='2024130105' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_06_se01 FROM enrollment WHERE student_no='2024130106' AND section_id=@sec_se01;
SELECT enrollment_id INTO @e_07_se01 FROM enrollment WHERE student_no='2024130107' AND section_id=@sec_se01;

SELECT enrollment_id INTO @e_01_net  FROM enrollment WHERE student_no='2024130101' AND section_id=@sec_net01;
SELECT enrollment_id INTO @e_02_net  FROM enrollment WHERE student_no='2024130102' AND section_id=@sec_net01;
SELECT enrollment_id INTO @e_03_net  FROM enrollment WHERE student_no='2024130103' AND section_id=@sec_net01;

SELECT enrollment_id INTO @e_01_dbcd FROM enrollment WHERE student_no='2024130101' AND section_id=@sec_dbcd;
SELECT enrollment_id INTO @e_02_dbcd FROM enrollment WHERE student_no='2024130102' AND section_id=@sec_dbcd;

SELECT enrollment_id INTO @e_01_pe   FROM enrollment WHERE student_no='2024130101' AND section_id=@sec_pe;
SELECT enrollment_id INTO @e_02_pe   FROM enrollment WHERE student_no='2024130102' AND section_id=@sec_pe;

-- SE3001《软件工程理论》百分制（T1001 陈明录分）
CALL sp_upsert_grade(@e_01_se01, 'REGULAR', 1, 'PERCENT', 90.00, 88.00, 89.00, 89.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_01_se01);
CALL sp_upsert_grade(@e_02_se01, 'REGULAR', 1, 'PERCENT', 96.00, 94.00, 95.00, 95.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_02_se01);
CALL sp_upsert_grade(@e_03_se01, 'REGULAR', 1, 'PERCENT', 80.00, 76.00, 78.00, 78.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_03_se01);
CALL sp_upsert_grade(@e_04_se01, 'REGULAR', 1, 'PERCENT', 68.00, 62.00, 65.00, 65.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_04_se01);
-- 2024130105：正考 52 不及格 + 补考 68 通过（验证 1:N 与最佳成绩自动剔除不及格名单）
CALL sp_upsert_grade(@e_05_se01, 'REGULAR', 1, 'PERCENT', 58.00, 50.00, 50.00, 52.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_05_se01_reg);
CALL sp_upsert_grade(@e_05_se01, 'MAKEUP',  1, 'PERCENT', NULL,  NULL,  68.00, 68.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_05_se01_mk);
-- 2024130106：正考 48 不及格（保留在不及格视图 v_student_failed_courses 中）
CALL sp_upsert_grade(@e_06_se01, 'REGULAR', 1, 'PERCENT', 55.00, 45.00, 46.00, 48.00, NULL, 'NORMAL', 'SUBMITTED', 'T1001', @g_06_se01);
-- 2024130107：暂存草稿（DRAFT），可供继续编辑或验证未提交不可查卷/不可更正
CALL sp_upsert_grade(@e_07_se01, 'REGULAR', 1, 'PERCENT', 85.00, 80.00, 82.00, 82.00, NULL, 'NORMAL', 'DRAFT',     'T1001', @g_07_se01);

-- SE3002《计算机网络》百分制（主讲 T1002 周琳录分）
CALL sp_upsert_grade(@e_01_net, 'REGULAR', 1, 'PERCENT', 86.00, 82.00, 84.00, 84.00, NULL, 'NORMAL', 'SUBMITTED', 'T1002', @g_01_net);
CALL sp_upsert_grade(@e_02_net, 'REGULAR', 1, 'PERCENT', 92.00, 90.00, 91.00, 91.00, NULL, 'NORMAL', 'SUBMITTED', 'T1002', @g_02_net);
CALL sp_upsert_grade(@e_03_net, 'REGULAR', 1, 'PERCENT', 75.00, 70.00, 73.00, 73.00, NULL, 'NORMAL', 'SUBMITTED', 'T1002', @g_03_net);

-- SE3005《数据库系统原理课程设计》五级制（王芳 T1004 与李伟 T1005 均有录分权）
CALL sp_upsert_grade(@e_01_dbcd, 'REGULAR', 1, 'FIVE_LEVEL', NULL, NULL, NULL, NULL, 'EXCELLENT', 'NORMAL', 'SUBMITTED', 'T1004', @g_01_dbcd);
CALL sp_upsert_grade(@e_02_dbcd, 'REGULAR', 1, 'FIVE_LEVEL', NULL, NULL, NULL, NULL, 'GOOD',      'NORMAL', 'SUBMITTED', 'T1005', @g_02_dbcd);

-- PE1008《太极拳》二级制（T1010 钱刚录分）
CALL sp_upsert_grade(@e_01_pe, 'REGULAR', 1, 'TWO_LEVEL', NULL, NULL, NULL, NULL, 'QUALIFIED', 'NORMAL', 'SUBMITTED', 'T1010', @g_01_pe);
CALL sp_upsert_grade(@e_02_pe, 'REGULAR', 1, 'TWO_LEVEL', NULL, NULL, NULL, NULL, 'QUALIFIED', 'NORMAL', 'SUBMITTED', 'T1010', @g_02_pe);

-- ----------------------------------------------------------------------------
-- 4. 成绩查卷复核 + 教师更正申请 + 教务审批留痕闭环
-- ----------------------------------------------------------------------------
-- 2024130103 对 SE3001（78 分）发起查卷复核 -> T1001 核查确认漏加 5 分 -> 发起更正 -> 教务批准生效（78->83）
CALL sp_submit_grade_review(@g_03_se01, '2024130103', '期末大题第四问评分与参考答案核对疑似漏加5分，申请查卷。', @rev_03);
CALL sp_handle_grade_review(@rev_03, 'T1001', 'NEED_CORRECTION', '已复核原卷，第四大题合分漏加5分，已提交成绩更正申请。');
CALL sp_request_grade_change(@g_03_se01, 'T1001', 80.00, 76.00, 83.00, 83.00, NULL, '查卷确认期末卷面合分漏加5分（关联复核单）', @chg_03);
CALL sp_approve_grade_change(@chg_03, @admin_id, 'APPROVED', '核对原始试卷扫描件无误，同意更正为83分。');

-- 保留 1 笔待审批的更正申请（2024130104：65 -> 69）
CALL sp_request_grade_change(@g_04_se01, 'T1001', 72.00, 66.00, 69.00, 69.00, NULL, '平时考勤与实验报告加分漏录，申请更正为69分', @chg_04);

-- ----------------------------------------------------------------------------
-- 5. 评教批次与仿真评教数据（涵盖全校 10 位非代课教师，支撑后 10% 统计与查分闸门）
-- ----------------------------------------------------------------------------
CALL sp_open_eval_batch(
    @admin_id,
    '2026-2027-1',
    '2026-2027学年秋季学期期末教学评价',
    '2026-12-01 00:00:00.000',
    '2027-01-15 23:59:59.000',
    @eval_batch_1
);

-- 学生 2024130101 完成全部 11 个 (教学班, 非代课教师) 评教任务 -> v_student_grade 实时解锁
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_se01,  'T1001', 96, 94, 92, 95, '理论脉络清晰，案例贴合工程实践', '2026-12-10 10:00:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_net01, 'T1002', 94, 92, 90, 93, '协议分层讲解透彻',               '2026-12-10 10:02:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_net01, 'T1003', 90, 88, 86, 89, '抓包实验指导细致',               '2026-12-10 10:04:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_ooad,  'T1007', 88, 86, 84, 86, 'UML 建模实战有帮助',             '2026-12-10 10:06:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_comp,  'T1008', 92, 90, 88, 91, '语法分析推导严谨',               '2026-12-10 10:08:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_dbcd,  'T1004', 95, 94, 92, 95, 'ER 建模点评一针见血',            '2026-12-10 10:10:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_dbcd,  'T1005', 93, 92, 90, 92, 'SQL 调优实验答疑及时',           '2026-12-10 10:12:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_cloud, 'T1006', 72, 70, 68, 70, '实验环境配置文档有待更新',       '2026-12-10 10:14:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_bd,    'T1009', 86, 85, 84, 86, 'Hadoop/Spark 案例丰富',          '2026-12-10 10:16:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_arch,  'T1009', 88, 87, 85, 87, '架构演进剖析清晰',               '2026-12-10 10:18:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130101', @sec_pe,    'T1010', 92, 90, 91, 93, '动作分解示范规范',               '2026-12-10 10:20:00.000', @ev_id);

-- 学生 2024130102 完成 10 项，故意漏评 SE3005 双师中的 T1005(李伟) -> 查成绩仍被闸门拦截
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_se01,  'T1001', 94, 92, 90, 92, NULL, '2026-12-10 11:00:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_net01, 'T1002', 92, 90, 88, 90, NULL, '2026-12-10 11:02:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_net01, 'T1003', 88, 86, 85, 87, NULL, '2026-12-10 11:04:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_ooad,  'T1007', 86, 84, 83, 85, NULL, '2026-12-10 11:06:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_comp,  'T1008', 90, 89, 87, 89, NULL, '2026-12-10 11:08:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_dbcd,  'T1004', 94, 93, 91, 94, NULL, '2026-12-10 11:10:00.000', @ev_id);
-- 注意：此处故意未评 (@sec_dbcd, 'T1005')，供验收脚本演示“补评最后一位合讲教师后成绩瞬间解锁”
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_cloud, 'T1006', 74, 72, 70, 72, NULL, '2026-12-10 11:14:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_bd,    'T1009', 85, 84, 82, 84, NULL, '2026-12-10 11:16:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_arch,  'T1009', 87, 86, 84, 86, NULL, '2026-12-10 11:18:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130102', @sec_pe,    'T1010', 90, 88, 89, 91, NULL, '2026-12-10 11:20:00.000', @ev_id);

-- 学生 2024130103 也完成全部 11 项，丰富 10 位教师多样本均分统计
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_se01,  'T1001', 95, 93, 91, 94, NULL, '2026-12-10 14:00:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_net01, 'T1002', 91, 90, 89, 91, NULL, '2026-12-10 14:02:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_net01, 'T1003', 87, 85, 84, 86, NULL, '2026-12-10 14:04:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_ooad,  'T1007', 84, 82, 80, 82, NULL, '2026-12-10 14:06:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_comp,  'T1008', 89, 88, 86, 88, NULL, '2026-12-10 14:08:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_dbcd,  'T1004', 96, 95, 93, 96, NULL, '2026-12-10 14:10:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_dbcd,  'T1005', 92, 91, 89, 91, NULL, '2026-12-10 14:12:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_cloud, 'T1006', 73, 71, 69, 71, NULL, '2026-12-10 14:14:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_bd,    'T1009', 84, 83, 81, 83, NULL, '2026-12-10 14:16:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_arch,  'T1009', 86, 85, 83, 85, NULL, '2026-12-10 14:18:00.000', @ev_id);
CALL sp_submit_evaluation(@eval_batch_1, '2024130103', @sec_pe,    'T1010', 91, 89, 90, 92, NULL, '2026-12-10 14:20:00.000', @ev_id);
