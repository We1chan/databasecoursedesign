-- ============================================================================
-- 课程管理模块（除选课外）｜角色专属视图与学时对账视图（4 张视图）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 视图清单：
--   1. v_admin_schedule_overview ：教务排课总览（含计划/生效容量、余量、行政班汇总）
--   2. v_teacher_timetable       ：教师个人授课课表（覆盖主讲/合讲/实验/代课角色）
--   3. v_student_timetable       ：学生个人周课表（联合选课记录，自动剔除免听与已退选）
--   4. v_section_hours_audit     ：BIT_COUNT(week_mask) 理论/实验学时自动对账视图
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 教务排课总览视图
CREATE OR REPLACE VIEW v_admin_schedule_overview AS
SELECT ts.term_code,
       ts.section_id,
       ts.course_code,
       c.course_name,
       c.credits,
       ts.section_no,
       ts.offering_kind,
       ts.status                                       AS section_status,
       ts.planned_capacity,
       ts.effective_capacity,
       ts.enrolled_count,
       GREATEST(CAST(ts.effective_capacity AS SIGNED) - CAST(ts.enrolled_count AS SIGNED), 0)
                                                       AS remaining_seats,
       cs.schedule_id,
       cs.segment_type,
       cs.required_room_type,
       cs.teacher_no,
       t.teacher_name,
       st.role                                         AS teacher_role,
       st.can_enter_score,
       cs.room_code,
       r.building,
       r.room_name,
       r.room_type,
       r.seat_count,
       cs.day_of_week,
       cs.start_period,
       cs.end_period,
       p1.start_time,
       p2.end_time,
       cs.week_mask,
       cs.week_desc,
       (SELECT GROUP_CONCAT(CONCAT(ac.class_name, '(', sc.bind_type, ')')
                            ORDER BY sc.class_no SEPARATOR '、')
          FROM section_class sc
          JOIN admin_class ac ON ac.class_no = sc.class_no
         WHERE sc.section_id = ts.section_id)          AS bound_classes
  FROM teaching_section ts
  JOIN course c             ON c.course_code = ts.course_code
  LEFT JOIN course_schedule cs
                            ON cs.section_id = ts.section_id AND cs.status = 'ACTIVE'
  LEFT JOIN section_teacher st
                            ON st.section_id = cs.section_id AND st.teacher_no = cs.teacher_no
  LEFT JOIN teacher t       ON t.teacher_no = cs.teacher_no
  LEFT JOIN classroom r     ON r.room_code = cs.room_code
  LEFT JOIN period_time p1  ON p1.period_no = cs.start_period
  LEFT JOIN period_time p2  ON p2.period_no = cs.end_period;

-- 2. 教师个人授课课表视图（支持按 teacher_no, term_code 及 (week_mask & (1 << (w-1))) <> 0 查指定周）
CREATE OR REPLACE VIEW v_teacher_timetable AS
SELECT cs.teacher_no,
       t.teacher_name,
       st.role                                         AS teacher_role,
       st.can_enter_score,
       cs.term_code,
       ts.section_id,
       ts.course_code,
       c.course_name,
       ts.section_no,
       cs.schedule_id,
       cs.segment_type,
       cs.day_of_week,
       cs.start_period,
       cs.end_period,
       p1.start_time,
       p2.end_time,
       cs.room_code,
       r.building,
       r.room_name,
       cs.week_mask,
       cs.week_desc,
       ts.effective_capacity,
       ts.enrolled_count,
       (SELECT GROUP_CONCAT(ac.class_name ORDER BY sc.class_no SEPARATOR '、')
          FROM section_class sc
          JOIN admin_class ac ON ac.class_no = sc.class_no
         WHERE sc.section_id = ts.section_id)          AS target_classes
  FROM course_schedule cs
  JOIN teaching_section ts  ON ts.section_id = cs.section_id
  JOIN course c             ON c.course_code = ts.course_code
  JOIN section_teacher st   ON st.section_id = cs.section_id AND st.teacher_no = cs.teacher_no
  JOIN teacher t            ON t.teacher_no = cs.teacher_no
  JOIN classroom r          ON r.room_code = cs.room_code
  JOIN period_time p1       ON p1.period_no = cs.start_period
  JOIN period_time p2       ON p2.period_no = cs.end_period
 WHERE cs.status = 'ACTIVE'
   AND ts.status <> 'CANCELLED';

-- 3. 学生个人周课表视图（查询第 w 周：WHERE student_no=? AND term_code=? AND (week_mask & (1<<(w-1))) <> 0）
CREATE OR REPLACE VIEW v_student_timetable AS
SELECT e.student_no,
       cs.term_code,
       ts.section_id,
       ts.course_code,
       c.course_name,
       c.credits,
       ts.section_no,
       cs.schedule_id,
       cs.segment_type,
       t.teacher_name,
       cs.day_of_week,
       cs.start_period,
       cs.end_period,
       p1.start_time,
       p2.end_time,
       cs.room_code,
       r.building,
       r.room_name,
       cs.week_mask,
       cs.week_desc
  FROM enrollment e
  JOIN teaching_section ts  ON ts.section_id = e.section_id
  JOIN course c             ON c.course_code = ts.course_code
  JOIN course_schedule cs   ON cs.section_id = ts.section_id AND cs.status = 'ACTIVE'
  JOIN teacher t            ON t.teacher_no = cs.teacher_no
  JOIN classroom r          ON r.room_code = cs.room_code
  JOIN period_time p1       ON p1.period_no = cs.start_period
  JOIN period_time p2       ON p2.period_no = cs.end_period
 WHERE e.state IN ('ENROLLED', 'COMPLETED')
   AND e.is_exempt = 0
   AND ts.status <> 'CANCELLED';

-- 4. BIT_COUNT(week_mask) 理论/实验学时自动对账视图
CREATE OR REPLACE VIEW v_section_hours_audit AS
SELECT ts.term_code,
       ts.section_id,
       ts.course_code,
       c.course_name,
       ts.section_no,
       ts.status                                       AS section_status,
       c.lecture_hours                                 AS required_lecture_hours,
       COALESCE(SUM(CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'THEORY'
                         THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                         ELSE 0 END), 0)               AS scheduled_lecture_hours,
       CAST(c.lecture_hours AS SIGNED) - COALESCE(SUM(
                         CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'THEORY'
                              THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                              ELSE 0 END), 0)          AS lecture_hours_gap,
       c.lab_hours                                     AS required_lab_hours,
       COALESCE(SUM(CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'LAB'
                         THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                         ELSE 0 END), 0)               AS scheduled_lab_hours,
       CAST(c.lab_hours AS SIGNED) - COALESCE(SUM(
                         CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'LAB'
                              THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                              ELSE 0 END), 0)          AS lab_hours_gap,
       IF(
           COALESCE(SUM(CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'THEORY'
                             THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                             ELSE 0 END), 0) = c.lecture_hours
           AND
           COALESCE(SUM(CASE WHEN cs.status = 'ACTIVE' AND cs.segment_type = 'LAB'
                             THEN BIT_COUNT(cs.week_mask) * (cs.end_period - cs.start_period + 1)
                             ELSE 0 END), 0) = c.lab_hours,
           1, 0
       )                                               AS is_hours_matched
  FROM teaching_section ts
  JOIN course c             ON c.course_code = ts.course_code
  LEFT JOIN course_schedule cs
                            ON cs.section_id = ts.section_id
 GROUP BY ts.term_code, ts.section_id, ts.course_code, c.course_name,
          ts.section_no, ts.status, c.lecture_hours, c.lab_hours;
