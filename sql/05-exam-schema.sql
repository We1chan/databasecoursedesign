-- v2 排考四表。先部署公共表、课程管理和正式选课表。
-- 场次归属原开课学期和课程，同一范围内的教学班共用场次。
SET NAMES utf8mb4;

CREATE TABLE exam (
    exam_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    term_code CHAR(11) NOT NULL COMMENT '原开课学期',
    course_code VARCHAR(20) NOT NULL COMMENT '开课课程',
    exam_period ENUM('BEGINNING', 'MIDTERM', 'FINAL') NOT NULL,
    -- 补缓考共用场次。缓考或补考是考生参加这场考试的类别。
    attempt_kind ENUM('REGULAR', 'FOLLOW_UP') NOT NULL,
    starts_at DATETIME(3) NOT NULL,
    ends_at DATETIME(3) NOT NULL,
    state ENUM('DRAFT', 'PUBLISHED', 'CANCELLED') NOT NULL DEFAULT 'DRAFT',
    -- 取消场次保留历史，NULL 不参与有效场次的唯一限制。
    active_guard TINYINT GENERATED ALWAYS AS (IF(state <> 'CANCELLED', 1, NULL)) VIRTUAL,
    UNIQUE KEY uq_exam_active_scope (term_code, course_code, exam_period, attempt_kind, active_guard),
    CONSTRAINT fk_exam_term FOREIGN KEY (term_code) REFERENCES term (term_code),
    CONSTRAINT fk_exam_course FOREIGN KEY (course_code) REFERENCES course (course_code),
    CONSTRAINT ck_exam_time_order CHECK (ends_at > starts_at)
) ENGINE=InnoDB;

CREATE TABLE exam_candidate (
    exam_id BIGINT UNSIGNED NOT NULL,
    enrollment_id BIGINT UNSIGNED NOT NULL,
    room_code VARCHAR(24) NOT NULL,
    PRIMARY KEY (exam_id, enrollment_id),
    KEY ix_exam_candidate_enrollment (enrollment_id),
    KEY ix_exam_candidate_room (room_code, exam_id),
    FOREIGN KEY (exam_id) REFERENCES exam (exam_id),
    FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    FOREIGN KEY (room_code) REFERENCES classroom (room_code)
) ENGINE=InnoDB;

CREATE TABLE invigilation (
    exam_id BIGINT UNSIGNED NOT NULL,
    teacher_no VARCHAR(20) NOT NULL,
    room_code VARCHAR(24) NOT NULL,
    -- 同间考场可有多位监考老师。一位老师在同一场最多监考一间。
    PRIMARY KEY (exam_id, teacher_no),
    KEY ix_invigilation_teacher (teacher_no, exam_id),
    KEY ix_invigilation_room (room_code),
    FOREIGN KEY (exam_id) REFERENCES exam (exam_id),
    FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no),
    FOREIGN KEY (room_code) REFERENCES classroom (room_code)
) ENGINE=InnoDB;

CREATE TABLE deferral_req (
    enrollment_id BIGINT UNSIGNED NOT NULL,
    exam_period ENUM('BEGINNING', 'MIDTERM', 'FINAL') NOT NULL,
    reason VARCHAR(500) NOT NULL,
    evidence_ref VARCHAR(250) NOT NULL,
    requested_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    state ENUM('PENDING', 'APPROVED', 'REJECTED') NOT NULL DEFAULT 'PENDING',
    reviewed_by BIGINT UNSIGNED NULL,
    reviewed_at DATETIME(3) NULL,
    review_opinion VARCHAR(500) NULL,
    PRIMARY KEY (enrollment_id, exam_period),
    KEY ix_deferral_queue (state, requested_at),
    FOREIGN KEY (enrollment_id) REFERENCES enrollment (enrollment_id),
    FOREIGN KEY (reviewed_by) REFERENCES user_account (account_id),
    CONSTRAINT ck_deferral_material CHECK (
        REGEXP_LIKE(reason, '[^[:space:]]') AND REGEXP_LIKE(evidence_ref, '[^[:space:]]')
    ),
    CONSTRAINT ck_deferral_review CHECK (
        (state = 'PENDING' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_opinion IS NULL)
        OR (state IN ('APPROVED', 'REJECTED') AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL
            AND reviewed_at >= requested_at)
    )
) ENGINE=InnoDB;

DELIMITER $$

CREATE PROCEDURE sp_exam_check_candidate_scope(
    IN p_exam_id BIGINT UNSIGNED,
    IN p_enrollment_id BIGINT UNSIGNED
)
BEGIN
    DECLARE v_scope_matches BOOLEAN DEFAULT TRUE;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_scope_matches = TRUE;

    -- 缺失的场次或选课由外键拦截。锁定读防止校验期间教学班变更归属。
    SELECT x.term_code = s.term_code AND x.course_code = s.course_code
      INTO v_scope_matches
      FROM exam x
      JOIN enrollment e ON e.enrollment_id = p_enrollment_id
      JOIN teaching_section s ON s.section_id = e.section_id
     WHERE x.exam_id = p_exam_id
     FOR SHARE;

    IF NOT v_scope_matches THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_CANDIDATE_SCOPE_MISMATCH';
    END IF;
END$$

CREATE TRIGGER trg_exam_candidate_scope_insert
BEFORE INSERT ON exam_candidate FOR EACH ROW
BEGIN
    CALL sp_exam_check_candidate_scope(NEW.exam_id, NEW.enrollment_id);
END$$

CREATE TRIGGER trg_exam_candidate_scope_update
BEFORE UPDATE ON exam_candidate FOR EACH ROW
BEGIN
    IF NEW.exam_id <> OLD.exam_id OR NEW.enrollment_id <> OLD.enrollment_id THEN
        CALL sp_exam_check_candidate_scope(NEW.exam_id, NEW.enrollment_id);
    END IF;
END$$

CREATE TRIGGER trg_exam_scope_update
BEFORE UPDATE ON exam FOR EACH ROW
BEGIN
    IF NEW.term_code <> OLD.term_code OR NEW.course_code <> OLD.course_code THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_SCOPE_IMMUTABLE';
    END IF;
END$$

CREATE TRIGGER trg_exam_section_scope_update
BEFORE UPDATE ON teaching_section FOR EACH ROW FOLLOWS trg_ts_before_update
BEGIN
    IF NEW.term_code <> OLD.term_code OR NEW.course_code <> OLD.course_code THEN
        IF EXISTS (
            SELECT 1 FROM enrollment e JOIN exam_candidate k USING (enrollment_id)
            WHERE e.section_id = OLD.section_id
            FOR SHARE
        ) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_SECTION_SCOPE_LOCKED';
        END IF;
    END IF;
END$$

DELIMITER ;
