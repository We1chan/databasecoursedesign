-- ============================================================================
-- 选课模块验收夹具（在 sql/seed/01-bupt-2026-autumn.sql 之后加载）
--   1. 给全部学生开学生账号（选课、免听、重修都要本人账号操作）
--   2. 新开两个《数值计算与分析》教学班：01 小班 2 人演示“名额已满”；
--      02 排在周一 6-7 节，与软工 1-3 班必修《软件工程理论》01（周一 6-8 节）撞车
--   3. 《软件体系结构》按小班研讨把计划人数定为 5，演示并发抢最后几个名额
-- ============================================================================

SET NAMES utf8mb4;

INSERT INTO user_account (login_name, role_code, student_no)
SELECT CONCAT('s', student_no), 'STUDENT', student_no
  FROM student;

INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3009', '01', 'PLANNED', 2);
SET @sec_num1 = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_num1, 'T1012', 'LEAD', 1);
CALL sp_assign_schedule(@sec_num1, 'T1012', 'GEN101', 'THEORY', 'GENERAL', 4, 1, 2, fn_make_week_mask(3, 18, 'ALL'), @sch_num1);
CALL sp_publish_section(@sec_num1);

INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3009', '02', 'PLANNED', 40);
SET @sec_num2 = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_num2, 'T1012', 'LEAD', 1);
CALL sp_assign_schedule(@sec_num2, 'T1012', 'GEN101', 'THEORY', 'GENERAL', 1, 6, 7, fn_make_week_mask(3, 18, 'ALL'), @sch_num2);
CALL sp_publish_section(@sec_num2);

UPDATE teaching_section
   SET planned_capacity = 5
 WHERE term_code = '2026-2027-1' AND course_code = 'SE3008' AND section_no = '01';
