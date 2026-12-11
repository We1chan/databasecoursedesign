-- ============================================================================
-- 教务系统 v2 正式主干｜02 选课模块触发器、存储过程与视图
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
-- 部署顺序：紧接 02-selection-schema.sql，在 03-course-routines.sql 之前
--
-- 写入入口：
--   学生    sp_select_course / sp_drop_course（轮次开放时间内）
--   教务    sp_open_selection_round / sp_close_selection_round（正选结束时停开人数不足的公选课）
--           sp_auto_enroll_required（必修按行政班自动置入）
--           sp_admin_adjust_selection（特殊情况补选、退选，必须写事由）
--   申请    sp_submit_exempt_application / sp_review_exempt_application（免听）
--           sp_submit_retake_application / sp_confirm_retake_payment / sp_review_retake_application（重修、补修）
--
-- 数据库层兜底（任何写入路径都生效，包括 Workbench 里直接 INSERT / UPDATE）：
--   enrollment 触发器在同一事务内
--     ① 校验学籍在读、教学班已发布、同学期同一门课只选一个教学班、上课时间不冲突（免听课除外）；
--     ② 按 teaching_section.effective_capacity 条件占座，满了直接报错，退选释放名额；
--     ③ 写 enroll_log；存储过程通过 @sel_ctx_* 会话变量传入操作人、动作和事由，直接写入记为 DIRECT_SQL；
--     ④ 必修课只能由教务调整或公选停开退掉，学生和直接 UPDATE 都退不掉。
--   selection_round 触发器保证同学期轮次时间不重叠，退补选排在正选之后。
-- ============================================================================

SET NAMES utf8mb4;

DELIMITER $$

-- ----------------------------------------------------------------------------
-- 一、辅助函数与写入上下文
-- ----------------------------------------------------------------------------

-- 报错时显示“《课程名》01 课堂”
DROP FUNCTION IF EXISTS fn_sel_section_label$$
CREATE FUNCTION fn_sel_section_label(p_section_id BIGINT UNSIGNED)
RETURNS VARCHAR(160)
READS SQL DATA
BEGIN
    DECLARE v_label VARCHAR(160) DEFAULT NULL;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_label = NULL;

    SELECT CONCAT('《', c.course_name, '》', s.section_no, ' 课堂')
      INTO v_label
      FROM teaching_section s
      JOIN course c ON c.course_code = s.course_code
     WHERE s.section_id = p_section_id;

    RETURN COALESCE(v_label, CONCAT('教学班 ', p_section_id));
END$$

-- 对该学生而言是不是必修：必修自动置入的记录、本班必修绑定的教学班、初修时本人培养方案标为必修的课程
DROP FUNCTION IF EXISTS fn_sel_is_required$$
CREATE FUNCTION fn_sel_is_required(
    p_student_no CHAR(10),
    p_section_id BIGINT UNSIGNED,
    p_source     VARCHAR(16),
    p_study_type VARCHAR(16)
)
RETURNS BOOLEAN
READS SQL DATA
BEGIN
    DECLARE v_hit INT DEFAULT 0;

    IF p_source = 'AUTO_REQUIRED' THEN
        RETURN TRUE;
    END IF;

    SELECT COUNT(*)
      INTO v_hit
      FROM student st
      JOIN section_class sc
        ON sc.class_no = st.class_no AND sc.section_id = p_section_id AND sc.bind_type = 'MANDATORY'
     WHERE st.student_no = p_student_no;
    IF v_hit > 0 THEN
        RETURN TRUE;
    END IF;

    IF p_study_type = 'FIRST' THEN
        SELECT COUNT(*)
          INTO v_hit
          FROM student st
          JOIN admin_class ac     ON ac.class_no = st.class_no
          JOIN program p          ON p.major_code = ac.major_code AND p.entry_year = ac.entry_year
          JOIN teaching_section s ON s.section_id = p_section_id
          JOIN program_course pc
            ON pc.program_id = p.program_id AND pc.course_code = s.course_code AND pc.course_attr = 'REQUIRED'
         WHERE st.student_no = p_student_no;
        RETURN v_hit > 0;
    END IF;

    RETURN FALSE;
END$$

DROP PROCEDURE IF EXISTS sp_sel_set_ctx$$
CREATE PROCEDURE sp_sel_set_ctx(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_action   VARCHAR(20),
    IN p_round_id BIGINT UNSIGNED,
    IN p_reason   VARCHAR(200),
    IN p_now      DATETIME(3)
)
BEGIN
    SET @sel_ctx_actor  = p_actor_id,
        @sel_ctx_action = p_action,
        @sel_ctx_round  = p_round_id,
        @sel_ctx_reason = p_reason,
        @sel_ctx_time   = p_now;
END$$

DROP PROCEDURE IF EXISTS sp_sel_clear_ctx$$
CREATE PROCEDURE sp_sel_clear_ctx()
BEGIN
    SET @sel_ctx_actor = NULL, @sel_ctx_action = NULL, @sel_ctx_round = NULL,
        @sel_ctx_reason = NULL, @sel_ctx_time = NULL;
END$$

DROP PROCEDURE IF EXISTS sp_sel_require_admin$$
CREATE PROCEDURE sp_sel_require_admin(IN p_actor_id BIGINT UNSIGNED, IN p_prefix VARCHAR(40))
BEGIN
    DECLARE v_msg VARCHAR(255);
    IF NOT EXISTS (
        SELECT 1 FROM user_account
         WHERE account_id = p_actor_id AND role_code = 'ADMIN' AND account_state = 'ACTIVE'
    ) THEN
        SET v_msg = CONCAT(p_prefix, '：只有在用的管理员账号可以办理');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

DROP PROCEDURE IF EXISTS sp_sel_require_student$$
CREATE PROCEDURE sp_sel_require_student(
    IN p_actor_id   BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_prefix     VARCHAR(40)
)
BEGIN
    DECLARE v_msg VARCHAR(255);
    IF NOT EXISTS (
        SELECT 1 FROM user_account
         WHERE account_id = p_actor_id AND role_code = 'STUDENT'
           AND student_no = p_student_no AND account_state = 'ACTIVE'
    ) THEN
        SET v_msg = CONCAT(p_prefix, '：当前账号不是学生 ', COALESCE(p_student_no, '（空）'), ' 本人的在用账号');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

-- ----------------------------------------------------------------------------
-- 二、选课记录的不变量：校验、占座 / 释放名额、写日志（触发器调用）
-- ----------------------------------------------------------------------------

-- 进入“已选”状态前的校验：学籍在读、教学班已发布、同课程不重复、上课时间不冲突、重修/补修申请有效
DROP PROCEDURE IF EXISTS sp_sel_check_enroll$$
CREATE PROCEDURE sp_sel_check_enroll(
    IN p_student_no    CHAR(10),
    IN p_section_id    BIGINT UNSIGNED,
    IN p_is_exempt     BOOLEAN,
    IN p_study_type    VARCHAR(16),
    IN p_retake_app_id BIGINT UNSIGNED
)
chk: BEGIN
    DECLARE v_found     TINYINT DEFAULT 1;
    DECLARE v_acad      VARCHAR(16);
    DECLARE v_term      CHAR(11);
    DECLARE v_course    VARCHAR(20);
    DECLARE v_status    VARCHAR(16);
    DECLARE v_app_study VARCHAR(16) DEFAULT NULL;
    DECLARE v_other     BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_day       TINYINT UNSIGNED;
    DECLARE v_from      TINYINT UNSIGNED;
    DECLARE v_to        TINYINT UNSIGNED;
    DECLARE v_msg       VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;

    -- 用共享锁做当前读（避免与批量 INSERT ... SELECT ... FROM student 产生 1442）
    SELECT academic_state
      INTO v_acad
      FROM student
     WHERE student_no = p_student_no
       FOR SHARE;
    IF v_found = 0 THEN
        LEAVE chk;  -- 学号不存在交给外键报错
    END IF;
    IF v_acad <> 'ACTIVE' THEN
        SET v_msg = CONCAT('选课失败：学生 ', p_student_no, ' 学籍状态为 ', v_acad, '，不能选课');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 用排他锁做当前读，防止并发停开/结课与直接写库交错，也避免与占座时的 X 锁升级死锁
    SELECT term_code, course_code, status
      INTO v_term, v_course, v_status
      FROM teaching_section
     WHERE section_id = p_section_id
       FOR UPDATE;
    IF v_found = 0 THEN
        LEAVE chk;  -- 教学班不存在交给外键报错
    END IF;
    IF v_status NOT IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS') THEN
        SET v_msg = CONCAT('选课失败：', fn_sel_section_label(p_section_id), ' 状态为 ', v_status,
                           '（未发布、已停开或已结课）');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 同学期同一门课只能选一个教学班（当前读，看得到并发事务已提交的记录）
    SET v_other = NULL;
    SELECT e.section_id
      INTO v_other
      FROM enrollment e
      JOIN teaching_section s ON s.section_id = e.section_id
     WHERE e.student_no = p_student_no
       AND e.state IN ('ENROLLED', 'COMPLETED')
       AND e.section_id <> p_section_id
       AND s.term_code = v_term
       AND s.course_code = v_course
     LIMIT 1
       FOR SHARE OF e;
    IF v_other IS NOT NULL THEN
        SET v_msg = CONCAT('选课失败：本学期已选 ', fn_sel_section_label(v_other), '，同一门课不能再选其他教学班');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 上课时间冲突：同学期、同星期、节次重叠且周次位图相交（免听课不占用课表时间）
    IF NOT p_is_exempt THEN
        SET v_other = NULL;
        SELECT b.section_id, a.day_of_week,
               GREATEST(a.start_period, b.start_period), LEAST(a.end_period, b.end_period)
          INTO v_other, v_day, v_from, v_to
          FROM course_schedule a
          JOIN course_schedule b
            ON b.term_code = a.term_code
           AND b.day_of_week = a.day_of_week
           AND b.start_period <= a.end_period
           AND a.start_period <= b.end_period
           AND (a.week_mask & b.week_mask) <> 0
           AND b.status = 'ACTIVE'
          JOIN enrollment e ON e.section_id = b.section_id
         WHERE a.section_id = p_section_id
           AND a.status = 'ACTIVE'
           AND b.section_id <> p_section_id
           AND e.student_no = p_student_no
           AND e.state = 'ENROLLED'
           AND e.is_exempt = 0
         LIMIT 1
           FOR SHARE OF a, b, e;
        IF v_other IS NOT NULL THEN
            SET v_msg = CONCAT('选课失败：与已选 ', fn_sel_section_label(v_other), ' 上课时间冲突（周', v_day,
                               ' 第 ', v_from, '-', v_to, ' 节）');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 重修 / 补修申请校验：归属、学期、课程、审批与缴费、修读类型须匹配，且同一申请不能同时用于两门在读课
    IF p_retake_app_id IS NOT NULL THEN
        SET v_app_study = NULL;
        SELECT study_type
          INTO v_app_study
          FROM retake_application
         WHERE application_id = p_retake_app_id
           AND student_no = p_student_no
           AND term_code = v_term
           AND status = 'APPROVED'
           AND payment_state IN ('NOT_REQUIRED', 'PAID')
           AND (course_code = v_course OR replacement_course_code = v_course)
           FOR SHARE;
        IF v_app_study IS NULL OR NOT (v_app_study <=> p_study_type) THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '选课失败：重修 / 补修申请未通过、未缴费，或与学生、课程、学期、修读类型不符';
        END IF;

        SET v_other = NULL;
        SELECT e.section_id
          INTO v_other
          FROM enrollment e
         WHERE e.retake_app_id = p_retake_app_id
           AND e.state IN ('ENROLLED', 'COMPLETED')
           AND e.section_id <> p_section_id
         LIMIT 1
           FOR SHARE;
        IF v_other IS NOT NULL THEN
            SET v_msg = CONCAT('选课失败：该重修 / 补修申请已用于 ', fn_sel_section_label(v_other), '，不能重复使用');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;
END$$

-- 占一个名额：只有教学班在开且已选人数 < 生效容量时才加 1，满了直接报错（带行锁的条件更新，并发下不会超卖）
DROP PROCEDURE IF EXISTS sp_sel_take_seat$$
CREATE PROCEDURE sp_sel_take_seat(IN p_section_id BIGINT UNSIGNED)
BEGIN
    DECLARE v_planned SMALLINT UNSIGNED;
    DECLARE v_eff     SMALLINT UNSIGNED;
    DECLARE v_cnt     SMALLINT UNSIGNED;
    DECLARE v_status  VARCHAR(16);
    DECLARE v_seat    SMALLINT UNSIGNED;
    DECLARE v_msg     VARCHAR(255);

    UPDATE teaching_section
       SET enrolled_count = enrolled_count + 1
     WHERE section_id = p_section_id
       AND status IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS')
       AND enrolled_count < effective_capacity;

    IF ROW_COUNT() = 0 THEN
        SELECT planned_capacity, effective_capacity, enrolled_count, status
          INTO v_planned, v_eff, v_cnt, v_status
          FROM teaching_section
         WHERE section_id = p_section_id
           FOR SHARE;
        IF v_status NOT IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS') THEN
            SET v_msg = CONCAT('选课失败：', fn_sel_section_label(p_section_id), ' 状态为 ', v_status,
                               '（未发布、已停开或已结课）');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
        SELECT MIN(r.seat_count)
          INTO v_seat
          FROM course_schedule cs
          JOIN classroom r ON r.room_code = cs.room_code
         WHERE cs.section_id = p_section_id AND cs.status = 'ACTIVE';
        SET v_msg = CONCAT('选课失败：', fn_sel_section_label(p_section_id), ' 名额已满（已选 ', v_cnt,
                           ' / 上限 ', v_eff, '，上限取计划 ', COALESCE(v_planned, '不限'),
                           ' 与最小教室 ', COALESCE(v_seat, 0), ' 座的较小值）');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

DROP PROCEDURE IF EXISTS sp_sel_release_seat$$
CREATE PROCEDURE sp_sel_release_seat(IN p_section_id BIGINT UNSIGNED)
BEGIN
    UPDATE teaching_section
       SET enrolled_count = IF(enrolled_count > 0, enrolled_count - 1, 0)
     WHERE section_id = p_section_id;
END$$

DROP PROCEDURE IF EXISTS sp_sel_write_log$$
CREATE PROCEDURE sp_sel_write_log(
    IN p_enrollment_id BIGINT UNSIGNED,
    IN p_old_state     VARCHAR(16),
    IN p_new_state     VARCHAR(16),
    IN p_round_id      BIGINT UNSIGNED
)
BEGIN
    DECLARE v_action VARCHAR(20);
    DECLARE v_round  BIGINT UNSIGNED;

    SET v_action = COALESCE(@sel_ctx_action, 'DIRECT_SQL');
    -- 存储过程显式传入的轮次为准（避免 ADJUST 退选或 DIRECT_SQL 误沿用学生原选课轮次）
    IF @sel_ctx_action IS NOT NULL THEN
        SET v_round = @sel_ctx_round;
    ELSE
        SET v_round = IF(p_old_state IS NULL, p_round_id, NULL);
    END IF;

    INSERT INTO enroll_log (enrollment_id, action_type, old_state, new_state, round_id, actor_id, reason, acted_at)
    VALUES (p_enrollment_id,
            v_action,
            p_old_state,
            p_new_state,
            v_round,
            @sel_ctx_actor,
            @sel_ctx_reason,
            COALESCE(@sel_ctx_time, NOW(3)));
END$$

-- ----------------------------------------------------------------------------
-- 三、触发器
-- ----------------------------------------------------------------------------

DROP TRIGGER IF EXISTS trg_enrollment_bi$$
CREATE TRIGGER trg_enrollment_bi
BEFORE INSERT ON enrollment
FOR EACH ROW
BEGIN
    IF NEW.state = 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '操作失败：不能直接新增已结课（COMPLETED）的选课记录，请先选课再结课';
    END IF;
    IF NEW.is_exempt = 1 AND NEW.state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听失败：只能给在读的选课记录设置免听';
    END IF;
    IF NEW.state = 'ENROLLED' THEN
        CALL sp_sel_check_enroll(NEW.student_no, NEW.section_id, NEW.is_exempt, NEW.study_type, NEW.retake_app_id);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_enrollment_ai$$
CREATE TRIGGER trg_enrollment_ai
AFTER INSERT ON enrollment
FOR EACH ROW
BEGIN
    IF NEW.state = 'ENROLLED' THEN
        CALL sp_sel_take_seat(NEW.section_id);
    END IF;
    CALL sp_sel_write_log(NEW.enrollment_id, NULL, NEW.state, NEW.round_id);
END$$

DROP TRIGGER IF EXISTS trg_enrollment_bu$$
CREATE TRIGGER trg_enrollment_bu
BEFORE UPDATE ON enrollment
FOR EACH ROW
BEGIN
    DECLARE v_msg VARCHAR(255);

    IF NEW.student_no <> OLD.student_no OR NEW.section_id <> OLD.section_id THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '操作失败：选课记录的学生和教学班不能修改，请退选后重新选课';
    END IF;

    IF OLD.state = 'COMPLETED' AND NEW.state <> 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '操作失败：已结课的选课记录不能再改状态';
    END IF;

    IF OLD.state = 'DROPPED' AND NEW.state = 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '操作失败：已退选的选课记录不能直接改为已结课（COMPLETED）';
    END IF;

    -- 必修课只能由教务调整（ADJUST）或公选停开（CANCEL_SECTION）退掉
    IF OLD.state = 'ENROLLED' AND NEW.state = 'DROPPED'
       AND COALESCE(@sel_ctx_action, '') NOT IN ('ADJUST', 'CANCEL_SECTION')
       AND fn_sel_is_required(OLD.student_no, OLD.section_id, OLD.enroll_source, OLD.study_type) THEN
        SET v_msg = CONCAT('退选失败：', fn_sel_section_label(OLD.section_id), ' 是必修课，学生不能退选');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    IF OLD.is_exempt = 0 AND NEW.is_exempt = 1 AND NEW.state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听失败：只能给在读的选课记录设置免听';
    END IF;

    -- 退选自动清除免听标记，防止日后直接 UPDATE 重选时沿用旧免听跳过撞课检查
    IF OLD.state = 'ENROLLED' AND NEW.state = 'DROPPED' THEN
        SET NEW.is_exempt = 0;
    END IF;

    IF NEW.state = 'ENROLLED'
       AND (OLD.state <> 'ENROLLED'
            OR (OLD.is_exempt = 1 AND NEW.is_exempt = 0)
            OR NOT (OLD.retake_app_id <=> NEW.retake_app_id)
            OR OLD.study_type <> NEW.study_type) THEN
        CALL sp_sel_check_enroll(NEW.student_no, NEW.section_id, NEW.is_exempt, NEW.study_type, NEW.retake_app_id);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_enrollment_au$$
CREATE TRIGGER trg_enrollment_au
AFTER UPDATE ON enrollment
FOR EACH ROW
BEGIN
    IF OLD.state = 'DROPPED' AND NEW.state = 'ENROLLED' THEN
        CALL sp_sel_take_seat(NEW.section_id);
    ELSEIF OLD.state = 'ENROLLED' AND NEW.state = 'DROPPED' THEN
        CALL sp_sel_release_seat(NEW.section_id);
        -- 退选同步撤回该选课记录上未审批的免听申请，防止重选复用记录后被误批
        UPDATE exempt_application
           SET status = 'WITHDRAWN'
         WHERE enrollment_id = NEW.enrollment_id
           AND status = 'PENDING';
    END IF;

    IF NEW.state <> OLD.state THEN
        CALL sp_sel_write_log(NEW.enrollment_id, OLD.state, NEW.state, NEW.round_id);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_enrollment_bd$$
CREATE TRIGGER trg_enrollment_bd
BEFORE DELETE ON enrollment
FOR EACH ROW
BEGIN
    SIGNAL SQLSTATE '45000'
        SET MESSAGE_TEXT = '操作失败：选课记录不能删除（成绩、评教和日志都引用它），退选请改为 DROPPED';
END$$

-- 轮次时间：同学期不重叠；退补选必须在正选（含体育先选等全部正选类轮次）结束之后开始
DROP PROCEDURE IF EXISTS sp_sel_check_round$$
CREATE PROCEDURE sp_sel_check_round(
    IN p_round_id BIGINT UNSIGNED,
    IN p_term     CHAR(11),
    IN p_kind     VARCHAR(10),
    IN p_start    DATETIME(3),
    IN p_end      DATETIME(3)
)
BEGIN
    DECLARE v_lock      INT DEFAULT 0;
    DECLARE v_name      VARCHAR(60) DEFAULT NULL;
    DECLARE v_main_cnt  INT DEFAULT 0;
    DECLARE v_main_end  DATETIME(3);
    DECLARE v_add_start DATETIME(3);
    DECLARE v_msg       VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_name = NULL;

    -- 按学期行锁串行化，防止直接写 selection_round 时并发写入重叠或乱序轮次
    SELECT COUNT(*) INTO v_lock FROM term WHERE term_code = p_term FOR UPDATE;

    IF p_kind = 'ADD_DROP' THEN
        SELECT COUNT(*), MAX(ends_at)
          INTO v_main_cnt, v_main_end
          FROM selection_round
         WHERE term_code = p_term AND round_kind = 'MAIN' AND round_id <> COALESCE(p_round_id, 0)
           FOR SHARE;
        IF v_main_cnt = 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '设置轮次失败：本学期还没有正选轮次，退补选必须排在正选之后';
        END IF;
        IF p_start < v_main_end THEN
            SET v_msg = CONCAT('设置轮次失败：退补选必须在正选结束（', DATE_FORMAT(v_main_end, '%Y-%m-%d %H:%i'),
                               '）之后开始');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    ELSE
        SELECT MIN(starts_at)
          INTO v_add_start
          FROM selection_round
         WHERE term_code = p_term AND round_kind = 'ADD_DROP' AND round_id <> COALESCE(p_round_id, 0)
           FOR SHARE;
        IF v_add_start IS NOT NULL AND p_end > v_add_start THEN
            SET v_msg = CONCAT('设置轮次失败：正选必须在退补选开始（', DATE_FORMAT(v_add_start, '%Y-%m-%d %H:%i'),
                               '）之前结束');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 同类轮次（如正选分多轮）之间也不能重叠
    SELECT round_name
      INTO v_name
      FROM selection_round
     WHERE term_code = p_term
       AND round_id <> COALESCE(p_round_id, 0)
       AND starts_at < p_end
       AND ends_at > p_start
     LIMIT 1
       FOR SHARE;
    IF v_name IS NOT NULL THEN
        SET v_msg = CONCAT('设置轮次失败：与本学期的“', v_name, '”时间重叠');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;
END$$

-- 防止通过 DELETE 或跨学期 UPDATE 移走最后一个正选轮次，留下孤立的退补选轮次
DROP PROCEDURE IF EXISTS sp_sel_check_round_leave$$
CREATE PROCEDURE sp_sel_check_round_leave(
    IN p_round_id BIGINT UNSIGNED,
    IN p_old_term CHAR(11)
)
BEGIN
    DECLARE v_lock     INT DEFAULT 0;
    DECLARE v_add_cnt  INT DEFAULT 0;
    DECLARE v_main_cnt INT DEFAULT 0;

    SELECT COUNT(*) INTO v_lock FROM term WHERE term_code = p_old_term FOR UPDATE;

    SELECT COUNT(*)
      INTO v_add_cnt
      FROM selection_round
     WHERE term_code = p_old_term
       AND round_kind = 'ADD_DROP'
       AND round_id <> p_round_id
       FOR SHARE;

    IF v_add_cnt > 0 THEN
        SELECT COUNT(*)
          INTO v_main_cnt
          FROM selection_round
         WHERE term_code = p_old_term
           AND round_kind = 'MAIN'
           AND round_id <> p_round_id
           FOR SHARE;
        IF v_main_cnt = 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '操作失败：该学期存在退补选轮次，不能移除最后一个正选轮次';
        END IF;
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_round_bi$$
CREATE TRIGGER trg_round_bi
BEFORE INSERT ON selection_round
FOR EACH ROW
BEGIN
    CALL sp_sel_check_round(NULL, NEW.term_code, NEW.round_kind, NEW.starts_at, NEW.ends_at);
END$$

DROP TRIGGER IF EXISTS trg_round_bu$$
CREATE TRIGGER trg_round_bu
BEFORE UPDATE ON selection_round
FOR EACH ROW
BEGIN
    IF OLD.round_kind = 'MAIN' AND (NEW.term_code <> OLD.term_code OR NEW.round_kind <> 'MAIN') THEN
        CALL sp_sel_check_round_leave(OLD.round_id, OLD.term_code);
    END IF;
    IF NEW.term_code <> OLD.term_code OR NEW.round_kind <> OLD.round_kind
       OR NEW.starts_at <> OLD.starts_at OR NEW.ends_at <> OLD.ends_at THEN
        CALL sp_sel_check_round(OLD.round_id, NEW.term_code, NEW.round_kind, NEW.starts_at, NEW.ends_at);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_round_bd$$
CREATE TRIGGER trg_round_bd
BEFORE DELETE ON selection_round
FOR EACH ROW
BEGIN
    IF OLD.round_kind = 'MAIN' THEN
        CALL sp_sel_check_round_leave(OLD.round_id, OLD.term_code);
    END IF;
END$$

-- ----------------------------------------------------------------------------
-- 四、业务存储过程
-- 锁序：selection_round → student → teaching_section → enrollment
-- ----------------------------------------------------------------------------

-- 1. 教务设置选课轮次（正选可分多轮，如体育先选、正选；退补选在正选之后）
DROP PROCEDURE IF EXISTS sp_open_selection_round$$
CREATE PROCEDURE sp_open_selection_round(
    IN p_actor_id     BIGINT UNSIGNED,
    IN p_term_code    CHAR(11),
    IN p_round_name   VARCHAR(60),
    IN p_round_kind   VARCHAR(10),
    IN p_starts_at    DATETIME(3),
    IN p_ends_at      DATETIME(3),
    IN p_credit_limit DECIMAL(4,1)
)
BEGIN
    DECLARE v_terms    INT DEFAULT 0;
    DECLARE v_round_id BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    CALL sp_sel_require_admin(p_actor_id, '设置轮次失败');
    IF p_round_kind IS NULL OR p_round_kind NOT IN ('MAIN', 'ADD_DROP') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '设置轮次失败：轮次类型只能是 MAIN（正选）或 ADD_DROP（退补选）';
    END IF;
    IF p_starts_at IS NULL OR p_ends_at IS NULL OR p_ends_at <= p_starts_at THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '设置轮次失败：结束时间必须晚于开始时间';
    END IF;

    START TRANSACTION;
    -- 同一学期的轮次设置串行化，避免两个教务并发插入后时间重叠
    SELECT COUNT(*) INTO v_terms FROM term WHERE term_code = p_term_code FOR UPDATE;
    IF v_terms = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '设置轮次失败：学期不存在';
    END IF;

    INSERT INTO selection_round (term_code, round_name, round_kind, starts_at, ends_at, credit_limit)
    VALUES (p_term_code, p_round_name, p_round_kind, p_starts_at, p_ends_at, p_credit_limit);
    SET v_round_id = LAST_INSERT_ID();
    COMMIT;

    SELECT v_round_id AS round_id, p_term_code AS term_code, p_round_kind AS round_kind,
           p_starts_at AS starts_at, p_ends_at AS ends_at;
END$$

-- 2. 必修课按行政班自动置入（教学班绑定 MANDATORY 的行政班全部在读学生；可重复执行）
DROP PROCEDURE IF EXISTS sp_auto_enroll_required$$
CREATE PROCEDURE sp_auto_enroll_required(
    IN p_actor_id  BIGINT UNSIGNED,
    IN p_term_code CHAR(11),
    IN p_now       DATETIME(3)
)
BEGIN
    DECLARE v_now   DATETIME(3);
    DECLARE v_added INT DEFAULT 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        CALL sp_sel_clear_ctx();
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    CALL sp_sel_require_admin(p_actor_id, '必修置入失败');

    START TRANSACTION;
    CALL sp_sel_set_ctx(p_actor_id, 'AUTO_ENROLL', NULL, '必修课按行政班自动置入', v_now);

    BEGIN
        DECLARE v_done TINYINT DEFAULT 0;
        DECLARE v_sid  BIGINT UNSIGNED;
        DECLARE v_sno  CHAR(10);
        DECLARE cur CURSOR FOR
            SELECT sc.section_id, st.student_no
              FROM teaching_section s
              JOIN section_class sc ON sc.section_id = s.section_id AND sc.bind_type = 'MANDATORY'
              JOIN student st       ON st.class_no = sc.class_no AND st.academic_state = 'ACTIVE'
             WHERE s.term_code = p_term_code
               AND s.status IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS')
               AND NOT EXISTS (
                   SELECT 1 FROM enrollment e
                    WHERE e.student_no = st.student_no AND e.section_id = sc.section_id
               )
             ORDER BY sc.section_id, st.student_no;
        DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;

        OPEN cur;
        enroll_loop: LOOP
            FETCH cur INTO v_sid, v_sno;
            IF v_done = 1 THEN
                LEAVE enroll_loop;
            END IF;
            INSERT INTO enrollment (section_id, student_no, state, enroll_source, study_type, selected_at)
            VALUES (v_sid, v_sno, 'ENROLLED', 'AUTO_REQUIRED', 'FIRST', v_now);
            SET v_added = v_added + 1;
        END LOOP;
        CLOSE cur;
    END;

    CALL sp_sel_clear_ctx();
    COMMIT;
    SELECT p_term_code AS term_code, v_added AS enrolled_added;
END$$

-- 3. 学生选课（正选、退补选；重修 / 补修凭已通过的申请可跨行政班选）
DROP PROCEDURE IF EXISTS sp_select_course$$
CREATE PROCEDURE sp_select_course(
    IN p_actor_id      BIGINT UNSIGNED,
    IN p_student_no    CHAR(10),
    IN p_round_id      BIGINT UNSIGNED,
    IN p_section_id    BIGINT UNSIGNED,
    IN p_retake_app_id BIGINT UNSIGNED,
    IN p_now           DATETIME(3)
)
proc: BEGIN
    DECLARE v_found      TINYINT DEFAULT 1;
    DECLARE v_now        DATETIME(3);
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_name VARCHAR(60);
    DECLARE v_state      VARCHAR(10);
    DECLARE v_start      DATETIME(3);
    DECLARE v_end        DATETIME(3);
    DECLARE v_limit      DECIMAL(4,1);
    DECLARE v_acad       VARCHAR(16);
    DECLARE v_class      CHAR(10);
    DECLARE v_term       CHAR(11);
    DECLARE v_course     VARCHAR(20);
    DECLARE v_credits    DECIMAL(4,2);
    DECLARE v_eid        BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_old        VARCHAR(16) DEFAULT NULL;
    DECLARE v_study      VARCHAR(16) DEFAULT 'FIRST';
    DECLARE v_used       DECIMAL(6,2) DEFAULT 0;
    DECLARE v_msg        VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        CALL sp_sel_clear_ctx();
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    CALL sp_sel_require_student(p_actor_id, p_student_no, '选课失败');

    START TRANSACTION;
    SELECT term_code, round_name, state, starts_at, ends_at, credit_limit
      INTO v_round_term, v_round_name, v_state, v_start, v_end, v_limit
      FROM selection_round
     WHERE round_id = p_round_id
       FOR SHARE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：选课轮次不存在';
    END IF;
    IF v_state <> 'OPEN' OR v_now < v_start OR v_now >= v_end THEN
        SET v_msg = CONCAT('选课失败：当前不在选课时间内（', v_round_name, '：', DATE_FORMAT(v_start, '%m-%d %H:%i'),
                           ' 至 ', DATE_FORMAT(v_end, '%m-%d %H:%i'), '）');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT academic_state, class_no INTO v_acad, v_class
      FROM student WHERE student_no = p_student_no FOR UPDATE;
    IF v_acad <> 'ACTIVE' THEN
        SET v_msg = CONCAT('选课失败：学生 ', p_student_no, ' 学籍状态为 ', v_acad, '，不能选课');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT s.term_code, s.course_code, c.credits
      INTO v_term, v_course, v_credits
      FROM teaching_section s
      JOIN course c ON c.course_code = s.course_code
     WHERE s.section_id = p_section_id
       FOR UPDATE OF s;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：教学班不存在';
    END IF;
    IF v_term <> v_round_term THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班不属于本轮次所在学期';
    END IF;

    SELECT enrollment_id, state INTO v_eid, v_old
      FROM enrollment
     WHERE student_no = p_student_no AND section_id = p_section_id
       FOR UPDATE;
    IF v_found = 0 THEN
        SET v_eid = NULL, v_old = NULL, v_found = 1;
    END IF;
    IF v_old = 'ENROLLED' THEN
        COMMIT;  -- 重复提交：直接返回已有结果
        SELECT v_eid AS enrollment_id, 'ENROLLED' AS state, 1 AS idempotent;
        LEAVE proc;
    END IF;
    IF v_old = 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班已修读完成';
    END IF;

    IF p_retake_app_id IS NULL THEN
        -- 初修：教学班绑定了行政班（必修或限班选修）时，只有这些班的学生能选；未绑定表示全校开放
        IF EXISTS (SELECT 1 FROM section_class WHERE section_id = p_section_id)
           AND NOT EXISTS (SELECT 1 FROM section_class WHERE section_id = p_section_id AND class_no = v_class) THEN
            SET v_msg = CONCAT('选课失败：', fn_sel_section_label(p_section_id), ' 只面向指定行政班，',
                               v_class, ' 班不在范围内');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    ELSE
        SELECT study_type INTO v_study
          FROM retake_application
         WHERE application_id = p_retake_app_id
           AND student_no = p_student_no
           AND term_code = v_term
           AND status = 'APPROVED'
           AND payment_state IN ('NOT_REQUIRED', 'PAID')
           AND (course_code = v_course OR replacement_course_code = v_course)
           FOR SHARE;
        IF v_found = 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '选课失败：重修 / 补修申请未通过、未缴费，或与所选课程、学期不符';
        END IF;
    END IF;

    IF v_limit IS NOT NULL THEN
        SELECT COALESCE(SUM(c.credits), 0)
          INTO v_used
          FROM enrollment e
          JOIN teaching_section s ON s.section_id = e.section_id
          JOIN course c ON c.course_code = s.course_code
         WHERE e.student_no = p_student_no
           AND e.state = 'ENROLLED'
           AND s.term_code = v_term
           FOR SHARE OF e;
        IF v_used + v_credits > v_limit THEN
            SET v_msg = CONCAT('选课失败：超出本学期学分上限（上限 ', v_limit, '，已选 ', v_used,
                               '，本课 ', v_credits, '）');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 重复课程、时间冲突、名额由 enrollment 触发器在同一事务内检查
    CALL sp_sel_set_ctx(p_actor_id, 'SELECT', p_round_id, NULL, v_now);
    IF v_eid IS NULL THEN
        INSERT INTO enrollment (section_id, student_no, state, enroll_source, round_id, study_type, retake_app_id, selected_at)
        VALUES (p_section_id, p_student_no, 'ENROLLED', 'STUDENT_SELECT', p_round_id, v_study, p_retake_app_id, v_now);
        SET v_eid = LAST_INSERT_ID();
    ELSE
        UPDATE enrollment
           SET state = 'ENROLLED', enroll_source = 'STUDENT_SELECT', round_id = p_round_id,
               study_type = v_study, retake_app_id = p_retake_app_id, is_exempt = 0, selected_at = v_now
         WHERE enrollment_id = v_eid;
    END IF;
    CALL sp_sel_clear_ctx();
    COMMIT;

    SELECT v_eid AS enrollment_id, 'ENROLLED' AS state, 0 AS idempotent;
END$$

-- 4. 学生退选（只能在轮次开放时间内；必修课不能退）
DROP PROCEDURE IF EXISTS sp_drop_course$$
CREATE PROCEDURE sp_drop_course(
    IN p_actor_id   BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_round_id   BIGINT UNSIGNED,
    IN p_section_id BIGINT UNSIGNED,
    IN p_now        DATETIME(3)
)
proc: BEGIN
    DECLARE v_found      TINYINT DEFAULT 1;
    DECLARE v_now        DATETIME(3);
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_name VARCHAR(60);
    DECLARE v_state      VARCHAR(10);
    DECLARE v_start      DATETIME(3);
    DECLARE v_end        DATETIME(3);
    DECLARE v_class      CHAR(10);
    DECLARE v_term       CHAR(11);
    DECLARE v_eid        BIGINT UNSIGNED;
    DECLARE v_old        VARCHAR(16);
    DECLARE v_source     VARCHAR(16);
    DECLARE v_study      VARCHAR(16);
    DECLARE v_msg        VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        CALL sp_sel_clear_ctx();
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    CALL sp_sel_require_student(p_actor_id, p_student_no, '退选失败');

    START TRANSACTION;
    SELECT term_code, round_name, state, starts_at, ends_at
      INTO v_round_term, v_round_name, v_state, v_start, v_end
      FROM selection_round
     WHERE round_id = p_round_id
       FOR SHARE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：选课轮次不存在';
    END IF;
    IF v_state <> 'OPEN' OR v_now < v_start OR v_now >= v_end THEN
        SET v_msg = CONCAT('退选失败：当前不在选课时间内（', v_round_name, '：', DATE_FORMAT(v_start, '%m-%d %H:%i'),
                           ' 至 ', DATE_FORMAT(v_end, '%m-%d %H:%i'), '）');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT class_no INTO v_class FROM student WHERE student_no = p_student_no FOR UPDATE;
    SELECT term_code INTO v_term FROM teaching_section WHERE section_id = p_section_id FOR UPDATE;
    IF v_found = 0 OR v_term <> v_round_term THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：教学班不存在或不属于本轮次所在学期';
    END IF;

    SELECT enrollment_id, state, enroll_source, study_type
      INTO v_eid, v_old, v_source, v_study
      FROM enrollment
     WHERE student_no = p_student_no AND section_id = p_section_id
       FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：没有这门课的选课记录';
    END IF;
    IF v_old = 'DROPPED' THEN
        COMMIT;  -- 重复提交
        SELECT v_eid AS enrollment_id, 'DROPPED' AS state, 1 AS idempotent;
        LEAVE proc;
    END IF;
    IF v_old <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：已结课的课程不能退选';
    END IF;
    IF fn_sel_is_required(p_student_no, p_section_id, v_source, v_study) THEN
        SET v_msg = CONCAT('退选失败：', fn_sel_section_label(p_section_id), ' 是必修课，学生不能退选');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    CALL sp_sel_set_ctx(p_actor_id, 'DROP', p_round_id, NULL, v_now);
    UPDATE enrollment SET state = 'DROPPED' WHERE enrollment_id = v_eid;
    CALL sp_sel_clear_ctx();
    COMMIT;

    SELECT v_eid AS enrollment_id, 'DROPPED' AS state, 0 AS idempotent;
END$$

-- 5. 关闭轮次：最后一个正选轮次结束时，停开已选人数低于最低开课人数的公共选修课（K11）
DROP PROCEDURE IF EXISTS sp_close_selection_round$$
CREATE PROCEDURE sp_close_selection_round(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_round_id BIGINT UNSIGNED,
    IN p_now      DATETIME(3)
)
proc: BEGIN
    DECLARE v_found     TINYINT DEFAULT 1;
    DECLARE v_now       DATETIME(3);
    DECLARE v_term      CHAR(11);
    DECLARE v_kind      VARCHAR(10);
    DECLARE v_state     VARCHAR(10);
    DECLARE v_start     DATETIME(3);
    DECLARE v_end       DATETIME(3);
    DECLARE v_later     INT DEFAULT 0;
    DECLARE v_cancelled INT DEFAULT 0;
    DECLARE v_dropped   INT DEFAULT 0;
    DECLARE v_msg       VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        CALL sp_sel_clear_ctx();
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    CALL sp_sel_require_admin(p_actor_id, '关闭轮次失败');

    START TRANSACTION;
    SELECT term_code, round_kind, state, starts_at, ends_at
      INTO v_term, v_kind, v_state, v_start, v_end
      FROM selection_round
     WHERE round_id = p_round_id
       FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '关闭轮次失败：轮次不存在';
    END IF;
    IF v_state = 'CLOSED' THEN
        COMMIT;
        SELECT p_round_id AS round_id, 0 AS cancelled_sections, 0 AS dropped_enrollments, 1 AS idempotent;
        LEAVE proc;
    END IF;
    IF v_now < v_end THEN
        SET v_msg = CONCAT('关闭轮次失败：本轮到 ', DATE_FORMAT(v_end, '%m-%d %H:%i'), ' 才结束，不能提前结算');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT COUNT(*) INTO v_later
      FROM selection_round
     WHERE term_code = v_term AND round_kind = 'MAIN' AND starts_at > v_start;

    IF v_kind = 'MAIN' AND v_later = 0 THEN
        BEGIN
            DECLARE v_done TINYINT DEFAULT 0;
            DECLARE v_sid  BIGINT UNSIGNED;
            DECLARE v_cnt  SMALLINT UNSIGNED;
            DECLARE v_min  SMALLINT UNSIGNED;
            DECLARE v_n    INT;
            DECLARE cur CURSOR FOR
                SELECT section_id
                  FROM teaching_section
                 WHERE term_code = v_term
                   AND offering_kind = 'PUBLIC_ELECTIVE'
                   AND status IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS')
                   AND enrolled_count < min_enrollment
                 ORDER BY section_id;
            DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;

            OPEN cur;
            sec_loop: LOOP
                FETCH cur INTO v_sid;
                IF v_done = 1 THEN
                    LEAVE sec_loop;
                END IF;

                SELECT enrolled_count, min_enrollment INTO v_cnt, v_min
                  FROM teaching_section WHERE section_id = v_sid FOR UPDATE;
                IF v_cnt < v_min THEN
                    CALL sp_sel_set_ctx(p_actor_id, 'CANCEL_SECTION', p_round_id,
                                        CONCAT('公共选修课已选 ', v_cnt, ' 人，低于最低开课人数 ', v_min, '，停开'),
                                        v_now);
                    UPDATE enrollment SET state = 'DROPPED' WHERE section_id = v_sid AND state = 'ENROLLED';
                    SET v_n = ROW_COUNT();
                    UPDATE teaching_section SET status = 'CANCELLED' WHERE section_id = v_sid;
                    SET v_cancelled = v_cancelled + 1, v_dropped = v_dropped + v_n;
                END IF;
            END LOOP;
            CLOSE cur;
        END;
        CALL sp_sel_clear_ctx();
    END IF;

    UPDATE selection_round SET state = 'CLOSED' WHERE round_id = p_round_id;
    COMMIT;

    SELECT p_round_id AS round_id, v_cancelled AS cancelled_sections, v_dropped AS dropped_enrollments,
           0 AS idempotent;
END$$

-- 6. 教务手工调整：ADD 补选 / DROP 退选，必须写事由；补选同样校验重复课程、时间冲突和名额
DROP PROCEDURE IF EXISTS sp_admin_adjust_selection$$
CREATE PROCEDURE sp_admin_adjust_selection(
    IN p_actor_id   BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_section_id BIGINT UNSIGNED,
    IN p_action     VARCHAR(8),
    IN p_reason     VARCHAR(200),
    IN p_now        DATETIME(3)
)
BEGIN
    DECLARE v_found TINYINT DEFAULT 1;
    DECLARE v_now   DATETIME(3);
    DECLARE v_sno   CHAR(10);
    DECLARE v_term  CHAR(11);
    DECLARE v_eid   BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_old   VARCHAR(16) DEFAULT NULL;
    DECLARE v_msg   VARCHAR(255);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        CALL sp_sel_clear_ctx();
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    -- 显式判空：NULL NOT IN (...) 的结果是 NULL，不显式判断会被 IF 当成“不成立”放过
    IF p_action IS NULL OR p_action NOT IN ('ADD', 'DROP') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：调整动作只能是 ADD（补选）或 DROP（退选）';
    END IF;
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：必须填写调整事由';
    END IF;
    CALL sp_sel_require_admin(p_actor_id, '教务调整失败');

    START TRANSACTION;
    SELECT student_no INTO v_sno FROM student WHERE student_no = p_student_no FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：学生不存在';
    END IF;
    SELECT term_code INTO v_term FROM teaching_section WHERE section_id = p_section_id FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：教学班不存在';
    END IF;
    SELECT enrollment_id, state INTO v_eid, v_old
      FROM enrollment
     WHERE student_no = p_student_no AND section_id = p_section_id
       FOR UPDATE;
    IF v_found = 0 THEN
        SET v_eid = NULL, v_old = NULL, v_found = 1;
    END IF;

    CALL sp_sel_set_ctx(p_actor_id, 'ADJUST', NULL, p_reason, v_now);
    IF p_action = 'ADD' THEN
        IF v_old = 'ENROLLED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务补选失败：该学生已在这个教学班';
        END IF;
        IF v_old = 'COMPLETED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务补选失败：该学生已修完这个教学班';
        END IF;
        IF v_eid IS NULL THEN
            INSERT INTO enrollment (section_id, student_no, state, enroll_source, study_type, selected_at)
            VALUES (p_section_id, p_student_no, 'ENROLLED', 'ADMIN_ADJUST', 'FIRST', v_now);
            SET v_eid = LAST_INSERT_ID();
        ELSE
            UPDATE enrollment
               SET state = 'ENROLLED', enroll_source = 'ADMIN_ADJUST', round_id = NULL,
                   study_type = 'FIRST', retake_app_id = NULL, is_exempt = 0, selected_at = v_now
             WHERE enrollment_id = v_eid;
        END IF;
    ELSE
        IF v_old IS NULL OR v_old <> 'ENROLLED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务退选失败：该学生当前没有选这个教学班';
        END IF;
        UPDATE enrollment SET state = 'DROPPED' WHERE enrollment_id = v_eid;
    END IF;
    CALL sp_sel_clear_ctx();
    COMMIT;

    SELECT v_eid AS enrollment_id, IF(p_action = 'ADD', 'ENROLLED', 'DROPPED') AS state;
END$$

-- 7. 学生提交免听申请（挂本人在读的选课记录）
DROP PROCEDURE IF EXISTS sp_submit_exempt_application$$
CREATE PROCEDURE sp_submit_exempt_application(
    IN p_actor_id      BIGINT UNSIGNED,
    IN p_enrollment_id BIGINT UNSIGNED,
    IN p_reason        VARCHAR(500),
    IN p_now           DATETIME(3)
)
BEGIN
    DECLARE v_found   TINYINT DEFAULT 1;
    DECLARE v_now     DATETIME(3);
    DECLARE v_student CHAR(10);
    DECLARE v_state   VARCHAR(16);
    DECLARE v_exempt  TINYINT;
    DECLARE v_app_id  BIGINT UNSIGNED;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：申请理由不能为空';
    END IF;

    START TRANSACTION;
    SELECT student_no, state, is_exempt INTO v_student, v_state, v_exempt
      FROM enrollment WHERE enrollment_id = p_enrollment_id FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：选课记录不存在';
    END IF;
    CALL sp_sel_require_student(p_actor_id, v_student, '免听申请失败');
    IF v_state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：只能为在读的课程申请免听';
    END IF;
    IF v_exempt = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：这门课已经免听';
    END IF;
    IF EXISTS (SELECT 1 FROM exempt_application WHERE enrollment_id = p_enrollment_id AND status = 'PENDING') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：这门课已有待审批的免听申请';
    END IF;

    INSERT INTO exempt_application (enrollment_id, applicant_id, reason, submitted_at)
    VALUES (p_enrollment_id, p_actor_id, p_reason, v_now);
    SET v_app_id = LAST_INSERT_ID();
    COMMIT;

    SELECT v_app_id AS application_id, p_enrollment_id AS enrollment_id, 'PENDING' AS status;
END$$

-- 8. 教务审批免听：通过时同一事务把选课记录标为免听（免听课不再参与上课时间冲突检查）
DROP PROCEDURE IF EXISTS sp_review_exempt_application$$
CREATE PROCEDURE sp_review_exempt_application(
    IN p_actor_id       BIGINT UNSIGNED,
    IN p_application_id BIGINT UNSIGNED,
    IN p_decision       VARCHAR(10),
    IN p_opinion        VARCHAR(500),
    IN p_now            DATETIME(3)
)
BEGIN
    DECLARE v_found  TINYINT DEFAULT 1;
    DECLARE v_now    DATETIME(3);
    DECLARE v_eid    BIGINT UNSIGNED;
    DECLARE v_status VARCHAR(10);
    DECLARE v_state  VARCHAR(16);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    IF p_decision IS NULL OR p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：审批结论只能是 APPROVED 或 REJECTED';
    END IF;
    CALL sp_sel_require_admin(p_actor_id, '免听审批失败');

    START TRANSACTION;
    SELECT enrollment_id, status INTO v_eid, v_status
      FROM exempt_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：申请不存在';
    END IF;
    IF v_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：该申请已经审批过';
    END IF;
    SELECT state INTO v_state FROM enrollment WHERE enrollment_id = v_eid FOR UPDATE;
    IF p_decision = 'APPROVED' AND v_state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：该课程已退选或已结课';
    END IF;

    UPDATE exempt_application
       SET status = p_decision, reviewer_id = p_actor_id, review_opinion = p_opinion, reviewed_at = v_now
     WHERE application_id = p_application_id;
    IF p_decision = 'APPROVED' THEN
        UPDATE enrollment SET is_exempt = 1 WHERE enrollment_id = v_eid;
    END IF;
    COMMIT;

    SELECT p_application_id AS application_id, p_decision AS status, v_eid AS enrollment_id;
END$$

-- 9. 学生提交重修 / 补修申请
DROP PROCEDURE IF EXISTS sp_submit_retake_application$$
CREATE PROCEDURE sp_submit_retake_application(
    IN p_actor_id                BIGINT UNSIGNED,
    IN p_student_no              CHAR(10),
    IN p_course_code             VARCHAR(20),
    IN p_term_code               CHAR(11),
    IN p_replacement_course_code VARCHAR(20),
    IN p_study_type              VARCHAR(16),
    IN p_require_payment         BOOLEAN,
    IN p_reason                  VARCHAR(500),
    IN p_now                     DATETIME(3)
)
BEGIN
    DECLARE v_now    DATETIME(3);
    DECLARE v_dup    INT DEFAULT 0;
    DECLARE v_app_id BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    IF p_study_type IS NULL OR p_study_type NOT IN ('RETAKE', 'MAKEUP_STUDY') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：类型只能是 RETAKE（重修）或 MAKEUP_STUDY（补修）';
    END IF;
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：申请理由不能为空';
    END IF;
    CALL sp_sel_require_student(p_actor_id, p_student_no, '重修申请失败');

    START TRANSACTION;
    SELECT COUNT(*) INTO v_dup
      FROM retake_application
     WHERE student_no = p_student_no AND course_code = p_course_code AND term_code = p_term_code
       AND status IN ('PENDING', 'APPROVED')
       FOR UPDATE;
    IF v_dup > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：本学期这门课已有待审或已通过的申请';
    END IF;

    INSERT INTO retake_application (student_no, course_code, term_code, replacement_course_code,
                                    study_type, reason, payment_state, submitted_at)
    VALUES (p_student_no, p_course_code, p_term_code, p_replacement_course_code,
            p_study_type, p_reason, IF(COALESCE(p_require_payment, FALSE), 'PENDING', 'NOT_REQUIRED'), v_now);
    SET v_app_id = LAST_INSERT_ID();
    COMMIT;

    SELECT v_app_id AS application_id, 'PENDING' AS status;
END$$

-- 10. 财务回写缴费结果（按流水号幂等）
DROP PROCEDURE IF EXISTS sp_confirm_retake_payment$$
CREATE PROCEDURE sp_confirm_retake_payment(
    IN p_application_id BIGINT UNSIGNED,
    IN p_payment_ref    VARCHAR(64)
)
proc: BEGIN
    DECLARE v_found  TINYINT DEFAULT 1;
    DECLARE v_pay    VARCHAR(16);
    DECLARE v_ref    VARCHAR(64);
    DECLARE v_status VARCHAR(10);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_payment_ref IS NULL OR CHAR_LENGTH(TRIM(p_payment_ref)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：财务流水号不能为空';
    END IF;

    START TRANSACTION;
    SELECT payment_state, payment_ref, status INTO v_pay, v_ref, v_status
      FROM retake_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：申请不存在';
    END IF;
    IF v_pay = 'PAID' AND v_ref = p_payment_ref THEN
        COMMIT;
        SELECT p_application_id AS application_id, 'PAID' AS payment_state, 1 AS idempotent;
        LEAVE proc;
    END IF;
    IF v_status IN ('REJECTED', 'WITHDRAWN') OR v_pay <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：该申请已驳回、撤回、无需缴费或已用其他流水缴费';
    END IF;

    UPDATE retake_application SET payment_state = 'PAID', payment_ref = p_payment_ref
     WHERE application_id = p_application_id;
    COMMIT;

    SELECT p_application_id AS application_id, 'PAID' AS payment_state, 0 AS idempotent;
END$$

-- 11. 教务审批重修 / 补修申请
DROP PROCEDURE IF EXISTS sp_review_retake_application$$
CREATE PROCEDURE sp_review_retake_application(
    IN p_actor_id       BIGINT UNSIGNED,
    IN p_application_id BIGINT UNSIGNED,
    IN p_decision       VARCHAR(10),
    IN p_opinion        VARCHAR(500),
    IN p_now            DATETIME(3)
)
BEGIN
    DECLARE v_found  TINYINT DEFAULT 1;
    DECLARE v_now    DATETIME(3);
    DECLARE v_status VARCHAR(10);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_found = 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, NOW(3));
    IF p_decision IS NULL OR p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：审批结论只能是 APPROVED 或 REJECTED';
    END IF;
    CALL sp_sel_require_admin(p_actor_id, '重修审批失败');

    START TRANSACTION;
    SELECT status INTO v_status FROM retake_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_found = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：申请不存在';
    END IF;
    IF v_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：该申请已经审批过';
    END IF;

    UPDATE retake_application
       SET status = p_decision, reviewer_id = p_actor_id, review_opinion = p_opinion, reviewed_at = v_now
     WHERE application_id = p_application_id;
    COMMIT;

    SELECT p_application_id AS application_id, p_decision AS status;
END$$

DELIMITER ;

-- ----------------------------------------------------------------------------
-- 五、视图
-- ----------------------------------------------------------------------------

-- 教学班名额：计划容量、最小教室座位、木桶生效上限、已选、余量（演示“已满”用）
CREATE OR REPLACE VIEW v_section_seat AS
SELECT s.section_id,
       s.term_code,
       s.course_code,
       c.course_name,
       s.section_no,
       s.offering_kind,
       s.status,
       s.planned_capacity,
       (SELECT MIN(r.seat_count)
          FROM course_schedule cs
          JOIN classroom r ON r.room_code = cs.room_code
         WHERE cs.section_id = s.section_id AND cs.status = 'ACTIVE') AS min_room_seats,
       s.effective_capacity,
       s.enrolled_count,
       GREATEST(CAST(s.effective_capacity AS SIGNED) - CAST(s.enrolled_count AS SIGNED), 0) AS remaining,
       s.min_enrollment
  FROM teaching_section s
  JOIN course c ON c.course_code = s.course_code;

-- 学生选课结果（K12）：课程、学分、教师、来源、修读类型、是否免听
CREATE OR REPLACE VIEW v_student_enrollment AS
SELECT e.enrollment_id,
       e.student_no,
       st.student_name,
       st.class_no,
       s.term_code,
       s.section_id,
       s.section_no,
       c.course_code,
       c.course_name,
       c.credits,
       s.offering_kind,
       e.state,
       e.enroll_source,
       e.study_type,
       e.is_exempt,
       r.round_name,
       e.selected_at,
       (SELECT GROUP_CONCAT(t.teacher_name
                            ORDER BY FIELD(x.role, 'LEAD', 'CO_LEAD', 'LAB_INSTRUCTOR', 'SUBSTITUTE'), x.teacher_no
                            SEPARATOR '、')
          FROM section_teacher x
          JOIN teacher t ON t.teacher_no = x.teacher_no
         WHERE x.section_id = s.section_id) AS teachers
  FROM enrollment e
  JOIN student st         ON st.student_no = e.student_no
  JOIN teaching_section s ON s.section_id = e.section_id
  JOIN course c           ON c.course_code = s.course_code
  LEFT JOIN selection_round r ON r.round_id = e.round_id;

-- 教师上课名单：只给授课团队看本班在读学生，带免听标记（排除已停开教学班）
CREATE OR REPLACE VIEW v_section_roster AS
SELECT x.teacher_no,
       x.role,
       s.term_code,
       s.section_id,
       c.course_name,
       s.section_no,
       e.student_no,
       st.student_name,
       st.class_no,
       e.study_type,
       e.is_exempt
  FROM section_teacher x
  JOIN teaching_section s ON s.section_id = x.section_id AND s.status <> 'CANCELLED'
  JOIN course c           ON c.course_code = s.course_code
  JOIN enrollment e       ON e.section_id = s.section_id AND e.state IN ('ENROLLED', 'COMPLETED')
  JOIN student st         ON st.student_no = e.student_no;
