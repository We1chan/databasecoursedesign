-- ============================================================================
-- 教务系统 v2 正式主干｜06 成绩管理模块表结构 DDL（4 张核心表）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 设计依据（落实 2026-12-08 课堂审阅意见）：
--   1. 成绩锚定选课记录 enrollment，不挂考试（考查课/课设不进排考）；
--      正常选课与成绩为 1:1，因补考/缓考会产生 1:N，故独立建 grade 表。
--   2. 合并原 grade_sheet / grade_component / grade_item，将平时/期中/期末/总评、
--      计分制、绩点与提交状态直接归入 grade，消除冗余拆分与多表 JOIN。
--   3. 删除无真实多级流转业务的 grade_sheet_log，按北邮“谁交成绩谁负责”落地。
--   4. 从原通用 request 大表拆分回本模块：grade_change_request（教师改分申请）与
--      grade_review_request（学生查卷复核），各自直接外键关联 grade(grade_id)。
--   5. 保留 grade_change_log 不可篡改追责日志，每次生效改分必留前后分值、版本号与审批人。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 成绩主表（锚定 enrollment，支持正考/补考/缓考多次记录）
CREATE TABLE grade (
    grade_id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    enrollment_id    BIGINT UNSIGNED NOT NULL COMMENT '关联选课记录（不挂考试）',
    exam_type        ENUM('REGULAR','MAKEUP','DEFERRED') NOT NULL DEFAULT 'REGULAR'
                     COMMENT '考试性质：REGULAR正考 / MAKEUP补考 / DEFERRED缓考',
    attempt_no       TINYINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '同性质第几次成绩（正考固定为1）',
    grading_mode     ENUM('PERCENT','FIVE_LEVEL','TWO_LEVEL') NOT NULL DEFAULT 'PERCENT'
                     COMMENT '计分制：百分制 / 五级制 / 二级制',
    regular_score    DECIMAL(5,2) NULL COMMENT '平时成绩（0..100）',
    midterm_score    DECIMAL(5,2) NULL COMMENT '期中成绩（0..100）',
    final_score      DECIMAL(5,2) NULL COMMENT '期末/实验成绩（0..100）',
    total_score      DECIMAL(5,2) NULL COMMENT '总评数字分（百分制或等级折算分，0..100）',
    level_code       ENUM('EXCELLENT','GOOD','MEDIUM','PASS','FAIL','QUALIFIED','UNQUALIFIED') NULL
                     COMMENT '等级制代码（百分制时为空）',
    grade_flag       ENUM('NORMAL','ABSENT','VIOLATION','CHEAT','DISQUALIFIED','DEFERRED')
                     NOT NULL DEFAULT 'NORMAL' COMMENT '成绩特殊标识',
    gpa              DECIMAL(3,2) NOT NULL DEFAULT 0.00 COMMENT '绩点（0.00..4.00）',
    is_passed        BOOLEAN      NOT NULL DEFAULT FALSE COMMENT '是否通过（0/1）',
    credits_snapshot DECIMAL(4,2) NOT NULL COMMENT '开课学分快照（防止后续课改改变历史口径）',
    status           ENUM('DRAFT','SUBMITTED') NOT NULL DEFAULT 'DRAFT'
                     COMMENT '状态：DRAFT草稿暂存 / SUBMITTED已提交生效',
    entered_by       VARCHAR(20)  NOT NULL COMMENT '录分教师工号（须满足 section_teacher.can_enter_score=1）',
    version_no       INT UNSIGNED NOT NULL DEFAULT 1 COMMENT '乐观锁版本号（每次更正生效+1）',
    submitted_at     DATETIME(3)  NULL COMMENT '提交生效时间（UTC）',
    updated_at       DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),

    UNIQUE KEY uq_grade_enroll_attempt (enrollment_id, exam_type, attempt_no),
    KEY        ix_grade_enroll_status  (enrollment_id, status, is_passed, total_score),
    KEY        ix_grade_entered_status (entered_by, status),
    KEY        ix_grade_status_type    (status, exam_type, is_passed),

    CONSTRAINT fk_grade_enrollment FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    CONSTRAINT fk_grade_teacher    FOREIGN KEY (entered_by)    REFERENCES teacher (teacher_no),

    CONSTRAINT ck_grade_attempt_no CHECK (
        attempt_no >= 1 AND (exam_type <> 'REGULAR' OR attempt_no = 1)
    ),
    CONSTRAINT ck_grade_scores_range CHECK (
        (regular_score IS NULL OR regular_score BETWEEN 0.00 AND 100.00)
        AND (midterm_score IS NULL OR midterm_score BETWEEN 0.00 AND 100.00)
        AND (final_score   IS NULL OR final_score   BETWEEN 0.00 AND 100.00)
        AND (total_score   IS NULL OR total_score   BETWEEN 0.00 AND 100.00)
    ),
    CONSTRAINT ck_grade_gpa_range   CHECK (gpa BETWEEN 0.00 AND 4.00),
    CONSTRAINT ck_grade_passed_bool CHECK (is_passed IN (0, 1)),
    CONSTRAINT ck_grade_credits     CHECK (credits_snapshot >= 0.00),
    CONSTRAINT ck_grade_version     CHECK (version_no >= 1),
    CONSTRAINT ck_grade_mode_level  CHECK (
        (grading_mode = 'PERCENT' AND level_code IS NULL)
        OR (grading_mode = 'FIVE_LEVEL' AND (grade_flag <> 'NORMAL' OR level_code IN ('EXCELLENT','GOOD','MEDIUM','PASS','FAIL')))
        OR (grading_mode = 'TWO_LEVEL'  AND (grade_flag <> 'NORMAL' OR level_code IN ('QUALIFIED','UNQUALIFIED')))
    ),
    CONSTRAINT ck_grade_flag_pass   CHECK (
        grade_flag = 'NORMAL' OR (is_passed = 0 AND gpa = 0.00)
    ),
    CONSTRAINT ck_grade_submit_time CHECK (
        (status = 'SUBMITTED' AND submitted_at IS NOT NULL)
        OR (status = 'DRAFT' AND submitted_at IS NULL)
    )
) ENGINE=InnoDB COMMENT='成绩模块：学生课程成绩主表（锚定 enrollment）';

-- 2. 教师成绩更正申请表（从原通用 request 拆回本模块，直接挂接 grade）
CREATE TABLE grade_change_request (
    request_id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    grade_id             BIGINT UNSIGNED NOT NULL COMMENT '拟更正的成绩记录',
    applicant_teacher_no VARCHAR(20)     NOT NULL COMMENT '发起更正的任课教师工号',
    expected_version     INT UNSIGNED    NOT NULL COMMENT '申请时的原成绩版本号（乐观锁防覆盖）',
    old_total_score      DECIMAL(5,2)    NULL     COMMENT '更正前总评快照',
    new_total_score      DECIMAL(5,2)    NOT NULL COMMENT '申请更正后的新总评（0..100）',
    new_regular_score    DECIMAL(5,2)    NULL     COMMENT '可选：新平时成绩',
    new_midterm_score    DECIMAL(5,2)    NULL     COMMENT '可选：新期中成绩',
    new_final_score      DECIMAL(5,2)    NULL     COMMENT '可选：新期末成绩',
    new_level_code       ENUM('EXCELLENT','GOOD','MEDIUM','PASS','FAIL','QUALIFIED','UNQUALIFIED') NULL
                         COMMENT '等级制课程的新等级代码',
    reason               VARCHAR(500)    NOT NULL COMMENT '更正原因说明',
    status               ENUM('PENDING','APPROVED','REJECTED','WITHDRAWN') NOT NULL DEFAULT 'PENDING',
    -- 生成列 + 唯一键：同一成绩同时至多存在 1 条待审批更正申请
    active_guard         TINYINT GENERATED ALWAYS AS (IF(status = 'PENDING', 1, NULL)) VIRTUAL,
    reviewer_id          BIGINT UNSIGNED NULL     COMMENT '审批管理员账户',
    review_opinion       VARCHAR(500)    NULL     COMMENT '审批意见',
    submitted_at         DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    reviewed_at          DATETIME(3)     NULL,

    UNIQUE KEY uq_gcr_one_pending   (grade_id, active_guard),
    KEY        ix_gcr_status_time   (status, submitted_at, request_id),
    KEY        ix_gcr_applicant     (applicant_teacher_no, submitted_at),

    CONSTRAINT fk_gcr_grade     FOREIGN KEY (grade_id)             REFERENCES grade (grade_id),
    CONSTRAINT fk_gcr_applicant FOREIGN KEY (applicant_teacher_no) REFERENCES teacher (teacher_no),
    CONSTRAINT fk_gcr_reviewer  FOREIGN KEY (reviewer_id)          REFERENCES user_account (account_id),

    CONSTRAINT ck_gcr_scores CHECK (
        new_total_score BETWEEN 0.00 AND 100.00
        AND (old_total_score   IS NULL OR old_total_score   BETWEEN 0.00 AND 100.00)
        AND (new_regular_score IS NULL OR new_regular_score BETWEEN 0.00 AND 100.00)
        AND (new_midterm_score IS NULL OR new_midterm_score BETWEEN 0.00 AND 100.00)
        AND (new_final_score   IS NULL OR new_final_score   BETWEEN 0.00 AND 100.00)
    ),
    CONSTRAINT ck_gcr_reason CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CONSTRAINT ck_gcr_review_state CHECK (
        (status IN ('APPROVED','REJECTED') AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND reviewer_id IS NULL AND reviewed_at IS NULL)
    )
) ENGINE=InnoDB COMMENT='成绩模块：教师成绩更正申请（拆自原通用申请表）';

-- 3. 学生成绩复核（查卷）申请表（拆回本模块，直接挂接 grade）
CREATE TABLE grade_review_request (
    review_id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    grade_id           BIGINT UNSIGNED NOT NULL COMMENT '申请复核的成绩记录',
    student_no         CHAR(10)        NOT NULL COMMENT '申请人学号（须与成绩所属学生一致）',
    reason             VARCHAR(500)    NOT NULL COMMENT '复核理由',
    status             ENUM('PENDING','UPHELD','NEED_CORRECTION','WITHDRAWN') NOT NULL DEFAULT 'PENDING'
                       COMMENT 'PENDING待查 / UPHELD维持原分 / NEED_CORRECTION确认有误待更正 / WITHDRAWN撤回',
    active_guard       TINYINT GENERATED ALWAYS AS (IF(status = 'PENDING', 1, NULL)) VIRTUAL,
    handler_teacher_no VARCHAR(20)     NULL     COMMENT '复核处理教师工号',
    reply_opinion      VARCHAR(500)    NULL     COMMENT '复核结论说明',
    submitted_at       DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    handled_at         DATETIME(3)     NULL,

    UNIQUE KEY uq_grr_one_pending (grade_id, active_guard),
    KEY        ix_grr_student     (student_no, submitted_at),
    KEY        ix_grr_status_time (status, submitted_at),

    CONSTRAINT fk_grr_grade   FOREIGN KEY (grade_id)           REFERENCES grade (grade_id),
    CONSTRAINT fk_grr_student FOREIGN KEY (student_no)         REFERENCES student (student_no),
    CONSTRAINT fk_grr_handler FOREIGN KEY (handler_teacher_no) REFERENCES teacher (teacher_no),

    CONSTRAINT ck_grr_reason CHECK (CHAR_LENGTH(TRIM(reason)) > 0),
    CONSTRAINT ck_grr_handle_state CHECK (
        (status IN ('UPHELD','NEED_CORRECTION') AND handler_teacher_no IS NOT NULL AND handled_at IS NOT NULL)
        OR (status IN ('PENDING','WITHDRAWN') AND handler_teacher_no IS NULL AND handled_at IS NULL)
    )
) ENGINE=InnoDB COMMENT='成绩模块：学生成绩复核（查卷）申请';

-- 4. 成绩更正追责日志（不可修改/删除，每次已批准更正精确落 1 条审计记录）
CREATE TABLE grade_change_log (
    log_id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    grade_id        BIGINT UNSIGNED NOT NULL COMMENT '被修改的成绩 ID',
    request_id      BIGINT UNSIGNED NOT NULL COMMENT '触发本次更正的已批准申请单 ID',
    teacher_no      VARCHAR(20)     NOT NULL COMMENT '发起更正的教师工号（追责人）',
    reviewer_id     BIGINT UNSIGNED NOT NULL COMMENT '审批放行的管理员账户',
    old_version     INT UNSIGNED    NOT NULL,
    new_version     INT UNSIGNED    NOT NULL,
    old_total_score DECIMAL(5,2)    NULL,
    new_total_score DECIMAL(5,2)    NOT NULL,
    old_gpa         DECIMAL(3,2)    NOT NULL,
    new_gpa         DECIMAL(3,2)    NOT NULL,
    reason          VARCHAR(500)    NOT NULL,
    changed_at      DATETIME(3)     NOT NULL DEFAULT CURRENT_TIMESTAMP(3),

    UNIQUE KEY uq_gcl_request       (request_id),
    UNIQUE KEY uq_gcl_grade_version (grade_id, new_version),
    KEY        ix_gcl_teacher_time  (teacher_no, changed_at),

    CONSTRAINT fk_gcl_grade    FOREIGN KEY (grade_id)    REFERENCES grade (grade_id),
    CONSTRAINT fk_gcl_request  FOREIGN KEY (request_id)  REFERENCES grade_change_request (request_id),
    CONSTRAINT fk_gcl_teacher  FOREIGN KEY (teacher_no)  REFERENCES teacher (teacher_no),
    CONSTRAINT fk_gcl_reviewer FOREIGN KEY (reviewer_id) REFERENCES user_account (account_id),

    CONSTRAINT ck_gcl_version CHECK (new_version = old_version + 1),
    CONSTRAINT ck_gcl_scores  CHECK (
        new_total_score BETWEEN 0.00 AND 100.00
        AND (old_total_score IS NULL OR old_total_score BETWEEN 0.00 AND 100.00)
        AND old_gpa BETWEEN 0.00 AND 4.00
        AND new_gpa BETWEEN 0.00 AND 4.00
    )
) ENGINE=InnoDB COMMENT='成绩模块：已生效成绩更正追责日志（只增不改）';
