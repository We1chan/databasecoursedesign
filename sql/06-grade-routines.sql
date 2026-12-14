-- ============================================================================
-- 教务系统 v2 正式主干｜06 成绩管理模块：函数、触发器与业务存储过程
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   1. fn_calc_bupt_gpa：实现北邮本科真实四分制 GPA 公式
--      百分制 >= 60：4.0 - 3 * (100 - score)^2 / 1600（如 89 分 -> 3.77），< 60 为 0；
--      五级制：优 4.00 / 良 3.50 / 中 2.50 / 及格 1.50 / 不及格 0.00；
--      二级制：合格 3.00 / 不合格 0.00；缺考/违纪/舞弊/缓考一律 0.00。
--   2. 底层触发器：校验有效选课、section_teacher.can_enter_score=1 录分权、
--      已提交成绩防直接篡改（仅允许 sp_approve_grade_change 授权通道改分）、
--      以及 grade_change_log 永久不可篡改。
--   3. 业务存储过程：单事务完成录分/提交、学生查卷复核、教师更正申请与教务审批生效。
-- ============================================================================

SET NAMES utf8mb4;

DELIMITER $$

-- ----------------------------------------------------------------------------
-- 一、北邮 GPA 与及格判定工具函数
-- ----------------------------------------------------------------------------

DROP FUNCTION IF EXISTS fn_calc_bupt_gpa$$
CREATE FUNCTION fn_calc_bupt_gpa(
    p_mode  VARCHAR(16),
    p_score DECIMAL(5,2),
    p_level VARCHAR(16),
    p_flag  VARCHAR(16)
) RETURNS DECIMAL(3,2)
DETERMINISTIC
BEGIN
    IF p_flag <> 'NORMAL' THEN
        RETURN 0.00;
    END IF;

    IF p_mode = 'PERCENT' THEN
        IF p_score IS NULL OR p_score < 60.00 THEN
            RETURN 0.00;
        END IF;
        RETURN ROUND(4.00 - 3.0 * POW(100.00 - p_score, 2) / 1600.0, 2);
    ELSEIF p_mode = 'FIVE_LEVEL' THEN
        RETURN CASE p_level
            WHEN 'EXCELLENT' THEN 4.00
            WHEN 'GOOD'      THEN 3.50
            WHEN 'MEDIUM'    THEN 2.50
            WHEN 'PASS'      THEN 1.50
            ELSE 0.00
        END;
    ELSEIF p_mode = 'TWO_LEVEL' THEN
        RETURN IF(p_level = 'QUALIFIED', 3.00, 0.00);
    END IF;

    RETURN 0.00;
END$$

DROP FUNCTION IF EXISTS fn_grade_is_passed$$
CREATE FUNCTION fn_grade_is_passed(
    p_mode  VARCHAR(16),
    p_score DECIMAL(5,2),
    p_level VARCHAR(16),
    p_flag  VARCHAR(16)
) RETURNS TINYINT
DETERMINISTIC
BEGIN
    IF p_flag <> 'NORMAL' THEN
        RETURN 0;
    END IF;

    IF p_mode = 'PERCENT' THEN
        RETURN IF(p_score IS NOT NULL AND p_score >= 60.00, 1, 0);
    ELSEIF p_mode = 'FIVE_LEVEL' THEN
        RETURN IF(p_level IN ('EXCELLENT','GOOD','MEDIUM','PASS'), 1, 0);
    ELSEIF p_mode = 'TWO_LEVEL' THEN
        RETURN IF(p_level = 'QUALIFIED', 1, 0);
    END IF;

    RETURN 0;
END$$

-- ----------------------------------------------------------------------------
-- 二、底层数据库防线触发器
-- ----------------------------------------------------------------------------

DROP TRIGGER IF EXISTS trg_grade_bi$$
CREATE TRIGGER trg_grade_bi
BEFORE INSERT ON grade
FOR EACH ROW
BEGIN
    DECLARE v_section_id   BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_enroll_state VARCHAR(16)     DEFAULT NULL;
    DECLARE v_can_enter    TINYINT         DEFAULT NULL;

    SELECT section_id, state
      INTO v_section_id, v_enroll_state
      FROM enrollment
     WHERE enrollment_id = NEW.enrollment_id;

    IF v_enroll_state IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：未找到对应的选课记录';
    END IF;

    IF v_enroll_state NOT IN ('ENROLLED', 'COMPLETED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：该选课记录已退选，禁止录入成绩';
    END IF;

    SELECT can_enter_score
      INTO v_can_enter
      FROM section_teacher
     WHERE section_id = v_section_id
       AND teacher_no = NEW.entered_by;

    IF v_can_enter IS NULL OR v_can_enter <> 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：该教师非本教学班授权录分教师（can_enter_score=1）';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_grade_bu$$
CREATE TRIGGER trg_grade_bu
BEFORE UPDATE ON grade
FOR EACH ROW
BEGIN
    DECLARE v_section_id BIGINT UNSIGNED;
    DECLARE v_can_enter  TINYINT;

    IF OLD.enrollment_id <> NEW.enrollment_id
       OR OLD.exam_type <> NEW.exam_type
       OR OLD.attempt_no <> NEW.attempt_no THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：禁止修改成绩归属选课或考试性质';
    END IF;

    -- 已提交成绩严禁绕过更正审批直接修改
    IF OLD.status = 'SUBMITTED' AND COALESCE(@allow_grade_correction, 0) <> 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：已提交成绩禁止直接修改，必须走教师更正申请与教务审批流程';
    END IF;

    IF NEW.entered_by <> OLD.entered_by THEN
        SELECT section_id INTO v_section_id FROM enrollment WHERE enrollment_id = NEW.enrollment_id;
        SELECT can_enter_score INTO v_can_enter
          FROM section_teacher
         WHERE section_id = v_section_id AND teacher_no = NEW.entered_by;
        IF v_can_enter IS NULL OR v_can_enter <> 1 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '成绩拦截：新录分教师无本教学班录分权限';
        END IF;
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_grade_bd$$
CREATE TRIGGER trg_grade_bd
BEFORE DELETE ON grade
FOR EACH ROW
BEGIN
    IF OLD.status = 'SUBMITTED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：已提交成绩禁止物理删除';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_grade_change_req_bi$$
CREATE TRIGGER trg_grade_change_req_bi
BEFORE INSERT ON grade_change_request
FOR EACH ROW
BEGIN
    DECLARE v_status     VARCHAR(16)     DEFAULT NULL;
    DECLARE v_section_id BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_can_enter  TINYINT         DEFAULT NULL;

    SELECT g.status, e.section_id
      INTO v_status, v_section_id
      FROM grade g
      JOIN enrollment e ON e.enrollment_id = g.enrollment_id
     WHERE g.grade_id = NEW.grade_id;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '更正拦截：成绩记录不存在';
    END IF;

    IF v_status <> 'SUBMITTED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '更正拦截：仅已提交成绩需要走更正申请，草稿成绩可直接修改';
    END IF;

    SELECT can_enter_score
      INTO v_can_enter
      FROM section_teacher
     WHERE section_id = v_section_id
       AND teacher_no = NEW.applicant_teacher_no;

    IF v_can_enter IS NULL OR v_can_enter <> 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '更正拦截：仅本教学班授权录分教师可发起成绩更正申请';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_grade_review_req_bi$$
CREATE TRIGGER trg_grade_review_req_bi
BEFORE INSERT ON grade_review_request
FOR EACH ROW
BEGIN
    DECLARE v_owner  CHAR(10)    DEFAULT NULL;
    DECLARE v_status VARCHAR(16) DEFAULT NULL;

    SELECT e.student_no, g.status
      INTO v_owner, v_status
      FROM grade g
      JOIN enrollment e ON e.enrollment_id = g.enrollment_id
     WHERE g.grade_id = NEW.grade_id;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：成绩记录不存在';
    END IF;

    IF v_status <> 'SUBMITTED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：仅可对已提交成绩发起查卷复核';
    END IF;

    IF v_owner <> NEW.student_no THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：只能对本人成绩发起查卷复核';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_grade_change_log_bu$$
CREATE TRIGGER trg_grade_change_log_bu
BEFORE UPDATE ON grade_change_log
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = '审计拦截：成绩更正追责日志禁止修改';
END$$

DROP TRIGGER IF EXISTS trg_grade_change_log_bd$$
CREATE TRIGGER trg_grade_change_log_bd
BEFORE DELETE ON grade_change_log
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = '审计拦截：成绩更正追责日志禁止删除';
END$$

-- ----------------------------------------------------------------------------
-- 三、核心业务存储过程
-- ----------------------------------------------------------------------------

-- 1. 教师录入/暂存/提交成绩（自动抓取课程学分快照、计算北邮 GPA 与及格标记）
DROP PROCEDURE IF EXISTS sp_upsert_grade$$
CREATE PROCEDURE sp_upsert_grade(
    IN  p_enrollment_id BIGINT UNSIGNED,
    IN  p_exam_type     VARCHAR(16),
    IN  p_attempt_no    TINYINT UNSIGNED,
    IN  p_grading_mode  VARCHAR(16),
    IN  p_regular_score DECIMAL(5,2),
    IN  p_midterm_score DECIMAL(5,2),
    IN  p_final_score   DECIMAL(5,2),
    IN  p_total_score   DECIMAL(5,2),
    IN  p_level_code    VARCHAR(16),
    IN  p_grade_flag    VARCHAR(16),
    IN  p_status        VARCHAR(16),
    IN  p_entered_by    VARCHAR(20),
    OUT o_grade_id      BIGINT UNSIGNED
)
BEGIN
    DECLARE v_credits    DECIMAL(4,2);
    DECLARE v_calc_total DECIMAL(5,2);
    DECLARE v_gpa        DECIMAL(3,2);
    DECLARE v_passed     TINYINT;
    DECLARE v_existing   BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_sub_time   DATETIME(3) DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT c.credits
      INTO v_credits
      FROM enrollment e
      JOIN teaching_section ts ON ts.section_id = e.section_id
      JOIN course c            ON c.course_code = ts.course_code
     WHERE e.enrollment_id = p_enrollment_id
       FOR SHARE;

    IF v_credits IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '成绩拦截：未找到对应选课或课程记录';
    END IF;

    -- 等级制未传数字折算分时按标准折算（方便比较与排序）
    SET v_calc_total = p_total_score;
    IF p_grade_flag = 'NORMAL' AND v_calc_total IS NULL THEN
        IF p_grading_mode = 'FIVE_LEVEL' THEN
            SET v_calc_total = CASE p_level_code
                WHEN 'EXCELLENT' THEN 95.00
                WHEN 'GOOD'      THEN 85.00
                WHEN 'MEDIUM'    THEN 75.00
                WHEN 'PASS'      THEN 65.00
                WHEN 'FAIL'      THEN 50.00
                ELSE NULL
            END;
        ELSEIF p_grading_mode = 'TWO_LEVEL' THEN
            SET v_calc_total = CASE p_level_code
                WHEN 'QUALIFIED'   THEN 80.00
                WHEN 'UNQUALIFIED' THEN 50.00
                ELSE NULL
            END;
        END IF;
    END IF;

    SET v_gpa    = fn_calc_bupt_gpa(p_grading_mode, v_calc_total, p_level_code, p_grade_flag);
    SET v_passed = fn_grade_is_passed(p_grading_mode, v_calc_total, p_level_code, p_grade_flag);
    IF p_status = 'SUBMITTED' THEN
        SET v_sub_time = UTC_TIMESTAMP(3);
    END IF;

    SELECT grade_id
      INTO v_existing
      FROM grade
     WHERE enrollment_id = p_enrollment_id
       AND exam_type     = p_exam_type
       AND attempt_no    = p_attempt_no
       FOR UPDATE;

    IF v_existing IS NULL THEN
        INSERT INTO grade (
            enrollment_id, exam_type, attempt_no, grading_mode,
            regular_score, midterm_score, final_score, total_score,
            level_code, grade_flag, gpa, is_passed, credits_snapshot,
            status, entered_by, submitted_at
        ) VALUES (
            p_enrollment_id, p_exam_type, p_attempt_no, p_grading_mode,
            p_regular_score, p_midterm_score, p_final_score, v_calc_total,
            p_level_code, p_grade_flag, v_gpa, v_passed, v_credits,
            p_status, p_entered_by, v_sub_time
        );
        SET o_grade_id = LAST_INSERT_ID();
    ELSE
        UPDATE grade
           SET grading_mode     = p_grading_mode,
               regular_score    = p_regular_score,
               midterm_score    = p_midterm_score,
               final_score      = p_final_score,
               total_score      = v_calc_total,
               level_code       = p_level_code,
               grade_flag       = p_grade_flag,
               gpa              = v_gpa,
               is_passed        = v_passed,
               credits_snapshot = v_credits,
               status           = p_status,
               entered_by       = p_entered_by,
               submitted_at     = v_sub_time
         WHERE grade_id = v_existing;
        SET o_grade_id = v_existing;
    END IF;

    COMMIT;
END$$

-- 2. 学生发起查卷复核申请
DROP PROCEDURE IF EXISTS sp_submit_grade_review$$
CREATE PROCEDURE sp_submit_grade_review(
    IN  p_grade_id   BIGINT UNSIGNED,
    IN  p_student_no CHAR(10),
    IN  p_reason     VARCHAR(500),
    OUT o_review_id  BIGINT UNSIGNED
)
BEGIN
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;
    INSERT INTO grade_review_request (grade_id, student_no, reason)
    VALUES (p_grade_id, p_student_no, p_reason);
    SET o_review_id = LAST_INSERT_ID();
    COMMIT;
END$$

-- 3. 任课教师处理学生查卷复核
DROP PROCEDURE IF EXISTS sp_handle_grade_review$$
CREATE PROCEDURE sp_handle_grade_review(
    IN p_review_id          BIGINT UNSIGNED,
    IN p_handler_teacher_no VARCHAR(20),
    IN p_decision           VARCHAR(20),
    IN p_reply_opinion      VARCHAR(500)
)
BEGIN
    DECLARE v_status     VARCHAR(20);
    DECLARE v_section_id BIGINT UNSIGNED;
    DECLARE v_can_enter  TINYINT;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_decision NOT IN ('UPHELD', 'NEED_CORRECTION') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：处理结论仅允许 UPHELD 或 NEED_CORRECTION';
    END IF;

    START TRANSACTION;

    SELECT gr.status, e.section_id
      INTO v_status, v_section_id
      FROM grade_review_request gr
      JOIN grade g      ON g.grade_id = gr.grade_id
      JOIN enrollment e ON e.enrollment_id = g.enrollment_id
     WHERE gr.review_id = p_review_id
       FOR UPDATE;

    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：复核申请不存在';
    END IF;
    IF v_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：该复核申请已处理或已撤回';
    END IF;

    SELECT can_enter_score
      INTO v_can_enter
      FROM section_teacher
     WHERE section_id = v_section_id
       AND teacher_no = p_handler_teacher_no;

    IF v_can_enter IS NULL OR v_can_enter <> 1 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '复核拦截：仅本教学班授权录分教师可处理查卷复核';
    END IF;

    UPDATE grade_review_request
       SET status             = p_decision,
           handler_teacher_no = p_handler_teacher_no,
           reply_opinion      = p_reply_opinion,
           handled_at         = UTC_TIMESTAMP(3)
     WHERE review_id = p_review_id;

    COMMIT;
END$$

-- 4. 教师发起成绩更正申请
DROP PROCEDURE IF EXISTS sp_request_grade_change$$
CREATE PROCEDURE sp_request_grade_change(
    IN  p_grade_id             BIGINT UNSIGNED,
    IN  p_applicant_teacher_no VARCHAR(20),
    IN  p_new_regular_score    DECIMAL(5,2),
    IN  p_new_midterm_score    DECIMAL(5,2),
    IN  p_new_final_score      DECIMAL(5,2),
    IN  p_new_total_score      DECIMAL(5,2),
    IN  p_new_level_code       VARCHAR(16),
    IN  p_reason               VARCHAR(500),
    OUT o_request_id           BIGINT UNSIGNED
)
BEGIN
    DECLARE v_old_score DECIMAL(5,2);
    DECLARE v_ver       INT UNSIGNED;
    DECLARE v_exam_type VARCHAR(16);
    DECLARE v_closes_at DATETIME(3) DEFAULT NULL;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT g.total_score, g.version_no, g.exam_type, t.final_grade_correction_closes_at
      INTO v_old_score, v_ver, v_exam_type, v_closes_at
      FROM grade g
      JOIN enrollment e        ON e.enrollment_id = g.enrollment_id
      JOIN teaching_section ts ON ts.section_id   = e.section_id
      JOIN term t              ON t.term_code     = ts.term_code
     WHERE g.grade_id = p_grade_id
       FOR SHARE;

    IF v_ver IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '更正拦截：成绩记录不存在';
    END IF;

    -- 与考试模块 05-exam-calendar.sql 共用原学期期末正考改分截止时间（北京时间）
    IF v_exam_type = 'REGULAR'
       AND v_closes_at IS NOT NULL
       AND DATE_ADD(UTC_TIMESTAMP(3), INTERVAL 8 HOUR) >= v_closes_at THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '更正拦截：原学期期末正考成绩更正已截止，禁止发起正考改分申请';
    END IF;

    INSERT INTO grade_change_request (
        grade_id, applicant_teacher_no, expected_version,
        old_total_score, new_total_score,
        new_regular_score, new_midterm_score, new_final_score,
        new_level_code, reason
    ) VALUES (
        p_grade_id, p_applicant_teacher_no, v_ver,
        v_old_score, p_new_total_score,
        p_new_regular_score, p_new_midterm_score, p_new_final_score,
        p_new_level_code, p_reason
    );

    SET o_request_id = LAST_INSERT_ID();
    COMMIT;
END$$

-- 5. 教务管理员审批成绩更正（单事务：校验管理员身份与乐观锁 -> 更新 grade -> 写入追责日志）
DROP PROCEDURE IF EXISTS sp_approve_grade_change$$
CREATE PROCEDURE sp_approve_grade_change(
    IN p_request_id     BIGINT UNSIGNED,
    IN p_reviewer_id    BIGINT UNSIGNED,
    IN p_decision       VARCHAR(16),
    IN p_review_opinion VARCHAR(500)
)
BEGIN
    DECLARE v_role       VARCHAR(16);
    DECLARE v_req_status VARCHAR(16);
    DECLARE v_grade_id   BIGINT UNSIGNED;
    DECLARE v_teacher_no VARCHAR(20);
    DECLARE v_exp_ver    INT UNSIGNED;
    DECLARE v_new_reg    DECIMAL(5,2);
    DECLARE v_new_mid    DECIMAL(5,2);
    DECLARE v_new_fin    DECIMAL(5,2);
    DECLARE v_new_total  DECIMAL(5,2);
    DECLARE v_new_level  VARCHAR(16);
    DECLARE v_reason     VARCHAR(500);

    DECLARE v_cur_ver    INT UNSIGNED;
    DECLARE v_old_total  DECIMAL(5,2);
    DECLARE v_old_gpa    DECIMAL(3,2);
    DECLARE v_mode       VARCHAR(16);
    DECLARE v_flag       VARCHAR(16);
    DECLARE v_exam_type  VARCHAR(16);
    DECLARE v_closes_at  DATETIME(3) DEFAULT NULL;
    DECLARE v_new_gpa    DECIMAL(3,2);
    DECLARE v_new_passed TINYINT;

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        SET @allow_grade_correction = 0;
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '审批拦截：结论仅允许 APPROVED 或 REJECTED';
    END IF;

    START TRANSACTION;

    SELECT role_code
      INTO v_role
      FROM user_account
     WHERE account_id = p_reviewer_id
       AND account_state = 'ACTIVE';

    IF v_role IS NULL OR v_role <> 'ADMIN' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '审批拦截：仅在用管理员账户可审批成绩更正申请';
    END IF;

    SELECT status, grade_id, applicant_teacher_no, expected_version,
           new_regular_score, new_midterm_score, new_final_score,
           new_total_score, new_level_code, reason
      INTO v_req_status, v_grade_id, v_teacher_no, v_exp_ver,
           v_new_reg, v_new_mid, v_new_fin,
           v_new_total, v_new_level, v_reason
      FROM grade_change_request
     WHERE request_id = p_request_id
       FOR UPDATE;

    IF v_req_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '审批拦截：更正申请不存在';
    END IF;
    IF v_req_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '审批拦截：该更正申请已处于终态，禁止重复审批';
    END IF;

    IF p_decision = 'REJECTED' THEN
        UPDATE grade_change_request
           SET status         = 'REJECTED',
               reviewer_id    = p_reviewer_id,
               review_opinion = p_review_opinion,
               reviewed_at    = UTC_TIMESTAMP(3)
         WHERE request_id = p_request_id;
        COMMIT;
    ELSE
        SELECT g.version_no, g.total_score, g.gpa, g.grading_mode, g.grade_flag,
               g.exam_type, t.final_grade_correction_closes_at
          INTO v_cur_ver, v_old_total, v_old_gpa, v_mode, v_flag,
               v_exam_type, v_closes_at
          FROM grade g
          JOIN enrollment e        ON e.enrollment_id = g.enrollment_id
          JOIN teaching_section ts ON ts.section_id   = e.section_id
          JOIN term t              ON t.term_code     = ts.term_code
         WHERE g.grade_id = v_grade_id
           FOR UPDATE OF g;

        -- 共享锁原学期校历记录，与补考发布串行化核对同一期末正考更正截止时间（北京时间）
        SELECT t.final_grade_correction_closes_at
          INTO v_closes_at
          FROM grade g
          JOIN enrollment e        ON e.enrollment_id = g.enrollment_id
          JOIN teaching_section ts ON ts.section_id   = e.section_id
          JOIN term t              ON t.term_code     = ts.term_code
         WHERE g.grade_id = v_grade_id
           FOR SHARE OF t;

        IF v_exam_type = 'REGULAR'
           AND v_closes_at IS NOT NULL
           AND DATE_ADD(UTC_TIMESTAMP(3), INTERVAL 8 HOUR) >= v_closes_at THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '审批拦截：原学期期末正考成绩更正已截止，禁止批准正考改分';
        END IF;

        IF v_cur_ver <> v_exp_ver THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '审批拦截：原成绩版本已变更（乐观锁冲突），请重新发起更正';
        END IF;

        SET v_new_gpa    = fn_calc_bupt_gpa(v_mode, v_new_total, v_new_level, 'NORMAL');
        SET v_new_passed = fn_grade_is_passed(v_mode, v_new_total, v_new_level, 'NORMAL');

        UPDATE grade_change_request
           SET status         = 'APPROVED',
               reviewer_id    = p_reviewer_id,
               review_opinion = p_review_opinion,
               reviewed_at    = UTC_TIMESTAMP(3)
         WHERE request_id = p_request_id;

        SET @allow_grade_correction = 1;
        UPDATE grade
           SET regular_score = COALESCE(v_new_reg, regular_score),
               midterm_score = COALESCE(v_new_mid, midterm_score),
               final_score   = COALESCE(v_new_fin, final_score),
               total_score   = v_new_total,
               level_code    = COALESCE(v_new_level, level_code),
               grade_flag    = 'NORMAL',
               gpa           = v_new_gpa,
               is_passed     = v_new_passed,
               version_no    = v_cur_ver + 1
         WHERE grade_id = v_grade_id;
        SET @allow_grade_correction = 0;

        INSERT INTO grade_change_log (
            grade_id, request_id, teacher_no, reviewer_id,
            old_version, new_version, old_total_score, new_total_score,
            old_gpa, new_gpa, reason
        ) VALUES (
            v_grade_id, p_request_id, v_teacher_no, p_reviewer_id,
            v_cur_ver, v_cur_ver + 1, v_old_total, v_new_total,
            v_old_gpa, v_new_gpa, v_reason
        );

        COMMIT;
    END IF;
END$$

DELIMITER ;
