-- ============================================================================
-- 教务系统 v2 正式主干｜02 选课模块建表（5 张表）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 部署顺序：00-base-schema → 01-course-schema → 本文件 → 02-selection-routines
--           → 03-course-routines → 04-course-views
--
-- 设计要点（依据 12 月 8 日课堂指导，见 docs/模块指导/03-选课.md）：
--   1. 选课挂在教学班 teaching_section 上，不挂排课；学生选的是课程，名额由教学班的
--      effective_capacity（课程管理模块按排课教室最小座位数“木桶”维护）限定。
--   2. 轮次只保留一张 selection_round，表达正选（可分体育先选等多轮）与退补选的时间窗
--      和学分上限；面向哪些行政班由 section_class 决定，不再拆轮次范围表。
--   3. enrollment 记结果，enroll_log 记过程（老师认可两者并存）。
--   4. 申请按业务拆回本模块：免听挂选课记录，重修 / 补修挂学生 + 课程 + 学期。
--   5. enrollment 保持占位表约定的列（enrollment_id、section_id、student_no、state、
--      is_exempt），课程管理、考试、成绩、评教直接引用。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 选课轮次：正选（MAIN，可有体育先选、正选多轮）与退补选（ADD_DROP）
--    轮次先后与时间不重叠由 02-selection-routines.sql 的触发器保证
CREATE TABLE selection_round (
    round_id     BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code    CHAR(11)     NOT NULL,
    round_name   VARCHAR(60)  NOT NULL COMMENT '如：体育先选、正选、退补选',
    round_kind   ENUM('MAIN','ADD_DROP') NOT NULL COMMENT '正选类 / 退补选',
    starts_at    DATETIME(3)  NOT NULL COMMENT '开放时刻（含）',
    ends_at      DATETIME(3)  NOT NULL COMMENT '结束时刻（不含）',
    credit_limit DECIMAL(4,1) NULL     COMMENT '本学期学分上限（含必修），NULL 表示不限',
    state        ENUM('OPEN','CLOSED') NOT NULL DEFAULT 'OPEN'
                 COMMENT 'OPEN：在时间窗内可选退；CLOSED：已结束并完成公选停开结算',

    UNIQUE KEY uq_round_term_name (term_code, round_name),
    KEY ix_round_term_time (term_code, starts_at, ends_at),
    CONSTRAINT fk_round_term   FOREIGN KEY (term_code) REFERENCES term (term_code),
    CONSTRAINT ck_round_window CHECK (ends_at > starts_at),
    CONSTRAINT ck_round_credit CHECK (credit_limit IS NULL OR credit_limit > 0),
    CONSTRAINT ck_round_name   CHECK (CHAR_LENGTH(TRIM(round_name)) > 0)
) ENGINE=InnoDB COMMENT='选课轮次（正选 / 退补选的时间窗与学分上限）';

-- 2. 重修 / 补修申请：挂学生、课程、学期；审批通过且无需缴费或已缴费后才能凭它选课
CREATE TABLE retake_application (
    application_id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    student_no              CHAR(10)     NOT NULL,
    course_code             VARCHAR(20)  NOT NULL COMMENT '要重修 / 补修的原课程',
    term_code               CHAR(11)     NOT NULL COMMENT '在哪个学期修读',
    replacement_course_code VARCHAR(20)  NULL     COMMENT '原课程停开时的替代课程',
    study_type              ENUM('RETAKE','MAKEUP_STUDY') NOT NULL COMMENT '重修 / 补修',
    reason                  VARCHAR(500) NOT NULL,
    payment_state           ENUM('NOT_REQUIRED','PENDING','PAID') NOT NULL DEFAULT 'NOT_REQUIRED',
    payment_ref             VARCHAR(64)  NULL     COMMENT '财务流水号（幂等回写）',
    status                  ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    -- 同一学生、同门课程、同学期至多一条待审或已通过的申请
    active_guard            TINYINT GENERATED ALWAYS AS (IF(status IN ('PENDING','APPROVED'), 1, NULL)) VIRTUAL,
    submitted_at            DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewer_id             BIGINT UNSIGNED NULL,
    review_opinion          VARCHAR(500) NULL,
    reviewed_at             DATETIME(3)  NULL,

    UNIQUE KEY uq_retake_active_per_term (student_no, course_code, term_code, active_guard),
    UNIQUE KEY uq_retake_payment_ref (payment_ref),
    KEY ix_retake_queue (status, submitted_at, application_id),
    CONSTRAINT fk_retake_student     FOREIGN KEY (student_no)              REFERENCES student (student_no),
    CONSTRAINT fk_retake_course      FOREIGN KEY (course_code)             REFERENCES course (course_code),
    CONSTRAINT fk_retake_term        FOREIGN KEY (term_code)               REFERENCES term (term_code),
    CONSTRAINT fk_retake_replacement FOREIGN KEY (replacement_course_code) REFERENCES course (course_code),
    CONSTRAINT fk_retake_reviewer    FOREIGN KEY (reviewer_id)             REFERENCES user_account (account_id),
    CONSTRAINT ck_retake_reason      CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CONSTRAINT ck_retake_replacement CHECK (replacement_course_code IS NULL OR replacement_course_code <> course_code),
    CONSTRAINT ck_retake_payment     CHECK (
        (payment_state = 'PAID' AND payment_ref IS NOT NULL AND CHAR_LENGTH(TRIM(payment_ref)) > 0)
        OR (payment_state <> 'PAID' AND payment_ref IS NULL)
    ),
    CONSTRAINT ck_retake_review      CHECK (
        (status IN ('APPROVED','REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL)
    )
) ENGINE=InnoDB COMMENT='重修与补修申请（含缴费回写与审批结果）';

-- 3. 选课结果：一名学生在一个教学班至多一条记录，退补选重选时复用原记录
CREATE TABLE enrollment (
    enrollment_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    section_id    BIGINT UNSIGNED NOT NULL,
    student_no    CHAR(10)        NOT NULL,
    state         ENUM('ENROLLED','DROPPED','COMPLETED') NOT NULL DEFAULT 'ENROLLED',
    is_exempt     BOOLEAN         NOT NULL DEFAULT FALSE COMMENT '免听（免听课不参与上课时间冲突检查）',
    -- 未经存储过程直接写入时视为教务维护，默认 ADMIN_ADJUST
    enroll_source ENUM('AUTO_REQUIRED','STUDENT_SELECT','ADMIN_ADJUST') NOT NULL DEFAULT 'ADMIN_ADJUST'
                  COMMENT '必修自动置入 / 学生自选 / 教务调整',
    round_id      BIGINT UNSIGNED NULL COMMENT '学生自选所在轮次；必修置入与教务调整为空',
    study_type    ENUM('FIRST','RETAKE','MAKEUP_STUDY') NOT NULL DEFAULT 'FIRST' COMMENT '初修 / 重修 / 补修',
    retake_app_id BIGINT UNSIGNED NULL COMMENT '重修 / 补修所凭的申请',
    selected_at   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    UNIQUE KEY uq_enroll_student_section (student_no, section_id),
    KEY ix_enroll_section_state (section_id, state, is_exempt, student_no),
    KEY ix_enroll_round  (round_id),
    KEY ix_enroll_retake (retake_app_id),
    CONSTRAINT fk_enroll_section FOREIGN KEY (section_id)    REFERENCES teaching_section (section_id),
    CONSTRAINT fk_enroll_student FOREIGN KEY (student_no)    REFERENCES student (student_no),
    CONSTRAINT fk_enroll_round   FOREIGN KEY (round_id)      REFERENCES selection_round (round_id),
    CONSTRAINT fk_enroll_retake  FOREIGN KEY (retake_app_id) REFERENCES retake_application (application_id),
    CONSTRAINT ck_enroll_exempt  CHECK (is_exempt IN (0, 1)),
    CONSTRAINT ck_enroll_round   CHECK (enroll_source <> 'STUDENT_SELECT' OR round_id IS NOT NULL),
    CONSTRAINT ck_enroll_retake  CHECK ((study_type = 'FIRST') = (retake_app_id IS NULL))
) ENGINE=InnoDB COMMENT='选课结果（挂教学班 teaching_section）';

-- 4. 选退课过程日志：由 enrollment 的触发器在同一事务内写入，任何写入路径都会留痕
CREATE TABLE enroll_log (
    log_id        BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    action_type   ENUM('AUTO_ENROLL','SELECT','DROP','ADJUST','CANCEL_SECTION','DIRECT_SQL') NOT NULL
                  COMMENT 'DIRECT_SQL：未经存储过程的直接写入',
    old_state     ENUM('ENROLLED','DROPPED','COMPLETED') NULL,
    new_state     ENUM('ENROLLED','DROPPED','COMPLETED') NOT NULL,
    round_id      BIGINT UNSIGNED NULL,
    actor_id      BIGINT UNSIGNED NULL COMMENT '操作账号；直接写入时为空',
    reason        VARCHAR(200)    NULL,
    acted_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    KEY ix_enroll_log_enrollment (enrollment_id, acted_at, log_id),
    KEY ix_enroll_log_actor      (actor_id, acted_at),
    CONSTRAINT fk_enroll_log_enrollment FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    CONSTRAINT fk_enroll_log_round      FOREIGN KEY (round_id)      REFERENCES selection_round (round_id),
    CONSTRAINT fk_enroll_log_actor      FOREIGN KEY (actor_id)      REFERENCES user_account (account_id),
    CONSTRAINT ck_enroll_log_actor      CHECK (action_type = 'DIRECT_SQL' OR actor_id IS NOT NULL),
    CONSTRAINT ck_enroll_log_reason     CHECK (
        action_type NOT IN ('ADJUST','CANCEL_SECTION')
        OR (reason IS NOT NULL AND CHAR_LENGTH(TRIM(reason)) > 0)
    )
) ENGINE=InnoDB COMMENT='选课、退选、必修置入、公选停开与教务调整的过程日志';

-- 5. 免听申请：挂选课记录，审批通过时同一事务把 enrollment.is_exempt 置 1
CREATE TABLE exempt_application (
    application_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    enrollment_id  BIGINT UNSIGNED NOT NULL,
    applicant_id   BIGINT UNSIGNED NOT NULL,
    reason         VARCHAR(500)    NOT NULL,
    status         ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    -- 同一条选课记录至多一条待审批的免听申请
    active_guard   TINYINT GENERATED ALWAYS AS (IF(status = 'PENDING', 1, NULL)) VIRTUAL,
    submitted_at   DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewer_id    BIGINT UNSIGNED NULL,
    review_opinion VARCHAR(500)    NULL,
    reviewed_at    DATETIME(3)     NULL,

    UNIQUE KEY uq_exempt_pending (enrollment_id, active_guard),
    KEY ix_exempt_queue (status, submitted_at, application_id),
    CONSTRAINT fk_exempt_enrollment FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    CONSTRAINT fk_exempt_applicant  FOREIGN KEY (applicant_id)  REFERENCES user_account (account_id),
    CONSTRAINT fk_exempt_reviewer   FOREIGN KEY (reviewer_id)   REFERENCES user_account (account_id),
    CONSTRAINT ck_exempt_reason     CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CONSTRAINT ck_exempt_review     CHECK (
        (status IN ('APPROVED','REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL)
    )
) ENGINE=InnoDB COMMENT='免听申请（审批通过同事务回写 enrollment.is_exempt）';
