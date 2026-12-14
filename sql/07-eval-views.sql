-- ============================================================================
-- 教务系统 v2 正式主干｜07 评教与跨模块学生成绩视图
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   1. v_student_pending_eval：学生待评清单（实时查询 enrollment × section_teacher − evaluation），
--      彻底替代原 eval_target 与 eval_assignment 两张冗余表。
--   2. v_teacher_eval_summary：教师匿名评教汇总（替代原 eval_result / eval_indicator_result），
--      不暴露任何学号或选课 ID，保证评教匿名性。
--   3. v_eval_bottom_decile：教务查某学期评教成绩后 10% 教师名单（窗口函数处理并列）。
--   4. v_student_grade：学生可见成绩视图，内置“先评教后查成绩”实时闸门（同课程合讲多位教师
--      须全部评完后方可见该学期成绩）。评教每学期只有一次、过期不可补评：批次关闭后仍未评完的
--      学生在网上一直查不到该学期成绩，需要时打印纸质成绩单（本校实际做法）。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 学生待评清单视图（待评对象由选课记录实时查出，不建评教对象表）
CREATE OR REPLACE VIEW v_student_pending_eval AS
SELECT b.batch_id,
       b.term_code,
       b.batch_name,
       b.opens_at,
       b.closes_at,
       b.status          AS batch_status,
       e.student_no,
       e.enrollment_id,
       ts.section_id,
       c.course_code,
       c.course_name,
       ts.section_no,
       st.teacher_no,
       t.teacher_name,
       st.role           AS teacher_role
  FROM eval_batch b
  JOIN teaching_section ts ON ts.term_code  = b.term_code
  JOIN course c            ON c.course_code = ts.course_code
  JOIN enrollment e        ON e.section_id  = ts.section_id
                          AND e.state IN ('ENROLLED', 'COMPLETED')
  JOIN section_teacher st  ON st.section_id = ts.section_id
                          AND st.role <> 'SUBSTITUTE'
  JOIN teacher t           ON t.teacher_no  = st.teacher_no
 WHERE b.status = 'OPEN'
   AND NOT EXISTS (
       SELECT 1
         FROM evaluation ev
        WHERE ev.batch_id      = b.batch_id
          AND ev.enrollment_id = e.enrollment_id
          AND ev.teacher_no    = st.teacher_no
   );

-- 2. 教师匿名评教汇总视图（零学生身份信息，实时聚合总均分、分项均分与参评率）
CREATE OR REPLACE VIEW v_teacher_eval_summary AS
SELECT b.batch_id,
       b.term_code,
       b.batch_name,
       b.status                                 AS batch_status,
       ts.section_id,
       c.course_code,
       c.course_name,
       ts.section_no,
       st.teacher_no,
       t.teacher_name,
       COUNT(DISTINCT e.enrollment_id)          AS eligible_count,
       COUNT(ev.eval_id)                        AS response_count,
       ROUND(100.0 * COUNT(ev.eval_id) / NULLIF(COUNT(DISTINCT e.enrollment_id), 0), 2) AS response_rate_percent,
       ROUND(AVG(ev.total_score), 2)            AS avg_total_score,
       ROUND(AVG(ev.attitude_score), 2)         AS avg_attitude_score,
       ROUND(AVG(ev.content_score), 2)          AS avg_content_score,
       ROUND(AVG(ev.method_score), 2)           AS avg_method_score,
       ROUND(AVG(ev.effect_score), 2)           AS avg_effect_score
  FROM eval_batch b
  JOIN teaching_section ts ON ts.term_code  = b.term_code
  JOIN course c            ON c.course_code = ts.course_code
  JOIN section_teacher st  ON st.section_id = ts.section_id
                          AND st.role <> 'SUBSTITUTE'
  JOIN teacher t           ON t.teacher_no  = st.teacher_no
  JOIN enrollment e        ON e.section_id  = ts.section_id
                          AND e.state IN ('ENROLLED', 'COMPLETED')
  LEFT JOIN evaluation ev  ON ev.batch_id      = b.batch_id
                          AND ev.enrollment_id = e.enrollment_id
                          AND ev.teacher_no    = st.teacher_no
 WHERE b.status IN ('OPEN', 'CLOSED')
 GROUP BY b.batch_id, b.term_code, b.batch_name, b.status,
          ts.section_id, c.course_code, c.course_name, ts.section_no,
          st.teacher_no, t.teacher_name;

-- 3. 教务查询某学期评教成绩后 10% 教师名单视图（按有效样本加权均分，RANK 处理并列）
CREATE OR REPLACE VIEW v_eval_bottom_decile AS
WITH teacher_term_scores AS (
    SELECT b.term_code,
           ev.teacher_no,
           t.teacher_name,
           t.department_code,
           COUNT(ev.eval_id)             AS total_responses,
           ROUND(AVG(ev.total_score), 2) AS weighted_score
      FROM eval_batch b
      JOIN evaluation ev ON ev.batch_id  = b.batch_id
      JOIN teacher t     ON t.teacher_no = ev.teacher_no
     WHERE b.status IN ('OPEN', 'CLOSED')
     GROUP BY b.term_code, ev.teacher_no, t.teacher_name, t.department_code
),
ranked AS (
    SELECT term_code,
           teacher_no,
           teacher_name,
           department_code,
           total_responses,
           weighted_score,
           RANK()    OVER (PARTITION BY term_code ORDER BY weighted_score ASC) AS low_rank,
           COUNT(*)  OVER (PARTITION BY term_code)                             AS teacher_count
      FROM teacher_term_scores
)
SELECT term_code,
       teacher_no,
       teacher_name,
       department_code,
       total_responses,
       weighted_score,
       low_rank,
       teacher_count,
       CEIL(teacher_count * 0.10) AS cutoff_rank
  FROM ranked
 WHERE low_rank <= CEIL(teacher_count * 0.10);

-- 4. 学生查成绩视图（内置“先评教后查成绩”实时闸门，不依赖物化待评表）
--    批次开放（OPEN）和已关闭（CLOSED）都拦：关闭后没评完的学生不能补评，也一直看不到该学期成绩；
--    批次还是草稿（DRAFT）时不拦。
CREATE OR REPLACE VIEW v_student_grade AS
SELECT e.student_no,
       ts.term_code,
       ts.section_id,
       c.course_code,
       c.course_name,
       ts.section_no,
       g.grade_id,
       g.exam_type,
       g.attempt_no,
       g.grading_mode,
       g.regular_score,
       g.midterm_score,
       g.final_score,
       g.total_score,
       g.level_code,
       g.grade_flag,
       g.gpa,
       g.is_passed,
       g.credits_snapshot,
       g.version_no,
       g.submitted_at
  FROM grade g
  JOIN enrollment e        ON e.enrollment_id = g.enrollment_id
  JOIN teaching_section ts ON ts.section_id   = e.section_id
  JOIN course c            ON c.course_code   = ts.course_code
 WHERE g.status = 'SUBMITTED'
   AND NOT EXISTS (
       SELECT 1
         FROM eval_batch b
         JOIN teaching_section ts2 ON ts2.term_code = b.term_code
         JOIN enrollment e2        ON e2.section_id = ts2.section_id
                                  AND e2.student_no = e.student_no
                                  AND e2.state IN ('ENROLLED', 'COMPLETED')
         JOIN section_teacher st2  ON st2.section_id = ts2.section_id
                                  AND st2.role <> 'SUBSTITUTE'
        WHERE b.term_code = ts.term_code
          AND b.status IN ('OPEN', 'CLOSED')
          AND NOT EXISTS (
              SELECT 1
                FROM evaluation ev
               WHERE ev.batch_id      = b.batch_id
                 AND ev.enrollment_id = e2.enrollment_id
                 AND ev.teacher_no    = st2.teacher_no
          )
   );
