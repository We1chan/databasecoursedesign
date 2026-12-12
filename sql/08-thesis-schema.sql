-- 毕业设计依赖 v2 公共学生和教师表。
CREATE TABLE graduation_topic (
    topic_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    teacher_no VARCHAR(20) NOT NULL,
    title VARCHAR(200) NOT NULL,
    description VARCHAR(2000) NOT NULL DEFAULT '',
    created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    KEY ix_graduation_topic_teacher (teacher_no, topic_id),
    FOREIGN KEY (teacher_no) REFERENCES teacher (teacher_no),
    CHECK (CHAR_LENGTH(TRIM(title)) > 0)
) ENGINE=InnoDB;

CREATE TABLE graduation_selection (
    selection_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    student_no CHAR(10) NOT NULL,
    topic_id BIGINT UNSIGNED NOT NULL,
    advisor_no VARCHAR(20) NOT NULL,
    confirmation_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    task_doc VARCHAR(2048),
    proposal VARCHAR(2048),
    midterm_check VARCHAR(2048),
    defense_record VARCHAR(2048),
    thesis VARCHAR(2048),
    defense_score DECIMAL(5,2),
    confirmed_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    UNIQUE KEY uq_graduation_student (student_no),
    UNIQUE KEY uq_graduation_confirmation (confirmation_id),
    KEY ix_graduation_advisor (advisor_no, selection_id),
    FOREIGN KEY (student_no) REFERENCES student (student_no),
    FOREIGN KEY (topic_id) REFERENCES graduation_topic (topic_id),
    FOREIGN KEY (advisor_no) REFERENCES teacher (teacher_no),
    CHECK (defense_score BETWEEN 0 AND 100)
) ENGINE=InnoDB;

CREATE TABLE graduation_change (
    change_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    selection_id BIGINT UNSIGNED NOT NULL,
    from_topic_id BIGINT UNSIGNED NOT NULL,
    to_topic_id BIGINT UNSIGNED NOT NULL,
    from_advisor_no VARCHAR(20) NOT NULL,
    to_advisor_no VARCHAR(20) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    state ENUM('PENDING','APPROVED','REJECTED','CLOSED') NOT NULL DEFAULT 'PENDING',
    from_vote ENUM('APPROVE','REJECT'),
    to_vote ENUM('APPROVE','REJECT'),
    from_voted_at DATETIME(3),
    to_voted_at DATETIME(3),
    requested_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    resolved_at DATETIME(3),
    resolution_reason VARCHAR(100),
    archived_materials JSON,
    pending_selection_id BIGINT UNSIGNED GENERATED ALWAYS AS
        (CASE WHEN state='PENDING' THEN selection_id END) STORED,
    UNIQUE KEY uq_graduation_pending_change (pending_selection_id),
    KEY ix_graduation_change_selection (selection_id, change_id),
    KEY ix_graduation_change_from (from_advisor_no, state, change_id),
    KEY ix_graduation_change_to (to_advisor_no, state, change_id),
    FOREIGN KEY (selection_id) REFERENCES graduation_selection (selection_id),
    FOREIGN KEY (from_topic_id) REFERENCES graduation_topic (topic_id),
    FOREIGN KEY (to_topic_id) REFERENCES graduation_topic (topic_id),
    FOREIGN KEY (from_advisor_no) REFERENCES teacher (teacher_no),
    FOREIGN KEY (to_advisor_no) REFERENCES teacher (teacher_no),
    CONSTRAINT ck_graduation_from_vote_time CHECK ((from_vote IS NULL) = (from_voted_at IS NULL)),
    CONSTRAINT ck_graduation_to_vote_time CHECK ((to_vote IS NULL) = (to_voted_at IS NULL)),
    CHECK (from_topic_id <> to_topic_id OR from_advisor_no <> to_advisor_no)
) ENGINE=InnoDB;
