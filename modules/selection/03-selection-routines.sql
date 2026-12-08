-- ============================================================================
-- 模块 3｜选课模块数据库层逻辑：视图、兜底触发器与事务存储过程
-- 特性：
--   1. 教室容量反推有效名额：effective_capacity = LEAST(section.capacity, MIN(classroom.seat_count))
--   2. 触发器兜底防绕过：即使在 Workbench 手写 INSERT/UPDATE enrollment 也会拦截并抛中文提示
--   3. 统一锁序（term -> selection_round -> student -> section -> enrollment）防死锁、防超卖
--   4. 必修课自动置入与禁退、跨校区时间与午休互斥、重修资格与缴费核验、免听审批原子回写
-- MySQL 8.0.16+ / InnoDB / utf8mb4
-- ============================================================================
SET NAMES utf8mb4;

-- ============================================================================
-- 一、读模型视图（5 个）
-- ============================================================================

-- 1. 教学班有效容量视图：关联排课教室座位数反推选课上限（答辩展示亮点）
CREATE OR REPLACE VIEW v_section_effective_capacity AS
SELECT
    s.section_id,
    s.offering_no,
    s.course_code,
    s.term_code,
    s.section_no,
    s.offering_kind,
    s.min_enrollment,
    s.capacity AS planned_capacity,
    MIN(r.seat_count) AS min_room_seats,
    LEAST(s.capacity, COALESCE(MIN(r.seat_count), s.capacity)) AS effective_capacity,
    s.enrolled_count,
    GREATEST(
        0,
        CAST(LEAST(s.capacity, COALESCE(MIN(r.seat_count), s.capacity)) AS SIGNED)
            - CAST(s.enrolled_count AS SIGNED)
    ) AS remaining_seats,
    s.state
FROM section s
LEFT JOIN schedule m ON m.section_id = s.section_id AND m.active = 1
LEFT JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
GROUP BY
    s.section_id, s.offering_no, s.course_code, s.term_code, s.section_no,
    s.offering_kind, s.min_enrollment, s.capacity, s.enrolled_count, s.state;

-- 2. 上课时间槽适配视图：封装上游排课/周次/校区节次/按校区午休边界
--    （若模块 2 后续将 schedule_week 合入 schedule，只需改此视图，其余代码零改动）
CREATE OR REPLACE VIEW v_selection_schedule_slot AS
SELECT
    m.schedule_id,
    m.section_id,
    s.term_code,
    m.room_code,
    r.campus_code,
    m.day_of_week,
    w.week_no,
    m.first_period,
    m.last_period,
    p.starts_at,
    q.ends_at,
    EXISTS (
        SELECT 1
        FROM period_time pt
        JOIN timetable_break br ON br.campus_code = pt.campus_code
        WHERE pt.campus_code = r.campus_code
          AND pt.period_no BETWEEN m.first_period AND m.last_period
          AND pt.ends_at = br.morning_end
    ) AS hits_morning_end,
    EXISTS (
        SELECT 1
        FROM period_time pt
        JOIN timetable_break br ON br.campus_code = pt.campus_code
        WHERE pt.campus_code = r.campus_code
          AND pt.period_no BETWEEN m.first_period AND m.last_period
          AND pt.starts_at = br.afternoon_start
    ) AS hits_afternoon_start
FROM schedule m
JOIN section s ON s.section_id = m.section_id
JOIN schedule_week w ON w.schedule_id = m.schedule_id
JOIN classroom r ON r.room_code = m.room_code
JOIN period_time p ON p.campus_code = r.campus_code AND p.period_no = m.first_period
JOIN period_time q ON q.campus_code = r.campus_code AND q.period_no = m.last_period
WHERE m.active = 1;

-- 3. 学生选课结果总览视图
CREATE OR REPLACE VIEW v_student_selection_overview AS
SELECT
    e.enrollment_id,
    e.student_no,
    st.student_name,
    st.class_no,
    s.term_code,
    s.section_id,
    s.offering_no,
    s.course_code,
    c.course_name,
    s.offered_credits,
    s.offering_kind,
    e.enroll_source,
    e.study_type,
    e.retake_app_id,
    e.is_exempt,
    e.state,
    e.round_id,
    sr.round_name,
    e.selected_at,
    (
        SELECT GROUP_CONCAT(t.teacher_name ORDER BY stc.duty, stc.teacher_no SEPARATOR '、')
        FROM section_teacher stc
        JOIN teacher t ON t.teacher_no = stc.teacher_no
        WHERE stc.section_id = s.section_id
    ) AS teachers
FROM enrollment e
JOIN student st ON st.student_no = e.student_no
JOIN section s ON s.section_id = e.section_id
JOIN course c ON c.course_code = s.course_code
LEFT JOIN selection_round sr ON sr.round_id = e.round_id;

-- 4. 学生按周课表视图（排除已退选和已获批免听的课程）
CREATE OR REPLACE VIEW v_student_weekly_timetable AS
SELECT
    e.student_no,
    sl.term_code,
    sl.week_no,
    sl.day_of_week,
    sl.first_period,
    sl.last_period,
    sl.starts_at,
    sl.ends_at,
    s.section_id,
    s.offering_no,
    s.course_code,
    c.course_name,
    s.offered_credits,
    sl.campus_code,
    cp.campus_name,
    r.building,
    r.room_name,
    e.enroll_source,
    e.study_type
FROM enrollment e
JOIN section s ON s.section_id = e.section_id
JOIN course c ON c.course_code = s.course_code
JOIN v_selection_schedule_slot sl ON sl.section_id = s.section_id
JOIN classroom r ON r.room_code = sl.room_code
JOIN campus cp ON cp.campus_code = sl.campus_code
WHERE e.state IN ('ENROLLED', 'COMPLETED')
  AND e.is_exempt = 0;

-- 5. 教师授课名单视图（隔离学生敏感字段）
CREATE OR REPLACE VIEW v_teacher_section_roster AS
SELECT
    st.teacher_no,
    st.duty,
    e.section_id,
    e.student_no,
    stu.student_name,
    stu.class_no,
    e.enroll_source,
    e.study_type,
    e.is_exempt
FROM section_teacher st
JOIN enrollment e ON e.section_id = st.section_id
JOIN student stu ON stu.student_no = e.student_no
WHERE e.state IN ('ENROLLED', 'COMPLETED');

-- ============================================================================
-- 二、兜底触发器（2 个）：防绕过存储过程直接写表破坏业务规则
-- ============================================================================
DELIMITER $$

DROP TRIGGER IF EXISTS trg_enrollment_before_insert$$
CREATE TRIGGER trg_enrollment_before_insert
BEFORE INSERT ON enrollment
FOR EACH ROW
trg_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_class_no CHAR(10);
    DECLARE v_term_code CHAR(11);
    DECLARE v_course_code VARCHAR(20);
    DECLARE v_offered_credits DECIMAL(4,2);
    DECLARE v_sec_cap INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_state VARCHAR(20);
    DECLARE v_round_start DATETIME(3);
    DECLARE v_round_end DATETIME(3);
    DECLARE v_credit_limit DECIMAL(5,2);
    DECLARE v_min_room_seats INT;
    DECLARE v_effective_cap INT;
    DECLARE v_active_cnt INT DEFAULT 0;
    DECLARE v_dup_cnt INT DEFAULT 0;
    DECLARE v_used_credits DECIMAL(6,2) DEFAULT 0;
    DECLARE v_scope_cnt INT DEFAULT 0;
    DECLARE v_in_scope INT DEFAULT 0;
    DECLARE v_retake_ok INT DEFAULT 0;
    DECLARE v_has_conflict INT DEFAULT 0;
    DECLARE v_msg VARCHAR(128);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;

    IF NEW.state <> 'ENROLLED' THEN
        LEAVE trg_body;
    END IF;

    -- 1. 学生存在性与学籍状态（不存在则放行交由 FK 报 1452）
    SET v_not_found = 0;
    SELECT academic_state, class_no INTO v_academic_state, v_class_no
    FROM student WHERE student_no = NEW.student_no;
    IF v_not_found = 1 THEN
        LEAVE trg_body;
    END IF;
    IF v_academic_state <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：当前学生学籍非在读状态，无法选课';
    END IF;

    -- 2. 教学班存在性与状态（不存在则放行交由 FK 报 1452）
    SET v_not_found = 0;
    SELECT term_code, course_code, offered_credits, capacity, state
    INTO v_term_code, v_course_code, v_offered_credits, v_sec_cap, v_sec_state
    FROM section WHERE section_id = NEW.section_id;
    IF v_not_found = 1 THEN
        LEAVE trg_body;
    END IF;

    IF NEW.enroll_source = 'STUDENT_SELECT' AND v_sec_state <> 'OPEN' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班当前未处于开放选课状态';
    END IF;
    IF NEW.enroll_source IN ('AUTO_REQUIRED', 'ADMIN_ADJUST')
       AND v_sec_state NOT IN ('SCHEDULED', 'OPEN') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班当前状态不允许置入或补选';
    END IF;

    -- 3. 学生自选必须校验轮次开放状态、学期一致性与时间窗
    IF NEW.enroll_source = 'STUDENT_SELECT' THEN
        SET v_not_found = 0;
        SELECT term_code, state, starts_at, ends_at, credit_limit
        INTO v_round_term, v_round_state, v_round_start, v_round_end, v_credit_limit
        FROM selection_round WHERE round_id = NEW.round_id;
        IF v_not_found = 1 THEN
            LEAVE trg_body;
        END IF;
        IF v_round_term <> v_term_code THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：选课轮次与教学班所属学期不一致';
        END IF;
        IF v_round_state <> 'OPEN' OR NEW.selected_at < v_round_start OR NEW.selected_at >= v_round_end THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：当前不在该选课轮次开放时间窗内';
        END IF;

        -- 4. 行政班范围校验（首修受 section_class 约束；重修/补修凭审批跨班选）
        IF NEW.study_type = 'FIRST' THEN
            SELECT COUNT(*) INTO v_scope_cnt FROM section_class WHERE section_id = NEW.section_id;
            IF v_scope_cnt > 0 THEN
                SELECT COUNT(*) INTO v_in_scope
                FROM section_class
                WHERE section_id = NEW.section_id AND class_no = v_class_no;
                IF v_in_scope = 0 THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班仅面向指定行政班，当前学生不在范围内';
                END IF;
            END IF;
        END IF;
    END IF;

    -- 5. 重修/补修资格与缴费核验
    IF NEW.study_type IN ('RETAKE', 'MAKEUP_STUDY') THEN
        IF NEW.retake_app_id IS NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修选课必须关联已审批的重修申请';
        END IF;
        SELECT COUNT(*) INTO v_retake_ok
        FROM retake_application ra
        WHERE ra.application_id = NEW.retake_app_id
          AND ra.student_no = NEW.student_no
          AND ra.term_code = v_term_code
          AND ra.study_type = NEW.study_type
          AND ra.status = 'APPROVED'
          AND ra.payment_state IN ('NOT_REQUIRED', 'PAID')
          AND (ra.course_code = v_course_code OR ra.replacement_course_code = v_course_code);
        IF v_retake_ok = 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修申请未审批通过、未完成缴费或与所选课程不匹配';
        END IF;
    END IF;

    -- 6. 同一学生同学期同一门课程不可重复选两个教学班
    SELECT COUNT(*) INTO v_dup_cnt
    FROM enrollment e
    JOIN section s2 ON s2.section_id = e.section_id
    WHERE e.student_no = NEW.student_no
      AND s2.term_code = v_term_code
      AND s2.course_code = v_course_code
      AND e.state IN ('ENROLLED', 'COMPLETED');
    IF v_dup_cnt > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：本学期已选同一门课程，禁止重复选课';
    END IF;

    -- 7. 有效容量检查（联动排课教室座位数反推限额）
    SELECT MIN(r.seat_count) INTO v_min_room_seats
    FROM schedule m
    JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
    WHERE m.section_id = NEW.section_id AND m.active = 1;
    SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));

    SELECT COUNT(*) INTO v_active_cnt
    FROM enrollment
    WHERE section_id = NEW.section_id AND state IN ('ENROLLED', 'COMPLETED');
    IF v_active_cnt >= v_effective_cap THEN
        IF v_min_room_seats IS NOT NULL AND v_min_room_seats < v_sec_cap THEN
            SET v_msg = CONCAT(
                '选课失败：教学班名额已满（计划容量', v_sec_cap,
                '，教室座位', v_min_room_seats,
                '，有效上限', v_effective_cap, '，已选', v_active_cnt, '）'
            );
        ELSE
            SET v_msg = CONCAT(
                '选课失败：教学班名额已满（有效上限', v_effective_cap,
                '，已选', v_active_cnt, '）'
            );
        END IF;
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 8. 学分上限检查（学生自选且轮次配置了学分上限时）
    IF NEW.enroll_source = 'STUDENT_SELECT' AND v_credit_limit IS NOT NULL THEN
        SELECT COALESCE(SUM(s2.offered_credits), 0) INTO v_used_credits
        FROM enrollment e
        JOIN section s2 ON s2.section_id = e.section_id
        WHERE e.student_no = NEW.student_no
          AND s2.term_code = v_term_code
          AND e.state IN ('ENROLLED', 'COMPLETED');
        IF v_used_credits + v_offered_credits > v_credit_limit THEN
            SET v_msg = CONCAT(
                '选课失败：超出本轮次学分上限（上限', v_credit_limit,
                '，已选', v_used_credits, '，本课', v_offered_credits, '）'
            );
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 9. 上课时间冲突与午休两侧互斥检查（已免听课程不占用个人课表时间）
    IF NEW.enroll_source = 'STUDENT_SELECT' AND NEW.is_exempt = 0 THEN
        SELECT EXISTS (
            SELECT 1
            FROM v_selection_schedule_slot a
            JOIN v_selection_schedule_slot b
              ON a.term_code = b.term_code
             AND a.week_no = b.week_no
             AND a.day_of_week = b.day_of_week
             AND a.section_id = b.section_id
            WHERE a.section_id = NEW.section_id
              AND a.hits_morning_end = 1
              AND b.hits_afternoon_start = 1
        ) INTO v_has_conflict;
        IF v_has_conflict = 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：目标教学班自身存在午休两侧连排冲突';
        END IF;

        SELECT EXISTS (
            SELECT 1
            FROM v_selection_schedule_slot a
            JOIN v_selection_schedule_slot b
              ON a.term_code = b.term_code
             AND a.week_no = b.week_no
             AND a.day_of_week = b.day_of_week
            JOIN enrollment e ON e.section_id = b.section_id
            WHERE a.section_id = NEW.section_id
              AND e.student_no = NEW.student_no
              AND e.state IN ('ENROLLED', 'COMPLETED')
              AND e.is_exempt = 0
              AND (
                  (a.starts_at < b.ends_at AND b.starts_at < a.ends_at)
                  OR (a.hits_morning_end = 1 AND b.hits_afternoon_start = 1)
                  OR (a.hits_afternoon_start = 1 AND b.hits_morning_end = 1)
              )
        ) INTO v_has_conflict;
        IF v_has_conflict = 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：与已选课程存在上课时间重叠或午休两侧冲突';
        END IF;
    END IF;
END$$

DROP TRIGGER IF EXISTS trg_enrollment_before_update$$
CREATE TRIGGER trg_enrollment_before_update
BEFORE UPDATE ON enrollment
FOR EACH ROW
trg_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_class_no CHAR(10);
    DECLARE v_term_code CHAR(11);
    DECLARE v_course_code VARCHAR(20);
    DECLARE v_offered_credits DECIMAL(4,2);
    DECLARE v_sec_cap INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_state VARCHAR(20);
    DECLARE v_round_start DATETIME(3);
    DECLARE v_round_end DATETIME(3);
    DECLARE v_credit_limit DECIMAL(5,2);
    DECLARE v_min_room_seats INT;
    DECLARE v_effective_cap INT;
    DECLARE v_active_cnt INT DEFAULT 0;
    DECLARE v_dup_cnt INT DEFAULT 0;
    DECLARE v_used_credits DECIMAL(6,2) DEFAULT 0;
    DECLARE v_scope_cnt INT DEFAULT 0;
    DECLARE v_in_scope INT DEFAULT 0;
    DECLARE v_retake_ok INT DEFAULT 0;
    DECLARE v_has_conflict INT DEFAULT 0;
    DECLARE v_msg VARCHAR(128);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;

    -- 1. 已修读完成不可任意回退状态
    IF OLD.state = 'COMPLETED' AND NEW.state <> 'COMPLETED'
       AND COALESCE(@selection_admin_override, 0) <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '操作失败：已修读完成的选课记录不允许变更状态';
    END IF;

    -- 2. 必修课自动置入记录禁止学生退选（仅管理员显式调整可覆盖）
    IF OLD.enroll_source = 'AUTO_REQUIRED'
       AND OLD.state = 'ENROLLED'
       AND NEW.state = 'DROPPED'
       AND COALESCE(@selection_admin_override, 0) <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：必修课由系统自动置入，不允许学生退选';
    END IF;

    -- 3. 仅在选中的有效记录可开启免听标记
    IF OLD.is_exempt = 0 AND NEW.is_exempt = 1 AND NEW.state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听失败：仅在选中的有效选课记录可设置免听标记';
    END IF;

    -- 4. 从已退选状态重新选入（退补选重选复用原记录）时，复核全部准入规则
    IF OLD.state <> 'ENROLLED' AND NEW.state = 'ENROLLED' THEN
        SET v_not_found = 0;
        SELECT academic_state, class_no INTO v_academic_state, v_class_no
        FROM student WHERE student_no = NEW.student_no;
        IF v_not_found = 1 THEN
            LEAVE trg_body;
        END IF;
        IF v_academic_state <> 'ACTIVE' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：当前学生学籍非在读状态，无法选课';
        END IF;

        SET v_not_found = 0;
        SELECT term_code, course_code, offered_credits, capacity, state
        INTO v_term_code, v_course_code, v_offered_credits, v_sec_cap, v_sec_state
        FROM section WHERE section_id = NEW.section_id;
        IF v_not_found = 1 THEN
            LEAVE trg_body;
        END IF;

        IF NEW.enroll_source = 'STUDENT_SELECT' AND v_sec_state <> 'OPEN' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班当前未处于开放选课状态';
        END IF;

        IF NEW.enroll_source = 'STUDENT_SELECT' THEN
            SET v_not_found = 0;
            SELECT term_code, state, starts_at, ends_at, credit_limit
            INTO v_round_term, v_round_state, v_round_start, v_round_end, v_credit_limit
            FROM selection_round WHERE round_id = NEW.round_id;
            IF v_not_found = 1 THEN
                LEAVE trg_body;
            END IF;
            IF v_round_term <> v_term_code THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：选课轮次与教学班所属学期不一致';
            END IF;
            IF v_round_state <> 'OPEN' OR NEW.selected_at < v_round_start OR NEW.selected_at >= v_round_end THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：当前不在该选课轮次开放时间窗内';
            END IF;

            IF NEW.study_type = 'FIRST' THEN
                SELECT COUNT(*) INTO v_scope_cnt FROM section_class WHERE section_id = NEW.section_id;
                IF v_scope_cnt > 0 THEN
                    SELECT COUNT(*) INTO v_in_scope
                    FROM section_class
                    WHERE section_id = NEW.section_id AND class_no = v_class_no;
                    IF v_in_scope = 0 THEN
                        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班仅面向指定行政班，当前学生不在范围内';
                    END IF;
                END IF;
            END IF;
        END IF;

        IF NEW.study_type IN ('RETAKE', 'MAKEUP_STUDY') THEN
            IF NEW.retake_app_id IS NULL THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修选课必须关联已审批的重修申请';
            END IF;
            SELECT COUNT(*) INTO v_retake_ok
            FROM retake_application ra
            WHERE ra.application_id = NEW.retake_app_id
              AND ra.student_no = NEW.student_no
              AND ra.term_code = v_term_code
              AND ra.study_type = NEW.study_type
              AND ra.status = 'APPROVED'
              AND ra.payment_state IN ('NOT_REQUIRED', 'PAID')
              AND (ra.course_code = v_course_code OR ra.replacement_course_code = v_course_code);
            IF v_retake_ok = 0 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修申请未审批通过、未完成缴费或与所选课程不匹配';
            END IF;
        END IF;

        SELECT COUNT(*) INTO v_dup_cnt
        FROM enrollment e
        JOIN section s2 ON s2.section_id = e.section_id
        WHERE e.student_no = NEW.student_no
          AND s2.term_code = v_term_code
          AND s2.course_code = v_course_code
          AND e.state IN ('ENROLLED', 'COMPLETED')
          AND e.enrollment_id <> OLD.enrollment_id;
        IF v_dup_cnt > 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：本学期已选同一门课程，禁止重复选课';
        END IF;

        SELECT MIN(r.seat_count) INTO v_min_room_seats
        FROM schedule m
        JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
        WHERE m.section_id = NEW.section_id AND m.active = 1;
        SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));

        SELECT COUNT(*) INTO v_active_cnt
        FROM enrollment
        WHERE section_id = NEW.section_id
          AND state IN ('ENROLLED', 'COMPLETED')
          AND enrollment_id <> OLD.enrollment_id;
        IF v_active_cnt >= v_effective_cap THEN
            IF v_min_room_seats IS NOT NULL AND v_min_room_seats < v_sec_cap THEN
                SET v_msg = CONCAT(
                    '选课失败：教学班名额已满（计划容量', v_sec_cap,
                    '，教室座位', v_min_room_seats,
                    '，有效上限', v_effective_cap, '，已选', v_active_cnt, '）'
                );
            ELSE
                SET v_msg = CONCAT(
                    '选课失败：教学班名额已满（有效上限', v_effective_cap,
                    '，已选', v_active_cnt, '）'
                );
            END IF;
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;

        IF NEW.enroll_source = 'STUDENT_SELECT' AND v_credit_limit IS NOT NULL THEN
            SELECT COALESCE(SUM(s2.offered_credits), 0) INTO v_used_credits
            FROM enrollment e
            JOIN section s2 ON s2.section_id = e.section_id
            WHERE e.student_no = NEW.student_no
              AND s2.term_code = v_term_code
              AND e.state IN ('ENROLLED', 'COMPLETED')
              AND e.enrollment_id <> OLD.enrollment_id;
            IF v_used_credits + v_offered_credits > v_credit_limit THEN
                SET v_msg = CONCAT(
                    '选课失败：超出本轮次学分上限（上限', v_credit_limit,
                    '，已选', v_used_credits, '，本课', v_offered_credits, '）'
                );
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
            END IF;
        END IF;

        IF NEW.enroll_source = 'STUDENT_SELECT' AND NEW.is_exempt = 0 THEN
            SELECT EXISTS (
                SELECT 1
                FROM v_selection_schedule_slot a
                JOIN v_selection_schedule_slot b
                  ON a.term_code = b.term_code
                 AND a.week_no = b.week_no
                 AND a.day_of_week = b.day_of_week
                JOIN enrollment e ON e.section_id = b.section_id
                WHERE a.section_id = NEW.section_id
                  AND e.student_no = NEW.student_no
                  AND e.state IN ('ENROLLED', 'COMPLETED')
                  AND e.is_exempt = 0
                  AND e.enrollment_id <> OLD.enrollment_id
                  AND (
                      (a.starts_at < b.ends_at AND b.starts_at < a.ends_at)
                      OR (a.hits_morning_end = 1 AND b.hits_afternoon_start = 1)
                      OR (a.hits_afternoon_start = 1 AND b.hits_morning_end = 1)
                  )
            ) INTO v_has_conflict;
            IF v_has_conflict = 1 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：与已选课程存在上课时间重叠或午休两侧冲突';
            END IF;
        END IF;
    END IF;
END$$

-- ============================================================================
-- 三、业务事务存储过程（11 个）
-- 统一锁序：term -> selection_round -> student -> section -> enrollment
-- ============================================================================

-- 1. 发布选课轮次（正选 MAIN / 退补选 ADD_DROP）
DROP PROCEDURE IF EXISTS sp_open_selection_round$$
CREATE PROCEDURE sp_open_selection_round(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_term_code CHAR(11),
    IN p_round_name VARCHAR(80),
    IN p_round_kind VARCHAR(16),
    IN p_starts_at DATETIME(3),
    IN p_ends_at DATETIME(3),
    IN p_credit_limit DECIMAL(5,2)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_term_check CHAR(11);
    DECLARE v_overlap_cnt INT DEFAULT 0;
    DECLARE v_round_id BIGINT UNSIGNED;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_round_kind NOT IN ('MAIN', 'ADD_DROP') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '发布轮次失败：轮次类型仅支持 MAIN（正选）或 ADD_DROP（退补选）';
    END IF;
    IF p_starts_at IS NULL OR p_ends_at IS NULL OR p_ends_at <= p_starts_at THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '发布轮次失败：结束时间必须晚于开始时间';
    END IF;
    IF p_credit_limit IS NOT NULL AND p_credit_limit <= 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '发布轮次失败：学分上限必须大于 0';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT term_code INTO v_term_check FROM term WHERE term_code = p_term_code FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '发布轮次失败：目标学期不存在';
    END IF;

    SELECT COUNT(*) INTO v_overlap_cnt
    FROM selection_round
    WHERE term_code = p_term_code
      AND state = 'OPEN'
      AND starts_at < p_ends_at
      AND ends_at > p_starts_at;
    IF v_overlap_cnt > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '发布轮次失败：同一学期已存在时间重叠的开放轮次';
    END IF;

    INSERT INTO selection_round (term_code, round_name, round_kind, starts_at, ends_at, credit_limit, state)
    VALUES (p_term_code, p_round_name, p_round_kind, p_starts_at, p_ends_at, p_credit_limit, 'OPEN');
    SET v_round_id = LAST_INSERT_ID();

    COMMIT;
    SELECT v_round_id AS round_id, p_term_code AS term_code, p_round_kind AS round_kind, 'OPEN' AS state;
END$$

-- 2. 必修课按行政班自动置入（不占轮次，round_id 为 NULL，学生不可退选）
DROP PROCEDURE IF EXISTS sp_auto_enroll_required$$
CREATE PROCEDURE sp_auto_enroll_required(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_term_code CHAR(11),
    IN p_section_id BIGINT UNSIGNED,
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_sec_term CHAR(11);
    DECLARE v_course_code VARCHAR(20);
    DECLARE v_offering_kind VARCHAR(20);
    DECLARE v_sec_cap INT;
    DECLARE v_enrolled_count INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_min_room_seats INT;
    DECLARE v_effective_cap INT;
    DECLARE v_req_class_cnt INT DEFAULT 0;
    DECLARE v_to_add INT DEFAULT 0;
    DECLARE v_added INT DEFAULT 0;
    DECLARE v_new_eid BIGINT UNSIGNED;
    DECLARE v_msg VARCHAR(128);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));

    START TRANSACTION;
    -- 锁序：term -> section
    SELECT term_code INTO v_sec_term FROM term WHERE term_code = p_term_code FOR SHARE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：目标学期不存在';
    END IF;

    SET v_not_found = 0;
    SELECT term_code, course_code, offering_kind, capacity, enrolled_count, state
    INTO v_sec_term, v_course_code, v_offering_kind, v_sec_cap, v_enrolled_count, v_sec_state
    FROM section WHERE section_id = p_section_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：目标教学班不存在';
    END IF;
    IF v_sec_term <> p_term_code THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：教学班不属于目标学期';
    END IF;
    IF v_offering_kind <> 'PLANNED' OR v_sec_state NOT IN ('SCHEDULED', 'OPEN') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：仅已排课或开放的计划内课程支持必修自动置入';
    END IF;

    -- 核验该教学班面向的行政班确实在培养方案中将此课程标为 REQUIRED
    SELECT COUNT(*) INTO v_req_class_cnt
    FROM section_class sc
    JOIN admin_class ac ON ac.class_no = sc.class_no
    JOIN program pr ON pr.major_code = ac.major_code AND pr.entry_year = ac.entry_year
    JOIN program_course pc ON pc.program_id = pr.program_id
                          AND pc.course_code = v_course_code
                          AND pc.course_attribute = 'REQUIRED'
    WHERE sc.section_id = p_section_id;
    IF v_req_class_cnt = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：该教学班未关联培养方案中标为必修的行政班';
    END IF;

    -- 教室容量反推校验整班是否装得下
    SELECT MIN(r.seat_count) INTO v_min_room_seats
    FROM schedule m
    JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
    WHERE m.section_id = p_section_id AND m.active = 1;
    SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));

    SELECT COUNT(*) INTO v_to_add
    FROM section_class sc
    JOIN admin_class ac ON ac.class_no = sc.class_no
    JOIN program pr ON pr.major_code = ac.major_code AND pr.entry_year = ac.entry_year
    JOIN program_course pc ON pc.program_id = pr.program_id
                          AND pc.course_code = v_course_code
                          AND pc.course_attribute = 'REQUIRED'
    JOIN student st ON st.class_no = ac.class_no AND st.academic_state = 'ACTIVE'
    WHERE sc.section_id = p_section_id
      AND NOT EXISTS (
          SELECT 1 FROM enrollment e
          WHERE e.student_no = st.student_no AND e.section_id = p_section_id
      );

    IF v_enrolled_count + v_to_add > v_effective_cap THEN
        SET v_msg = CONCAT(
            '自动置入失败：行政班在读人数超出有效容量（有效上限', v_effective_cap,
            '，已选', v_enrolled_count, '，待置入', v_to_add, '）'
        );
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 隔离内部游标块，避免 NOT FOUND 处理器干扰外层逻辑
    BEGIN
        DECLARE v_done TINYINT DEFAULT 0;
        DECLARE v_sno CHAR(10);
        DECLARE cur_stu CURSOR FOR
            SELECT st.student_no
            FROM section_class sc
            JOIN admin_class ac ON ac.class_no = sc.class_no
            JOIN program pr ON pr.major_code = ac.major_code AND pr.entry_year = ac.entry_year
            JOIN program_course pc ON pc.program_id = pr.program_id
                                  AND pc.course_code = v_course_code
                                  AND pc.course_attribute = 'REQUIRED'
            JOIN student st ON st.class_no = ac.class_no AND st.academic_state = 'ACTIVE'
            WHERE sc.section_id = p_section_id
            ORDER BY st.student_no;
        DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;

        OPEN cur_stu;
        stu_loop: LOOP
            FETCH cur_stu INTO v_sno;
            IF v_done = 1 THEN
                LEAVE stu_loop;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM enrollment WHERE student_no = v_sno AND section_id = p_section_id
            ) THEN
                INSERT INTO enrollment (
                    student_no, section_id, round_id, enroll_source, study_type, state, selected_at
                ) VALUES (
                    v_sno, p_section_id, NULL, 'AUTO_REQUIRED', 'FIRST', 'ENROLLED', v_now
                );
                SET v_new_eid = LAST_INSERT_ID();
                INSERT INTO enroll_log (
                    enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
                ) VALUES (
                    v_new_eid, NULL, p_actor_id, NULL, 'ENROLLED', 'AUTO_ENROLL', '必修课系统自动置入', v_now
                );
                SET v_added = v_added + 1;
            END IF;
        END LOOP;
        CLOSE cur_stu;
    END;

    IF v_added > 0 THEN
        UPDATE section
        SET enrolled_count = enrolled_count + v_added
        WHERE section_id = p_section_id
          AND enrolled_count + v_added <= v_effective_cap;
        IF ROW_COUNT() <> 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '自动置入失败：更新教学班人数时超出有效容量';
        END IF;
    END IF;

    COMMIT;
    SELECT
        p_section_id AS section_id,
        v_added AS enrolled_added,
        v_effective_cap AS effective_capacity,
        (v_enrolled_count + v_added) AS enrolled_count;
END$$

-- 3. 学生选课（支持正选、退补选重选、重修/补修选课，支持高并发抢最后一个名额）
DROP PROCEDURE IF EXISTS sp_select_course$$
CREATE PROCEDURE sp_select_course(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_round_id BIGINT UNSIGNED,
    IN p_section_id BIGINT UNSIGNED,
    IN p_study_type VARCHAR(16),
    IN p_retake_app_id BIGINT UNSIGNED,
    IN p_now DATETIME(3)
)
proc_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_study_type VARCHAR(16);
    DECLARE v_actor_ok INT DEFAULT 0;
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_state VARCHAR(20);
    DECLARE v_round_start DATETIME(3);
    DECLARE v_round_end DATETIME(3);
    DECLARE v_credit_limit DECIMAL(5,2);
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_class_no CHAR(10);
    DECLARE v_sec_term CHAR(11);
    DECLARE v_course_code VARCHAR(20);
    DECLARE v_offered_credits DECIMAL(4,2);
    DECLARE v_sec_cap INT;
    DECLARE v_enrolled_count INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_old_eid BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_old_state VARCHAR(20) DEFAULT NULL;
    DECLARE v_scope_cnt INT DEFAULT 0;
    DECLARE v_in_scope INT DEFAULT 0;
    DECLARE v_retake_ok INT DEFAULT 0;
    DECLARE v_dup_cnt INT DEFAULT 0;
    DECLARE v_used_credits DECIMAL(6,2) DEFAULT 0;
    DECLARE v_has_conflict INT DEFAULT 0;
    DECLARE v_min_room_seats INT;
    DECLARE v_effective_cap INT;
    DECLARE v_final_eid BIGINT UNSIGNED;
    DECLARE v_msg VARCHAR(128);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    SET v_study_type = COALESCE(p_study_type, 'FIRST');
    IF v_study_type NOT IN ('FIRST', 'RETAKE', 'MAKEUP_STUDY') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：修读类型仅支持 FIRST、RETAKE 或 MAKEUP_STUDY';
    END IF;

    -- 校验操作账号归属当前学生
    SELECT COUNT(*) INTO v_actor_ok
    FROM user_account
    WHERE account_id = p_actor_id
      AND student_no = p_student_no
      AND account_state = 'ACTIVE';
    IF v_actor_ok = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：操作账号无权为该学号选课或账号不可用';
    END IF;

    -- 先查轮次所属学期以按固定锁序加锁
    SET v_not_found = 0;
    SELECT term_code INTO v_round_term FROM selection_round WHERE round_id = p_round_id;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：指定的选课轮次不存在';
    END IF;

    START TRANSACTION;
    -- 统一锁序：1) term(SHARE) -> 2) selection_round(SHARE) -> 3) student(UPDATE) -> 4) section(UPDATE) -> 5) enrollment(UPDATE)
    SELECT term_code INTO v_round_term FROM term WHERE term_code = v_round_term FOR SHARE;

    SET v_not_found = 0;
    SELECT term_code, state, starts_at, ends_at, credit_limit
    INTO v_round_term, v_round_state, v_round_start, v_round_end, v_credit_limit
    FROM selection_round WHERE round_id = p_round_id FOR SHARE;
    IF v_not_found = 1 OR v_round_state <> 'OPEN'
       OR v_now < v_round_start OR v_now >= v_round_end THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：当前不在该选课轮次开放时间窗内';
    END IF;

    SET v_not_found = 0;
    SELECT academic_state, class_no INTO v_academic_state, v_class_no
    FROM student WHERE student_no = p_student_no FOR UPDATE;
    IF v_not_found = 1 OR v_academic_state <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：学生不存在或学籍非在读状态';
    END IF;

    SET v_not_found = 0;
    SELECT term_code, course_code, offered_credits, capacity, enrolled_count, state
    INTO v_sec_term, v_course_code, v_offered_credits, v_sec_cap, v_enrolled_count, v_sec_state
    FROM section WHERE section_id = p_section_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：目标教学班不存在';
    END IF;
    IF v_sec_term <> v_round_term THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：目标教学班不属于当前选课轮次所在学期';
    END IF;
    IF v_sec_state <> 'OPEN' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班当前未开放选课（可能已停开或未发布）';
    END IF;

    SET v_not_found = 0;
    SELECT enrollment_id, state INTO v_old_eid, v_old_state
    FROM enrollment
    WHERE student_no = p_student_no AND section_id = p_section_id
    FOR UPDATE;
    IF v_not_found = 1 THEN
        SET v_old_eid = NULL;
        SET v_old_state = NULL;
    END IF;

    -- 幂等处理：已选中的同一教学班重复提交直接返回既有记录
    IF v_old_state = 'ENROLLED' THEN
        SELECT MIN(r.seat_count) INTO v_min_room_seats
        FROM schedule m
        JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
        WHERE m.section_id = p_section_id AND m.active = 1;
        SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));
        COMMIT;
        SELECT v_old_eid AS enrollment_id, 'ENROLLED' AS state,
               v_effective_cap AS effective_capacity, v_enrolled_count AS enrolled_count, 1 AS idempotent;
        LEAVE proc_body;
    END IF;
    IF v_old_state = 'COMPLETED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班记录已修读完成，不可重复选入';
    END IF;

    -- 精细教学班行政班范围检查（首修校验；重修/补修凭审批允许跨行政班选课）
    IF v_study_type = 'FIRST' THEN
        SELECT COUNT(*) INTO v_scope_cnt FROM section_class WHERE section_id = p_section_id;
        IF v_scope_cnt > 0 THEN
            SELECT COUNT(*) INTO v_in_scope
            FROM section_class WHERE section_id = p_section_id AND class_no = v_class_no;
            IF v_in_scope = 0 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：该教学班仅面向指定行政班，当前学生不在范围内';
            END IF;
        END IF;
    ELSE
        IF p_retake_app_id IS NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修选课必须提供已通过审批的重修申请编号';
        END IF;
        SELECT COUNT(*) INTO v_retake_ok
        FROM retake_application ra
        WHERE ra.application_id = p_retake_app_id
          AND ra.student_no = p_student_no
          AND ra.term_code = v_sec_term
          AND ra.study_type = v_study_type
          AND ra.status = 'APPROVED'
          AND ra.payment_state IN ('NOT_REQUIRED', 'PAID')
          AND (ra.course_code = v_course_code OR ra.replacement_course_code = v_course_code);
        IF v_retake_ok = 0 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：重修或补修申请未审批通过、未完成缴费或与所选课程不匹配';
        END IF;
    END IF;

    -- 同一学期同一课程不可重复选
    SELECT COUNT(*) INTO v_dup_cnt
    FROM enrollment e
    JOIN section s2 ON s2.section_id = e.section_id
    WHERE e.student_no = p_student_no
      AND s2.term_code = v_sec_term
      AND s2.course_code = v_course_code
      AND e.state IN ('ENROLLED', 'COMPLETED');
    IF v_dup_cnt > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：本学期已选同一门课程，禁止重复选课';
    END IF;

    -- 学分上限检查
    IF v_credit_limit IS NOT NULL THEN
        SELECT COALESCE(SUM(s2.offered_credits), 0) INTO v_used_credits
        FROM enrollment e
        JOIN section s2 ON s2.section_id = e.section_id
        WHERE e.student_no = p_student_no
          AND s2.term_code = v_sec_term
          AND e.state IN ('ENROLLED', 'COMPLETED');
        IF v_used_credits + v_offered_credits > v_credit_limit THEN
            SET v_msg = CONCAT(
                '选课失败：超出本轮次学分上限（上限', v_credit_limit,
                '，已选', v_used_credits, '，本课', v_offered_credits, '）'
            );
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
        END IF;
    END IF;

    -- 时间冲突与按校区午休两侧互斥检查（已获批免听课程不阻塞选课）
    SELECT EXISTS (
        SELECT 1
        FROM v_selection_schedule_slot a
        JOIN v_selection_schedule_slot b
          ON a.term_code = b.term_code
         AND a.week_no = b.week_no
         AND a.day_of_week = b.day_of_week
         AND a.section_id = b.section_id
        WHERE a.section_id = p_section_id
          AND a.hits_morning_end = 1
          AND b.hits_afternoon_start = 1
    ) INTO v_has_conflict;
    IF v_has_conflict = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：目标教学班自身存在午休两侧连排冲突';
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM v_selection_schedule_slot a
        JOIN v_selection_schedule_slot b
          ON a.term_code = b.term_code
         AND a.week_no = b.week_no
         AND a.day_of_week = b.day_of_week
        JOIN enrollment e ON e.section_id = b.section_id
        WHERE a.section_id = p_section_id
          AND e.student_no = p_student_no
          AND e.state IN ('ENROLLED', 'COMPLETED')
          AND e.is_exempt = 0
          AND e.section_id <> p_section_id
          AND (
              (a.starts_at < b.ends_at AND b.starts_at < a.ends_at)
              OR (a.hits_morning_end = 1 AND b.hits_afternoon_start = 1)
              OR (a.hits_afternoon_start = 1 AND b.hits_morning_end = 1)
          )
    ) INTO v_has_conflict;
    IF v_has_conflict = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '选课失败：与已选课程存在上课时间重叠或午休两侧冲突';
    END IF;

    -- 教室容量反推有效名额 + 原子条件占座（防超卖核心语句）
    SELECT MIN(r.seat_count) INTO v_min_room_seats
    FROM schedule m
    JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
    WHERE m.section_id = p_section_id AND m.active = 1;
    SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));

    UPDATE section
    SET enrolled_count = enrolled_count + 1
    WHERE section_id = p_section_id
      AND enrolled_count < v_effective_cap;
    IF ROW_COUNT() <> 1 THEN
        IF v_min_room_seats IS NOT NULL AND v_min_room_seats < v_sec_cap THEN
            SET v_msg = CONCAT(
                '选课失败：教学班名额已满（计划容量', v_sec_cap,
                '，教室座位', v_min_room_seats,
                '，有效上限', v_effective_cap, '，已选', v_enrolled_count, '）'
            );
        ELSE
            SET v_msg = CONCAT(
                '选课失败：教学班名额已满（有效上限', v_effective_cap,
                '，已选', v_enrolled_count, '）'
            );
        END IF;
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = v_msg;
    END IF;

    -- 写入或复用选课记录，并同事务记录过程日志
    IF v_old_eid IS NULL THEN
        INSERT INTO enrollment (
            student_no, section_id, round_id, enroll_source, study_type, retake_app_id, state, selected_at
        ) VALUES (
            p_student_no, p_section_id, p_round_id, 'STUDENT_SELECT', v_study_type,
            IF(v_study_type = 'FIRST', NULL, p_retake_app_id), 'ENROLLED', v_now
        );
        SET v_final_eid = LAST_INSERT_ID();
    ELSE
        SET v_final_eid = v_old_eid;
        UPDATE enrollment
        SET round_id = p_round_id,
            enroll_source = 'STUDENT_SELECT',
            study_type = v_study_type,
            retake_app_id = IF(v_study_type = 'FIRST', NULL, p_retake_app_id),
            is_exempt = 0,
            state = 'ENROLLED',
            selected_at = v_now
        WHERE enrollment_id = v_final_eid;
    END IF;

    INSERT INTO enroll_log (
        enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
    ) VALUES (
        v_final_eid, p_round_id, p_actor_id, v_old_state, 'ENROLLED', 'SELECT', NULL, v_now
    );

    COMMIT;
    SELECT v_final_eid AS enrollment_id, 'ENROLLED' AS state,
           v_effective_cap AS effective_capacity, (v_enrolled_count + 1) AS enrolled_count, 0 AS idempotent;
END$$

-- 4. 学生退选（拦截必修课退选与时间窗外退选，释放名额并写退选日志）
DROP PROCEDURE IF EXISTS sp_drop_course$$
CREATE PROCEDURE sp_drop_course(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_round_id BIGINT UNSIGNED,
    IN p_section_id BIGINT UNSIGNED,
    IN p_now DATETIME(3)
)
proc_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_actor_ok INT DEFAULT 0;
    DECLARE v_round_term CHAR(11);
    DECLARE v_round_state VARCHAR(20);
    DECLARE v_round_start DATETIME(3);
    DECLARE v_round_end DATETIME(3);
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_class_no CHAR(10);
    DECLARE v_sec_term CHAR(11);
    DECLARE v_course_code VARCHAR(20);
    DECLARE v_enrolled_count INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_eid BIGINT UNSIGNED;
    DECLARE v_old_state VARCHAR(20);
    DECLARE v_enroll_source VARCHAR(20);
    DECLARE v_is_required INT DEFAULT 0;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));

    SELECT COUNT(*) INTO v_actor_ok
    FROM user_account
    WHERE account_id = p_actor_id
      AND student_no = p_student_no
      AND account_state = 'ACTIVE';
    IF v_actor_ok = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：操作账号无权为该学号退选或账号不可用';
    END IF;

    SET v_not_found = 0;
    SELECT term_code INTO v_round_term FROM selection_round WHERE round_id = p_round_id;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：指定的选课轮次不存在';
    END IF;

    START TRANSACTION;
    SELECT term_code INTO v_round_term FROM term WHERE term_code = v_round_term FOR SHARE;

    SET v_not_found = 0;
    SELECT term_code, state, starts_at, ends_at
    INTO v_round_term, v_round_state, v_round_start, v_round_end
    FROM selection_round WHERE round_id = p_round_id FOR SHARE;
    IF v_not_found = 1 OR v_round_state <> 'OPEN'
       OR v_now < v_round_start OR v_now >= v_round_end THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：当前不在该选课轮次开放时间窗内';
    END IF;

    SET v_not_found = 0;
    SELECT academic_state, class_no INTO v_academic_state, v_class_no
    FROM student WHERE student_no = p_student_no FOR UPDATE;
    IF v_not_found = 1 OR v_academic_state <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：学生不存在或学籍非在读状态';
    END IF;

    SET v_not_found = 0;
    SELECT term_code, course_code, enrolled_count, state
    INTO v_sec_term, v_course_code, v_enrolled_count, v_sec_state
    FROM section WHERE section_id = p_section_id FOR UPDATE;
    IF v_not_found = 1 OR v_sec_term <> v_round_term OR v_sec_state <> 'OPEN' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：目标教学班不存在或当前未开放选退';
    END IF;

    SET v_not_found = 0;
    SELECT enrollment_id, state, enroll_source
    INTO v_eid, v_old_state, v_enroll_source
    FROM enrollment
    WHERE student_no = p_student_no AND section_id = p_section_id
    FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：未找到该教学班的选课记录';
    END IF;

    IF v_old_state = 'DROPPED' THEN
        COMMIT;
        SELECT v_eid AS enrollment_id, 'DROPPED' AS state, v_enrolled_count AS enrolled_count, 1 AS idempotent;
        LEAVE proc_body;
    END IF;
    IF v_old_state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：仅在选中的课程允许退选';
    END IF;

    -- 必修课不允许退选（来源为 AUTO_REQUIRED 或本专业培养方案标为 REQUIRED）
    SELECT COUNT(*) INTO v_is_required
    FROM admin_class ac
    JOIN program pr ON pr.major_code = ac.major_code AND pr.entry_year = ac.entry_year
    JOIN program_course pc ON pc.program_id = pr.program_id
                          AND pc.course_code = v_course_code
                          AND pc.course_attribute = 'REQUIRED'
    WHERE ac.class_no = v_class_no;
    IF v_enroll_source = 'AUTO_REQUIRED' OR v_is_required > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：必修课由系统自动置入，不允许学生退选';
    END IF;

    UPDATE section
    SET enrolled_count = enrolled_count - 1
    WHERE section_id = p_section_id AND enrolled_count > 0;
    IF ROW_COUNT() <> 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '退选失败：教学班已选人数计数异常，事务已回滚';
    END IF;

    UPDATE enrollment
    SET state = 'DROPPED', round_id = p_round_id
    WHERE enrollment_id = v_eid;

    INSERT INTO enroll_log (
        enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
    ) VALUES (
        v_eid, p_round_id, p_actor_id, 'ENROLLED', 'DROPPED', 'DROP', NULL, v_now
    );

    COMMIT;
    SELECT v_eid AS enrollment_id, 'DROPPED' AS state, (v_enrolled_count - 1) AS enrolled_count, 0 AS idempotent;
END$$

-- 5. 正选结束关闭轮次并原子停开人数不足的公共选修课（K11）
DROP PROCEDURE IF EXISTS sp_close_main_round$$
CREATE PROCEDURE sp_close_main_round(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_round_id BIGINT UNSIGNED,
    IN p_now DATETIME(3)
)
proc_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_term_code CHAR(11);
    DECLARE v_round_kind VARCHAR(16);
    DECLARE v_round_state VARCHAR(20);
    DECLARE v_ends_at DATETIME(3);
    DECLARE v_cancelled_sections INT DEFAULT 0;
    DECLARE v_dropped_enrollments INT DEFAULT 0;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));

    SET v_not_found = 0;
    SELECT term_code INTO v_term_code FROM selection_round WHERE round_id = p_round_id;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '关闭轮次失败：指定的选课轮次不存在';
    END IF;

    START TRANSACTION;
    SELECT term_code INTO v_term_code FROM term WHERE term_code = v_term_code FOR UPDATE;

    SET v_not_found = 0;
    SELECT round_kind, state, ends_at INTO v_round_kind, v_round_state, v_ends_at
    FROM selection_round WHERE round_id = p_round_id FOR UPDATE;
    IF v_round_kind <> 'MAIN' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '关闭轮次失败：仅正选（MAIN）轮次执行公选停开结算';
    END IF;
    IF v_round_state = 'CLOSED' THEN
        COMMIT;
        SELECT p_round_id AS round_id, 0 AS cancelled_sections, 0 AS dropped_enrollments;
        LEAVE proc_body;
    END IF;
    IF v_round_state <> 'OPEN' OR v_now < v_ends_at THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '关闭轮次失败：正选轮次尚未到结束时间，不可提前停开结算';
    END IF;

    -- 逐班锁定并停开人数不足的公共选修课（计划内课程不受影响）
    BEGIN
        DECLARE v_sec_done TINYINT DEFAULT 0;
        DECLARE v_sid BIGINT UNSIGNED;
        DECLARE cur_sec CURSOR FOR
            SELECT section_id
            FROM section
            WHERE term_code = v_term_code
              AND state = 'OPEN'
              AND offering_kind = 'PUBLIC_ELECTIVE'
              AND enrolled_count < min_enrollment
            ORDER BY section_id;
        DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_sec_done = 1;

        OPEN cur_sec;
        sec_loop: LOOP
            FETCH cur_sec INTO v_sid;
            IF v_sec_done = 1 THEN
                LEAVE sec_loop;
            END IF;

            -- 锁定该教学班并清理其有效选课记录
            SELECT section_id INTO v_sid FROM section WHERE section_id = v_sid FOR UPDATE;

            BEGIN
                DECLARE v_enr_done TINYINT DEFAULT 0;
                DECLARE v_eid BIGINT UNSIGNED;
                DECLARE cur_enr CURSOR FOR
                    SELECT enrollment_id
                    FROM enrollment
                    WHERE section_id = v_sid AND state = 'ENROLLED'
                    ORDER BY enrollment_id;
                DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_enr_done = 1;

                OPEN cur_enr;
                enr_loop: LOOP
                    FETCH cur_enr INTO v_eid;
                    IF v_enr_done = 1 THEN
                        LEAVE enr_loop;
                    END IF;

                    UPDATE enrollment SET state = 'DROPPED' WHERE enrollment_id = v_eid;
                    INSERT INTO enroll_log (
                        enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
                    ) VALUES (
                        v_eid, p_round_id, p_actor_id, 'ENROLLED', 'DROPPED',
                        'CANCEL_SECTION', '公共选修课未达到最低开课人数停开', v_now
                    );
                    SET v_dropped_enrollments = v_dropped_enrollments + 1;
                END LOOP;
                CLOSE cur_enr;
            END;

            UPDATE section SET state = 'CANCELLED', enrolled_count = 0 WHERE section_id = v_sid;
            SET v_cancelled_sections = v_cancelled_sections + 1;
        END LOOP;
        CLOSE cur_sec;
    END;

    UPDATE selection_round SET state = 'CLOSED' WHERE round_id = p_round_id;
    COMMIT;
    SELECT p_round_id AS round_id, v_cancelled_sections AS cancelled_sections,
           v_dropped_enrollments AS dropped_enrollments;
END$$

-- 6. 管理员手工补选 / 退选（必须写事由，沿用教室容量上限，完整写日志）
DROP PROCEDURE IF EXISTS sp_admin_adjust_selection$$
CREATE PROCEDURE sp_admin_adjust_selection(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_section_id BIGINT UNSIGNED,
    IN p_action VARCHAR(10),
    IN p_round_id BIGINT UNSIGNED,
    IN p_reason VARCHAR(250),
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_term_code CHAR(11);
    DECLARE v_round_term CHAR(11);
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_sec_cap INT;
    DECLARE v_enrolled_count INT;
    DECLARE v_sec_state VARCHAR(20);
    DECLARE v_min_room_seats INT;
    DECLARE v_effective_cap INT;
    DECLARE v_old_eid BIGINT UNSIGNED DEFAULT NULL;
    DECLARE v_old_state VARCHAR(20) DEFAULT NULL;
    DECLARE v_final_eid BIGINT UNSIGNED;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        SET @selection_admin_override = 0;
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    IF p_action NOT IN ('ADD', 'DROP') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：动作类型仅支持 ADD 或 DROP';
    END IF;
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：管理员手工补退必须填写事由';
    END IF;

    SET v_not_found = 0;
    SELECT term_code INTO v_term_code FROM section WHERE section_id = p_section_id;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：目标教学班不存在';
    END IF;

    START TRANSACTION;
    SELECT term_code INTO v_term_code FROM term WHERE term_code = v_term_code FOR SHARE;

    IF p_round_id IS NOT NULL THEN
        SET v_not_found = 0;
        SELECT term_code INTO v_round_term FROM selection_round WHERE round_id = p_round_id FOR SHARE;
        IF v_not_found = 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：指定的选课轮次不存在';
        END IF;
        IF v_round_term <> v_term_code THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：选课轮次与教学班所属学期不一致';
        END IF;
    END IF;

    SET v_not_found = 0;
    SELECT academic_state INTO v_academic_state FROM student WHERE student_no = p_student_no FOR UPDATE;
    IF v_not_found = 1 OR v_academic_state <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：学生不存在或非在读状态';
    END IF;

    SET v_not_found = 0;
    SELECT capacity, enrolled_count, state INTO v_sec_cap, v_enrolled_count, v_sec_state
    FROM section WHERE section_id = p_section_id FOR UPDATE;
    IF v_not_found = 1 OR v_sec_state NOT IN ('SCHEDULED', 'OPEN') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：目标教学班当前状态不允许调整';
    END IF;

    SET v_not_found = 0;
    SELECT enrollment_id, state INTO v_old_eid, v_old_state
    FROM enrollment WHERE student_no = p_student_no AND section_id = p_section_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SET v_old_eid = NULL;
        SET v_old_state = NULL;
    END IF;

    IF p_action = 'ADD' THEN
        IF v_old_state IN ('ENROLLED', 'COMPLETED') THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：该学生已在当前教学班有效名单中';
        END IF;
        SELECT MIN(r.seat_count) INTO v_min_room_seats
        FROM schedule m
        JOIN classroom r ON r.room_code = m.room_code AND r.is_active = 1
        WHERE m.section_id = p_section_id AND m.active = 1;
        SET v_effective_cap = LEAST(v_sec_cap, COALESCE(v_min_room_seats, v_sec_cap));

        UPDATE section
        SET enrolled_count = enrolled_count + 1
        WHERE section_id = p_section_id AND enrolled_count < v_effective_cap;
        IF ROW_COUNT() <> 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：教学班已达到教室与计划有效人数上限';
        END IF;

        IF v_old_eid IS NULL THEN
            INSERT INTO enrollment (
                student_no, section_id, round_id, enroll_source, study_type, state, selected_at
            ) VALUES (
                p_student_no, p_section_id, p_round_id, 'ADMIN_ADJUST', 'FIRST', 'ENROLLED', v_now
            );
            SET v_final_eid = LAST_INSERT_ID();
        ELSE
            SET v_final_eid = v_old_eid;
            UPDATE enrollment
            SET round_id = p_round_id,
                enroll_source = 'ADMIN_ADJUST',
                state = 'ENROLLED',
                selected_at = v_now
            WHERE enrollment_id = v_final_eid;
        END IF;

        INSERT INTO enroll_log (
            enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
        ) VALUES (
            v_final_eid, p_round_id, p_actor_id, v_old_state, 'ENROLLED', 'ADJUST', p_reason, v_now
        );
    ELSE
        IF v_old_state <> 'ENROLLED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：未找到在选中的记录，无法手工退选';
        END IF;
        UPDATE section
        SET enrolled_count = enrolled_count - 1
        WHERE section_id = p_section_id AND enrolled_count > 0;
        IF ROW_COUNT() <> 1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '教务调整失败：教学班人数计数不一致';
        END IF;

        SET v_final_eid = v_old_eid;
        SET @selection_admin_override = 1;
        UPDATE enrollment SET state = 'DROPPED' WHERE enrollment_id = v_final_eid;
        SET @selection_admin_override = 0;

        INSERT INTO enroll_log (
            enrollment_id, round_id, actor_id, old_state, new_state, action_type, reason, acted_at
        ) VALUES (
            v_final_eid, p_round_id, p_actor_id, 'ENROLLED', 'DROPPED', 'ADJUST', p_reason, v_now
        );
    END IF;

    COMMIT;
    SELECT v_final_eid AS enrollment_id, p_action AS adjust_action,
           IF(p_action = 'ADD', 'ENROLLED', 'DROPPED') AS new_state;
END$$

-- 7. 提交免听申请（独立申请表，直接关联 enrollment）
DROP PROCEDURE IF EXISTS sp_submit_exempt_application$$
CREATE PROCEDURE sp_submit_exempt_application(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_enrollment_id BIGINT UNSIGNED,
    IN p_reason VARCHAR(500),
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_student_no CHAR(10);
    DECLARE v_enr_student CHAR(10);
    DECLARE v_enr_state VARCHAR(20);
    DECLARE v_is_exempt TINYINT;
    DECLARE v_pending_cnt INT DEFAULT 0;
    DECLARE v_app_id BIGINT UNSIGNED;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：申请理由不能为空';
    END IF;

    SET v_not_found = 0;
    SELECT student_no INTO v_student_no
    FROM user_account
    WHERE account_id = p_actor_id AND account_state = 'ACTIVE' AND student_no IS NOT NULL;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：仅在读学生账号可提交本人免听申请';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT student_no, state, is_exempt INTO v_enr_student, v_enr_state, v_is_exempt
    FROM enrollment WHERE enrollment_id = p_enrollment_id FOR SHARE;
    IF v_not_found = 1 OR v_enr_student <> v_student_no THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：选课记录不存在或不属于当前学生';
    END IF;
    IF v_enr_state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：仅在选中的有效课程可申请免听';
    END IF;
    IF v_is_exempt = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：该选课记录已具备免听资格，无需重复申请';
    END IF;

    SELECT COUNT(*) INTO v_pending_cnt
    FROM exempt_application
    WHERE enrollment_id = p_enrollment_id AND status = 'PENDING';
    IF v_pending_cnt > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听申请失败：该选课已存在待审核的免听申请';
    END IF;

    INSERT INTO exempt_application (enrollment_id, applicant_id, reason, status, submitted_at)
    VALUES (p_enrollment_id, p_actor_id, p_reason, 'PENDING', v_now);
    SET v_app_id = LAST_INSERT_ID();

    COMMIT;
    SELECT v_app_id AS application_id, p_enrollment_id AS enrollment_id, 'PENDING' AS status;
END$$

-- 8. 审批免听申请（通过时同事务原子回写 enrollment.is_exempt = 1）
DROP PROCEDURE IF EXISTS sp_review_exempt_application$$
CREATE PROCEDURE sp_review_exempt_application(
    IN p_reviewer_id BIGINT UNSIGNED,
    IN p_application_id BIGINT UNSIGNED,
    IN p_decision VARCHAR(16),
    IN p_opinion VARCHAR(500),
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_eid BIGINT UNSIGNED;
    DECLARE v_status VARCHAR(16);
    DECLARE v_enr_state VARCHAR(20);
    DECLARE v_is_exempt TINYINT DEFAULT 0;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    IF p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：审批结论仅支持 APPROVED 或 REJECTED';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT enrollment_id, status INTO v_eid, v_status
    FROM exempt_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：免听申请不存在';
    END IF;
    IF v_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：该免听申请已终态，不可重复审批';
    END IF;

    SELECT state, is_exempt INTO v_enr_state, v_is_exempt
    FROM enrollment WHERE enrollment_id = v_eid FOR UPDATE;
    IF p_decision = 'APPROVED' AND v_enr_state <> 'ENROLLED' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '免听审批失败：关联选课记录已退选或结束，无法批准免听';
    END IF;

    UPDATE exempt_application
    SET status = p_decision,
        reviewer_id = p_reviewer_id,
        review_opinion = p_opinion,
        reviewed_at = v_now
    WHERE application_id = p_application_id;

    IF p_decision = 'APPROVED' THEN
        UPDATE enrollment SET is_exempt = 1 WHERE enrollment_id = v_eid;
        SET v_is_exempt = 1;
    END IF;

    COMMIT;
    SELECT p_application_id AS application_id, p_decision AS status,
           v_eid AS enrollment_id, v_is_exempt AS is_exempt;
END$$

-- 9. 提交重修/补修申请（独立申请表，直接关联学生、课程、学期）
DROP PROCEDURE IF EXISTS sp_submit_retake_application$$
CREATE PROCEDURE sp_submit_retake_application(
    IN p_actor_id BIGINT UNSIGNED,
    IN p_student_no CHAR(10),
    IN p_course_code VARCHAR(20),
    IN p_term_code CHAR(11),
    IN p_replacement_course_code VARCHAR(20),
    IN p_study_type VARCHAR(16),
    IN p_require_payment TINYINT,
    IN p_reason VARCHAR(500),
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_actor_ok INT DEFAULT 0;
    DECLARE v_academic_state VARCHAR(20);
    DECLARE v_dup_cnt INT DEFAULT 0;
    DECLARE v_payment_state VARCHAR(16);
    DECLARE v_app_id BIGINT UNSIGNED;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    IF p_study_type NOT IN ('RETAKE', 'MAKEUP_STUDY') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：类型仅支持 RETAKE（重修）或 MAKEUP_STUDY（补修）';
    END IF;
    IF p_reason IS NULL OR CHAR_LENGTH(TRIM(p_reason)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：申请理由不能为空';
    END IF;

    SELECT COUNT(*) INTO v_actor_ok
    FROM user_account
    WHERE account_id = p_actor_id AND student_no = p_student_no AND account_state = 'ACTIVE';
    IF v_actor_ok = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：操作账号与学生学号不匹配';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT academic_state INTO v_academic_state
    FROM student WHERE student_no = p_student_no FOR SHARE;
    IF v_not_found = 1 OR v_academic_state <> 'ACTIVE' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：学生不存在或非在读状态';
    END IF;

    SELECT COUNT(*) INTO v_dup_cnt
    FROM retake_application
    WHERE student_no = p_student_no
      AND course_code = p_course_code
      AND term_code = p_term_code
      AND status IN ('PENDING', 'APPROVED');
    IF v_dup_cnt > 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修申请失败：该学期此课程已存在待审或已通过的重修申请';
    END IF;

    SET v_payment_state = IF(COALESCE(p_require_payment, 0) = 1, 'PENDING', 'NOT_REQUIRED');

    INSERT INTO retake_application (
        student_no, course_code, term_code, replacement_course_code,
        study_type, reason, payment_state, status, submitted_at
    ) VALUES (
        p_student_no, p_course_code, p_term_code, p_replacement_course_code,
        p_study_type, p_reason, v_payment_state, 'PENDING', v_now
    );
    SET v_app_id = LAST_INSERT_ID();

    COMMIT;
    SELECT v_app_id AS application_id, p_study_type AS study_type,
           v_payment_state AS payment_state, 'PENDING' AS status;
END$$

-- 10. 重修缴费财务流水回写（按 payment_ref 幂等）
DROP PROCEDURE IF EXISTS sp_confirm_retake_payment$$
CREATE PROCEDURE sp_confirm_retake_payment(
    IN p_application_id BIGINT UNSIGNED,
    IN p_payment_ref VARCHAR(64)
)
proc_body: BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_pay_state VARCHAR(16);
    DECLARE v_old_ref VARCHAR(64);
    DECLARE v_status VARCHAR(16);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    IF p_payment_ref IS NULL OR CHAR_LENGTH(TRIM(p_payment_ref)) = 0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：财务流水号不能为空';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT payment_state, payment_ref, status INTO v_pay_state, v_old_ref, v_status
    FROM retake_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：重修申请不存在';
    END IF;
    IF v_status IN ('REJECTED', 'WITHDRAWN') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：该重修申请已驳回或撤回';
    END IF;
    IF v_pay_state = 'PAID' AND v_old_ref = p_payment_ref THEN
        COMMIT;
        SELECT p_application_id AS application_id, 'PAID' AS payment_state, p_payment_ref AS payment_ref, 1 AS idempotent;
        LEAVE proc_body;
    END IF;
    IF v_pay_state <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '缴费回写失败：当前申请无需缴费或已使用其他流水完成缴费';
    END IF;

    UPDATE retake_application
    SET payment_state = 'PAID', payment_ref = p_payment_ref
    WHERE application_id = p_application_id;

    COMMIT;
    SELECT p_application_id AS application_id, 'PAID' AS payment_state, p_payment_ref AS payment_ref, 0 AS idempotent;
END$$

-- 11. 审批重修/补修申请
DROP PROCEDURE IF EXISTS sp_review_retake_application$$
CREATE PROCEDURE sp_review_retake_application(
    IN p_reviewer_id BIGINT UNSIGNED,
    IN p_application_id BIGINT UNSIGNED,
    IN p_decision VARCHAR(16),
    IN p_opinion VARCHAR(500),
    IN p_now DATETIME(3)
)
BEGIN
    DECLARE v_not_found TINYINT DEFAULT 0;
    DECLARE v_now DATETIME(3);
    DECLARE v_status VARCHAR(16);
    DECLARE v_payment_state VARCHAR(16);
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_not_found = 1;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION
    BEGIN
        ROLLBACK;
        RESIGNAL;
    END;

    SET v_now = COALESCE(p_now, UTC_TIMESTAMP(3));
    IF p_decision NOT IN ('APPROVED', 'REJECTED') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：审批结论仅支持 APPROVED 或 REJECTED';
    END IF;

    START TRANSACTION;
    SET v_not_found = 0;
    SELECT status, payment_state INTO v_status, v_payment_state
    FROM retake_application WHERE application_id = p_application_id FOR UPDATE;
    IF v_not_found = 1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：重修申请不存在';
    END IF;
    IF v_status <> 'PENDING' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = '重修审批失败：该重修申请已终态，不可重复审批';
    END IF;

    UPDATE retake_application
    SET status = p_decision,
        reviewer_id = p_reviewer_id,
        review_opinion = p_opinion,
        reviewed_at = v_now
    WHERE application_id = p_application_id;

    COMMIT;
    SELECT p_application_id AS application_id, p_decision AS status, v_payment_state AS payment_state;
END$$

DELIMITER ;
