-- MySQL 8.0 / InnoDB。适用于全新建库，依赖 enrollment、classroom、teacher、user_account 已建好。
-- 本文件只定义考试模块四表。课程编号须由上游保证跨学期不复用。
SET NAMES utf8mb4;

CREATE TABLE exam (
    exam_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    exam_period ENUM('BEGINNING', 'MIDTERM', 'FINAL') NOT NULL,
    -- 补缓考共用场次。缓考或补考是考生参加这场考试的类别。
    attempt_kind ENUM('REGULAR', 'FOLLOW_UP') NOT NULL,
    starts_at DATETIME(3) NOT NULL,
    ends_at DATETIME(3) NOT NULL,
    state ENUM('DRAFT', 'PUBLISHED', 'CANCELLED') NOT NULL DEFAULT 'DRAFT',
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
