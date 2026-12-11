-- ============================================================================
-- 教务系统 v2 正式主干｜00 公共基础表（全组共享上游底座）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   本文件定义全组共同依赖的基础实体表（院系、专业、行政班、学生、教师、校区、
--   校区午休边界、教室、系统账户）。后续由学籍、教师、教室、权限模块在同一文件内增量扩充字段或约束，
--   请保持现有表名、主键及已约定公共列向后兼容。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 学院（来自基础组织/学籍模块）
CREATE TABLE department (
    department_code VARCHAR(10)  PRIMARY KEY,
    department_name VARCHAR(100) NOT NULL
) ENGINE=InnoDB COMMENT='公共基础表：学院';

-- 2. 专业（来自学籍模块）
CREATE TABLE major (
    major_code      VARCHAR(16)      PRIMARY KEY,
    department_code VARCHAR(10)      NOT NULL,
    major_name      VARCHAR(100)     NOT NULL,
    study_years     TINYINT UNSIGNED NOT NULL,
    CONSTRAINT fk_major_dept FOREIGN KEY (department_code) REFERENCES department (department_code),
    CONSTRAINT ck_major_years CHECK (study_years BETWEEN 1 AND 8)
) ENGINE=InnoDB COMMENT='公共基础表：专业';

-- 3. 行政班（来自学籍模块）
CREATE TABLE admin_class (
    class_no    CHAR(10)          PRIMARY KEY,
    major_code  VARCHAR(16)       NOT NULL,
    entry_year  SMALLINT UNSIGNED NOT NULL,
    class_name  VARCHAR(100)      NOT NULL,
    KEY ix_admin_class_major_year (major_code, entry_year),
    CONSTRAINT fk_admin_class_major FOREIGN KEY (major_code) REFERENCES major (major_code),
    CONSTRAINT ck_admin_class_year CHECK (entry_year BETWEEN 1950 AND 2100)
) ENGINE=InnoDB COMMENT='公共基础表：行政班';

-- 4. 学生（来自学籍模块；供统计必修行政班在读人数与下游选课引用）
CREATE TABLE student (
    student_no     CHAR(10)     PRIMARY KEY,
    class_no       CHAR(10)     NOT NULL,
    student_name   VARCHAR(50)  NOT NULL,
    academic_state ENUM('ACTIVE','SUSPENDED','WITHDRAWN','GRADUATED','COMPLETED')
                   NOT NULL DEFAULT 'ACTIVE',
    KEY ix_student_class_state (class_no, academic_state),
    CONSTRAINT fk_student_class FOREIGN KEY (class_no) REFERENCES admin_class (class_no)
) ENGINE=InnoDB COMMENT='公共基础表：学生';

-- 5. 教师（来自教师信息管理模块）
CREATE TABLE teacher (
    teacher_no      VARCHAR(20) PRIMARY KEY,
    teacher_name    VARCHAR(50) NOT NULL,
    department_code VARCHAR(10) NOT NULL,
    job_title       VARCHAR(40) NULL,
    is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
    KEY ix_teacher_dept (department_code, is_active),
    CONSTRAINT fk_teacher_dept FOREIGN KEY (department_code) REFERENCES department (department_code),
    CONSTRAINT ck_teacher_active CHECK (is_active IN (0, 1))
) ENGINE=InnoDB COMMENT='公共基础表：教师';

-- 6. 校区（来自教室管理模块；表名与列名沿用 v1 及选课模块 campus 契约）
CREATE TABLE campus (
    campus_code VARCHAR(10) PRIMARY KEY,
    campus_name VARCHAR(60) NOT NULL
) ENGINE=InnoDB COMMENT='公共基础表：校区';

-- 7. 校区午休边界（沿用 v1 sql/09-campus-lunch-break.sql 的 timetable_break 契约）
--    同一段连排的时间跨度不得与 (morning_end, afternoon_start) 午休窗口重叠，
--    例如校本部/沙河 12:15-13:00 禁止第 5-6 节连排。
CREATE TABLE timetable_break (
    campus_code     VARCHAR(10) PRIMARY KEY,
    morning_end     TIME        NOT NULL DEFAULT '12:15:00',
    afternoon_start TIME        NOT NULL DEFAULT '13:00:00',
    CONSTRAINT fk_break_campus FOREIGN KEY (campus_code) REFERENCES campus (campus_code)
        ON UPDATE CASCADE ON DELETE CASCADE,
    CONSTRAINT ck_break_order  CHECK (morning_end < afternoon_start)
) ENGINE=InnoDB COMMENT='公共基础表：校区午休边界';

-- 8. 教室/教学场地（来自教室管理模块）
CREATE TABLE classroom (
    room_code     VARCHAR(24)       PRIMARY KEY,
    campus_code   VARCHAR(10)       NOT NULL,
    building      VARCHAR(60)       NOT NULL,
    room_name     VARCHAR(40)       NOT NULL,
    seat_count    SMALLINT UNSIGNED NOT NULL,
    exam_capacity SMALLINT UNSIGNED NOT NULL,
    room_type     ENUM('GENERAL','MULTIMEDIA','LAB','SMART','SPORTS')
                  NOT NULL DEFAULT 'MULTIMEDIA',
    is_active     BOOLEAN           NOT NULL DEFAULT TRUE,
    KEY ix_classroom_type_seats (is_active, room_type, seat_count),
    CONSTRAINT fk_classroom_campus FOREIGN KEY (campus_code) REFERENCES campus (campus_code),
    CONSTRAINT ck_classroom_seats  CHECK (seat_count > 0 AND exam_capacity <= seat_count),
    CONSTRAINT ck_classroom_active CHECK (is_active IN (0, 1))
) ENGINE=InnoDB COMMENT='公共基础表：教室与教学场地';

-- 9. 系统账户（来自权限/系统管理模块；供调停课审批人外键引用）
CREATE TABLE user_account (
    account_id    BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    login_name    VARCHAR(64) COLLATE utf8mb4_0900_as_cs NOT NULL,
    role_code     ENUM('ADMIN','TEACHER','STUDENT')      NOT NULL,
    student_no    CHAR(10)                               NULL,
    teacher_no    VARCHAR(20)                            NULL,
    account_state ENUM('ACTIVE','LOCKED','DISABLED')     NOT NULL DEFAULT 'ACTIVE',
    UNIQUE KEY uq_user_login   (login_name),
    UNIQUE KEY uq_user_student (student_no),
    UNIQUE KEY uq_user_teacher (teacher_no),
    CONSTRAINT fk_user_student FOREIGN KEY (student_no) REFERENCES student (student_no),
    CONSTRAINT fk_user_teacher FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no),
    CONSTRAINT ck_user_identity CHECK (student_no IS NULL OR teacher_no IS NULL)
) ENGINE=InnoDB COMMENT='公共基础表：系统账户';
