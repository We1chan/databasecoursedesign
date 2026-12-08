-- 《数据库测试业务.xlsx》课程范围内的 33 项核心业务。
-- 依 11 月 17 日检查点，毕设管理 4 项与教室借用 2 项不纳入本系统。
-- 在按 02 至 07 初始化的样例库中执行。写入演示包含在三个回滚事务中。
-- 独立业务权限由服务校验。下列账户、学号、工号与学期均为样例参数。
SET NAMES utf8mb4;
SET time_zone = '+00:00';
SET @student = '2023211001', @teacher = 'T00001', @term = '2025-2026-1',
    @course = 'BUPT0001', @major = 'SE', @year = 2023,
    @class_no = '20230101', @room = 'MAIN-001', @week = 1, @department = 'CS',
    @section = 1, @round = 1, @grade = 1, @exam = 1, @scheme = 1,
    @elective_teacher = 'T00002', @elective_course = 'BUPT0002', @evaluation_term = '2025-2026-2';

-- G-01 查询学生单科成绩，视图校验评教完成状态
SELECT student_no, course_term, course_code, grade_id, total_score, passed
FROM v_student_grade
WHERE student_no = @student AND course_term = @term AND course_code = @course
ORDER BY grade_term, grade_id;

-- G-02 查询任课身份及成绩写入阶段，发布后的更正与生效日志一并查询
SELECT sh.sheet_id, sh.state AS sheet_state, st.duty, g.grade_id, g.total_score, g.version_no,
       rq.state AS correction_state, gl.old_version, gl.new_version
FROM grade g
JOIN grade_sheet sh USING (sheet_id)
JOIN section_teacher st ON st.section_id = sh.section_id AND st.teacher_no = @teacher
LEFT JOIN grade_log gl ON gl.grade_id = g.grade_id
LEFT JOIN request rq ON rq.request_id = gl.correction_request_id
WHERE g.grade_id = @grade;

-- G-03 按授课关系查询教师所授课程的学生成绩
SELECT e.student_no, s.student_name, g.grade_id, sh.attempt_no, g.total_score, g.grade_flag
FROM section sec
JOIN section_teacher st ON st.section_id = sec.section_id AND st.teacher_no = @teacher
JOIN grade_sheet sh ON sh.section_id = sec.section_id
JOIN grade g ON g.sheet_id = sh.sheet_id
JOIN enrollment e ON e.enrollment_id = g.enrollment_id AND e.section_id = sec.section_id
JOIN student s ON s.student_no = e.student_no
WHERE sec.term_code = @term AND sec.course_code = @course
ORDER BY e.student_no, sh.sheet_id;

-- G-04 查询指定学期本人全部可见成绩，保留各次修读和考试结果
SELECT course_code, course_name, grade_term, attempt_kind, total_score, grade_flag, passed
FROM v_student_grade
WHERE student_no = @student AND course_term = @term
ORDER BY course_code, grade_term, grade_id;

-- G-05 统计正考百分制成绩。分母为有数字成绩的人数，不计缓考和缺考
WITH scores AS (
    SELECT g.total_score, r.passed
    FROM section sec
    JOIN section_teacher st ON st.section_id = sec.section_id AND st.teacher_no = @teacher
    JOIN grade_sheet sh ON sh.section_id = sec.section_id AND sh.state = 'PUBLISHED'
    JOIN grade_input_window w ON w.window_id = sh.window_id AND w.attempt_kind = 'REGULAR'
    JOIN grade g ON g.sheet_id = sh.sheet_id
    JOIN gpa_rule r ON r.rule_id = g.rule_id
    WHERE sec.term_code = @term AND sec.course_code = @course AND g.total_score IS NOT NULL
), bands AS (
    SELECT 1 AS band_no, '不及格' AS band, 0 AS lower_bound, 60 AS upper_bound
    UNION ALL SELECT 2, '60–69', 60, 70
    UNION ALL SELECT 3, '70–79', 70, 80
    UNION ALL SELECT 4, '80–89', 80, 90
    UNION ALL SELECT 5, '90–100', 90, 101
), totals AS (
    SELECT COUNT(*) AS total_count, ROUND(AVG(total_score), 2) AS average_score,
           MAX(total_score) AS max_score, MIN(total_score) AS min_score,
           ROUND(100 * AVG(passed), 2) AS pass_percent
    FROM scores
)
SELECT bands.band, COUNT(scores.total_score) AS score_count,
       ROUND(100 * COUNT(scores.total_score) / NULLIF(totals.total_count, 0), 2) AS score_percent,
       totals.total_count, totals.average_score, totals.max_score, totals.min_score, totals.pass_percent
FROM bands CROSS JOIN totals
LEFT JOIN scores ON scores.total_score >= bands.lower_bound AND scores.total_score < bands.upper_bound
GROUP BY bands.band_no, bands.band, totals.total_count, totals.average_score,
         totals.max_score, totals.min_score, totals.pass_percent
ORDER BY bands.band_no;

-- G-06 按专业与年级查尚未通过的课程，已有已发布及格记录的课程剔除
SELECT e.student_no, c.course_code, c.course_name,
       MAX(COALESCE(g.total_score, r.comparable_score)) AS best_failed_score
FROM admin_class ac
JOIN student s USING (class_no)
JOIN enrollment e USING (student_no)
JOIN section sec USING (section_id)
JOIN course c USING (course_code)
JOIN grade g USING (enrollment_id)
JOIN grade_sheet sh ON sh.sheet_id = g.sheet_id AND sh.section_id = sec.section_id AND sh.state = 'PUBLISHED'
JOIN gpa_rule r ON r.rule_id = g.rule_id
WHERE ac.major_code = @major AND ac.entry_year = @year
GROUP BY e.student_no, c.course_code, c.course_name
HAVING MAX(r.passed) = 0
ORDER BY e.student_no, c.course_code;

-- G-07 统计本人尚未通过的学分，同一课程使用最新失败记录的学分快照
WITH attempts AS (
    SELECT sec.course_code, g.credits_snapshot,
           MAX(r.passed) OVER (PARTITION BY sec.course_code) AS has_pass,
           ROW_NUMBER() OVER (PARTITION BY sec.course_code ORDER BY sh.published_at DESC, g.grade_id DESC) AS pick
    FROM enrollment e
    JOIN section sec USING (section_id)
    JOIN grade g USING (enrollment_id)
    JOIN grade_sheet sh ON sh.sheet_id = g.sheet_id AND sh.section_id = sec.section_id AND sh.state = 'PUBLISHED'
    JOIN gpa_rule r ON r.rule_id = g.rule_id
    WHERE e.student_no = @student
)
SELECT COALESCE(SUM(credits_snapshot), 0) AS failed_credits
FROM attempts WHERE has_pass = 0 AND pick = 1;

-- G-08 毕业年级专业选修学分，取同一课程最佳通过记录，保留零学分学生
WITH graduates AS (
    SELECT s.student_no, s.student_name, p.program_id
    FROM admin_class ac
    JOIN student s USING (class_no)
    JOIN program p ON p.major_code = ac.major_code AND p.entry_year = ac.entry_year
    WHERE ac.entry_year = @year AND s.academic_state = 'GRADUATED'
), passed_electives AS (
    SELECT grad.student_no, g.credits_snapshot,
           ROW_NUMBER() OVER (PARTITION BY grad.student_no, sec.course_code
               ORDER BY COALESCE(g.total_score, r.comparable_score) DESC, g.gpa_snapshot DESC,
                        sh.published_at DESC, g.grade_id DESC) AS pick
    FROM graduates grad
    JOIN enrollment e ON e.student_no = grad.student_no
    JOIN section sec USING (section_id)
    JOIN program_course pc ON pc.program_id = grad.program_id AND pc.course_code = sec.course_code
                          AND pc.course_attribute = 'ELECTIVE'
    JOIN grade g USING (enrollment_id)
    JOIN grade_sheet sh ON sh.sheet_id = g.sheet_id AND sh.section_id = sec.section_id AND sh.state = 'PUBLISHED'
    JOIN gpa_rule r ON r.rule_id = g.rule_id AND r.passed = 1
)
SELECT grad.student_no, grad.student_name, COALESCE(SUM(pe.credits_snapshot), 0) AS elective_credits
FROM graduates grad
LEFT JOIN passed_electives pe ON pe.student_no = grad.student_no AND pe.pick = 1
GROUP BY grad.student_no, grad.student_name
ORDER BY grad.student_no;

-- G-09 查看拦截 101 分的 CHECK，pytest 执行非法插入并捕获 MySQL 3819
SELECT cc.constraint_name, cc.check_clause, 101 AS invalid_score
FROM information_schema.check_constraints cc
JOIN information_schema.table_constraints tc USING (constraint_schema, constraint_name)
WHERE tc.table_schema = DATABASE() AND tc.table_name = 'grade'
  AND cc.check_clause LIKE '%total_score%between%0%100%';

-- G-10 演示审批写入后回滚。事务内写申请、审批、成绩与生效日志，再查询回滚结果
START TRANSACTION;
SET @original = (SELECT total_score FROM grade WHERE grade_id = @grade);
SET @version = (SELECT version_no FROM grade WHERE grade_id = @grade);
INSERT INTO request (applicant_id, request_type, state, reason)
VALUES (11, 'GRADE_CORRECTION', 'PENDING', '回滚演示');
SET @correction = LAST_INSERT_ID();
INSERT INTO correction_req (request_id, grade_id, expected_version, old_snapshot, proposed_snapshot)
VALUES (@correction, @grade, @version, JSON_OBJECT('total_score', @original), JSON_OBJECT('total_score', 96));
SAVEPOINT pending_correction;
UPDATE request SET state = 'APPROVED' WHERE request_id = @correction;
INSERT INTO approval_log (request_id, actor_id, action_type) VALUES (@correction, 1, 'APPROVE');
UPDATE grade SET total_score = 96, version_no = version_no + 1 WHERE grade_id = @grade;
UPDATE grade_item SET item_score = 96 WHERE grade_id = @grade;
INSERT INTO grade_log (grade_id, correction_request_id, actor_id, old_version, new_version, old_snapshot, new_snapshot)
SELECT @grade, @correction, 1, @version, @version + 1, old_snapshot, proposed_snapshot
FROM correction_req WHERE request_id = @correction;
ROLLBACK TO SAVEPOINT pending_correction;
SELECT state AS restored_request_state FROM request WHERE request_id = @correction;
ROLLBACK;
SELECT (SELECT COUNT(*) FROM request WHERE request_id = @correction) AS requests_left,
       (SELECT COUNT(*) FROM approval_log WHERE request_id = @correction) AS approvals_left,
       (SELECT COUNT(*) FROM grade_log WHERE correction_request_id = @correction) AS logs_left,
       total_score = @original AND version_no = @version AS grade_restored
FROM grade WHERE grade_id = @grade;

-- K-01 查看调课审批与前后课次快照
SELECT r.request_id, r.state, rs.change_type, rs.original_schedule, rs.proposed_schedule,
       s.schedule_id, s.room_code, s.day_of_week, s.first_period, s.last_period
FROM request r
JOIN reschedule_req rs USING (request_id)
JOIN schedule s USING (schedule_id)
WHERE r.applicant_id = (SELECT account_id FROM user_account WHERE teacher_no = @teacher)
ORDER BY r.request_id;

-- K-02 学生个人课表，免听与退选记录不占上课时段
SELECT sl.section_id, sl.schedule_id, c.course_name, sl.week_no, sl.day_of_week,
       sl.first_period, sl.last_period, sl.starts_at, sl.ends_at, sl.room_code
FROM enrollment e
JOIN v_schedule_slot sl USING (section_id)
JOIN section sec USING (section_id)
JOIN course c USING (course_code)
WHERE e.student_no = @student AND e.state IN ('ENROLLED','COMPLETED') AND NOT e.is_exempt
  AND sl.term_code = @term AND sl.week_no = @week
ORDER BY sl.day_of_week, sl.starts_at, sl.schedule_id;

-- K-03 教师课表，按有效安排的实际任课教师查询
SELECT sl.schedule_id, sl.section_id, sec.course_code, sl.week_no, sl.day_of_week,
       sl.starts_at, sl.ends_at, sl.room_code
FROM schedule_teacher st
JOIN v_schedule_slot sl USING (schedule_id)
JOIN section sec USING (section_id)
WHERE st.teacher_no = @teacher AND sl.term_code = @term AND sl.week_no = @week
ORDER BY sl.day_of_week, sl.starts_at, sl.schedule_id;

-- K-04 行政班课表，按排课的适用班级查询
SELECT sl.schedule_id, sl.section_id, sec.course_code, sl.week_no, sl.day_of_week,
       sl.starts_at, sl.ends_at, sl.room_code
FROM section_class sc
JOIN v_schedule_slot sl USING (section_id)
JOIN section sec USING (section_id)
WHERE sc.class_no = @class_no AND sl.term_code = @term AND sl.week_no = @week
ORDER BY sl.day_of_week, sl.starts_at, sl.schedule_id;

-- K-05 教室课表，按教室实际校区时刻展示
SELECT sl.schedule_id, sl.section_id, sec.course_code, sl.week_no, sl.day_of_week,
       sl.starts_at, sl.ends_at, sl.room_code
FROM v_schedule_slot sl
JOIN section sec USING (section_id)
WHERE sl.room_code = @room AND sl.term_code = @term AND sl.week_no = @week
ORDER BY sl.day_of_week, sl.starts_at, sl.schedule_id;

-- K-06 教师查询本人专业选修或公共选修课的选课名单
SELECT r.student_no, r.student_name, r.class_no, r.study_type
FROM v_teacher_roster r
JOIN section sec USING (section_id)
WHERE r.teacher_no = @elective_teacher AND sec.term_code = @term AND sec.course_code = @elective_course
  AND (sec.offering_kind = 'PUBLIC_ELECTIVE' OR sec.offered_nature = '专业选修')
ORDER BY r.student_no;

-- K-07 按启用状态、多媒体设备、容量及完整节次筛选候选教室
-- 排课保存事务还校验实际教师、学生与行政班冲突及午休互斥
SELECT c.room_code, c.room_type, c.has_multimedia, c.seat_count
FROM classroom c
JOIN section sec ON sec.section_id = @section
JOIN period_time p ON p.campus_code = c.campus_code AND p.period_no BETWEEN 1 AND 2
WHERE c.is_active AND c.seat_count >= sec.capacity
  AND (NOT sec.requires_multimedia OR c.has_multimedia)
GROUP BY c.room_code, c.room_type, c.has_multimedia, c.seat_count
HAVING COUNT(*) = 2
ORDER BY c.room_code;

-- K-08 学期开课情况，含未开设课程和停开数
SELECT c.course_code, c.course_name, COUNT(s.section_id) AS section_count,
       COUNT(CASE WHEN s.state = 'CANCELLED' THEN 1 END) AS cancelled_count,
       COALESCE(SUM(s.enrolled_count), 0) AS enrolled_count
FROM course c LEFT JOIN section s ON s.course_code = c.course_code AND s.term_code = @term
GROUP BY c.course_code, c.course_name
ORDER BY c.course_code;

-- K-09 选课容量与选退课日志，条件更新和最后一个名额由事务用例验证
SELECT sec.section_id, sec.capacity, sec.enrolled_count,
       sec.capacity - sec.enrolled_count AS seats_left, COUNT(el.log_id) AS logged_changes
FROM round_section rs
JOIN section sec USING (section_id)
LEFT JOIN enrollment e ON e.section_id = sec.section_id
LEFT JOIN enroll_log el ON el.enrollment_id = e.enrollment_id AND el.round_id = rs.round_id
WHERE rs.round_id = @round AND sec.section_id = @section
GROUP BY sec.section_id, sec.capacity, sec.enrolled_count;

-- K-10 按学院统计所有教师本学期调课，保留零次教师
WITH changes AS (
    SELECT ua.teacher_no, r.state
    FROM request r
    JOIN user_account ua ON ua.account_id = r.applicant_id
    JOIN reschedule_req rs USING (request_id)
    JOIN schedule sch USING (schedule_id)
    JOIN section sec USING (section_id)
    WHERE sec.term_code = @term
)
SELECT t.teacher_no, t.teacher_name, COUNT(changes.state) AS request_count,
       COUNT(CASE WHEN changes.state = 'APPROVED' THEN 1 END) AS approved_count,
       COUNT(CASE WHEN changes.state = 'PENDING' THEN 1 END) AS pending_count
FROM teacher t LEFT JOIN changes USING (teacher_no)
WHERE t.department_code = @department
GROUP BY t.teacher_no, t.teacher_name ORDER BY t.teacher_no;

-- K-11 检查候选上课时段是否与已有教室使用记录重叠
SELECT schedule_id, section_id, starts_at, ends_at
FROM v_schedule_slot
WHERE term_code = @term AND week_no = @week AND day_of_week = 1 AND room_code = @room
  AND starts_at < '09:35' AND ends_at > '08:00'
ORDER BY schedule_id;

-- K-12 写入上课安排、周次、教师后回滚，查询三张表的残留
START TRANSACTION;
INSERT INTO schedule (section_id, room_code, day_of_week, first_period, last_period)
VALUES (@section, @room, 7, 1, 2);
SET @meeting = LAST_INSERT_ID();
INSERT INTO schedule_week (schedule_id, week_no) VALUES (@meeting, 18);
INSERT INTO schedule_teacher (schedule_id, teacher_no) VALUES (@meeting, @teacher);
ROLLBACK;
SELECT (SELECT COUNT(*) FROM schedule WHERE schedule_id = @meeting) AS schedule_left,
       (SELECT COUNT(*) FROM schedule_week WHERE schedule_id = @meeting) AS weeks_left,
       (SELECT COUNT(*) FROM schedule_teacher WHERE schedule_id = @meeting) AS teachers_left;

-- E-01 排考参照数据，选课人数、分配结果与考场容量快照
SELECT er.exam_id, er.room_code, er.capacity_snapshot, c.exam_capacity,
       COUNT(es.exam_seat_id) AS seats_assigned, MAX(es.seat_no) AS last_seat
FROM exam_room er
JOIN classroom c USING (room_code)
LEFT JOIN exam_seat es ON es.exam_id = er.exam_id AND es.room_code = er.room_code
WHERE er.exam_id = @exam
GROUP BY er.exam_id, er.room_code, er.capacity_snapshot, c.exam_capacity;

-- E-02 从选课和考生座位查询学生个人考表
SELECT x.exam_id, sec.course_code, x.attempt_kind, x.starts_at, x.ends_at,
       es.room_code, es.seat_no, es.ticket_no
FROM enrollment e
JOIN exam_seat es USING (enrollment_id)
JOIN exam x USING (exam_id)
JOIN section sec ON sec.section_id = x.section_id AND sec.section_id = e.section_id
WHERE e.student_no = @student AND x.scheduled_term_code = @term
  AND x.state = 'PUBLISHED' AND es.candidate_state = 'SCHEDULED'
ORDER BY x.starts_at, x.exam_id;

-- E-03 教师考表，授课考试与本人监考合并显示
SELECT x.exam_id, sec.course_code, x.starts_at, x.ends_at,
       st.teacher_no IS NOT NULL AS teaches, i.room_code AS invigilation_room, i.duty
FROM exam x
JOIN section sec USING (section_id)
LEFT JOIN section_teacher st ON st.section_id = x.section_id AND st.teacher_no = @teacher
LEFT JOIN invigilation i ON i.exam_id = x.exam_id AND i.teacher_no = @teacher
WHERE x.scheduled_term_code = @term AND x.state = 'PUBLISHED'
  AND (st.teacher_no IS NOT NULL OR i.teacher_no IS NOT NULL)
ORDER BY x.starts_at, x.exam_id;

-- E-04 教师查询本人课程考试名单
SELECT x.exam_id, s.student_no, s.student_name, es.room_code, es.seat_no, es.ticket_no, es.candidate_state
FROM exam x
JOIN section sec USING (section_id)
JOIN section_teacher st ON st.section_id = sec.section_id AND st.teacher_no = @teacher
JOIN exam_seat es USING (exam_id)
JOIN enrollment e ON e.enrollment_id = es.enrollment_id AND e.section_id = sec.section_id
JOIN student s USING (student_no)
WHERE x.scheduled_term_code = @term AND x.state = 'PUBLISHED' AND sec.course_code = @course
ORDER BY x.exam_id, es.room_code, es.seat_no;

-- E-05 教务员查询已批准的缓考学生与原考试
SELECT x.exam_id, e.student_no, sec.course_code, es.room_code, es.seat_no, r.request_id
FROM exam x
JOIN section sec USING (section_id)
JOIN exam_seat es USING (exam_id)
JOIN enrollment e ON e.enrollment_id = es.enrollment_id AND e.section_id = sec.section_id
JOIN deferral_req dr USING (exam_seat_id)
JOIN request r USING (request_id)
WHERE x.scheduled_term_code = @term AND es.candidate_state = 'DEFERRED' AND r.state = 'APPROVED'
ORDER BY x.exam_id, e.student_no;

-- E-06 写入考试、考场、座位和监考后回滚
START TRANSACTION;
INSERT INTO exam (section_id, scheduled_term_code, exam_period, attempt_kind, attempt_no,
                  starts_at, ends_at, exam_method)
VALUES (@section, @term, 'FINAL', 'REGULAR', 99, '2026-01-30 01:00:00', '2026-01-30 03:00:00', '闭卷');
SET @probe_exam = LAST_INSERT_ID();
INSERT INTO exam_room (exam_id, room_code, capacity_snapshot) VALUES (@probe_exam, @room, 1);
INSERT INTO exam_seat (exam_id, enrollment_id, room_code, seat_no, ticket_no)
SELECT @probe_exam, enrollment_id, @room, 1, CONCAT('ROLLBACK-', @probe_exam)
FROM enrollment WHERE section_id = @section AND student_no = @student;
INSERT INTO invigilation (exam_id, room_code, teacher_no, duty) VALUES (@probe_exam, @room, @teacher, 'LEAD');
ROLLBACK;
SELECT (SELECT COUNT(*) FROM exam WHERE exam_id = @probe_exam) AS exams_left,
       (SELECT COUNT(*) FROM exam_room WHERE exam_id = @probe_exam) AS rooms_left,
       (SELECT COUNT(*) FROM exam_seat WHERE exam_id = @probe_exam) AS seats_left,
       (SELECT COUNT(*) FROM invigilation WHERE exam_id = @probe_exam) AS invigilation_left;

-- P-01 核对指标权重、评教对象数和待评任务数
SELECT b.batch_id, b.state,
       (SELECT SUM(weight_percent) FROM eval_indicator WHERE scheme_id = b.scheme_id) AS weight_sum,
       COUNT(DISTINCT t.target_id) AS target_count, COUNT(a.assignment_id) AS assignment_count
FROM eval_batch b
LEFT JOIN eval_target t USING (batch_id)
LEFT JOIN eval_assignment a USING (target_id)
WHERE b.term_code = @term AND b.scheme_id = @scheme
GROUP BY b.batch_id, b.state, b.scheme_id
ORDER BY b.batch_id;

-- P-02 教师查看指定课程的指标均分，结果仅包含汇总数据
SELECT sec.course_code, i.indicator_text, r.indicator_average, r.response_count
FROM v_teacher_eval_result r
JOIN section sec USING (section_id)
JOIN eval_indicator i USING (indicator_id)
WHERE r.teacher_no = @teacher AND sec.term_code = @term AND sec.course_code = @course
ORDER BY r.batch_id, i.order_no;

-- P-03 教师当学期各班评教汇总，学期均分按实际参评人数加权
WITH section_scores AS (
    SELECT t.section_id, s.course_code, SUM(r.average_score * r.response_count) AS score_sum,
           SUM(r.response_count) AS response_count, SUM(r.eligible_count) AS eligible_count
    FROM eval_target t
    JOIN eval_result r USING (target_id)
    JOIN eval_batch b USING (batch_id)
    JOIN section s ON s.section_id = t.section_id
    WHERE t.teacher_no = @teacher AND b.term_code = @term AND b.state = 'AGGREGATED'
    GROUP BY t.section_id, s.course_code
)
SELECT section_id, course_code, ROUND(score_sum / NULLIF(response_count, 0), 2) AS average_score,
       response_count, eligible_count,
       ROUND(SUM(score_sum) OVER () / NULLIF(SUM(response_count) OVER (), 0), 2) AS term_average
FROM section_scores ORDER BY section_id;

-- P-04 核对本人合讲课程逐教师待评状态
SELECT a.assignment_id, t.teacher_no, v.assignment_id IS NOT NULL AS submitted
FROM enrollment e
JOIN section s USING (section_id)
JOIN eval_assignment a USING (enrollment_id)
JOIN eval_target t ON t.target_id = a.target_id AND t.section_id = e.section_id
JOIN eval_batch b USING (batch_id)
LEFT JOIN evaluation v USING (assignment_id)
WHERE e.student_no = @student AND b.term_code = @evaluation_term AND s.course_code = @course AND b.state = 'OPEN'
ORDER BY t.teacher_no;

-- P-05 后 10% 名额向上取整，最低分排第 1，边界同分教师一并列出
WITH teacher_scores AS (
    SELECT t.teacher_no,
           CAST(SUM(r.average_score * r.response_count) AS DECIMAL(30, 12)) / SUM(r.response_count) AS weighted_score
    FROM eval_batch b
    JOIN eval_target t USING (batch_id)
    JOIN eval_result r USING (target_id)
    WHERE b.term_code = @term AND b.state = 'AGGREGATED' AND r.response_count > 0
    GROUP BY t.teacher_no
), ranks AS (
    SELECT teacher_no, weighted_score, RANK() OVER (ORDER BY weighted_score) AS teacher_rank,
           COUNT(*) OVER () AS teacher_count
    FROM teacher_scores
)
SELECT ranks.teacher_no, t.teacher_name, ROUND(weighted_score, 2) AS weighted_score, teacher_rank, teacher_count,
       CEIL(teacher_count * 0.10) AS cutoff_rank
FROM ranks JOIN teacher t USING (teacher_no)
WHERE teacher_rank <= CEIL(teacher_count * 0.10)
ORDER BY teacher_rank, ranks.teacher_no;
