-- ============================================================================
-- 模块 3｜选课模块独立测试用：上游最小依赖表（桩表）
-- 说明：字段名与主键暂时沿用 sql/02-schema.sql 与 sql/09-campus-lunch-break.sql，
--       便于选课模块单独建库自测；全组联调合库时，直接替换为各模块正式表即可。
-- MySQL 8.0.16+ / InnoDB / utf8mb4
-- ============================================================================
SET NAMES utf8mb4;

CREATE TABLE department (
    department_code VARCHAR(10) PRIMARY KEY,
    department_name VARCHAR(100) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE major (
    major_code VARCHAR(16) PRIMARY KEY,
    department_code VARCHAR(10) NOT NULL,
    major_name VARCHAR(100) NOT NULL,
    study_years TINYINT UNSIGNED NOT NULL CHECK (study_years > 0),
    FOREIGN KEY (department_code) REFERENCES department (department_code)
) ENGINE=InnoDB;

CREATE TABLE admin_class (
    class_no CHAR(10) PRIMARY KEY,
    major_code VARCHAR(16) NOT NULL,
    entry_year SMALLINT UNSIGNED NOT NULL,
    class_name VARCHAR(100) NOT NULL,
    KEY ix_class_major_year (major_code, entry_year),
    FOREIGN KEY (major_code) REFERENCES major (major_code)
) ENGINE=InnoDB;

CREATE TABLE term (
    term_code CHAR(11) PRIMARY KEY,
    starts_on DATE NOT NULL,
    week_count TINYINT UNSIGNED NOT NULL CHECK (week_count BETWEEN 1 AND 30),
    is_current BOOLEAN NOT NULL DEFAULT FALSE CHECK (is_current IN (0, 1)),
    current_guard TINYINT GENERATED ALWAYS AS (IF(is_current, 1, NULL)) VIRTUAL,
    UNIQUE KEY uq_current_term (current_guard)
) ENGINE=InnoDB;

CREATE TABLE campus (
    campus_code VARCHAR(10) PRIMARY KEY,
    campus_name VARCHAR(60) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE period_time (
    campus_code VARCHAR(10) NOT NULL,
    period_no TINYINT UNSIGNED NOT NULL CHECK (period_no BETWEEN 1 AND 14),
    starts_at TIME NOT NULL,
    ends_at TIME NOT NULL,
    PRIMARY KEY (campus_code, period_no),
    FOREIGN KEY (campus_code) REFERENCES campus (campus_code),
    CHECK (starts_at >= '00:00:00' AND ends_at < '24:00:00' AND ends_at > starts_at)
) ENGINE=InnoDB;

-- 按校区维护午休两侧互斥边界（沿用 sql/09-campus-lunch-break.sql）
CREATE TABLE timetable_break (
    campus_code VARCHAR(10) PRIMARY KEY,
    morning_end TIME NOT NULL DEFAULT '12:15:00',
    afternoon_start TIME NOT NULL DEFAULT '13:00:00',
    FOREIGN KEY (campus_code) REFERENCES campus (campus_code) ON UPDATE CASCADE ON DELETE CASCADE,
    CHECK (morning_end < afternoon_start)
) ENGINE=InnoDB;

CREATE TABLE teacher (
    teacher_no VARCHAR(20) PRIMARY KEY,
    teacher_name VARCHAR(50) NOT NULL,
    department_code VARCHAR(10) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE CHECK (is_active IN (0, 1)),
    FOREIGN KEY (department_code) REFERENCES department (department_code)
) ENGINE=InnoDB;

CREATE TABLE classroom (
    room_code VARCHAR(24) PRIMARY KEY,
    campus_code VARCHAR(10) NOT NULL,
    building VARCHAR(60) NOT NULL,
    room_name VARCHAR(40) NOT NULL,
    seat_count SMALLINT UNSIGNED NOT NULL,
    exam_capacity SMALLINT UNSIGNED NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE CHECK (is_active IN (0, 1)),
    FOREIGN KEY (campus_code) REFERENCES campus (campus_code),
    CHECK (seat_count > 0 AND exam_capacity <= seat_count)
) ENGINE=InnoDB;

CREATE TABLE student (
    student_no CHAR(10) PRIMARY KEY,
    class_no CHAR(10) NOT NULL,
    student_name VARCHAR(50) NOT NULL,
    academic_state ENUM('ACTIVE','SUSPENDED','WITHDRAWN','GRADUATED','COMPLETED')
        NOT NULL DEFAULT 'ACTIVE',
    KEY ix_student_class_state (class_no, academic_state),
    FOREIGN KEY (class_no) REFERENCES admin_class (class_no)
) ENGINE=InnoDB;

CREATE TABLE user_account (
    account_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    login_name VARCHAR(64) COLLATE utf8mb4_0900_as_cs NOT NULL,
    password_hash VARCHAR(255) NOT NULL DEFAULT 'demo_hash',
    student_no CHAR(10),
    teacher_no VARCHAR(20),
    account_state ENUM('ACTIVE','LOCKED','DISABLED') NOT NULL DEFAULT 'ACTIVE',
    UNIQUE KEY uq_account_login (login_name),
    UNIQUE KEY uq_account_student (student_no),
    UNIQUE KEY uq_account_teacher (teacher_no),
    FOREIGN KEY (student_no) REFERENCES student (student_no),
    FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no),
    CHECK (student_no IS NULL OR teacher_no IS NULL)
) ENGINE=InnoDB;

CREATE TABLE course (
    course_code VARCHAR(20) PRIMARY KEY,
    course_name VARCHAR(120) NOT NULL,
    department_code VARCHAR(10) NOT NULL,
    credits DECIMAL(4,2) NOT NULL CHECK (credits >= 0),
    assessment ENUM('EXAM','ASSESSMENT') NOT NULL DEFAULT 'EXAM',
    course_nature VARCHAR(40) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE CHECK (is_active IN (0, 1)),
    FOREIGN KEY (department_code) REFERENCES department (department_code)
) ENGINE=InnoDB;

CREATE TABLE program (
    program_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    major_code VARCHAR(16) NOT NULL,
    entry_year SMALLINT UNSIGNED NOT NULL,
    required_credits DECIMAL(6,2) NOT NULL CHECK (required_credits > 0),
    UNIQUE KEY uq_program_cohort (major_code, entry_year),
    FOREIGN KEY (major_code) REFERENCES major (major_code)
) ENGINE=InnoDB;

CREATE TABLE program_course (
    program_id BIGINT UNSIGNED NOT NULL,
    course_code VARCHAR(20) NOT NULL,
    curriculum_group VARCHAR(40) NOT NULL,
    course_attribute ENUM('REQUIRED','ELECTIVE','FREE_ELECTIVE') NOT NULL,
    suggested_term TINYINT UNSIGNED NOT NULL CHECK (suggested_term > 0),
    PRIMARY KEY (program_id, course_code),
    FOREIGN KEY (program_id) REFERENCES program (program_id),
    FOREIGN KEY (course_code) REFERENCES course (course_code)
) ENGINE=InnoDB;

-- 教学班（section）：选课与排课共同挂接的核心实体
CREATE TABLE section (
    section_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    offering_no VARCHAR(32) NOT NULL,
    course_code VARCHAR(20) NOT NULL,
    term_code CHAR(11) NOT NULL,
    section_no VARCHAR(10) NOT NULL,
    campus_code VARCHAR(10) NOT NULL,
    offered_credits DECIMAL(4,2) NOT NULL CHECK (offered_credits >= 0),
    offered_hours INT UNSIGNED NOT NULL DEFAULT 32,
    offered_nature VARCHAR(40) NOT NULL,
    offered_assessment ENUM('EXAM','ASSESSMENT') NOT NULL DEFAULT 'EXAM',
    offering_kind ENUM('PLANNED','PUBLIC_ELECTIVE') NOT NULL DEFAULT 'PLANNED',
    min_enrollment SMALLINT UNSIGNED,
    capacity SMALLINT UNSIGNED NOT NULL CHECK (capacity > 0),
    enrolled_count SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    state ENUM('DRAFT','SCHEDULED','OPEN','LOCKED','COMPLETED','CANCELLED')
        NOT NULL DEFAULT 'DRAFT',
    UNIQUE KEY uq_section_offering (offering_no),
    UNIQUE KEY uq_section_term_course_no (term_code, course_code, section_no),
    KEY ix_section_term_state (term_code, state),
    FOREIGN KEY (course_code) REFERENCES course (course_code),
    FOREIGN KEY (term_code) REFERENCES term (term_code),
    FOREIGN KEY (campus_code) REFERENCES campus (campus_code),
    CHECK (enrolled_count <= capacity),
    CHECK ((offering_kind = 'PUBLIC_ELECTIVE' AND min_enrollment IS NOT NULL
            AND min_enrollment BETWEEN 1 AND capacity)
        OR (offering_kind = 'PLANNED' AND min_enrollment IS NULL))
) ENGINE=InnoDB;

CREATE TABLE section_teacher (
    section_id BIGINT UNSIGNED NOT NULL,
    teacher_no VARCHAR(20) NOT NULL,
    duty ENUM('LEAD','CO_LEAD') NOT NULL,
    lead_guard TINYINT GENERATED ALWAYS AS (IF(duty = 'LEAD', 1, NULL)) VIRTUAL,
    PRIMARY KEY (section_id, teacher_no),
    UNIQUE KEY uq_section_lead (section_id, lead_guard),
    KEY ix_section_teacher_lookup (teacher_no, section_id),
    FOREIGN KEY (section_id) REFERENCES section (section_id),
    FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no)
) ENGINE=InnoDB;

-- 精细教学班与行政班的映射；空集合表示面向全校（如公共选修课）
CREATE TABLE section_class (
    section_id BIGINT UNSIGNED NOT NULL,
    class_no CHAR(10) NOT NULL,
    PRIMARY KEY (section_id, class_no),
    FOREIGN KEY (section_id) REFERENCES section (section_id),
    FOREIGN KEY (class_no) REFERENCES admin_class (class_no)
) ENGINE=InnoDB;

-- 排课安排（供教室容量反推与课表时间冲突检查读取，选课不直接外键关联排课）
CREATE TABLE schedule (
    schedule_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    section_id BIGINT UNSIGNED NOT NULL,
    room_code VARCHAR(24) NOT NULL,
    day_of_week TINYINT UNSIGNED NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
    first_period TINYINT UNSIGNED NOT NULL,
    last_period TINYINT UNSIGNED NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE CHECK (active IN (0, 1)),
    KEY ix_schedule_section_active (section_id, active),
    KEY ix_schedule_room_day (room_code, day_of_week, active, first_period),
    FOREIGN KEY (section_id) REFERENCES section (section_id),
    FOREIGN KEY (room_code) REFERENCES classroom (room_code),
    CHECK (first_period BETWEEN 1 AND 14 AND last_period BETWEEN first_period AND 14)
) ENGINE=InnoDB;

CREATE TABLE schedule_week (
    schedule_id BIGINT UNSIGNED NOT NULL,
    week_no TINYINT UNSIGNED NOT NULL CHECK (week_no BETWEEN 1 AND 30),
    PRIMARY KEY (schedule_id, week_no),
    FOREIGN KEY (schedule_id) REFERENCES schedule (schedule_id)
) ENGINE=InnoDB;
