-- ============================================================================
-- 模块 3｜选课模块演示与测试基础数据（覆盖全部业务与边界场景）
-- 依赖顺序：01-upstream-stubs.sql -> 02-selection-schema.sql -> 03-selection-routines.sql -> 本文件
-- ============================================================================
SET NAMES utf8mb4;
SET time_zone = '+00:00';

START TRANSACTION;

-- 1. 学院、专业、行政班
INSERT INTO department (department_code, department_name) VALUES
    ('CS', '计算机学院'),
    ('GE', '通识教育中心');

INSERT INTO major (major_code, department_code, major_name, study_years) VALUES
    ('SE', 'CS', '软件工程', 4);

INSERT INTO admin_class (class_no, major_code, entry_year, class_name) VALUES
    ('2024211101', 'SE', 2024, '软工2401班'),
    ('2024211102', 'SE', 2024, '软工2402班'),
    ('2023211101', 'SE', 2023, '软工2301班');

-- 2. 学期、校区、真实作息节次与按校区午休边界
INSERT INTO term (term_code, starts_on, week_count, is_current) VALUES
    ('2026-2027-1', '2026-09-07', 18, 1);

INSERT INTO campus (campus_code, campus_name) VALUES
    ('MAIN', '校本部'),
    ('HAINAN', '海南校区');

INSERT INTO period_time (campus_code, period_no, starts_at, ends_at) VALUES
    ('MAIN', 1, '08:00:00', '08:45:00'),
    ('MAIN', 2, '08:50:00', '09:35:00'),
    ('MAIN', 3, '09:50:00', '10:35:00'),
    ('MAIN', 4, '10:40:00', '11:25:00'),
    ('MAIN', 5, '11:30:00', '12:15:00'),
    ('MAIN', 6, '13:00:00', '13:45:00'),
    ('MAIN', 7, '13:50:00', '14:35:00'),
    ('MAIN', 8, '14:45:00', '15:30:00'),
    ('HAINAN', 1, '08:00:00', '08:45:00'),
    ('HAINAN', 2, '08:50:00', '09:35:00'),
    ('HAINAN', 3, '09:50:00', '10:35:00'),
    ('HAINAN', 4, '10:40:00', '11:25:00'),
    ('HAINAN', 5, '14:00:00', '14:45:00'),
    ('HAINAN', 6, '14:50:00', '15:35:00');

INSERT INTO timetable_break (campus_code, morning_end, afternoon_start) VALUES
    ('MAIN', '12:15:00', '13:00:00'),
    ('HAINAN', '11:25:00', '14:00:00');

-- 3. 教师与教室（注意 M-TINY 仅 2 个座位，用于演示“教室容量反推选课上限”）
INSERT INTO teacher (teacher_no, teacher_name, department_code, is_active) VALUES
    ('T001', '张老师', 'CS', 1),
    ('T002', '李老师', 'CS', 1),
    ('T003', '王老师', 'GE', 1);

INSERT INTO classroom (room_code, campus_code, building, room_name, seat_count, exam_capacity, is_active) VALUES
    ('M-101',  'MAIN',   '教三楼', '3-101', 60, 30, 1),
    ('M-102',  'MAIN',   '教三楼', '3-102', 40, 20, 1),
    ('M-TINY', 'MAIN',   '教三楼', '3-研讨室', 2, 2, 1),
    ('H-201',  'HAINAN', '黎安楼', 'H-201', 40, 20, 1);

-- 4. 学生与账号（含 2401/2402 正常在读、2301 高年级重修生、1 名休学学生）
INSERT INTO student (student_no, class_no, student_name, academic_state) VALUES
    ('2024211001', '2024211101', '张三', 'ACTIVE'),
    ('2024211002', '2024211101', '李四', 'ACTIVE'),
    ('2024211003', '2024211102', '王五', 'ACTIVE'),
    ('2023211001', '2023211101', '赵六', 'ACTIVE'),
    ('2024211004', '2024211101', '孙七', 'SUSPENDED');

INSERT INTO user_account (account_id, login_name, student_no, teacher_no, account_state) VALUES
    (1, 'admin',      NULL,         NULL,   'ACTIVE'),
    (2, '2024211001', '2024211001', NULL,   'ACTIVE'),
    (3, '2024211002', '2024211002', NULL,   'ACTIVE'),
    (4, '2024211003', '2024211003', NULL,   'ACTIVE'),
    (5, '2023211001', '2023211001', NULL,   'ACTIVE'),
    (6, '2024211004', '2024211004', NULL,   'ACTIVE'),
    (7, 'T001',       NULL,         'T001', 'ACTIVE');

-- 5. 课程与培养方案
INSERT INTO course (course_code, course_name, department_code, credits, assessment, course_nature, is_active) VALUES
    ('CS101', '数据库系统原理', 'CS', 4.00, 'EXAM',       '专业必修', 1),
    ('CS201', '分布式系统',     'CS', 3.00, 'EXAM',       '专业选修', 1),
    ('CS202', '编译原理',       'CS', 3.00, 'EXAM',       '专业选修', 1),
    ('CS203', '人工智能导论',   'CS', 3.00, 'EXAM',       '专业选修', 1),
    ('GE101', '音乐鉴赏',       'GE', 2.00, 'ASSESSMENT', '公共选修', 1),
    ('GE102', '书法艺术',       'GE', 2.00, 'ASSESSMENT', '公共选修', 1);

INSERT INTO program (program_id, major_code, entry_year, required_credits) VALUES
    (1, 'SE', 2024, 150.00),
    (2, 'SE', 2023, 150.00);

INSERT INTO program_course (program_id, course_code, curriculum_group, course_attribute, suggested_term) VALUES
    (1, 'CS101', '专业核心', 'REQUIRED',      5),
    (1, 'CS201', '专业方向', 'ELECTIVE',      5),
    (1, 'CS202', '专业方向', 'ELECTIVE',      5),
    (1, 'CS203', '专业方向', 'ELECTIVE',      5),
    (1, 'GE101', '通识人文', 'FREE_ELECTIVE', 5),
    (1, 'GE102', '通识人文', 'FREE_ELECTIVE', 5),
    (2, 'CS101', '专业核心', 'REQUIRED',      5);

-- 6. 教学班（section）：选课与排课共同挂接的核心实体
INSERT INTO section (
    section_id, offering_no, course_code, term_code, section_no, campus_code,
    offered_credits, offered_hours, offered_nature, offered_assessment,
    offering_kind, min_enrollment, capacity, enrolled_count, state
) VALUES
    -- 1: 必修课 01 班（面向 2401 班，测必修自动置入、禁退、高年级重修跨班）
    (1, '2026-CS101-01', 'CS101', '2026-2027-1', '01', 'MAIN',   4.00, 64, '专业必修', 'EXAM',       'PLANNED',         NULL, 50, 0, 'OPEN'),
    -- 2: 必修课 02 班（面向 2402 班，测多教学班划分）
    (2, '2026-CS101-02', 'CS101', '2026-2027-1', '02', 'MAIN',   4.00, 64, '专业必修', 'EXAM',       'PLANNED',         NULL, 50, 0, 'OPEN'),
    -- 3: 限班选修（计划容量 50，但排入仅 2 座的 M-TINY 教室 → 有效上限自动反推为 2！）
    (3, '2026-CS201-01', 'CS201', '2026-2027-1', '01', 'MAIN',   3.00, 48, '专业选修', 'EXAM',       'PLANNED',         NULL, 50, 0, 'OPEN'),
    -- 4: 限 2401 班选修（与 section 3 同在周二 1-2 节，测行政班限选、时间冲突与免听后放行）
    (4, '2026-CS202-01', 'CS202', '2026-2027-1', '01', 'MAIN',   3.00, 48, '专业选修', 'EXAM',       'PLANNED',         NULL, 30, 0, 'OPEN'),
    -- 5: 专业选修（周三第 5 节 11:30-12:15，测午休上午侧）
    (5, '2026-CS203-01', 'CS203', '2026-2027-1', '01', 'MAIN',   3.00, 48, '专业选修', 'EXAM',       'PLANNED',         NULL, 30, 0, 'OPEN'),
    -- 6: 公共选修课（最低开课 2 人，周三第 6 节 13:00-13:45，测午休互斥 + 人数不足停开）
    (6, '2026-GE101-01', 'GE101', '2026-2027-1', '01', 'MAIN',   2.00, 32, '公共选修', 'ASSESSMENT', 'PUBLIC_ELECTIVE', 2,    30, 0, 'OPEN'),
    -- 7: 公共选修课（最低开课 2 人，周四 3-4 节，测满门槛保留 + 退选重选复用记录 + 学分上限）
    (7, '2026-GE102-01', 'GE102', '2026-2027-1', '01', 'MAIN',   2.00, 32, '公共选修', 'ASSESSMENT', 'PUBLIC_ELECTIVE', 2,    30, 0, 'OPEN'),
    -- 8: 编译原理 02 班（海南校区，不限行政班，测同课重选拦截）
    (8, '2026-CS202-02', 'CS202', '2026-2027-1', '02', 'HAINAN', 3.00, 48, '专业选修', 'EXAM',       'PLANNED',         NULL, 30, 0, 'OPEN');

INSERT INTO section_teacher (section_id, teacher_no, duty) VALUES
    (1, 'T001', 'LEAD'),
    (2, 'T002', 'LEAD'),
    (3, 'T001', 'LEAD'),
    (4, 'T002', 'LEAD'),
    (5, 'T002', 'LEAD'),
    (6, 'T003', 'LEAD'),
    (7, 'T003', 'LEAD'),
    (8, 'T002', 'LEAD');

-- 教学班面向的行政班（section 5/6/7/8 无记录表示面向全校）
INSERT INTO section_class (section_id, class_no) VALUES
    (1, '2024211101'),
    (2, '2024211102'),
    (3, '2024211101'),
    (3, '2024211102'),
    (4, '2024211101');

-- 7. 排课安排与周次（用于教室容量反推与课表时间/午休冲突检测）
INSERT INTO schedule (schedule_id, section_id, room_code, day_of_week, first_period, last_period, active) VALUES
    (1, 1, 'M-101',  1, 1, 2, 1),
    (2, 2, 'M-102',  1, 3, 4, 1),
    (3, 3, 'M-TINY', 2, 1, 2, 1),
    (4, 4, 'M-102',  2, 1, 2, 1),
    (5, 5, 'M-101',  3, 5, 5, 1),
    (6, 6, 'M-102',  3, 6, 6, 1),
    (7, 7, 'M-101',  4, 3, 4, 1),
    (8, 8, 'H-201',  2, 1, 2, 1);

INSERT INTO schedule_week (schedule_id, week_no) VALUES
    (1, 1), (1, 2), (1, 3),
    (2, 1), (2, 2), (2, 3),
    (3, 1), (3, 2), (3, 3),
    (4, 1), (4, 2), (4, 3),
    (5, 1), (5, 2), (5, 3),
    (6, 1), (6, 2), (6, 3),
    (7, 1), (7, 2), (7, 3),
    (8, 1), (8, 2), (8, 3);

COMMIT;
