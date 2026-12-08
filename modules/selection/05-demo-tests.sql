-- ============================================================================
-- 模块 3｜选课模块纯 MySQL 自动化自测 + 答辩现场演示脚本（16 项全覆盖）
-- 执行前提：已依次执行 01-upstream-stubs.sql、02-selection-schema.sql、
--           03-selection-routines.sql、04-seed.sql。
-- 特点：
--   1. 直接在 MySQL Workbench 或 mysql CLI 中运行，自动跑完 16 项正反测试并输出 PASS 汇总表；
--   2. 捕获每一条边界拦截时 MySQL 真实抛出的中文错误提示（SQLSTATE 45000 / Errno 1644）；
--   3. 文件末尾附有“答辩现场单条红字报错演示语句”，可随时选中单句点击执行给老师看。
-- ============================================================================
SET NAMES utf8mb4;
SET time_zone = '+00:00';

DELIMITER $$

DROP PROCEDURE IF EXISTS sp_run_selection_selftest$$
CREATE PROCEDURE sp_run_selection_selftest()
BEGIN
    DECLARE v_errno INT DEFAULT 0;
    DECLARE v_msg VARCHAR(255) DEFAULT '';
    DECLARE v_main_rid BIGINT UNSIGNED;
    DECLARE v_add_drop_rid BIGINT UNSIGNED;
    DECLARE v_s1_sec3_eid BIGINT UNSIGNED;
    DECLARE v_exempt_app_id BIGINT UNSIGNED;
    DECLARE v_retake_app_id BIGINT UNSIGNED;
    DECLARE v_s2_sec7_eid_1 BIGINT UNSIGNED;
    DECLARE v_s2_sec7_eid_2 BIGINT UNSIGNED;
    DECLARE v_cnt INT DEFAULT 0;
    DECLARE v_cnt2 INT DEFAULT 0;
    DECLARE v_state VARCHAR(20);
    DECLARE v_exempt_flag TINYINT DEFAULT 0;

    -- 捕获每条预期失败操作抛出的 MySQL 真实错误码与中文提示
    DECLARE CONTINUE HANDLER FOR SQLEXCEPTION
    BEGIN
        GET DIAGNOSTICS CONDITION 1
            v_errno = MYSQL_ERRNO,
            v_msg = MESSAGE_TEXT;
    END;

    -- 使用 MEMORY 引擎临时表记录报告，不受子过程内部 ROLLBACK 影响
    SET @selection_admin_override = 0;
    DROP TEMPORARY TABLE IF EXISTS tmp_selection_test_report;
    CREATE TEMPORARY TABLE tmp_selection_test_report (
        case_no VARCHAR(8) PRIMARY KEY,
        case_name VARCHAR(80) NOT NULL,
        result VARCHAR(8) NOT NULL,
        detail VARCHAR(255) NOT NULL
    ) ENGINE=MEMORY;

    -- ------------------------------------------------------------------------
    -- T01：发布正选轮次 + 必修课按行政班自动置入（round_id 为 NULL，休学学生自动跳过）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_open_selection_round(1, '2026-2027-1', '2026秋正选', 'MAIN',
                                 '2026-09-01 00:00:00', '2026-09-08 00:00:00', 11.00);
    SELECT round_id INTO v_main_rid FROM selection_round WHERE round_name = '2026秋正选';

    CALL sp_auto_enroll_required(1, '2026-2027-1', 1, '2026-08-25 08:00:00');
    SELECT COUNT(*) INTO v_cnt
    FROM enrollment
    WHERE section_id = 1 AND enroll_source = 'AUTO_REQUIRED' AND round_id IS NULL AND state = 'ENROLLED';
    SELECT COUNT(*) INTO v_cnt2
    FROM enroll_log WHERE action_type = 'AUTO_ENROLL';
    INSERT INTO tmp_selection_test_report VALUES (
        'T01', '必修课按行政班自动置入（不占轮次、跳过休学）',
        IF(v_errno = 0 AND v_cnt = 2 AND v_cnt2 = 2, 'PASS', 'FAIL'),
        CONCAT('自动置入人数=', v_cnt, '，日志数=', v_cnt2, '（2401班在读2人置入，休学孙七已跳过）')
    );

    -- ------------------------------------------------------------------------
    -- T02：学生禁止退选必修课（存储过程拦截 + 直接 UPDATE 触发器兜底双验证）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_drop_course(2, '2024211001', v_main_rid, 1, '2026-09-02 10:00:00');
    SET v_cnt = v_errno;

    SET v_errno = 0; SET v_msg = '';
    UPDATE enrollment SET state = 'DROPPED' WHERE student_no = '2024211001' AND section_id = 1;
    INSERT INTO tmp_selection_test_report VALUES (
        'T02', '必修课禁止退选（过程与触发器双层拦截）',
        IF(v_cnt = 1644 AND v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('过程报错=', v_cnt, '，直改表触发器报错=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T03：选课时间窗外拦截（早于开始时间 & 晚于结束时间）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 3, 'FIRST', NULL, '2026-08-31 23:59:59');
    SET v_cnt = v_errno;

    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 3, 'FIRST', NULL, '2026-09-08 00:00:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T03', '选课时间窗外拦截（开始前与结束后）',
        IF(v_cnt = 1644 AND v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('开选前=', v_cnt, '，截止后=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T04：精细教学班行政班范围拦截（2402 班王五选仅限 2401 班的 section 4）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(4, '2024211003', v_main_rid, 4, 'FIRST', NULL, '2026-09-02 10:00:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T04', '行政班限选范围拦截（非指定行政班拒选）',
        IF(v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('Errno=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T05：正常选课 + 幂等重复提交不重复计数（S1、S2 占满 section 3 的 2 个教室座位）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 3, 'FIRST', NULL, '2026-09-02 10:01:00');
    CALL sp_select_course(2, '2024211001', v_main_rid, 3, 'FIRST', NULL, '2026-09-02 10:01:05');
    CALL sp_select_course(3, '2024211002', v_main_rid, 3, 'FIRST', NULL, '2026-09-02 10:02:00');
    SELECT enrolled_count INTO v_cnt FROM section WHERE section_id = 3;
    INSERT INTO tmp_selection_test_report VALUES (
        'T05', '正常选课与幂等防重（S1重复点选+S2选课）',
        IF(v_errno = 0 AND v_cnt = 2, 'PASS', 'FAIL'),
        CONCAT('section 3 已选人数=', v_cnt, '（幂等提交未重复占座）')
    );

    -- ------------------------------------------------------------------------
    -- T06：教室容量反推限额拦截（section 3 计划容量 50，但教室 M-TINY 仅 2 座！）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(4, '2024211003', v_main_rid, 3, 'FIRST', NULL, '2026-09-02 10:03:00');
    SET v_cnt = v_errno;

    -- 再测绕过存储过程直接 INSERT enrollment，同样被触发器拦住
    SET v_errno = 0; SET v_msg = '';
    INSERT INTO enrollment (student_no, section_id, round_id, enroll_source, study_type, state, selected_at)
    VALUES ('2024211003', 3, v_main_rid, 'STUDENT_SELECT', 'FIRST', 'ENROLLED', '2026-09-02 10:03:10');
    INSERT INTO tmp_selection_test_report VALUES (
        'T06', '教室容量反推上限拦截（计划50、教室仅2座）',
        IF(v_cnt = 1644 AND v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('过程=', v_cnt, '，直写触发器=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T07：退选释放名额 + 日志留痕 + 候补学生补选成功
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_drop_course(3, '2024211002', v_main_rid, 3, '2026-09-02 10:05:00');
    SELECT remaining_seats INTO v_cnt FROM v_section_effective_capacity WHERE section_id = 3;
    CALL sp_select_course(4, '2024211003', v_main_rid, 3, 'FIRST', NULL, '2026-09-02 10:06:00');
    SELECT remaining_seats INTO v_cnt2 FROM v_section_effective_capacity WHERE section_id = 3;
    INSERT INTO tmp_selection_test_report VALUES (
        'T07', '退选释放名额后他人补选成功',
        IF(v_errno = 0 AND v_cnt = 1 AND v_cnt2 = 0, 'PASS', 'FAIL'),
        CONCAT('退选后余量=', v_cnt, '，王五补选后余量=', v_cnt2)
    );

    -- ------------------------------------------------------------------------
    -- T08：时间冲突拦截 → 提交免听申请 → 审批通过原子写 is_exempt=1 → 冲突课程放行
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 4, 'FIRST', NULL, '2026-09-02 10:10:00');
    SET v_cnt = v_errno;

    SELECT enrollment_id INTO v_s1_sec3_eid
    FROM enrollment WHERE student_no = '2024211001' AND section_id = 3;

    SET v_errno = 0; SET v_msg = '';
    CALL sp_submit_exempt_application(2, v_s1_sec3_eid, '自学能力达标且与编译原理周二1-2节冲突', '2026-09-02 10:11:00');
    SELECT application_id INTO v_exempt_app_id
    FROM exempt_application WHERE enrollment_id = v_s1_sec3_eid AND status = 'PENDING';

    -- 重复提交待审免听申请应被拦住
    SET v_errno = 0; SET v_msg = '';
    CALL sp_submit_exempt_application(2, v_s1_sec3_eid, '重复提交测试', '2026-09-02 10:11:30');
    SET v_cnt2 = v_errno;

    -- 管理员审批通过免听，验证 enrollment.is_exempt 原子更新为 1，再选 section 4 成功
    SET v_errno = 0; SET v_msg = '';
    CALL sp_review_exempt_application(1, v_exempt_app_id, 'APPROVED', '同意免听分布式系统', '2026-09-02 10:12:00');
    SELECT is_exempt INTO v_exempt_flag FROM enrollment WHERE enrollment_id = v_s1_sec3_eid;
    CALL sp_select_course(2, '2024211001', v_main_rid, 4, 'FIRST', NULL, '2026-09-02 10:13:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T08', '时间冲突拦截与免听申请审批生效放行',
        IF(v_cnt = 1644 AND v_cnt2 = 1644 AND v_errno = 0 AND v_exempt_flag = 1, 'PASS', 'FAIL'),
        CONCAT('冲突拦截=', v_cnt, '，重复免听拦截=', v_cnt2, '，审批后is_exempt=', v_exempt_flag, '，改选section4成功')
    );

    -- ------------------------------------------------------------------------
    -- T09：同一学生同学期同门课程不可重复选两个教学班（S1 已有 CS202-01 再选 CS202-02）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 8, 'FIRST', NULL, '2026-09-02 10:15:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T09', '同课程不同教学班禁止重复选课',
        IF(v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('Errno=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T10：超出轮次学分上限拦截（S1 已选 4+3+3=10 学分，再选 2 学分超上限 11）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(2, '2024211001', v_main_rid, 7, 'FIRST', NULL, '2026-09-02 10:16:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T10', '超出选课轮次学分上限拦截（10+2 > 11）',
        IF(v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('Errno=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T11：按校区午休两侧互斥拦截（S2 选周三第5节 11:30-12:15 后再选周三第6节 13:00-13:45）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(3, '2024211002', v_main_rid, 5, 'FIRST', NULL, '2026-09-02 10:20:00');
    SET v_cnt = v_errno;

    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(3, '2024211002', v_main_rid, 6, 'FIRST', NULL, '2026-09-02 10:21:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T11', '午休两侧互斥冲突拦截（12:15与13:00）',
        IF(v_cnt = 0 AND v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('上午第5节成功，下午第6节拦截Errno=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T12：休学/非在读学生选课拦截（S5 休学状态）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(6, '2024211004', v_main_rid, 7, 'FIRST', NULL, '2026-09-02 10:22:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T12', '休学学生禁止选课拦截',
        IF(v_errno = 1644, 'PASS', 'FAIL'),
        CONCAT('Errno=', v_errno, '：', LEFT(v_msg, 120))
    );

    -- ------------------------------------------------------------------------
    -- T13：重修独立申请表全流程（未审拒选 → 审过未缴费拒选 → 缴费幂等回写 → 跨班重修成功）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_submit_retake_application(
        5, '2023211001', 'CS101', '2026-2027-1', NULL, 'RETAKE', 1,
        '2025学年期末未通过申请重修', '2026-09-02 10:25:00'
    );
    SELECT application_id INTO v_retake_app_id
    FROM retake_application WHERE student_no = '2023211001' AND course_code = 'CS101' AND term_code = '2026-2027-1';

    -- 未审批通过前选课应拦截
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(5, '2023211001', v_main_rid, 1, 'RETAKE', v_retake_app_id, '2026-09-02 10:26:00');
    SET v_cnt = v_errno;

    -- 审批通过但尚未缴费应继续拦截
    SET v_errno = 0; SET v_msg = '';
    CALL sp_review_retake_application(1, v_retake_app_id, 'APPROVED', '符合重修条件，请缴费后选课', '2026-09-02 10:27:00');
    CALL sp_select_course(5, '2023211001', v_main_rid, 1, 'RETAKE', v_retake_app_id, '2026-09-02 10:28:00');
    SET v_cnt2 = v_errno;

    -- 财务回写流水（重复回写同一流水幂等），再跨行政班选入 2401 班的 CS101 成功
    SET v_errno = 0; SET v_msg = '';
    CALL sp_confirm_retake_payment(v_retake_app_id, 'FIN-2026-0001');
    CALL sp_confirm_retake_payment(v_retake_app_id, 'FIN-2026-0001');
    CALL sp_select_course(5, '2023211001', v_main_rid, 1, 'RETAKE', v_retake_app_id, '2026-09-02 10:30:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T13', '重修申请审批+缴费幂等+跨行政班选课',
        IF(v_cnt = 1644 AND v_cnt2 = 1644 AND v_errno = 0, 'PASS', 'FAIL'),
        CONCAT('未审拦截=', v_cnt, '，未缴费拦截=', v_cnt2, '，缴费回写后跨班选入section1成功')
    );

    -- ------------------------------------------------------------------------
    -- T14：正选结束停开人数不足的公共选修课（section 6 仅1人<2停开；section 7 达2人保留）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_select_course(4, '2024211003', v_main_rid, 6, 'FIRST', NULL, '2026-09-02 10:35:00');
    CALL sp_select_course(3, '2024211002', v_main_rid, 7, 'FIRST', NULL, '2026-09-02 10:36:00');
    CALL sp_select_course(4, '2024211003', v_main_rid, 7, 'FIRST', NULL, '2026-09-02 10:37:00');

    -- 未到截止时间提前关闭正选应被拒
    SET v_errno = 0; SET v_msg = '';
    CALL sp_close_main_round(1, v_main_rid, '2026-09-07 23:00:00');
    SET v_cnt = v_errno;

    -- 截止后关闭正选并结算公选停开
    SET v_errno = 0; SET v_msg = '';
    CALL sp_close_main_round(1, v_main_rid, '2026-09-08 00:01:00');
    SELECT state INTO v_state FROM section WHERE section_id = 6;
    SELECT enrolled_count INTO v_cnt2 FROM section WHERE section_id = 7;
    INSERT INTO tmp_selection_test_report VALUES (
        'T14', '正选结束自动停开人数不足公选课（K11）',
        IF(v_cnt = 1644 AND v_errno = 0 AND v_state = 'CANCELLED' AND v_cnt2 = 2, 'PASS', 'FAIL'),
        CONCAT('提前关闭拦截=', v_cnt, '，section6状态=', v_state, '，达标公选section7保留人数=', v_cnt2)
    );

    -- ------------------------------------------------------------------------
    -- T15：退补选重选复用原记录 + 管理员手工调整（无理由拦截 / 有理由成功留痕）
    -- ------------------------------------------------------------------------
    SET v_errno = 0; SET v_msg = '';
    CALL sp_open_selection_round(1, '2026-2027-1', '2026秋退补选', 'ADD_DROP',
                                 '2026-09-15 00:00:00', '2026-09-20 00:00:00', 11.00);
    SELECT round_id INTO v_add_drop_rid FROM selection_round WHERE round_name = '2026秋退补选';

    SELECT enrollment_id INTO v_s2_sec7_eid_1
    FROM enrollment WHERE student_no = '2024211002' AND section_id = 7;
    CALL sp_drop_course(3, '2024211002', v_add_drop_rid, 7, '2026-09-16 09:00:00');
    CALL sp_select_course(3, '2024211002', v_add_drop_rid, 7, 'FIRST', NULL, '2026-09-16 09:05:00');
    SELECT enrollment_id INTO v_s2_sec7_eid_2
    FROM enrollment WHERE student_no = '2024211002' AND section_id = 7;

    -- 管理员无理由调整应被拒
    SET v_errno = 0; SET v_msg = '';
    CALL sp_admin_adjust_selection(1, '2024211002', 7, 'DROP', v_add_drop_rid, '   ', '2026-09-16 09:10:00');
    SET v_cnt = v_errno;

    -- 管理员填写合法事由调整退选
    SET v_errno = 0; SET v_msg = '';
    CALL sp_admin_adjust_selection(1, '2024211002', 7, 'DROP', v_add_drop_rid, '学业导师批准退选调整', '2026-09-16 09:11:00');
    INSERT INTO tmp_selection_test_report VALUES (
        'T15', '退补选重选复用记录与管理员手工调整审计',
        IF(v_s2_sec7_eid_1 = v_s2_sec7_eid_2 AND v_cnt = 1644 AND v_errno = 0, 'PASS', 'FAIL'),
        CONCAT('重选复用原enrollment_id=', v_s2_sec7_eid_2, '，无事由拦截=', v_cnt, '，有事由手工调整成功')
    );

    -- ------------------------------------------------------------------------
    -- T16：全局数据一致性对账（已选计数 vs 明细差异为 0，且均不超教室有效容量）
    -- ------------------------------------------------------------------------
    SELECT COUNT(*) INTO v_cnt
    FROM section s
    WHERE s.enrolled_count <> (
        SELECT COUNT(*) FROM enrollment e
        WHERE e.section_id = s.section_id AND e.state IN ('ENROLLED', 'COMPLETED')
    );
    SELECT COUNT(*) INTO v_cnt2
    FROM v_section_effective_capacity
    WHERE enrolled_count > effective_capacity;
    INSERT INTO tmp_selection_test_report VALUES (
        'T16', '全局计数对账与教室容量不变量校验',
        IF(v_cnt = 0 AND v_cnt2 = 0, 'PASS', 'FAIL'),
        CONCAT('计数差异教学班数=', v_cnt, '，超教室有效容量教学班数=', v_cnt2)
    );

    -- 输出完整自测报告 + 当前各教学班有效容量快照
    SELECT case_no AS '编号', case_name AS '测试场景', result AS '结果', detail AS '数据库实测反馈'
    FROM tmp_selection_test_report
    ORDER BY case_no;

    SELECT
        section_id, offering_no, course_code, offering_kind,
        planned_capacity, min_room_seats, effective_capacity, enrolled_count, remaining_seats, state
    FROM v_section_effective_capacity
    ORDER BY section_id;
END$$

DELIMITER ;

-- 运行 16 项自动化自测
CALL sp_run_selection_selftest();

-- ============================================================================
-- 答辩现场单句红字报错演示（可在 MySQL Workbench 中单独选中下面任意一句点击执行）
-- ============================================================================
-- 演示 1：先给老师看 section 3（计划容量 50，教室仅 2 座，已选 2 人，余量 0）
-- SELECT * FROM v_section_effective_capacity WHERE section_id = 3;
--
-- 演示 2：现场尝试再加一个人（李四）进已满的 section 3 → MySQL 当场弹出 1644 红字中文报错：
-- CALL sp_select_course(3, '2024211002', 2, 3, 'FIRST', NULL, '2026-09-16 10:00:00');
--
-- 演示 3：现场尝试在时间窗外选课 → MySQL 当场弹出 1644 红字中文报错：
-- CALL sp_select_course(3, '2024211002', 2, 7, 'FIRST', NULL, '2026-09-25 10:00:00');
--
-- 演示 4：现场尝试退掉系统自动置入的必修课 → MySQL 当场弹出 1644 红字中文报错：
-- CALL sp_drop_course(2, '2024211001', 2, 1, '2026-09-16 10:00:00');
--
-- 演示 5：展示选退过程完整审计日志、免听申请表与重修申请表：
-- SELECT * FROM enroll_log ORDER BY log_id;
-- SELECT * FROM exempt_application;
-- SELECT * FROM retake_application;
