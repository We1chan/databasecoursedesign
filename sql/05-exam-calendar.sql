-- Final exams use the actual end of normal teaching in the original term.
SET NAMES utf8mb4;

ALTER TABLE term
    ADD COLUMN normal_teaching_ends_on DATE NULL COMMENT '正常教学最后一日，NULL 表示从开学周起连续16周',
    ADD COLUMN final_grade_correction_closes_at DATETIME(3) NULL COMMENT '原学期期末正考成绩更正截止时间（北京时间）',
    ADD CONSTRAINT ck_term_teaching_end CHECK (normal_teaching_ends_on >= start_date);

DELIMITER $$

CREATE FUNCTION fn_final_exam_opens_on(p_term_start DATE, p_teaching_end DATE)
RETURNS DATE DETERMINISTIC NO SQL
RETURN COALESCE(DATE_ADD(p_teaching_end, INTERVAL 1 DAY), DATE_ADD(p_term_start, INTERVAL 16 WEEK))$$

DELIMITER ;

CREATE VIEW v_final_exam_window AS
SELECT term_code,
       TIMESTAMP(fn_final_exam_opens_on(start_date, normal_teaching_ends_on)) AS opens_at,
       TIMESTAMP(DATE_ADD(fn_final_exam_opens_on(start_date, normal_teaching_ends_on), INTERVAL 14 DAY)) AS closes_at
FROM term;

DELIMITER $$

CREATE PROCEDURE sp_exam_check_candidate_final_window(
    IN p_exam_id BIGINT UNSIGNED,
    IN p_enrollment_id BIGINT UNSIGNED
)
BEGIN
    IF EXISTS (
        SELECT 1 FROM exam x
        JOIN enrollment e ON e.enrollment_id = p_enrollment_id
        JOIN teaching_section s USING (section_id)
        JOIN v_final_exam_window w ON w.term_code = s.term_code
        WHERE x.exam_id = p_exam_id AND x.exam_period = 'FINAL'
          AND x.attempt_kind = 'REGULAR' AND x.state <> 'CANCELLED'
          AND (x.starts_at < w.opens_at OR x.ends_at > w.closes_at)
    ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'FINAL_OUTSIDE_EXAM_WEEKS';
    END IF;
END$$

CREATE TRIGGER trg_exam_candidate_final_window_insert
BEFORE INSERT ON exam_candidate FOR EACH ROW
BEGIN
    CALL sp_exam_check_candidate_final_window(NEW.exam_id, NEW.enrollment_id);
END$$

CREATE TRIGGER trg_exam_candidate_final_window_update
BEFORE UPDATE ON exam_candidate FOR EACH ROW
BEGIN
    IF NEW.exam_id <> OLD.exam_id OR NEW.enrollment_id <> OLD.enrollment_id THEN
        CALL sp_exam_check_candidate_final_window(NEW.exam_id, NEW.enrollment_id);
    END IF;
END$$

CREATE TRIGGER trg_exam_final_window_update
BEFORE UPDATE ON exam FOR EACH ROW
BEGIN
    IF NEW.exam_period = 'FINAL' AND NEW.attempt_kind = 'REGULAR' AND NEW.state <> 'CANCELLED'
       AND (NEW.starts_at <> OLD.starts_at OR NEW.ends_at <> OLD.ends_at
            OR NEW.exam_period <> OLD.exam_period OR NEW.attempt_kind <> OLD.attempt_kind
            OR (NEW.state = 'PUBLISHED' AND OLD.state <> 'PUBLISHED'))
       AND EXISTS (
           SELECT 1 FROM exam_candidate k JOIN enrollment e USING (enrollment_id)
           JOIN teaching_section s USING (section_id)
           JOIN v_final_exam_window w ON w.term_code = s.term_code
           WHERE k.exam_id = OLD.exam_id AND (NEW.starts_at < w.opens_at OR NEW.ends_at > w.closes_at)
       ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'FINAL_OUTSIDE_EXAM_WEEKS';
    END IF;
END$$

CREATE TRIGGER trg_term_final_window_update
BEFORE UPDATE ON term FOR EACH ROW
BEGIN
    DECLARE v_opens DATE;
    SET v_opens = fn_final_exam_opens_on(NEW.start_date, NEW.normal_teaching_ends_on);
    IF v_opens <> fn_final_exam_opens_on(OLD.start_date, OLD.normal_teaching_ends_on)
       AND EXISTS (
           SELECT 1 FROM teaching_section s JOIN enrollment e USING (section_id)
           JOIN exam_candidate k USING (enrollment_id) JOIN exam x USING (exam_id)
           WHERE s.term_code = OLD.term_code AND x.exam_period = 'FINAL'
             AND x.attempt_kind = 'REGULAR' AND x.state <> 'CANCELLED'
             AND (x.starts_at < v_opens OR x.ends_at > DATE_ADD(v_opens, INTERVAL 14 DAY))
       ) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'TERM_CALENDAR_CONFLICTS_WITH_FINAL_EXAMS';
    END IF;
END$$

DELIMITER ;
