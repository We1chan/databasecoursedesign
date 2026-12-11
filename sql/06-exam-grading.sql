-- 考试录分、成绩发布和成绩更正，引用 v2 的学期、课堂、选课及账号。
SET NAMES utf8mb4;

CREATE TABLE grade_scale (
    scale_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    scale_code VARCHAR(20) NOT NULL,
    version_no SMALLINT UNSIGNED NOT NULL CHECK (version_no > 0),
    scale_name VARCHAR(60) NOT NULL,
    value_kind ENUM('NUMERIC','LEVEL') NOT NULL,
    state ENUM('DRAFT','PUBLISHED','RETIRED') NOT NULL DEFAULT 'DRAFT',
    UNIQUE KEY uq_grade_scale_version (scale_code, version_no)
) ENGINE=InnoDB;

CREATE TABLE gpa_rule (
    rule_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    scale_id BIGINT UNSIGNED NOT NULL,
    min_score DECIMAL(5,2),
    max_score DECIMAL(5,2),
    level_code VARCHAR(12),
    comparable_score DECIMAL(5,2),
    gpa DECIMAL(3,2) NOT NULL CHECK (gpa BETWEEN 0 AND 4),
    passed BOOLEAN NOT NULL CHECK (passed IN (0, 1)),
    UNIQUE KEY uq_gpa_rule_level (scale_id, level_code),
    UNIQUE KEY uq_gpa_rule_range_start (scale_id, min_score),
    CONSTRAINT fk_gpa_rule_scale FOREIGN KEY (scale_id) REFERENCES grade_scale (scale_id),
    CONSTRAINT ck_gpa_rule_value CHECK (
        (level_code IS NOT NULL AND min_score IS NULL AND max_score IS NULL
            AND comparable_score IS NOT NULL AND comparable_score BETWEEN 0 AND 100)
        OR (level_code IS NULL AND min_score IS NOT NULL AND max_score IS NOT NULL
            AND min_score BETWEEN 0 AND 100 AND max_score BETWEEN min_score AND 100
            AND comparable_score IS NULL)
    )
) ENGINE=InnoDB;

CREATE TABLE grade_input_window (
    window_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code CHAR(11) NOT NULL,
    attempt_kind ENUM('REGULAR','FOLLOW_UP') NOT NULL,
    opens_at DATETIME(3) NOT NULL,
    closes_at DATETIME(3) NOT NULL,
    UNIQUE KEY uq_grade_window (term_code, attempt_kind),
    CONSTRAINT fk_grade_window_term FOREIGN KEY (term_code) REFERENCES term (term_code),
    CONSTRAINT ck_grade_window_time CHECK (closes_at > opens_at)
) ENGINE=InnoDB;

-- 同场考试按 exam_id 统一建单。课程总评单按 section_id 关联原教学班。
CREATE TABLE grade_sheet (
    sheet_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    section_id BIGINT UNSIGNED,
    exam_id BIGINT UNSIGNED,
    window_id BIGINT UNSIGNED NOT NULL,
    attempt_no TINYINT UNSIGNED NOT NULL DEFAULT 1 CHECK (attempt_no > 0),
    scale_id BIGINT UNSIGNED,
    state ENUM('EMPTY','DRAFT','SUBMITTED','PUBLISHED') NOT NULL DEFAULT 'EMPTY',
    submitted_at DATETIME(3),
    published_at DATETIME(3),
    UNIQUE KEY uq_grade_sheet_exam (exam_id),
    UNIQUE KEY uq_grade_sheet_window (section_id, window_id, attempt_no),
    KEY ix_grade_sheet_review (state, submitted_at, sheet_id),
    CONSTRAINT fk_grade_sheet_section FOREIGN KEY (section_id) REFERENCES teaching_section (section_id),
    CONSTRAINT fk_grade_sheet_exam FOREIGN KEY (exam_id) REFERENCES exam (exam_id),
    CONSTRAINT fk_grade_sheet_window FOREIGN KEY (window_id) REFERENCES grade_input_window (window_id),
    CONSTRAINT fk_grade_sheet_scale FOREIGN KEY (scale_id) REFERENCES grade_scale (scale_id),
    CONSTRAINT ck_grade_sheet_source CHECK ((exam_id IS NULL) <> (section_id IS NULL)),
    CONSTRAINT ck_grade_sheet_submission CHECK (
        (state IN ('SUBMITTED','PUBLISHED') AND scale_id IS NOT NULL AND submitted_at IS NOT NULL)
        OR (state IN ('EMPTY','DRAFT') AND submitted_at IS NULL)
    ),
    CONSTRAINT ck_grade_sheet_publication CHECK (
        (state='PUBLISHED' AND published_at IS NOT NULL AND published_at >= submitted_at)
        OR (state<>'PUBLISHED' AND published_at IS NULL)
    )
) ENGINE=InnoDB;

CREATE TABLE grade (
    grade_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sheet_id BIGINT UNSIGNED NOT NULL,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    total_score DECIMAL(5,2) CHECK (total_score BETWEEN 0 AND 100),
    level_code VARCHAR(12),
    grade_flag ENUM('NORMAL','ABSENT','DEFERRED','VIOLATION','CHEATING','INELIGIBLE') NOT NULL DEFAULT 'NORMAL',
    rule_id BIGINT UNSIGNED,
    gpa_snapshot DECIMAL(3,2) CHECK (gpa_snapshot BETWEEN 0 AND 4),
    credits_snapshot DECIMAL(4,2) NOT NULL CHECK (credits_snapshot >= 0),
    hours_snapshot INT UNSIGNED NOT NULL,
    nature_snapshot VARCHAR(40) NOT NULL,
    version_no INT UNSIGNED NOT NULL DEFAULT 1 CHECK (version_no > 0),
    UNIQUE KEY uq_grade_sheet_enrollment (sheet_id, enrollment_id),
    KEY ix_grade_enroll_history (enrollment_id, sheet_id),
    CONSTRAINT fk_grade_sheet FOREIGN KEY (sheet_id) REFERENCES grade_sheet (sheet_id),
    CONSTRAINT fk_grade_enrollment FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    CONSTRAINT fk_grade_rule FOREIGN KEY (rule_id) REFERENCES gpa_rule (rule_id),
    CONSTRAINT ck_grade_value_kind CHECK (total_score IS NULL OR level_code IS NULL),
    CONSTRAINT ck_grade_gpa_snapshot CHECK (
        (rule_id IS NULL AND gpa_snapshot IS NULL) OR (rule_id IS NOT NULL AND gpa_snapshot IS NOT NULL)
    ),
    CONSTRAINT ck_grade_flag_value CHECK (
        grade_flag='NORMAL' OR (total_score IS NULL AND level_code IS NULL AND rule_id IS NULL)
    )
) ENGINE=InnoDB;

CREATE TABLE grade_sheet_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sheet_id BIGINT UNSIGNED NOT NULL,
    actor_id BIGINT UNSIGNED NOT NULL,
    action_type ENUM('SUBMIT','RETURN','PUBLISH') NOT NULL,
    opinion VARCHAR(500),
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_grade_sheet_log_time (sheet_id, acted_at, log_id),
    CONSTRAINT fk_grade_sheet_log_sheet FOREIGN KEY (sheet_id) REFERENCES grade_sheet (sheet_id),
    CONSTRAINT fk_grade_sheet_log_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB;

-- 保持考试成绩更正接口的请求、审批和改分履历。
CREATE TABLE request (
    request_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    applicant_id BIGINT UNSIGNED NOT NULL,
    request_type ENUM('GRADE_CORRECTION') NOT NULL,
    state ENUM('PENDING','IN_REVIEW','APPROVED','REJECTED') NOT NULL DEFAULT 'PENDING',
    reason VARCHAR(500) NOT NULL,
    requested_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_request_queue (state, requested_at, request_id),
    CONSTRAINT fk_grade_request_applicant FOREIGN KEY (applicant_id) REFERENCES user_account (account_id),
    CONSTRAINT ck_grade_request_reason CHECK (CHAR_LENGTH(TRIM(reason)) > 0)
) ENGINE=InnoDB;

CREATE TABLE correction_req (
    request_id BIGINT UNSIGNED PRIMARY KEY,
    grade_id BIGINT UNSIGNED NOT NULL,
    expected_version INT UNSIGNED NOT NULL CHECK (expected_version > 0),
    old_snapshot JSON NOT NULL,
    proposed_snapshot JSON NOT NULL,
    CONSTRAINT fk_correction_request FOREIGN KEY (request_id) REFERENCES request (request_id),
    CONSTRAINT fk_correction_grade FOREIGN KEY (grade_id) REFERENCES grade (grade_id)
) ENGINE=InnoDB;

CREATE TABLE approval_log (
    approval_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    request_id BIGINT UNSIGNED NOT NULL,
    actor_id BIGINT UNSIGNED NOT NULL,
    action_type ENUM('APPROVE','REJECT') NOT NULL,
    opinion VARCHAR(500),
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_approval_request_time (request_id, acted_at, approval_id),
    CONSTRAINT fk_grade_approval_request FOREIGN KEY (request_id) REFERENCES request (request_id),
    CONSTRAINT fk_grade_approval_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id)
) ENGINE=InnoDB;

CREATE TABLE grade_log (
    log_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    grade_id BIGINT UNSIGNED NOT NULL,
    correction_request_id BIGINT UNSIGNED NOT NULL,
    actor_id BIGINT UNSIGNED NOT NULL,
    old_version INT UNSIGNED NOT NULL,
    new_version INT UNSIGNED NOT NULL,
    old_snapshot JSON NOT NULL,
    new_snapshot JSON NOT NULL,
    acted_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    UNIQUE KEY uq_grade_log_correction (correction_request_id),
    UNIQUE KEY uq_grade_log_version (grade_id, new_version),
    CONSTRAINT fk_grade_log_grade FOREIGN KEY (grade_id) REFERENCES grade (grade_id),
    CONSTRAINT fk_grade_log_correction FOREIGN KEY (correction_request_id) REFERENCES correction_req (request_id),
    CONSTRAINT fk_grade_log_actor FOREIGN KEY (actor_id) REFERENCES user_account (account_id),
    CONSTRAINT ck_grade_log_version CHECK (old_version > 0 AND new_version = old_version + 1)
) ENGINE=InnoDB;

-- 由正式评教模块提供仍需完成评教的 (student_no, term_code)；当前主干暂无该数据。
CREATE VIEW v_exam_grade_visibility_block AS
SELECT s.student_no, t.term_code
FROM student AS s CROSS JOIN term AS t
WHERE FALSE;

CREATE VIEW v_student_grade AS
SELECT e.student_no, c.course_code, c.course_name,
       s.term_code AS course_term, w.term_code AS grade_term, w.attempt_kind,
       g.grade_id, g.total_score, g.level_code, g.grade_flag, g.gpa_snapshot,
       g.credits_snapshot, g.hours_snapshot, g.nature_snapshot,
       COALESCE(r.passed, 0) AS passed,
       COALESCE(g.total_score, r.comparable_score) AS comparison_score,
       sh.published_at,
       CASE WHEN x.attempt_kind='FOLLOW_UP' AND d.enrollment_id IS NULL
            THEN 'MAKEUP' ELSE g.grade_flag END AS score_mark
FROM grade AS g
JOIN grade_sheet AS sh ON sh.sheet_id=g.sheet_id
JOIN grade_input_window AS w ON w.window_id=sh.window_id
JOIN enrollment AS e ON e.enrollment_id=g.enrollment_id
JOIN teaching_section AS s ON s.section_id=e.section_id
JOIN course AS c ON c.course_code=s.course_code
LEFT JOIN gpa_rule AS r ON r.rule_id=g.rule_id AND r.scale_id=sh.scale_id
LEFT JOIN exam AS x ON x.exam_id=sh.exam_id
LEFT JOIN deferral_req AS d ON d.enrollment_id=g.enrollment_id AND d.exam_period=x.exam_period
    AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
WHERE sh.state='PUBLISHED'
  AND e.state IN ('ENROLLED','COMPLETED')
  AND (
      sh.section_id=s.section_id OR
      (x.state='PUBLISHED' AND EXISTS (
          SELECT 1 FROM exam_candidate AS k WHERE k.exam_id=sh.exam_id AND k.enrollment_id=g.enrollment_id
      ))
  )
  AND NOT EXISTS (
      SELECT 1 FROM v_exam_grade_visibility_block AS b
      WHERE b.student_no=e.student_no AND b.term_code=s.term_code
  );
