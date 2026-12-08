-- ============================================================================
-- 模块 3｜选课模块核心建表脚本（重构版 · 共 5 张表）
-- 改造要点：
--   1. 方案 A 精简轮次：只留 selection_round，移除冗余的 round_class、round_section；
--   2. 选课直接挂在 section（教学班）上，round_id 允许为 NULL 以支持必修课自动置入；
--   3. 保留 enrollment（结果）与 enroll_log（过程日志）职责分离；
--   4. 从统一大 request 表拆回本模块两张独立业务申请表：
--      retake_application（重修/补修申请）与 exempt_application（免听申请）。
-- MySQL 8.0.16+ / InnoDB / utf8mb4
-- ============================================================================
SET NAMES utf8mb4;

-- 1. 选课轮次表：控正选 / 退补选两阶段时间窗与学期学分上限
CREATE TABLE selection_round (
    round_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code CHAR(11) NOT NULL,
    round_name VARCHAR(80) NOT NULL,
    -- 正选、退补选两类轮次，均采用先到先得、不抽签
    round_kind ENUM('MAIN','ADD_DROP') NOT NULL,
    starts_at DATETIME(3) NOT NULL,
    ends_at DATETIME(3) NOT NULL,
    credit_limit DECIMAL(5,2),
    state ENUM('DRAFT','OPEN','CLOSED') NOT NULL DEFAULT 'DRAFT',
    UNIQUE KEY uq_round_term_name (term_code, round_name),
    KEY ix_round_term_window (term_code, state, starts_at, ends_at),
    FOREIGN KEY (term_code) REFERENCES term (term_code),
    CHECK (ends_at > starts_at),
    CHECK (credit_limit IS NULL OR credit_limit > 0)
) ENGINE=InnoDB COMMENT='选课轮次（正选/退补选时间窗与学分上限）';

-- 2. 重修/补修申请表（从通用 request 表拆回选课模块，直接关联学生、课程与学期）
CREATE TABLE retake_application (
    application_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    student_no CHAR(10) NOT NULL,
    course_code VARCHAR(20) NOT NULL,
    term_code CHAR(11) NOT NULL,
    replacement_course_code VARCHAR(20),
    study_type ENUM('RETAKE','MAKEUP_STUDY') NOT NULL,
    reason VARCHAR(500) NOT NULL,
    payment_state ENUM('NOT_REQUIRED','PENDING','PAID') NOT NULL DEFAULT 'NOT_REQUIRED',
    payment_ref VARCHAR(64),
    status ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    -- 同一学生、同门课程、同学期至多存在一条待审或已通过的重修/补修申请
    active_guard TINYINT GENERATED ALWAYS AS (IF(status IN ('PENDING','APPROVED'), 1, NULL)) VIRTUAL,
    submitted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewer_id BIGINT UNSIGNED,
    review_opinion VARCHAR(500),
    reviewed_at DATETIME(3),
    UNIQUE KEY uq_retake_active_per_term (student_no, course_code, term_code, active_guard),
    UNIQUE KEY uq_retake_payment_ref (payment_ref),
    KEY ix_retake_status_time (status, submitted_at, application_id),
    FOREIGN KEY (student_no) REFERENCES student (student_no),
    FOREIGN KEY (course_code) REFERENCES course (course_code),
    FOREIGN KEY (term_code) REFERENCES term (term_code),
    FOREIGN KEY (replacement_course_code) REFERENCES course (course_code),
    FOREIGN KEY (reviewer_id) REFERENCES user_account (account_id),
    CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CHECK (replacement_course_code IS NULL OR replacement_course_code <> course_code),
    CHECK ((payment_state = 'PAID' AND payment_ref IS NOT NULL AND CHAR_LENGTH(TRIM(payment_ref)) > 0)
        OR (payment_state <> 'PAID' AND payment_ref IS NULL)),
    CHECK ((status IN ('APPROVED','REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL))
) ENGINE=InnoDB COMMENT='重修与补修申请（含缴费流水与审批结果）';

-- 3. 选课结果表：直接挂在 section（教学班）上，供课表、考试、成绩、评教复用
CREATE TABLE enrollment (
    enrollment_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    student_no CHAR(10) NOT NULL,
    section_id BIGINT UNSIGNED NOT NULL,
    -- 必修课系统自动置入（AUTO_REQUIRED）或非轮次教务调整（ADMIN_ADJUST）可为空
    round_id BIGINT UNSIGNED,
    enroll_source ENUM('AUTO_REQUIRED','STUDENT_SELECT','ADMIN_ADJUST') NOT NULL DEFAULT 'STUDENT_SELECT',
    study_type ENUM('FIRST','RETAKE','MAKEUP_STUDY') NOT NULL DEFAULT 'FIRST',
    retake_app_id BIGINT UNSIGNED,
    is_exempt BOOLEAN NOT NULL DEFAULT FALSE CHECK (is_exempt IN (0, 1)),
    state ENUM('ENROLLED','DROPPED','COMPLETED') NOT NULL DEFAULT 'ENROLLED',
    selected_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    UNIQUE KEY uq_enroll_student_section (student_no, section_id),
    KEY ix_enroll_section_state_student (section_id, state, student_no),
    KEY ix_enroll_round_state (round_id, state, section_id),
    KEY ix_enroll_retake_app (retake_app_id),
    FOREIGN KEY (student_no) REFERENCES student (student_no),
    FOREIGN KEY (section_id) REFERENCES section (section_id),
    FOREIGN KEY (round_id) REFERENCES selection_round (round_id),
    FOREIGN KEY (retake_app_id) REFERENCES retake_application (application_id),
    CHECK ((enroll_source = 'STUDENT_SELECT' AND round_id IS NOT NULL)
        OR enroll_source IN ('AUTO_REQUIRED','ADMIN_ADJUST')),
    CHECK ((study_type = 'FIRST' AND retake_app_id IS NULL)
        OR study_type IN ('RETAKE','MAKEUP_STUDY'))
) ENGINE=InnoDB COMMENT='学生选课结果（直接关联教学班 section）';

-- 4. 选退课过程日志表：完整留痕自动置入、学生选/退、公选停开与教务调整
CREATE TABLE enroll_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    round_id BIGINT UNSIGNED,
    actor_id BIGINT UNSIGNED NOT NULL,
    old_state ENUM('ENROLLED','DROPPED','COMPLETED'),
    new_state ENUM('ENROLLED','DROPPED','COMPLETED') NOT NULL,
    action_type ENUM('AUTO_ENROLL','SELECT','DROP','ADJUST','CANCEL_SECTION','COMPLETE') NOT NULL,
    reason VARCHAR(250),
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_enroll_log_time (enrollment_id, acted_at, log_id),
    KEY ix_enroll_log_actor_time (actor_id, acted_at),
    FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    FOREIGN KEY (round_id) REFERENCES selection_round (round_id),
    FOREIGN KEY (actor_id) REFERENCES user_account (account_id),
    CHECK ((action_type = 'ADJUST' AND reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0)
        OR action_type <> 'ADJUST')
) ENGINE=InnoDB COMMENT='选课与退选全过程审计日志';

-- 5. 免听申请表（从通用 request 表拆回选课模块，直接关联选课记录 enrollment）
CREATE TABLE exempt_application (
    application_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    applicant_id BIGINT UNSIGNED NOT NULL,
    reason VARCHAR(500) NOT NULL,
    status ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    -- 同一条选课记录至多存在一条待审批的免听申请
    active_guard TINYINT GENERATED ALWAYS AS (IF(status = 'PENDING', 1, NULL)) VIRTUAL,
    submitted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewer_id BIGINT UNSIGNED,
    review_opinion VARCHAR(500),
    reviewed_at DATETIME(3),
    UNIQUE KEY uq_exempt_pending_per_enroll (enrollment_id, active_guard),
    KEY ix_exempt_status_time (status, submitted_at, application_id),
    FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    FOREIGN KEY (applicant_id) REFERENCES user_account (account_id),
    FOREIGN KEY (reviewer_id) REFERENCES user_account (account_id),
    CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CHECK ((status IN ('APPROVED','REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL))
) ENGINE=InnoDB COMMENT='课程免听申请（审批通过同事务回写 enrollment.is_exempt）';
