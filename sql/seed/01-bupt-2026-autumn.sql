-- ============================================================================
-- 课程管理模块（除选课外）｜真实北邮软工大三上仿真数据集（2026 秋季学期）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 数据场景覆盖：
--   1. 2024 级软工 5 个行政班（每班 30 名在读学生，共 150 人）：
--      - 软工 1~3 班（90人）合班上 01 课堂；软工 4~5 班（60人）合班上 02 课堂
--   2. 方案 A（一码一规格）+ 培养方案 M:N：
--      - 同名不同学分：SE3002《计算机网络》(3.0学分 36+12) vs CS2001B《计算机网络》(2.0学分 32+0)
--      - 跨年级复用：2024 级与 2025 级软工培养方案共享 SE3001《软件工程理论》
--   3. 真实课表排课覆盖：
--      - 《软件工程理论》：大班必修分 01/02 课堂（按行政班划班）
--      - 《计算机网络》：主讲+实验双师团队，理论在 N208(120座) + 实验在 LAB308(96座)
--      - 《数据库系统原理课程设计》：分段合讲（10-11周理论王芳 + 12-15周实验李伟）+ 双师共同录分
--      - 《云计算技术》：周三1-2节平时在 N208，第9-10周抠出改去 LAB314(65座) → 木桶容量自动收紧为65
--      - 《大数据原理与技术》&《软件体系结构》：同一位郑凯老师带多门课
--      - 《太极拳》：不绑行政班（体育场 GYM01），体现弹性行政班映射
-- ============================================================================

SET NAMES utf8mb4;

-- ----------------------------------------------------------------------------
-- 1. 上游基础数据（学院、专业、行政班、学生、教师、教室、管理员账户）
-- ----------------------------------------------------------------------------
INSERT INTO department (department_code, department_name) VALUES
    ('CS',   '计算机学院（国家示范性软件学院）'),
    ('EE',   '信息与通信工程学院'),
    ('MATH', '理学院'),
    ('PE',   '体育部');

INSERT INTO major (major_code, department_code, major_name, study_years) VALUES
    ('SE', 'CS', '软件工程', 4),
    ('EE', 'EE', '信息工程', 4);

INSERT INTO admin_class (class_no, major_code, entry_year, class_name) VALUES
    ('2024211301', 'SE', 2024, '软工2401班'),
    ('2024211302', 'SE', 2024, '软工2402班'),
    ('2024211303', 'SE', 2024, '软工2403班'),
    ('2024211304', 'SE', 2024, '软工2404班'),
    ('2024211305', 'SE', 2024, '软工2405班'),
    ('2024211401', 'EE', 2024, '信工2401班');

-- 批量生成 2024 级软工 5 个班 × 30 名在读学生（共 150 人，供真实必修人数底线校验）
INSERT INTO student (student_no, class_no, student_name, academic_state)
WITH RECURSIVE seq(n) AS (
    SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 30
)
SELECT CONCAT('2024', RIGHT(ac.class_no, 4), LPAD(seq.n, 2, '0')),
       ac.class_no,
       CONCAT(ac.class_name, '-', LPAD(seq.n, 2, '0')),
       'ACTIVE'
  FROM admin_class ac
  CROSS JOIN seq
 WHERE ac.major_code = 'SE';

-- 给信工班也补 2 名示例学生
INSERT INTO student (student_no, class_no, student_name, academic_state) VALUES
    ('2024140101', '2024211401', '信工2401班-01', 'ACTIVE'),
    ('2024140102', '2024211401', '信工2401班-02', 'ACTIVE');

INSERT INTO teacher (teacher_no, teacher_name, department_code, job_title, is_active) VALUES
    ('T1001', '陈明', 'CS',   '教授',   1),
    ('T1002', '周琳', 'CS',   '教授',   1),
    ('T1003', '赵强', 'CS',   '实验师', 1),
    ('T1004', '王芳', 'CS',   '副教授', 1),
    ('T1005', '李伟', 'CS',   '副教授', 1),
    ('T1006', '孙涛', 'CS',   '副教授', 1),
    ('T1007', '刘洋', 'CS',   '副教授', 1),
    ('T1008', '吴敏', 'CS',   '教授',   1),
    ('T1009', '郑凯', 'CS',   '教授',   1),
    ('T1010', '钱刚', 'PE',   '讲师',   1),
    ('T1011', '冯华', 'CS',   '讲师',   1),
    ('T1012', '何军', 'MATH', '副教授', 1),
    ('T1099', '离职教师', 'CS', '讲师', 0);

INSERT INTO campus (campus_code, campus_name) VALUES
    ('MAIN',  '海淀校本部'),
    ('SHAHE', '沙河校区');

-- 校本部与沙河沿用 v1 午休边界：第 5 节 12:15 下课，第 6 节 13:00 上课，禁止 5-6 节连排
INSERT INTO timetable_break (campus_code, morning_end, afternoon_start) VALUES
    ('MAIN',  '12:15:00', '13:00:00'),
    ('SHAHE', '12:15:00', '13:00:00');

INSERT INTO classroom (room_code, campus_code, building, room_name, seat_count, exam_capacity, room_type, is_active) VALUES
    ('N206',   'MAIN',  '教学实验综合楼', 'N206', 120, 60, 'MULTIMEDIA', 1),
    ('N207',   'MAIN',  '教学实验综合楼', 'N207', 100, 50, 'MULTIMEDIA', 1),
    ('N208',   'MAIN',  '教学实验综合楼', 'N208', 120, 60, 'MULTIMEDIA', 1),
    ('N209',   'MAIN',  '教学实验综合楼', 'N209', 100, 50, 'MULTIMEDIA', 1),
    ('N307',   'MAIN',  '教学实验综合楼', 'N307', 100, 50, 'MULTIMEDIA', 1),
    ('N308',   'MAIN',  '教学实验综合楼', 'N308', 110, 55, 'MULTIMEDIA', 1),
    ('N310',   'MAIN',  '教学实验综合楼', 'N310',  70, 35, 'MULTIMEDIA', 1),
    ('S201',   'MAIN',  '智慧教学楼',     'S201',  90, 45, 'SMART',      1),
    ('LAB308', 'MAIN',  '工程实验楼',     '308',   96, 48, 'LAB',        1),
    ('LAB314', 'MAIN',  '工程实验楼',     '314',   65, 32, 'LAB',        1),
    ('LAB321', 'MAIN',  '工程实验楼',     '321',   50, 25, 'LAB',        1),
    ('GEN101', 'MAIN',  '教三楼',         '101',   45, 22, 'GENERAL',    1),
    ('GYM01',  'MAIN',  '体育场',         '东区',  50, 50, 'SPORTS',     1),
    ('OLD999', 'MAIN',  '旧教学楼',       '999',   80, 40, 'GENERAL',    0);

INSERT INTO user_account (login_name, role_code, teacher_no) VALUES
    ('jw_admin', 'ADMIN',   NULL),
    ('t_chen',   'TEACHER', 'T1001'),
    ('t_zhou',   'TEACHER', 'T1002');

-- ----------------------------------------------------------------------------
-- 2. 第 1 层：学年学期与 1..14 节作息时间
-- ----------------------------------------------------------------------------
INSERT INTO term (term_code, term_name, start_date, week_count, is_current) VALUES
    ('2026-2027-1', '2026-2027学年秋季学期', '2026-08-31', 18, 1),
    ('2026-2027-2', '2026-2027学年春季学期', '2027-02-22', 18, 0);

INSERT INTO period_time (period_no, start_time, end_time, day_part) VALUES
    ( 1, '08:00:00', '08:45:00', 'MORNING'),
    ( 2, '08:50:00', '09:35:00', 'MORNING'),
    ( 3, '09:50:00', '10:35:00', 'MORNING'),
    ( 4, '10:40:00', '11:25:00', 'MORNING'),
    ( 5, '11:30:00', '12:15:00', 'MORNING'),
    ( 6, '13:00:00', '13:45:00', 'AFTERNOON'),
    ( 7, '13:50:00', '14:35:00', 'AFTERNOON'),
    ( 8, '14:45:00', '15:30:00', 'AFTERNOON'),
    ( 9, '15:40:00', '16:25:00', 'AFTERNOON'),
    (10, '16:35:00', '17:20:00', 'AFTERNOON'),
    (11, '17:25:00', '18:10:00', 'AFTERNOON'),
    (12, '18:30:00', '19:15:00', 'EVENING'),
    (13, '19:20:00', '20:05:00', 'EVENING'),
    (14, '20:10:00', '20:55:00', 'EVENING');

-- ----------------------------------------------------------------------------
-- 3. 第 2 层：课程库（方案 A 一码一规格）与培养方案（M:N）
-- ----------------------------------------------------------------------------
INSERT INTO course (
    course_code, course_name, department_code, credits,
    lecture_hours, lab_hours, assessment_type, course_category
) VALUES
    ('SE3001',  '软件工程理论',           'CS',   3.00, 48,  0, 'EXAM',       '专业核心'),
    ('SE3002',  '计算机网络',             'CS',   3.00, 36, 12, 'EXAM',       '专业核心'),
    ('SE3003',  '面向对象的分析与设计',   'CS',   2.00, 32,  0, 'EXAM',       '专业核心'),
    ('SE3004',  '编译原理与技术',         'CS',   3.00, 48,  0, 'EXAM',       '专业核心'),
    ('SE3005',  '数据库系统原理课程设计', 'CS',   1.00,  6, 12, 'ASSESSMENT', '实践环节'),
    ('SE3006',  '云计算技术',             'CS',   2.00, 28,  4, 'ASSESSMENT', '专业选修'),
    ('SE3007',  '大数据原理与技术',       'CS',   2.00, 32,  0, 'ASSESSMENT', '专业选修'),
    ('SE3008',  '软件体系结构',           'CS',   2.00, 32,  0, 'ASSESSMENT', '专业选修'),
    ('SE3009',  '数值计算与分析',         'MATH', 2.00, 32,  0, 'ASSESSMENT', '学科限选'),
    ('PE1008',  '太极拳',                 'PE',   1.00,  0, 32, 'ASSESSMENT', '体育专项'),
    -- 同名不同学分对照（方案 A 一码一规格：信工专业2学分版《计算机网络》）
    ('CS2001B', '计算机网络',             'CS',   2.00, 32,  0, 'EXAM',       '学科基础');

INSERT INTO program (major_code, entry_year, program_name, required_total_credits, status) VALUES
    ('SE', 2024, '2024级软件工程本科培养方案', 160.0, 'ACTIVE'),
    ('SE', 2025, '2025级软件工程本科培养方案', 160.0, 'ACTIVE'),
    ('EE', 2024, '2024级信息工程本科培养方案', 162.0, 'ACTIVE');

-- 2024 级软工第 5 学期（大三上）培养方案课程
INSERT INTO program_course (program_id, course_code, course_attr, suggested_term, course_group) VALUES
    (1, 'SE3001', 'REQUIRED', 5, '专业核心'),
    (1, 'SE3002', 'REQUIRED', 5, '专业核心'),
    (1, 'SE3003', 'REQUIRED', 5, '专业核心'),
    (1, 'SE3004', 'REQUIRED', 5, '专业核心'),
    (1, 'SE3005', 'REQUIRED', 5, '集中实践'),
    (1, 'SE3006', 'ELECTIVE', 5, '专业方向选修'),
    (1, 'SE3007', 'ELECTIVE', 5, '专业方向选修'),
    (1, 'SE3008', 'ELECTIVE', 5, '专业方向选修'),
    (1, 'SE3009', 'ELECTIVE', 5, '数理限选二选一'),
    -- 2025 级软工培养方案共享 SE3001（验证 M:N 复用，不重复建课程）
    (2, 'SE3001', 'REQUIRED', 5, '专业核心'),
    -- 2024 级信工培养方案引用 2 学分版 CS2001B《计算机网络》（验证方案 A 一码一规格）
    (3, 'CS2001B', 'REQUIRED', 5, '学科基础');

-- ----------------------------------------------------------------------------
-- 4. 第 3 层 & 第 4 层：按真实软工大三上场景开班、配授课团队、绑行政班、排课并发布
-- ----------------------------------------------------------------------------

-- [1] 《软件工程理论》01课堂（软工1-3班 90人必修）& 02课堂（软工4-5班 60人必修）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3001', '01', 'PLANNED', 110);
SET @sec_se01 = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_se01, 'T1001', 'LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_se01, '2024211301', 'MANDATORY'),
    (@sec_se01, '2024211302', 'MANDATORY'),
    (@sec_se01, '2024211303', 'MANDATORY');
-- 周一 6-8 节 N308(110座)，第 3-18 周（16*3=48 理论学时）
CALL sp_assign_schedule(@sec_se01, 'T1001', 'N308', 'THEORY', 'MULTIMEDIA', 1, 6, 8, fn_make_week_mask(3, 18, 'ALL'), @sch_se01);
CALL sp_publish_section(@sec_se01);

INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3001', '02', 'PLANNED', 70);
SET @sec_se02 = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_se02, 'T1001', 'LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_se02, '2024211304', 'MANDATORY'),
    (@sec_se02, '2024211305', 'MANDATORY');
-- 周三 6-8 节 N310(70座，刚好覆盖 60 人必修)，第 3-18 周
CALL sp_assign_schedule(@sec_se02, 'T1001', 'N310', 'THEORY', 'MULTIMEDIA', 3, 6, 8, fn_make_week_mask(3, 18, 'ALL'), @sch_se02);
CALL sp_publish_section(@sec_se02);

-- [2] 《计算机网络》01课堂（软工1-3班 90人必修；主讲周琳 + 实验辅讲赵强；理论 N208 + 实验 LAB308）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3002', '01', 'PLANNED', 110);
SET @sec_net01 = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES
    (@sec_net01, 'T1002', 'LEAD', 1),
    (@sec_net01, 'T1003', 'LAB_INSTRUCTOR', 0);
INSERT INTO section_class VALUES
    (@sec_net01, '2024211301', 'MANDATORY'),
    (@sec_net01, '2024211302', 'MANDATORY'),
    (@sec_net01, '2024211303', 'MANDATORY');
-- 周二 9-11 节：第 3-14 周 N208(120座)=36 理论学时；第 15-18 周 LAB308(96座)=12 实验学时 → 木桶生效容量=96
CALL sp_assign_schedule(@sec_net01, 'T1002', 'N208',   'THEORY', 'MULTIMEDIA', 2, 9, 11, fn_make_week_mask(3, 14, 'ALL'),  @sch_net_th);
CALL sp_assign_schedule(@sec_net01, 'T1003', 'LAB308', 'LAB',    'LAB',        2, 9, 11, fn_make_week_mask(15, 18, 'ALL'), @sch_net_lab);
CALL sp_publish_section(@sec_net01);

-- [3] 《面向对象的分析与设计》01课堂（软工1-3班 90人必修）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3003', '01', 'PLANNED', 100);
SET @sec_ooad = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_ooad, 'T1007', 'LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_ooad, '2024211301', 'MANDATORY'),
    (@sec_ooad, '2024211302', 'MANDATORY'),
    (@sec_ooad, '2024211303', 'MANDATORY');
-- 周二 3-4 节 N307(100座)，第 3-18 周（16*2=32学时）
CALL sp_assign_schedule(@sec_ooad, 'T1007', 'N307', 'THEORY', 'MULTIMEDIA', 2, 3, 4, fn_make_week_mask(3, 18, 'ALL'), @sch_ooad);
CALL sp_publish_section(@sec_ooad);

-- [4] 《编译原理与技术》01课堂（软工1-3班 90人必修）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3004', '01', 'PLANNED', 120);
SET @sec_comp = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_comp, 'T1008', 'LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_comp, '2024211301', 'MANDATORY'),
    (@sec_comp, '2024211302', 'MANDATORY'),
    (@sec_comp, '2024211303', 'MANDATORY');
-- 周四 6-8 节 N206(120座)，第 3-18 周（16*3=48学时）
CALL sp_assign_schedule(@sec_comp, 'T1008', 'N206', 'THEORY', 'MULTIMEDIA', 4, 6, 8, fn_make_week_mask(3, 18, 'ALL'), @sch_comp);
CALL sp_publish_section(@sec_comp);

-- [5] 《数据库系统原理课程设计》01课堂（分段合讲 + 双师共同录分 can_enter_score=1）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3005', '01', 'PLANNED', 96);
SET @sec_dbcd = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES
    (@sec_dbcd, 'T1004', 'LEAD',    1),
    (@sec_dbcd, 'T1005', 'CO_LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_dbcd, '2024211301', 'MANDATORY'),
    (@sec_dbcd, '2024211302', 'MANDATORY'),
    (@sec_dbcd, '2024211303', 'MANDATORY');
-- 周二 6-8 节 LAB308(96座)：第 10-11 周理论指导(王芳，6学时) + 第 12-15 周实验答疑(李伟，12学时)
CALL sp_assign_schedule(@sec_dbcd, 'T1004', 'LAB308', 'THEORY', 'LAB', 2, 6, 8, fn_make_week_mask(10, 11, 'ALL'), @sch_dbcd1);
CALL sp_assign_schedule(@sec_dbcd, 'T1005', 'LAB308', 'LAB',    'LAB', 2, 6, 8, fn_make_week_mask(12, 15, 'ALL'), @sch_dbcd2);
CALL sp_publish_section(@sec_dbcd);

-- [6] 《云计算技术》01课堂（限软工班选修；中间抠出第 9-10 周去 LAB314 机房 → 木桶容量自动收紧为 65）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3006', '01', 'PLANNED', 100);
SET @sec_cloud = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_cloud, 'T1006', 'LEAD', 1);
INSERT INTO section_class VALUES
    (@sec_cloud, '2024211301', 'ELECTIVE_SCOPE'),
    (@sec_cloud, '2024211302', 'ELECTIVE_SCOPE'),
    (@sec_cloud, '2024211303', 'ELECTIVE_SCOPE');
-- 周三 1-2 节：3-8,11-18周(14*2=28理论)在 N208(120座) + 9-10周(2*2=4实验)在 LAB314(65座)
SET @cloud_th_mask = fn_make_week_mask(3, 18, 'ALL') & (~fn_make_week_mask(9, 10, 'ALL'));
CALL sp_assign_schedule(@sec_cloud, 'T1006', 'N208',   'THEORY', 'MULTIMEDIA', 3, 1, 2, @cloud_th_mask,                 @sch_cloud1);
CALL sp_assign_schedule(@sec_cloud, 'T1006', 'LAB314', 'LAB',    'LAB',        3, 1, 2, fn_make_week_mask(9, 10, 'ALL'), @sch_cloud2);
CALL sp_publish_section(@sec_cloud);

-- [7] 《大数据原理与技术》&《软件体系结构》（同一位郑凯老师带多门课）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3007', '01', 'PLANNED', 100);
SET @sec_bd = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_bd, 'T1009', 'LEAD', 1);
CALL sp_assign_schedule(@sec_bd, 'T1009', 'N207', 'THEORY', 'MULTIMEDIA', 1, 3, 4, fn_make_week_mask(3, 18, 'ALL'), @sch_bd);
CALL sp_publish_section(@sec_bd);

INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity)
VALUES ('2026-2027-1', 'SE3008', '01', 'PLANNED', 100);
SET @sec_arch = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_arch, 'T1009', 'LEAD', 1);
CALL sp_assign_schedule(@sec_arch, 'T1009', 'N209', 'THEORY', 'MULTIMEDIA', 2, 1, 2, fn_make_week_mask(3, 18, 'ALL'), @sch_arch);
CALL sp_publish_section(@sec_arch);

-- [8] 《太极拳》01课堂（公共选修/体育专项，不绑任何行政班，最低开课 15 人，场地 GYM01 50座）
INSERT INTO teaching_section (term_code, course_code, section_no, offering_kind, planned_capacity, min_enrollment)
VALUES ('2026-2027-1', 'PE1008', '01', 'PUBLIC_ELECTIVE', NULL, 15);
SET @sec_pe = LAST_INSERT_ID();
INSERT INTO section_teacher VALUES (@sec_pe, 'T1010', 'LEAD', 1);
CALL sp_assign_schedule(@sec_pe, 'T1010', 'GYM01', 'LAB', 'SPORTS', 3, 3, 4, fn_make_week_mask(3, 18, 'ALL'), @sch_pe);
CALL sp_publish_section(@sec_pe);
