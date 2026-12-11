-- ============================================================================
-- 课程管理模块（除选课外）｜MySQL 原生函数、触发器与存储过程
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 内容清单：
--   一、周次开关位图辅助函数
--       - fn_make_week_mask(start_week, end_week, mode)
--       - fn_format_week_mask(week_mask)
--   二、核心共享校验与容量同步过程（供触发器与业务入口共用）
--       - sp_validate_schedule_row(...)  ：资源行加锁串行化 + 5道安检关 + 校区午休 + 必修人数底线 + 不低于已选人数
--       - sp_sync_section_capacity(...)  ：木桶联动重算 teaching_section.effective_capacity
--       - sp_validate_class_binding(...) ：必修行政班绑定的座位数底线与撞课复核（新增/改绑共用）
--   三、底层触发器防线（即使直连 MySQL 手动写表也 100% 拦截脏数据）
--       - course_schedule  : BEFORE INSERT / BEFORE UPDATE / AFTER INSERT / AFTER UPDATE / AFTER DELETE
--       - teaching_section : BEFORE INSERT（新建只能为草稿，生效容量强制归零）
--                            BEFORE UPDATE（容量一律按教室木桶重算 + 发布态主讲与 BIT_COUNT 学时双对账）
--       - section_class    : BEFORE INSERT / BEFORE UPDATE（新增或改为必修绑定时复核座位数与撞课）
--   四、业务存储过程入口
--       - sp_generate_sections_from_program ：按培养方案批量生成本学期草稿教学班
--       - sp_assign_schedule                ：标准排课入口（自动填充 term_code 与 week_desc）
--       - sp_publish_section                ：学时对账与主讲校验后发布教学班（DRAFT -> SCHEDULED）
--       - sp_approve_adjustment             ：单事务审批 4 类调停课（含位图自动拆周与临时代课入队）
--       - sp_recommend_rooms                ：按时间/周次/类型/座位数升序推荐空闲合规教室
-- ============================================================================

SET NAMES utf8mb4;

DELIMITER $$

-- ----------------------------------------------------------------------------
-- 一、周次开关位图辅助函数
-- ----------------------------------------------------------------------------

DROP FUNCTION IF EXISTS fn_make_week_mask$$
CREATE FUNCTION fn_make_week_mask(
    p_start_week TINYINT UNSIGNED,
    p_end_week   TINYINT UNSIGNED,
    p_mode       VARCHAR(8)
) RETURNS INT UNSIGNED
DETERMINISTIC
COMMENT '按起止周与模式(ALL/ODD/EVEN)生成30位教学周次开关位图'
BEGIN
    DECLARE v_w    TINYINT UNSIGNED;
    DECLARE v_mask BIGINT UNSIGNED DEFAULT 0;

    IF p_start_week < 1 OR p_end_week > 30 OR p_start_week > p_end_week THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[周次参数非法] 起止周次必须在 1..30 之间且起始周不大于结束周';
    END IF;

    SET v_w = p_start_week;
    WHILE v_w <= p_end_week DO
        IF p_mode = 'ALL'
           OR (p_mode = 'ODD'  AND MOD(v_w, 2) = 1)
           OR (p_mode = 'EVEN' AND MOD(v_w, 2) = 0) THEN
            SET v_mask = v_mask | (CAST(1 AS UNSIGNED) << (v_w - 1));
        END IF;
        SET v_w = v_w + 1;
    END WHILE;

    IF v_mask = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[周次参数非法] 指定起止周与单双周模式下未选中任何教学周';
    END IF;

    RETURN CAST(v_mask AS UNSIGNED);
END$$

DROP FUNCTION IF EXISTS fn_format_week_mask$$
CREATE FUNCTION fn_format_week_mask(
    p_mask INT UNSIGNED
) RETURNS VARCHAR(64)
DETERMINISTIC
COMMENT '将30位周次开关位图格式化为人类可读文本，如 3-4,6-18周'
BEGIN
    DECLARE v_w         TINYINT UNSIGNED DEFAULT 1;
    DECLARE v_run_start TINYINT UNSIGNED DEFAULT 0;
    DECLARE v_run_end   TINYINT UNSIGNED DEFAULT 0;
    DECLARE v_result    VARCHAR(64) DEFAULT '';
    DECLARE v_seg       VARCHAR(16);

    IF p_mask IS NULL OR p_mask = 0 THEN
        RETURN '';
    END IF;

    WHILE v_w <= 31 DO
        IF v_w <= 30 AND ((p_mask & (CAST(1 AS UNSIGNED) << (v_w - 1))) <> 0) THEN
            IF v_run_start = 0 THEN
                SET v_run_start = v_w;
            END IF;
            SET v_run_end = v_w;
        ELSE
            IF v_run_start > 0 THEN
                IF v_run_start = v_run_end THEN
                    SET v_seg = CAST(v_run_start AS CHAR);
                ELSE
                    SET v_seg = CONCAT(v_run_start, '-', v_run_end);
                END IF;
                SET v_result = IF(v_result = '', v_seg, CONCAT(v_result, ',', v_seg));
                SET v_run_start = 0;
                SET v_run_end   = 0;
            END IF;
        END IF;
        SET v_w = v_w + 1;
    END WHILE;

    RETURN CONCAT(v_result, '周');
END$$

-- ----------------------------------------------------------------------------
-- 二、核心共享校验与木桶容量同步过程
-- ----------------------------------------------------------------------------

DROP PROCEDURE IF EXISTS sp_sync_section_capacity$$
CREATE PROCEDURE sp_sync_section_capacity(
    IN p_section_id BIGINT UNSIGNED
)
COMMENT '按木桶效应重算并回写教学班 effective_capacity'
BEGIN
    DECLARE v_min_seat    SMALLINT UNSIGNED DEFAULT NULL;
    DECLARE v_planned_cap SMALLINT UNSIGNED DEFAULT NULL;
    DECLARE v_eff_cap     SMALLINT UNSIGNED DEFAULT 0;

    SELECT planned_capacity
      INTO v_planned_cap
      FROM teaching_section
     WHERE section_id = p_section_id
       FOR UPDATE;

    SELECT MIN(r.seat_count)
      INTO v_min_seat
      FROM course_schedule cs
      JOIN classroom r ON r.room_code = cs.room_code
     WHERE cs.section_id = p_section_id
       AND cs.status = 'ACTIVE'
       FOR SHARE OF cs;

    IF v_min_seat IS NULL THEN
        SET v_eff_cap = 0;
    ELSEIF v_planned_cap IS NULL THEN
        SET v_eff_cap = v_min_seat;
    ELSE
        SET v_eff_cap = LEAST(v_planned_cap, v_min_seat);
    END IF;

    UPDATE teaching_section
       SET effective_capacity = v_eff_cap
     WHERE section_id = p_section_id;
END$$

DROP PROCEDURE IF EXISTS sp_validate_schedule_row$$
CREATE PROCEDURE sp_validate_schedule_row(
    IN p_exclude_id         BIGINT UNSIGNED,
    IN p_section_id         BIGINT UNSIGNED,
    IN p_term_code          CHAR(11),
    IN p_teacher_no         VARCHAR(20),
    IN p_room_code          VARCHAR(24),
    IN p_required_room_type VARCHAR(16),
    IN p_day_of_week        TINYINT UNSIGNED,
    IN p_start_period       TINYINT UNSIGNED,
    IN p_end_period         TINYINT UNSIGNED,
    IN p_week_mask          INT UNSIGNED,
    IN p_status             VARCHAR(16)
)
COMMENT '排课 5 道安检关 + 必修人数座位数底线 + 木桶容量不低于已选人数校验'
proc_main: BEGIN
    DECLARE v_sec_status         VARCHAR(16);
    DECLARE v_planned_cap        SMALLINT UNSIGNED;
    DECLARE v_enrolled_cnt       SMALLINT UNSIGNED;
    DECLARE v_term_weeks         TINYINT UNSIGNED;
    DECLARE v_teacher_active     TINYINT UNSIGNED;
    DECLARE v_teacher_name       VARCHAR(50);
    DECLARE v_room_active        TINYINT UNSIGNED;
    DECLARE v_room_type          VARCHAR(16);
    DECLARE v_seat_count         SMALLINT UNSIGNED;
    DECLARE v_other_min_seat     SMALLINT UNSIGNED;
    DECLARE v_new_min_seat       SMALLINT UNSIGNED;
    DECLARE v_new_eff_cap        SMALLINT UNSIGNED;
    DECLARE v_mandatory_students INT UNSIGNED DEFAULT 0;
    DECLARE v_clash_course       VARCHAR(120);
    DECLARE v_clash_extra        VARCHAR(120);
    DECLARE v_clash_start        TINYINT UNSIGNED;
    DECLARE v_clash_end          TINYINT UNSIGNED;
    DECLARE v_lock_cnt           INT UNSIGNED;
    DECLARE v_campus_code        VARCHAR(10);
    DECLARE v_morning_end        TIME;
    DECLARE v_afternoon_start    TIME;
    DECLARE v_seg_start          TIME;
    DECLARE v_seg_end            TIME;
    DECLARE v_msg                VARCHAR(255);

    -- ------------------------------------------------------------------------
    -- 并发防线：先按 教学班 -> 教室 -> 教师 -> 必修行政班 的固定顺序给资源行加排他锁，
    -- 让争用同一资源的排课事务串行执行；后续冲突查询一律使用 FOR SHARE 当前读，
    -- 保证在 REPEATABLE READ 下也能读到已提交的最新排课，而不是事务开始时的快照。
    -- ------------------------------------------------------------------------
    SELECT status, planned_capacity, enrolled_count
      INTO v_sec_status, v_planned_cap, v_enrolled_cnt
      FROM teaching_section
     WHERE section_id = p_section_id
       FOR UPDATE;

    -- 若本操作将某段排课改为 CANCELLED，需确保不会把已有选课学生的教学班清空至无教室可用
    IF p_status = 'CANCELLED' THEN
        IF v_enrolled_cnt > 0 THEN
            SELECT MIN(r.seat_count)
              INTO v_other_min_seat
              FROM course_schedule cs
              JOIN classroom r ON r.room_code = cs.room_code
             WHERE cs.section_id = p_section_id
               AND cs.status = 'ACTIVE'
               AND (p_exclude_id IS NULL OR cs.schedule_id <> p_exclude_id)
               FOR SHARE OF cs;

            IF v_other_min_seat IS NULL THEN
                SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = '[容量冲突] 该教学班已有已选学生，禁止取消最后一条有效排课';
            END IF;
        END IF;
        LEAVE proc_main;
    END IF;

    SELECT COUNT(*) INTO v_lock_cnt FROM classroom WHERE room_code  = p_room_code  FOR UPDATE;
    SELECT COUNT(*) INTO v_lock_cnt FROM teacher   WHERE teacher_no = p_teacher_no FOR UPDATE;
    SELECT COUNT(*)
      INTO v_lock_cnt
      FROM admin_class ac
      JOIN section_class sc ON sc.class_no = ac.class_no
     WHERE sc.section_id = p_section_id
       AND sc.bind_type = 'MANDATORY'
       FOR UPDATE OF ac
       FOR SHARE OF sc;

    -- ------------------------------------------------------------------------
    -- 安检关 1：基础合法性（教学班状态、学期周数边界、教师/教室状态、教室类型、容量底线）
    -- ------------------------------------------------------------------------
    IF v_sec_status IN ('COMPLETED', 'CANCELLED') THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[状态非法] 教学班已结课或已停开，禁止新增或修改排课';
    END IF;

    SELECT week_count INTO v_term_weeks FROM term WHERE term_code = p_term_code;
    IF CAST(p_week_mask AS UNSIGNED) >= (CAST(1 AS UNSIGNED) << v_term_weeks) THEN
        SET v_msg = CONCAT('[周次越界] 排课周次超出了学期 ', p_term_code, ' 的总教学周数(', v_term_weeks, '周)');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT is_active, teacher_name
      INTO v_teacher_active, v_teacher_name
      FROM teacher
     WHERE teacher_no = p_teacher_no;

    IF v_teacher_active = 0 THEN
        SET v_msg = CONCAT('[教师停用] 教师 ', v_teacher_name, '(', p_teacher_no, ') 已停用，无法排课');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    SELECT is_active, room_type, seat_count, campus_code
      INTO v_room_active, v_room_type, v_seat_count, v_campus_code
      FROM classroom
     WHERE room_code = p_room_code;

    IF v_room_active = 0 THEN
        SET v_msg = CONCAT('[教室停用] 教室 ', p_room_code, ' 未启用，无法排课');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 教室类型校验：ANY 全部放行；MULTIMEDIA 兼容 MULTIMEDIA/SMART；其余要求精确匹配
    IF p_required_room_type <> 'ANY' THEN
        IF NOT (
            (p_required_room_type = 'MULTIMEDIA' AND v_room_type IN ('MULTIMEDIA', 'SMART'))
            OR (v_room_type = p_required_room_type)
        ) THEN
            SET v_msg = CONCAT('[教室类型不匹配] 本段排课要求 ', p_required_room_type,
                               ' 教室，目标教室 ', p_room_code, ' 实际类型为 ', v_room_type);
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 校区午休边界：本段连排的实际时间跨度不得与教室所在校区的午休窗口重叠
    -- （如校本部/沙河 12:15-13:00 禁止第 5-6 节连排；未配置午休边界的校区不限制）
    SELECT morning_end, afternoon_start
      INTO v_morning_end, v_afternoon_start
      FROM timetable_break
     WHERE campus_code = v_campus_code;

    IF v_morning_end IS NOT NULL THEN
        SELECT MIN(start_time), MAX(end_time)
          INTO v_seg_start, v_seg_end
          FROM period_time
         WHERE period_no BETWEEN p_start_period AND p_end_period;

        IF v_seg_start < v_afternoon_start AND v_seg_end > v_morning_end THEN
            SET v_msg = CONCAT('[午休冲突] 教室 ', p_room_code, ' 所在校区(', v_campus_code, ')午休 ',
                               TIME_FORMAT(v_morning_end, '%H:%i'), '-', TIME_FORMAT(v_afternoon_start, '%H:%i'),
                               '，第', p_start_period, '-', p_end_period, '节连排跨越午休');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 必修行政班总人数座位数硬底线（选项 A：座位数不得小于绑定必修行政班的在读总人数）
    SELECT COUNT(*)
      INTO v_mandatory_students
      FROM section_class sc
      JOIN student st ON st.class_no = sc.class_no AND st.academic_state = 'ACTIVE'
     WHERE sc.section_id = p_section_id
       AND sc.bind_type = 'MANDATORY'
       FOR SHARE OF sc;

    IF v_mandatory_students > 0 AND v_seat_count < v_mandatory_students THEN
        SET v_msg = CONCAT('[必修人数超座] 目标教室 ', p_room_code, ' 座位数(', v_seat_count,
                           ')小于绑定必修行政班在读总人数(', v_mandatory_students, ')');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 木桶容量反向兜底：变更后教学班生效容量不得低于当前已选人数
    IF v_enrolled_cnt > 0 THEN
        SELECT MIN(r.seat_count)
          INTO v_other_min_seat
          FROM course_schedule cs
          JOIN classroom r ON r.room_code = cs.room_code
         WHERE cs.section_id = p_section_id
           AND cs.status = 'ACTIVE'
           AND (p_exclude_id IS NULL OR cs.schedule_id <> p_exclude_id)
           FOR SHARE OF cs;

        SET v_new_min_seat = IF(v_other_min_seat IS NULL, v_seat_count, LEAST(v_seat_count, v_other_min_seat));
        SET v_new_eff_cap  = IF(v_planned_cap IS NULL, v_new_min_seat, LEAST(v_planned_cap, v_new_min_seat));

        IF v_new_eff_cap < v_enrolled_cnt THEN
            SET v_msg = CONCAT('[容量低于已选人数] 排入教室 ', p_room_code, '(座位数', v_seat_count,
                               ')后生效上限为 ', v_new_eff_cap, '，低于当前已选人数(', v_enrolled_cnt, ')');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- ------------------------------------------------------------------------
    -- 安检关 2：教室不撞车（禁止双师同堂，同教室同周次同节次绝对互斥）
    -- ------------------------------------------------------------------------
    SET v_clash_course = NULL;
    SELECT c.course_name, cs.start_period, cs.end_period
      INTO v_clash_course, v_clash_start, v_clash_end
      FROM course_schedule cs
      JOIN teaching_section ts ON ts.section_id = cs.section_id
      JOIN course c ON c.course_code = ts.course_code
     WHERE cs.term_code = p_term_code
       AND cs.status = 'ACTIVE'
       AND cs.room_code = p_room_code
       AND cs.day_of_week = p_day_of_week
       AND cs.start_period <= p_end_period
       AND p_start_period <= cs.end_period
       AND (cs.week_mask & p_week_mask) <> 0
       AND (p_exclude_id IS NULL OR cs.schedule_id <> p_exclude_id)
     LIMIT 1
       FOR SHARE OF cs;

    IF v_clash_course IS NOT NULL THEN
        SET v_msg = CONCAT('[教室冲突] 教室 ', p_room_code, ' 在周', p_day_of_week,
                           '第', v_clash_start, '-', v_clash_end, '节与《', v_clash_course, '》周次重叠');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- ------------------------------------------------------------------------
    -- 安检关 3：教师不撞车（同一教师同一时间不能分身两处上课）
    -- ------------------------------------------------------------------------
    SET v_clash_course = NULL;
    SELECT c.course_name, cs.start_period, cs.end_period
      INTO v_clash_course, v_clash_start, v_clash_end
      FROM course_schedule cs
      JOIN teaching_section ts ON ts.section_id = cs.section_id
      JOIN course c ON c.course_code = ts.course_code
     WHERE cs.term_code = p_term_code
       AND cs.status = 'ACTIVE'
       AND cs.teacher_no = p_teacher_no
       AND cs.day_of_week = p_day_of_week
       AND cs.start_period <= p_end_period
       AND p_start_period <= cs.end_period
       AND (cs.week_mask & p_week_mask) <> 0
       AND (p_exclude_id IS NULL OR cs.schedule_id <> p_exclude_id)
     LIMIT 1
       FOR SHARE OF cs;

    IF v_clash_course IS NOT NULL THEN
        SET v_msg = CONCAT('[教师冲突] 教师 ', v_teacher_name, '(', p_teacher_no, ')在周', p_day_of_week,
                           '第', v_clash_start, '-', v_clash_end, '节已安排《', v_clash_course, '》且周次重叠');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- ------------------------------------------------------------------------
    -- 安检关 4a：本教学班不自撞
    -- ------------------------------------------------------------------------
    SET v_clash_start = NULL;
    SELECT cs.start_period, cs.end_period
      INTO v_clash_start, v_clash_end
      FROM course_schedule cs
     WHERE cs.section_id = p_section_id
       AND cs.status = 'ACTIVE'
       AND cs.day_of_week = p_day_of_week
       AND cs.start_period <= p_end_period
       AND p_start_period <= cs.end_period
       AND (cs.week_mask & p_week_mask) <> 0
       AND (p_exclude_id IS NULL OR cs.schedule_id <> p_exclude_id)
     LIMIT 1
       FOR SHARE OF cs;

    IF v_clash_start IS NOT NULL THEN
        SET v_msg = CONCAT('[教学班自冲突] 教学班(', p_section_id, ')在周', p_day_of_week,
                           '第', v_clash_start, '-', v_clash_end, '节已有重叠周次的排课');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- ------------------------------------------------------------------------
    -- 安检关 4b：必修行政班不撞车（共享 MANDATORY 行政班的不同教学班不可时间重叠）
    -- ------------------------------------------------------------------------
    SET v_clash_course = NULL;
    SELECT c.course_name, ac.class_name, cs.start_period, cs.end_period
      INTO v_clash_course, v_clash_extra, v_clash_start, v_clash_end
      FROM section_class sc_self
      JOIN section_class sc_other
        ON sc_other.class_no = sc_self.class_no
       AND sc_other.bind_type = 'MANDATORY'
       AND sc_other.section_id <> p_section_id
      JOIN admin_class ac ON ac.class_no = sc_self.class_no
      JOIN course_schedule cs
        ON cs.section_id = sc_other.section_id
       AND cs.term_code = p_term_code
       AND cs.status = 'ACTIVE'
      JOIN teaching_section ts ON ts.section_id = cs.section_id
      JOIN course c ON c.course_code = ts.course_code
     WHERE sc_self.section_id = p_section_id
       AND sc_self.bind_type = 'MANDATORY'
       AND cs.day_of_week = p_day_of_week
       AND cs.start_period <= p_end_period
       AND p_start_period <= cs.end_period
       AND (cs.week_mask & p_week_mask) <> 0
     LIMIT 1
       FOR SHARE OF sc_self, sc_other, cs;

    IF v_clash_course IS NOT NULL THEN
        SET v_msg = CONCAT('[行政班冲突] 必修行政班 ', v_clash_extra, ' 在周', p_day_of_week,
                           '第', v_clash_start, '-', v_clash_end, '节已有《', v_clash_course, '》且周次重叠');
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- ------------------------------------------------------------------------
    -- 安检关 5：已选学生不撞车（选课开始/开学后调课兜底；排除免听学生）
    -- ------------------------------------------------------------------------
    IF v_enrolled_cnt > 0 THEN
        SET v_clash_course = NULL;
        SELECT c.course_name, e1.student_no, cs.start_period, cs.end_period
          INTO v_clash_course, v_clash_extra, v_clash_start, v_clash_end
          FROM enrollment e1
          JOIN enrollment e2
            ON e2.student_no = e1.student_no
           AND e2.section_id <> p_section_id
           AND e2.state = 'ENROLLED'
           AND e2.is_exempt = 0
          JOIN course_schedule cs
            ON cs.section_id = e2.section_id
           AND cs.term_code = p_term_code
           AND cs.status = 'ACTIVE'
          JOIN teaching_section ts ON ts.section_id = cs.section_id
          JOIN course c ON c.course_code = ts.course_code
         WHERE e1.section_id = p_section_id
           AND e1.state = 'ENROLLED'
           AND e1.is_exempt = 0
           AND cs.day_of_week = p_day_of_week
           AND cs.start_period <= p_end_period
           AND p_start_period <= cs.end_period
           AND (cs.week_mask & p_week_mask) <> 0
         LIMIT 1
           FOR SHARE OF cs;

        IF v_clash_course IS NOT NULL THEN
            SET v_msg = CONCAT('[学生冲突] 已选学生(', v_clash_extra, ')在周', p_day_of_week,
                               '第', v_clash_start, '-', v_clash_end, '节与已选《', v_clash_course, '》时间重叠');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;
END proc_main$$

-- ----------------------------------------------------------------------------
-- 三、底层触发器防线
-- ----------------------------------------------------------------------------

DROP TRIGGER IF EXISTS trg_cs_before_insert$$
CREATE TRIGGER trg_cs_before_insert
BEFORE INSERT ON course_schedule
FOR EACH ROW
BEGIN
    CALL sp_validate_schedule_row(
        NULL,
        NEW.section_id, NEW.term_code, NEW.teacher_no, NEW.room_code,
        NEW.required_room_type, NEW.day_of_week, NEW.start_period, NEW.end_period,
        NEW.week_mask, NEW.status
    );
END$$

DROP TRIGGER IF EXISTS trg_cs_before_update$$
CREATE TRIGGER trg_cs_before_update
BEFORE UPDATE ON course_schedule
FOR EACH ROW
BEGIN
    CALL sp_validate_schedule_row(
        OLD.schedule_id,
        NEW.section_id, NEW.term_code, NEW.teacher_no, NEW.room_code,
        NEW.required_room_type, NEW.day_of_week, NEW.start_period, NEW.end_period,
        NEW.week_mask, NEW.status
    );
END$$

DROP TRIGGER IF EXISTS trg_cs_after_insert$$
CREATE TRIGGER trg_cs_after_insert
AFTER INSERT ON course_schedule
FOR EACH ROW
BEGIN
    CALL sp_sync_section_capacity(NEW.section_id);
END$$

DROP TRIGGER IF EXISTS trg_cs_after_update$$
CREATE TRIGGER trg_cs_after_update
AFTER UPDATE ON course_schedule
FOR EACH ROW
BEGIN
    CALL sp_sync_section_capacity(NEW.section_id);
    IF OLD.section_id <> NEW.section_id THEN
        CALL sp_sync_section_capacity(OLD.section_id);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_cs_after_delete$$
CREATE TRIGGER trg_cs_after_delete
AFTER DELETE ON course_schedule
FOR EACH ROW
BEGIN
    CALL sp_sync_section_capacity(OLD.section_id);
END$$

-- 教学班新增防线：新建教学班尚无任何有效排课，只能以草稿身份进入，且生效容量只能由木桶规则推导
DROP TRIGGER IF EXISTS trg_ts_before_insert$$
CREATE TRIGGER trg_ts_before_insert
BEFORE INSERT ON teaching_section
FOR EACH ROW
BEGIN
    IF NEW.status <> 'DRAFT' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[状态非法] 新建教学班只能为草稿(DRAFT)，排齐学时并配置主讲后请通过 sp_publish_section 发布';
    END IF;

    IF NEW.enrolled_count <> 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[已选人数非法] 新建教学班的已选人数必须为 0';
    END IF;

    SET NEW.effective_capacity = 0;
END$$

-- 教学班更新防线：① 生效容量一律按木桶规则重算（禁止手工改写）；② 禁止非法状态跳转，所有进入发布态的转换均校验主讲与学时排齐
DROP TRIGGER IF EXISTS trg_ts_before_update$$
CREATE TRIGGER trg_ts_before_update
BEFORE UPDATE ON teaching_section
FOR EACH ROW
BEGIN
    DECLARE v_min_seat      SMALLINT UNSIGNED DEFAULT NULL;
    DECLARE v_lead_cnt      INT UNSIGNED DEFAULT 0;
    DECLARE v_req_lecture   SMALLINT UNSIGNED DEFAULT 0;
    DECLARE v_req_lab       SMALLINT UNSIGNED DEFAULT 0;
    DECLARE v_sch_lecture   INT UNSIGNED DEFAULT 0;
    DECLARE v_sch_lab       INT UNSIGNED DEFAULT 0;
    DECLARE v_msg           VARCHAR(255);

    -- 调整 planned_capacity、手工改写 effective_capacity 或木桶同步回写时，均按现有有效排课教室重算
    IF NOT (OLD.planned_capacity <=> NEW.planned_capacity)
       OR NOT (OLD.effective_capacity <=> NEW.effective_capacity) THEN
        SELECT MIN(r.seat_count)
          INTO v_min_seat
          FROM course_schedule cs
          JOIN classroom r ON r.room_code = cs.room_code
         WHERE cs.section_id = NEW.section_id
           AND cs.status = 'ACTIVE'
           FOR SHARE OF cs;

        IF v_min_seat IS NULL THEN
            SET NEW.effective_capacity = 0;
        ELSEIF NEW.planned_capacity IS NULL THEN
            SET NEW.effective_capacity = v_min_seat;
        ELSE
            SET NEW.effective_capacity = LEAST(NEW.planned_capacity, v_min_seat);
        END IF;

        IF NEW.enrolled_count > NEW.effective_capacity AND NEW.status NOT IN ('DRAFT', 'CANCELLED') THEN
            SET v_msg = CONCAT('[容量低于已选人数] 按木桶规则重算后生效上限为 ', NEW.effective_capacity,
                               '，低于当前已选人数(', NEW.enrolled_count, ')');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 状态转换合法性防线：已结课为终态；草稿/停开不可跳过排课直接结课
    IF OLD.status = 'COMPLETED' AND NEW.status <> 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[状态非法] 已结课(COMPLETED)的教学班为终态，不可变更为其他状态';
    END IF;

    IF OLD.status IN ('DRAFT', 'CANCELLED') AND NEW.status = 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = '[状态非法] 草稿或已停开的教学班不可直接转为已结课(COMPLETED)';
    END IF;

    -- 任何状态进入已排课/开放选课/开课中时：强制核验主讲教师 + BIT_COUNT 理论/实验学时双排齐
    IF OLD.status <> NEW.status AND NEW.status IN ('SCHEDULED', 'OPEN', 'IN_PROGRESS') THEN
        SELECT COUNT(*)
          INTO v_lead_cnt
          FROM section_teacher
         WHERE section_id = NEW.section_id
           AND role = 'LEAD'
           FOR SHARE;

        IF v_lead_cnt = 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = '[缺少主讲教师] 教学班尚未分配主讲教师(role=LEAD)，禁止发布排课';
        END IF;

        SELECT lecture_hours, lab_hours
          INTO v_req_lecture, v_req_lab
          FROM course
         WHERE course_code = NEW.course_code;

        SELECT COALESCE(SUM(CASE WHEN segment_type = 'THEORY'
                                 THEN BIT_COUNT(week_mask) * (end_period - start_period + 1)
                                 ELSE 0 END), 0),
               COALESCE(SUM(CASE WHEN segment_type = 'LAB'
                                 THEN BIT_COUNT(week_mask) * (end_period - start_period + 1)
                                 ELSE 0 END), 0)
          INTO v_sch_lecture, v_sch_lab
          FROM course_schedule
         WHERE section_id = NEW.section_id
           AND status = 'ACTIVE'
           FOR SHARE;

        IF v_sch_lecture <> v_req_lecture OR v_sch_lab <> v_req_lab THEN
            SET v_msg = CONCAT('[学时未排齐] 理论学时(已排', v_sch_lecture, '/应排', v_req_lecture,
                               ')，实验学时(已排', v_sch_lab, '/应排', v_req_lab, ')，请排齐后再发布');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;
END$$

-- 行政班绑定防线：给已排过课的教学班新增 MANDATORY 绑定，或把已有绑定改为 MANDATORY 时，复核座位数与撞课
DROP PROCEDURE IF EXISTS sp_validate_class_binding$$
CREATE PROCEDURE sp_validate_class_binding(
    IN p_section_id    BIGINT UNSIGNED,
    IN p_class_no      CHAR(10),
    IN p_ex_section_id BIGINT UNSIGNED,
    IN p_ex_class_no   CHAR(10)
)
COMMENT '必修行政班绑定复核：在读总人数不超已排教室最小座位数，且不与该行政班其他必修课撞车'
BEGIN
    DECLARE v_existing_students INT UNSIGNED DEFAULT 0;
    DECLARE v_new_students      INT UNSIGNED DEFAULT 0;
    DECLARE v_min_seat          SMALLINT UNSIGNED DEFAULT NULL;
    DECLARE v_term_code         CHAR(11);
    DECLARE v_lock_cnt          INT UNSIGNED;
    DECLARE v_clash_course      VARCHAR(120);
    DECLARE v_msg               VARCHAR(255);

    -- 与排课校验相同的加锁顺序（教学班 -> 行政班），避免并发绑定与排课交错漏检
    SELECT term_code INTO v_term_code FROM teaching_section WHERE section_id = p_section_id FOR UPDATE;
    SELECT COUNT(*) INTO v_lock_cnt FROM admin_class WHERE class_no = p_class_no FOR UPDATE;

    SELECT MIN(r.seat_count)
      INTO v_min_seat
      FROM course_schedule cs
      JOIN classroom r ON r.room_code = cs.room_code
     WHERE cs.section_id = p_section_id
       AND cs.status = 'ACTIVE'
       FOR SHARE OF cs;

    IF v_min_seat IS NOT NULL THEN
        -- 已有必修绑定人数（改绑场景排除被修改的原记录，避免重复计数）
        SELECT COUNT(*)
          INTO v_existing_students
          FROM section_class sc
          JOIN student st ON st.class_no = sc.class_no AND st.academic_state = 'ACTIVE'
         WHERE sc.section_id = p_section_id
           AND sc.bind_type = 'MANDATORY'
           AND sc.class_no <> p_class_no
           AND NOT (sc.section_id <=> p_ex_section_id AND sc.class_no <=> p_ex_class_no)
           FOR SHARE OF sc;

        SELECT COUNT(*)
          INTO v_new_students
          FROM student
         WHERE class_no = p_class_no
           AND academic_state = 'ACTIVE';

        IF (v_existing_students + v_new_students) > v_min_seat THEN
            SET v_msg = CONCAT('[必修人数超座] 绑定必修行政班 ', p_class_no, ' 后必修在读总人数为 ',
                               v_existing_students + v_new_students, '，超出已排教室最小座位数(', v_min_seat, ')');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;

        SET v_clash_course = NULL;
        SELECT c.course_name
          INTO v_clash_course
          FROM course_schedule cs_self
          JOIN section_class sc_other
            ON sc_other.class_no = p_class_no
           AND sc_other.bind_type = 'MANDATORY'
           AND sc_other.section_id <> p_section_id
           AND NOT (sc_other.section_id <=> p_ex_section_id AND sc_other.class_no <=> p_ex_class_no)
          JOIN course_schedule cs_other
            ON cs_other.section_id = sc_other.section_id
           AND cs_other.term_code = v_term_code
           AND cs_other.status = 'ACTIVE'
          JOIN teaching_section ts ON ts.section_id = cs_other.section_id
          JOIN course c ON c.course_code = ts.course_code
         WHERE cs_self.section_id = p_section_id
           AND cs_self.status = 'ACTIVE'
           AND cs_self.day_of_week = cs_other.day_of_week
           AND cs_self.start_period <= cs_other.end_period
           AND cs_other.start_period <= cs_self.end_period
           AND (cs_self.week_mask & cs_other.week_mask) <> 0
         LIMIT 1
           FOR SHARE OF cs_self, sc_other, cs_other;

        IF v_clash_course IS NOT NULL THEN
            SET v_msg = CONCAT('[行政班冲突] 行政班 ', p_class_no, ' 已有必修课《', v_clash_course, '》与当前排课撞车');
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_sc_before_insert$$
CREATE TRIGGER trg_sc_before_insert
BEFORE INSERT ON section_class
FOR EACH ROW
BEGIN
    IF NEW.bind_type = 'MANDATORY' THEN
        CALL sp_validate_class_binding(NEW.section_id, NEW.class_no, NULL, NULL);
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_sc_before_update$$
CREATE TRIGGER trg_sc_before_update
BEFORE UPDATE ON section_class
FOR EACH ROW
BEGIN
    -- 由 ELECTIVE_SCOPE 改为 MANDATORY，或把必修绑定改挂到其他教学班/行政班时，按新绑定重新复核
    IF NEW.bind_type = 'MANDATORY'
       AND NOT (OLD.bind_type = 'MANDATORY'
                AND OLD.section_id = NEW.section_id
                AND OLD.class_no = NEW.class_no) THEN
        CALL sp_validate_class_binding(NEW.section_id, NEW.class_no, OLD.section_id, OLD.class_no);
    END IF;
END$$

-- ----------------------------------------------------------------------------
-- 四、业务存储过程入口
-- ----------------------------------------------------------------------------

-- 1. 从培养方案按建议修读学期一键生成本学期草稿教学班
DROP PROCEDURE IF EXISTS sp_generate_sections_from_program$$
CREATE PROCEDURE sp_generate_sections_from_program(
    IN p_term_code           CHAR(11),
    IN p_program_id          BIGINT UNSIGNED,
    IN p_suggested_term      TINYINT UNSIGNED,
    IN p_default_planned_cap SMALLINT UNSIGNED
)
COMMENT '按培养方案与建议开课学期批量生成本学期01课堂草稿教学班'
BEGIN
    DECLARE v_term_exists INT UNSIGNED DEFAULT 0;
    DECLARE v_prog_exists INT UNSIGNED DEFAULT 0;

    SELECT COUNT(*) INTO v_term_exists FROM term WHERE term_code = p_term_code;
    IF v_term_exists = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[学期不存在] 目标学期代码未维护';
    END IF;

    SELECT COUNT(*) INTO v_prog_exists FROM program WHERE program_id = p_program_id AND status = 'ACTIVE';
    IF v_prog_exists = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[培养方案不可用] 目标培养方案不存在或未启用';
    END IF;

    INSERT IGNORE INTO teaching_section (
        term_code, course_code, section_no, offering_kind, planned_capacity, status
    )
    SELECT p_term_code, pc.course_code, '01', 'PLANNED', p_default_planned_cap, 'DRAFT'
      FROM program_course pc
      JOIN course c ON c.course_code = pc.course_code AND c.is_active = 1
     WHERE pc.program_id = p_program_id
       AND pc.suggested_term = p_suggested_term;

    SELECT ts.section_id, ts.term_code, ts.course_code, c.course_name,
           c.credits, c.lecture_hours, c.lab_hours, ts.section_no, ts.status
      FROM teaching_section ts
      JOIN course c ON c.course_code = ts.course_code
      JOIN program_course pc ON pc.course_code = ts.course_code
     WHERE ts.term_code = p_term_code
       AND pc.program_id = p_program_id
       AND pc.suggested_term = p_suggested_term
     ORDER BY ts.course_code, ts.section_no;
END$$

-- 2. 标准排课入口（自动回填受控冗余 term_code 与可读 week_desc，触发全部校验与容量联动）
DROP PROCEDURE IF EXISTS sp_assign_schedule$$
CREATE PROCEDURE sp_assign_schedule(
    IN  p_section_id         BIGINT UNSIGNED,
    IN  p_teacher_no         VARCHAR(20),
    IN  p_room_code          VARCHAR(24),
    IN  p_segment_type       VARCHAR(16),
    IN  p_required_room_type VARCHAR(16),
    IN  p_day_of_week        TINYINT UNSIGNED,
    IN  p_start_period       TINYINT UNSIGNED,
    IN  p_end_period         TINYINT UNSIGNED,
    IN  p_week_mask          INT UNSIGNED,
    OUT p_schedule_id        BIGINT UNSIGNED
)
COMMENT '为教学班新增一段规律排课，自动校验5道安检关并联动更新木桶生效容量'
BEGIN
    DECLARE v_term_code CHAR(11);
    DECLARE v_week_desc VARCHAR(64);

    SELECT term_code INTO v_term_code
      FROM teaching_section
     WHERE section_id = p_section_id;

    IF v_term_code IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[教学班不存在] 未找到指定的 teaching_section';
    END IF;

    SET v_week_desc = fn_format_week_mask(p_week_mask);

    INSERT INTO course_schedule (
        section_id, term_code, teacher_no, room_code,
        segment_type, required_room_type,
        day_of_week, start_period, end_period,
        week_mask, week_desc, status
    ) VALUES (
        p_section_id, v_term_code, p_teacher_no, p_room_code,
        p_segment_type, p_required_room_type,
        p_day_of_week, p_start_period, p_end_period,
        p_week_mask, v_week_desc, 'ACTIVE'
    );

    SET p_schedule_id = LAST_INSERT_ID();
END$$

-- 3. 教学班发布入口（强制 BIT_COUNT 理论/实验学时双排齐 + 存在主讲教师）
DROP PROCEDURE IF EXISTS sp_publish_section$$
CREATE PROCEDURE sp_publish_section(
    IN p_section_id BIGINT UNSIGNED
)
COMMENT '核验理论与实验学时排齐且已配主讲后，将教学班状态从 DRAFT 推进至 SCHEDULED'
BEGIN
    DECLARE v_status VARCHAR(16);

    SELECT status INTO v_status FROM teaching_section WHERE section_id = p_section_id;
    IF v_status IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[教学班不存在] 未找到指定的 teaching_section';
    END IF;
    IF v_status <> 'DRAFT' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[状态非法] 只有草稿(DRAFT)状态的教学班可执行排课发布';
    END IF;

    -- 由 trg_ts_before_update 自动校验主讲教师与 BIT_COUNT 理论/实验学时排齐
    UPDATE teaching_section
       SET status = 'SCHEDULED'
     WHERE section_id = p_section_id;

    SELECT ts.section_id, ts.course_code, c.course_name, ts.section_no,
           ts.planned_capacity, ts.effective_capacity, ts.status,
           c.lecture_hours AS req_lecture_hours,
           c.lab_hours     AS req_lab_hours
      FROM teaching_section ts
      JOIN course c ON c.course_code = ts.course_code
     WHERE ts.section_id = p_section_id;
END$$

-- 4. 调停课单事务审批（支持 4 类变更 + 位图自动拆周 + 临时代课教师自动补录团队）
DROP PROCEDURE IF EXISTS sp_approve_adjustment$$
CREATE PROCEDURE sp_approve_adjustment(
    IN p_adjustment_id BIGINT UNSIGNED,
    IN p_reviewer_id   BIGINT UNSIGNED,
    IN p_decision      VARCHAR(16),
    IN p_opinion       VARCHAR(300)
)
COMMENT '单事务审批调停课申请，冲突时整笔回滚保护原课表'
proc_adj: BEGIN
    DECLARE v_schedule_id     BIGINT UNSIGNED;
    DECLARE v_change_type     VARCHAR(24);
    DECLARE v_affected_mask   INT UNSIGNED;
    DECLARE v_new_room        VARCHAR(24);
    DECLARE v_new_day         TINYINT UNSIGNED;
    DECLARE v_new_start       TINYINT UNSIGNED;
    DECLARE v_new_end         TINYINT UNSIGNED;
    DECLARE v_new_mask        INT UNSIGNED;
    DECLARE v_new_teacher     VARCHAR(20);
    DECLARE v_adj_status      VARCHAR(16);

    DECLARE v_section_id      BIGINT UNSIGNED;
    DECLARE v_term_code       CHAR(11);
    DECLARE v_orig_teacher    VARCHAR(20);
    DECLARE v_orig_room       VARCHAR(24);
    DECLARE v_orig_seg_type   VARCHAR(16);
    DECLARE v_orig_req_room   VARCHAR(16);
    DECLARE v_orig_day        TINYINT UNSIGNED;
    DECLARE v_orig_start      TINYINT UNSIGNED;
    DECLARE v_orig_end        TINYINT UNSIGNED;
    DECLARE v_orig_mask       INT UNSIGNED;
    DECLARE v_orig_status     VARCHAR(16);
    DECLARE v_remain_mask     INT UNSIGNED;
    DECLARE v_target_teacher  VARCHAR(20);

    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_decision IS NULL OR p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[审批参数非法] 审批决定只能为 APPROVED 或 REJECTED';
    END IF;

    START TRANSACTION;

    SELECT schedule_id, change_type, affected_week_mask,
           new_room_code, new_day_of_week, new_start_period, new_end_period,
           new_week_mask, new_teacher_no, status
      INTO v_schedule_id, v_change_type, v_affected_mask,
           v_new_room, v_new_day, v_new_start, v_new_end,
           v_new_mask, v_new_teacher, v_adj_status
      FROM schedule_adjustment
     WHERE adjustment_id = p_adjustment_id
     FOR UPDATE;

    IF v_adj_status IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[申请不存在] 未找到指定的调停课申请单';
    END IF;
    IF v_adj_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[申请已处理] 只有待审批(PENDING)申请单可审批';
    END IF;

    IF p_decision = 'REJECTED' THEN
        UPDATE schedule_adjustment
           SET status = 'REJECTED',
               reviewer_id = p_reviewer_id,
               review_opinion = p_opinion,
               reviewed_at = CURRENT_TIMESTAMP(3)
         WHERE adjustment_id = p_adjustment_id;
        COMMIT;
        LEAVE proc_adj;
    END IF;

    SELECT section_id, term_code, teacher_no, room_code,
           segment_type, required_room_type,
           day_of_week, start_period, end_period, week_mask, status
      INTO v_section_id, v_term_code, v_orig_teacher, v_orig_room,
           v_orig_seg_type, v_orig_req_room,
           v_orig_day, v_orig_start, v_orig_end, v_orig_mask, v_orig_status
      FROM course_schedule
     WHERE schedule_id = v_schedule_id
     FOR UPDATE;

    IF v_orig_status <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[排课已失效] 目标原排课已取消，无法执行调停课';
    END IF;

    IF (v_orig_mask & v_affected_mask) <> v_affected_mask THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '[周次不匹配] 申请影响的周次超出原排课有效周次范围';
    END IF;

    SET v_remain_mask = v_orig_mask & (~v_affected_mask);

    -- 若涉及新授课/代课教师且尚未在本班授课团队内，自动以 SUBSTITUTE(不可录分) 身份补录
    SET v_target_teacher = COALESCE(v_new_teacher, v_orig_teacher);
    IF v_new_teacher IS NOT NULL THEN
        INSERT IGNORE INTO section_teacher (section_id, teacher_no, role, can_enter_score)
        VALUES (v_section_id, v_new_teacher, 'SUBSTITUTE', 0);
    END IF;

    IF v_change_type = 'MOVE_ALL' THEN
        UPDATE course_schedule
           SET room_code    = v_new_room,
               day_of_week  = v_new_day,
               start_period = v_new_start,
               end_period   = v_new_end,
               teacher_no   = v_target_teacher,
               week_mask    = COALESCE(v_new_mask, v_orig_mask),
               week_desc    = fn_format_week_mask(COALESCE(v_new_mask, v_orig_mask))
         WHERE schedule_id = v_schedule_id;

    ELSEIF v_change_type = 'CANCEL_WEEKS' THEN
        IF v_remain_mask = 0 THEN
            UPDATE course_schedule
               SET status = 'CANCELLED'
             WHERE schedule_id = v_schedule_id;
        ELSE
            UPDATE course_schedule
               SET week_mask = v_remain_mask,
                   week_desc = fn_format_week_mask(v_remain_mask)
             WHERE schedule_id = v_schedule_id;
        END IF;

    ELSEIF v_change_type = 'MOVE_WEEKS' THEN
        IF v_remain_mask = 0 THEN
            -- 实际移走了原排课的全部剩余周次，直接原位更新，避免先取消最后一段触发保护
            UPDATE course_schedule
               SET room_code    = v_new_room,
                   day_of_week  = v_new_day,
                   start_period = v_new_start,
                   end_period   = v_new_end,
                   teacher_no   = v_target_teacher,
                   week_mask    = v_new_mask,
                   week_desc    = fn_format_week_mask(v_new_mask)
             WHERE schedule_id = v_schedule_id;
        ELSE
            -- 先从原记录位图抠出受影响周次（释放原时间/教室），再插入调入周次的新记录
            UPDATE course_schedule
               SET week_mask = v_remain_mask,
                   week_desc = fn_format_week_mask(v_remain_mask)
             WHERE schedule_id = v_schedule_id;

            INSERT INTO course_schedule (
                section_id, term_code, teacher_no, room_code,
                segment_type, required_room_type,
                day_of_week, start_period, end_period,
                week_mask, week_desc, status
            ) VALUES (
                v_section_id, v_term_code, v_target_teacher, v_new_room,
                v_orig_seg_type, v_orig_req_room,
                v_new_day, v_new_start, v_new_end,
                v_new_mask, fn_format_week_mask(v_new_mask), 'ACTIVE'
            );
        END IF;

    ELSEIF v_change_type = 'CHANGE_TEACHER' THEN
        IF v_remain_mask = 0 THEN
            UPDATE course_schedule
               SET teacher_no = v_new_teacher
             WHERE schedule_id = v_schedule_id;
        ELSE
            -- 先关掉原老师在受影响周次的开关，再为代课老师插入仅含受影响周次的同时间教室排课段
            UPDATE course_schedule
               SET week_mask = v_remain_mask,
                   week_desc = fn_format_week_mask(v_remain_mask)
             WHERE schedule_id = v_schedule_id;

            INSERT INTO course_schedule (
                section_id, term_code, teacher_no, room_code,
                segment_type, required_room_type,
                day_of_week, start_period, end_period,
                week_mask, week_desc, status
            ) VALUES (
                v_section_id, v_term_code, v_new_teacher, v_orig_room,
                v_orig_seg_type, v_orig_req_room,
                v_orig_day, v_orig_start, v_orig_end,
                v_affected_mask, fn_format_week_mask(v_affected_mask), 'ACTIVE'
            );
        END IF;
    END IF;

    UPDATE schedule_adjustment
       SET status         = 'APPROVED',
           reviewer_id    = p_reviewer_id,
           review_opinion = p_opinion,
           reviewed_at    = CURRENT_TIMESTAMP(3)
     WHERE adjustment_id = p_adjustment_id;

    COMMIT;
END proc_adj$$

-- 5. 空闲合规教室智能推荐（优先推荐座位数最贴合、避免大教室资源浪费）
DROP PROCEDURE IF EXISTS sp_recommend_rooms$$
CREATE PROCEDURE sp_recommend_rooms(
    IN p_term_code          CHAR(11),
    IN p_week_mask          INT UNSIGNED,
    IN p_day_of_week        TINYINT UNSIGNED,
    IN p_start_period       TINYINT UNSIGNED,
    IN p_end_period         TINYINT UNSIGNED,
    IN p_required_room_type VARCHAR(16),
    IN p_min_seats          SMALLINT UNSIGNED
)
COMMENT '按学期/周次位图/时段/类型/最少座位数筛选空闲教室，并按座位数从小到大推荐'
BEGIN
    SELECT r.room_code, r.building, r.room_name, r.room_type,
           r.seat_count, (r.seat_count - p_min_seats) AS spare_seats
      FROM classroom r
     WHERE r.is_active = 1
       AND r.seat_count >= p_min_seats
       AND (
           p_required_room_type = 'ANY'
           OR (p_required_room_type = 'MULTIMEDIA' AND r.room_type IN ('MULTIMEDIA', 'SMART'))
           OR (r.room_type = p_required_room_type)
       )
       AND NOT EXISTS (
           SELECT 1
             FROM course_schedule cs
            WHERE cs.term_code = p_term_code
              AND cs.status = 'ACTIVE'
              AND cs.room_code = r.room_code
              AND cs.day_of_week = p_day_of_week
              AND cs.start_period <= p_end_period
              AND p_start_period <= cs.end_period
              AND (cs.week_mask & p_week_mask) <> 0
       )
     ORDER BY r.seat_count ASC, r.room_code ASC;
END$$

DELIMITER ;
