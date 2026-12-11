-- Install after 05-exam-conflicts.sql.
SET NAMES utf8mb4;

DELIMITER $$

CREATE TRIGGER trg_exam_enrollment_withdrawal
BEFORE UPDATE ON enrollment FOR EACH ROW FOLLOWS trg_exam_enrollment_update
BEGIN
    DECLARE v_start_date DATE;
    DECLARE v_offering_kind VARCHAR(16);
    DECLARE v_course_attr VARCHAR(16);
    DECLARE v_bind_type VARCHAR(16);

    IF OLD.state IN ('ENROLLED', 'COMPLETED') AND NEW.state = 'DROPPED' THEN
        SELECT t.start_date, ts.offering_kind, pc.course_attr, sc.bind_type
          INTO v_start_date, v_offering_kind, v_course_attr, v_bind_type
          FROM teaching_section ts
          JOIN term t ON t.term_code = ts.term_code
          JOIN student st ON st.student_no = OLD.student_no
          JOIN admin_class ac ON ac.class_no = st.class_no
          LEFT JOIN program p ON p.major_code = ac.major_code AND p.entry_year = ac.entry_year
          LEFT JOIN program_course pc ON pc.program_id = p.program_id AND pc.course_code = ts.course_code
          LEFT JOIN section_class sc ON sc.section_id = ts.section_id AND sc.class_no = ac.class_no
         WHERE ts.section_id = OLD.section_id;

        IF v_course_attr = 'REQUIRED' OR v_bind_type = 'MANDATORY' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ENROLLMENT_REQUIRED_CANNOT_DROP';
        END IF;

        IF v_offering_kind <> 'PUBLIC_ELECTIVE'
           AND COALESCE(v_course_attr, '') NOT IN ('ELECTIVE', 'FREE_ELECTIVE') THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ENROLLMENT_DROP_COURSE_TYPE_UNKNOWN';
        END IF;

        -- start_date is the Monday of teaching week 1. Convert the week 3
        -- boundary from Beijing midnight (UTC+8) before comparing it to UTC.
        IF UTC_TIMESTAMP(3) >= TIMESTAMP(DATE_ADD(v_start_date, INTERVAL 14 DAY)) - INTERVAL 8 HOUR THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'ENROLLMENT_DROP_DEADLINE_PASSED';
        END IF;
    END IF;
END$$

DELIMITER ;
