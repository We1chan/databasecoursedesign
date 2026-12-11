-- Install after the v2 course routines and 05-exam-schema.sql.
SET NAMES utf8mb4;

-- These definitions can be reapplied to a database that already has exam tables.
DROP TRIGGER IF EXISTS trg_exam_course_schedule_insert;
DROP TRIGGER IF EXISTS trg_exam_course_schedule_update;
DROP TRIGGER IF EXISTS trg_exam_enrollment_insert;
DROP TRIGGER IF EXISTS trg_exam_enrollment_update;
DROP PROCEDURE IF EXISTS sp_exam_guard_course_schedule;
DROP PROCEDURE IF EXISTS sp_exam_guard_enrollment;
DROP PROCEDURE IF EXISTS sp_exam_lock_calendar;
DROP FUNCTION IF EXISTS fn_exam_teaching_overlap;

DELIMITER $$

-- term.start_date is the Monday of week 1. Resolve each selected week to the
-- interval from the first period's start through the last period's end.
CREATE FUNCTION fn_exam_teaching_overlap(
    p_exam_start DATETIME(3),
    p_exam_end DATETIME(3),
    p_term_start DATE,
    p_week_count TINYINT UNSIGNED,
    p_day_of_week TINYINT UNSIGNED,
    p_week_mask INT UNSIGNED,
    p_lesson_start TIME,
    p_lesson_end TIME
)
RETURNS BOOLEAN
DETERMINISTIC NO SQL
BEGIN
    DECLARE v_week TINYINT UNSIGNED DEFAULT 1;
    DECLARE v_lesson_date DATE;

    WHILE v_week <= p_week_count DO
        IF (p_week_mask & (1 << (v_week - 1))) <> 0 THEN
            SET v_lesson_date = DATE_ADD(p_term_start, INTERVAL ((v_week - 1) * 7 + p_day_of_week - 1) DAY);
            IF TIMESTAMP(v_lesson_date, p_lesson_start) < p_exam_end
               AND TIMESTAMP(v_lesson_date, p_lesson_end) > p_exam_start THEN
                RETURN TRUE;
            END IF;
        END IF;
        SET v_week = v_week + 1;
    END WHILE;

    RETURN FALSE;
END$$

-- Exam API writers lock the same calendar rows in primary-key order. A
-- locking read inside the guards sees commits made after an older snapshot.
CREATE PROCEDURE sp_exam_lock_calendar()
BEGIN
    DECLARE v_terms BIGINT UNSIGNED;
    SELECT COUNT(*) INTO v_terms FROM term FORCE INDEX (PRIMARY) FOR UPDATE;
END$$

CREATE PROCEDURE sp_exam_guard_course_schedule(
    IN p_section_id BIGINT UNSIGNED,
    IN p_term_code CHAR(11),
    IN p_teacher_no VARCHAR(20),
    IN p_room_code VARCHAR(24),
    IN p_day_of_week TINYINT UNSIGNED,
    IN p_start_period TINYINT UNSIGNED,
    IN p_end_period TINYINT UNSIGNED,
    IN p_week_mask INT UNSIGNED
)
BEGIN
    CALL sp_exam_lock_calendar();

    IF EXISTS (
        SELECT 1
        FROM exam x
        JOIN teaching_section s ON s.section_id = p_section_id AND s.term_code = p_term_code
        JOIN term t ON t.term_code = s.term_code
        JOIN period_time p1 ON p1.period_no = p_start_period
        JOIN period_time p2 ON p2.period_no = p_end_period
        WHERE x.exam_period IN ('MIDTERM', 'FINAL') AND x.state <> 'CANCELLED'
          AND s.status <> 'CANCELLED'
          AND (EXISTS (
              SELECT 1 FROM exam_candidate k
              WHERE k.exam_id = x.exam_id AND k.room_code = p_room_code
              FOR SHARE
          ) OR EXISTS (
              SELECT 1 FROM exam_candidate k JOIN enrollment candidate USING (enrollment_id)
              JOIN enrollment attendee USING (student_no)
              WHERE k.exam_id = x.exam_id AND attendee.section_id = p_section_id
                AND attendee.state = 'ENROLLED' AND NOT attendee.is_exempt
              FOR SHARE
          ) OR EXISTS (
              SELECT 1 FROM invigilation i
              WHERE i.exam_id = x.exam_id AND i.teacher_no = p_teacher_no
              FOR SHARE
          ))
          AND fn_exam_teaching_overlap(x.starts_at, x.ends_at, t.start_date, t.week_count,
                  p_day_of_week, p_week_mask, p1.start_time, p2.end_time)
        FOR SHARE
    ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_TEACHING_CONFLICT';
    END IF;
END$$

CREATE PROCEDURE sp_exam_guard_enrollment(
    IN p_section_id BIGINT UNSIGNED,
    IN p_student_no CHAR(10)
)
BEGIN
    CALL sp_exam_lock_calendar();

    IF EXISTS (
        SELECT 1
        FROM enrollment candidate
        JOIN exam_candidate k USING (enrollment_id)
        JOIN exam x USING (exam_id)
        JOIN course_schedule lesson ON lesson.section_id = p_section_id
        JOIN teaching_section s ON s.section_id = lesson.section_id
        JOIN term t ON t.term_code = lesson.term_code
        JOIN period_time p1 ON p1.period_no = lesson.start_period
        JOIN period_time p2 ON p2.period_no = lesson.end_period
        WHERE candidate.student_no = p_student_no
          AND x.exam_period IN ('MIDTERM', 'FINAL') AND x.state <> 'CANCELLED'
          AND lesson.status = 'ACTIVE' AND s.status <> 'CANCELLED'
          AND fn_exam_teaching_overlap(x.starts_at, x.ends_at, t.start_date, t.week_count,
                  lesson.day_of_week, lesson.week_mask, p1.start_time, p2.end_time)
        FOR SHARE
    ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_TEACHING_CONFLICT';
    END IF;
END$$

CREATE TRIGGER trg_exam_course_schedule_insert
BEFORE INSERT ON course_schedule FOR EACH ROW FOLLOWS trg_cs_before_insert
BEGIN
    IF NEW.status = 'ACTIVE' THEN
        CALL sp_exam_guard_course_schedule(
            NEW.section_id, NEW.term_code, NEW.teacher_no, NEW.room_code,
            NEW.day_of_week, NEW.start_period, NEW.end_period, NEW.week_mask
        );
    END IF;
END$$

CREATE TRIGGER trg_exam_course_schedule_update
BEFORE UPDATE ON course_schedule FOR EACH ROW FOLLOWS trg_cs_before_update
BEGIN
    IF NEW.status = 'ACTIVE' AND (
        OLD.status <> 'ACTIVE'
        OR OLD.section_id <> NEW.section_id OR OLD.term_code <> NEW.term_code
        OR OLD.teacher_no <> NEW.teacher_no OR OLD.room_code <> NEW.room_code
        OR OLD.day_of_week <> NEW.day_of_week
        OR OLD.start_period <> NEW.start_period OR OLD.end_period <> NEW.end_period
        OR (NEW.week_mask & ~OLD.week_mask) <> 0
    ) THEN
        CALL sp_exam_guard_course_schedule(
            NEW.section_id, NEW.term_code, NEW.teacher_no, NEW.room_code,
            NEW.day_of_week, NEW.start_period, NEW.end_period, NEW.week_mask
        );
    END IF;
END$$

CREATE TRIGGER trg_exam_enrollment_insert
BEFORE INSERT ON enrollment FOR EACH ROW
BEGIN
    IF NEW.state = 'ENROLLED' AND NOT NEW.is_exempt THEN
        CALL sp_exam_guard_enrollment(NEW.section_id, NEW.student_no);
    END IF;
END$$

CREATE TRIGGER trg_exam_enrollment_update
BEFORE UPDATE ON enrollment FOR EACH ROW
BEGIN
    -- The selected student and original section are historical once used by an exam.
    IF OLD.section_id <> NEW.section_id OR OLD.student_no <> NEW.student_no THEN
        CALL sp_exam_lock_calendar();
        IF EXISTS (
            SELECT 1 FROM exam_candidate WHERE enrollment_id = OLD.enrollment_id FOR SHARE
        ) OR EXISTS (
            SELECT 1 FROM deferral_req WHERE enrollment_id = OLD.enrollment_id FOR SHARE
        ) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'EXAM_ENROLLMENT_SCOPE_FIXED';
        END IF;
    END IF;

    IF NEW.state = 'ENROLLED' AND NOT NEW.is_exempt AND (
        OLD.state <> 'ENROLLED' OR OLD.is_exempt
        OR OLD.section_id <> NEW.section_id OR OLD.student_no <> NEW.student_no
    ) THEN
        CALL sp_exam_guard_enrollment(NEW.section_id, NEW.student_no);
    END IF;
END$$

DELIMITER ;
