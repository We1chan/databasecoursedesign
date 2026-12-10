-- ============================================================================
-- 教务系统 v2 正式主干｜07 评教管理模块：触发器与业务存储过程
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   1. eval_batch 触发器：已关闭批次不可重新开放（每学期评教仅一次、过期不补评）。
--   2. evaluation 触发器：五道底层安检防线——
--      (1) 校验 enrollment.section_id = evaluation.section_id（没选该课不可评）
--      (2) 校验 enrollment.state IN ('ENROLLED','COMPLETED')（已退选不可评）
--      (3) 校验 teaching_section.term_code = eval_batch.term_code（禁跨学期错评）
--      (4) 校验 eval_batch.status = 'OPEN' 且提交时刻在 [opens_at, closes_at) 内
--      (5) 校验被评教师非临时代课（role <> 'SUBSTITUTE'），且提交后禁止篡改或删除
--   3. 业务存储过程：sp_open_eval_batch / sp_close_eval_batch / sp_submit_evaluation。
-- ============================================================================

SET NAMES utf8mb4;

DELIMITER $$

-- ----------------------------------------------------------------------------
-- 一、评教底层防线触发器
-- ----------------------------------------------------------------------------

DROP TRIGGER IF EXISTS trg_eval_batch_bu$$
CREATE TRIGGER trg_eval_batch_bu
BEFORE UPDATE ON eval_batch
FOR EACH ROW
BEGIN
    IF OLD.status = 'CLOSED' AND NEW.status <> 'CLOSED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教批次拦截：已关闭批次禁止重新开放（每学期仅一次、过期不可补评）';
    END IF;
    IF OLD.status = 'CLOSED' AND (NEW.opens_at <> OLD.opens_at OR NEW.closes_at <> OLD.closes_at) THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教批次拦截：已关闭批次禁止修改起止时间';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_evaluation_bi$$
CREATE TRIGGER trg_evaluation_bi
BEFORE INSERT ON evaluation
FOR EACH ROW
BEGIN
    DECLARE v_enroll_sec   BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_enroll_state VARCHAR(16)     DEFAULT NULL;
    DECLARE v_sec_term     CHAR(11)        DEFAULT NULL;
    DECLARE v_batch_term   CHAR(11)        DEFAULT NULL;
    DECLARE v_batch_status VARCHAR(16)     DEFAULT NULL;
    DECLARE v_opens_at     DATETIME(3)     DEFAULT NULL;
    DECLARE v_closes_at    DATETIME(3)     DEFAULT NULL;
    DECLARE v_teacher_role VARCHAR(20)     DEFAULT NULL;

    SELECT e.section_id, e.state, ts.term_code
      INTO v_enroll_sec, v_enroll_state, v_sec_term
      FROM enrollment e
      JOIN teaching_section ts ON ts.section_id = e.section_id
     WHERE e.enrollment_id = NEW.enrollment_id;

    -- 防线 1：选课存在且归属与被评教学班必须一致
    IF v_enroll_sec IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：未找到对应的选课记录';
    END IF;

    IF v_enroll_sec <> NEW.section_id THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：该选课记录不属于目标教学班，未选该课禁止评教';
    END IF;

    -- 防线 2：已退选课程禁止评教
    IF v_enroll_state NOT IN ('ENROLLED', 'COMPLETED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：已退选课程禁止评教';
    END IF;

    -- 防线 3 & 4：批次状态、学期一致与开放时间窗校验
    SELECT term_code, status, opens_at, closes_at
      INTO v_batch_term, v_batch_status, v_opens_at, v_closes_at
      FROM eval_batch
     WHERE batch_id = NEW.batch_id;

    IF v_batch_term IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：评教批次不存在';
    END IF;

    IF v_batch_term <> v_sec_term THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：教学班学期与评教批次学期不一致';
    END IF;

    IF v_batch_status <> 'OPEN' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：当前评教批次未开放或已截止，禁止提交';
    END IF;

    IF NEW.submitted_at < v_opens_at OR NEW.submitted_at >= v_closes_at THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：当前提交时间不在评教批次开放时间窗内';
    END IF;

    -- 防线 5：教师必属本教学班团队且非临时代课
    SELECT role
      INTO v_teacher_role
      FROM section_teacher
     WHERE section_id = NEW.section_id
       AND teacher_no = NEW.teacher_no;

    IF v_teacher_role IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：该教师不在目标教学班的授课团队中';
    END IF;

    IF v_teacher_role = 'SUBSTITUTE' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：临时代课教师不纳入正式教学评价';
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_evaluation_bu$$
CREATE TRIGGER trg_evaluation_bu
BEFORE UPDATE ON evaluation
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = '评教拦截：已提交评教记录禁止修改';
END$$

DROP TRIGGER IF EXISTS trg_evaluation_bd$$
CREATE TRIGGER trg_evaluation_bd
BEFORE DELETE ON evaluation
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = '评教拦截：已提交评教记录禁止删除';
END$$

-- ----------------------------------------------------------------------------
-- 二、评教核心业务存储过程
-- ----------------------------------------------------------------------------

-- 1. 教务创建并开放评教批次
DROP PROCEDURE IF EXISTS sp_open_eval_batch$$
CREATE PROCEDURE sp_open_eval_batch(
    IN  p_admin_account_id BIGINT UNSIGNED,
    IN  p_term_code        CHAR(11),
    IN  p_batch_name       VARCHAR(80),
    IN  p_opens_at         DATETIME(3),
    IN  p_closes_at        DATETIME(3),
    OUT o_batch_id         BIGINT UNSIGNED
)
BEGIN
    DECLARE v_role VARCHAR(16);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT role_code
      INTO v_role
      FROM user_account
     WHERE account_id = p_admin_account_id
       AND account_state = 'ACTIVE';

    IF v_role IS NULL OR v_role <> 'ADMIN' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教批次拦截：仅在用管理员账户可发起评教批次';
    END IF;

    INSERT INTO eval_batch (term_code, batch_name, opens_at, closes_at, status)
    VALUES (p_term_code, p_batch_name, p_opens_at, p_closes_at, 'OPEN');
    SET o_batch_id = LAST_INSERT_ID();

    COMMIT;
END$$

-- 2. 教务关闭评教批次（关闭后不可重开）
DROP PROCEDURE IF EXISTS sp_close_eval_batch$$
CREATE PROCEDURE sp_close_eval_batch(
    IN p_admin_account_id BIGINT UNSIGNED,
    IN p_batch_id         BIGINT UNSIGNED
)
BEGIN
    DECLARE v_role   VARCHAR(16);
    DECLARE v_status VARCHAR(16);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    SELECT role_code
      INTO v_role
      FROM user_account
     WHERE account_id = p_admin_account_id
       AND account_state = 'ACTIVE';

    IF v_role IS NULL OR v_role <> 'ADMIN' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教批次拦截：仅在用管理员账户可关闭评教批次';
    END IF;

    SELECT status INTO v_status FROM eval_batch WHERE batch_id = p_batch_id FOR UPDATE;
    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教批次拦截：批次不存在';
    END IF;

    UPDATE eval_batch SET status = 'CLOSED' WHERE batch_id = p_batch_id;
    COMMIT;
END$$

-- 3. 学生提交评教（单事务校验本人选课身份 + 批次时间窗 + 写入评价）
DROP PROCEDURE IF EXISTS sp_submit_evaluation$$
CREATE PROCEDURE sp_submit_evaluation(
    IN  p_batch_id       BIGINT UNSIGNED,
    IN  p_student_no     CHAR(10),
    IN  p_section_id     BIGINT UNSIGNED,
    IN  p_teacher_no     VARCHAR(20),
    IN  p_attitude_score DECIMAL(5,2),
    IN  p_content_score  DECIMAL(5,2),
    IN  p_method_score   DECIMAL(5,2),
    IN  p_effect_score   DECIMAL(5,2),
    IN  p_comment_text   VARCHAR(1000),
    IN  p_submitted_at   DATETIME(3),
    OUT o_eval_id        BIGINT UNSIGNED
)
BEGIN
    DECLARE v_batch_id  BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_enroll_id BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_sub_time  DATETIME(3);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    START TRANSACTION;

    -- 共享锁批次，防止并发关闭
    SELECT batch_id INTO v_batch_id
      FROM eval_batch
     WHERE batch_id = p_batch_id
       FOR SHARE;

    IF v_batch_id IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：评教批次不存在';
    END IF;

    SELECT enrollment_id
      INTO v_enroll_id
      FROM enrollment
     WHERE student_no = p_student_no
       AND section_id = p_section_id
       AND state IN ('ENROLLED', 'COMPLETED')
       FOR SHARE;

    IF v_enroll_id IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '评教拦截：学生未选修该教学班（或已退选），无评教资格';
    END IF;

    SET v_sub_time = COALESCE(p_submitted_at, UTC_TIMESTAMP(3));

    INSERT INTO evaluation (
        batch_id, enrollment_id, section_id, teacher_no,
        attitude_score, content_score, method_score, effect_score,
        comment_text, submitted_at
    ) VALUES (
        p_batch_id, v_enroll_id, p_section_id, p_teacher_no,
        p_attitude_score, p_content_score, p_method_score, p_effect_score,
        p_comment_text, v_sub_time
    );

    SET o_eval_id = LAST_INSERT_ID();
    COMMIT;
END$$

DELIMITER ;
