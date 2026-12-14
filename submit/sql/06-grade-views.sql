-- ============================================================================
-- 教务系统 v2 正式主干｜06 成绩管理模块角色与统计视图（不依赖评教模块）
-- 适用版本：MySQL 8.0.16+ / InnoDB / utf8mb4
--
-- 说明：
--   带“先评教后查成绩”闸门的学生成绩视图 v_student_grade 定义在 07-eval-views.sql，
--   确保 06-grade-* 系列脚本可以独立于评教模块按编号顺序零报错部署。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 教师成绩单视图（按授课关系查看所教教学班全部学生成绩）
CREATE OR REPLACE VIEW v_teacher_grade_roster AS
SELECT st.teacher_no,
       st.role            AS teacher_role,
       st.can_enter_score,
       ts.term_code,
       ts.section_id,
       c.course_code,
       c.course_name,
       ts.section_no,
       e.enrollment_id,
       e.student_no,
       s.student_name,
       s.class_no,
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
       g.status,
       g.version_no,
       g.submitted_at
  FROM section_teacher st
  JOIN teaching_section ts ON ts.section_id = st.section_id
  JOIN course c            ON c.course_code = ts.course_code
  JOIN enrollment e        ON e.section_id  = ts.section_id AND e.state IN ('ENROLLED', 'COMPLETED')
  JOIN student s           ON s.student_no  = e.student_no
  LEFT JOIN grade g        ON g.enrollment_id = e.enrollment_id;

-- 2. 教学班正考成绩分段分布视图（教师与教务统计分析）
CREATE OR REPLACE VIEW v_course_grade_distribution AS
SELECT ts.term_code,
       ts.section_id,
       c.course_code,
       c.course_name,
       ts.section_no,
       COUNT(g.grade_id) AS graded_count,
       SUM(CASE WHEN g.total_score < 60 THEN 1 ELSE 0 END)                         AS cnt_fail,
       SUM(CASE WHEN g.total_score >= 60 AND g.total_score < 70 THEN 1 ELSE 0 END) AS cnt_60_69,
       SUM(CASE WHEN g.total_score >= 70 AND g.total_score < 80 THEN 1 ELSE 0 END) AS cnt_70_79,
       SUM(CASE WHEN g.total_score >= 80 AND g.total_score < 90 THEN 1 ELSE 0 END) AS cnt_80_89,
       SUM(CASE WHEN g.total_score >= 90 THEN 1 ELSE 0 END)                        AS cnt_90_100,
       ROUND(AVG(g.total_score), 2)          AS avg_score,
       MAX(g.total_score)                    AS max_score,
       MIN(g.total_score)                    AS min_score,
       ROUND(100.0 * AVG(g.is_passed), 2)    AS pass_rate_percent
  FROM teaching_section ts
  JOIN course c     ON c.course_code = ts.course_code
  JOIN enrollment e ON e.section_id  = ts.section_id
  JOIN grade g      ON g.enrollment_id = e.enrollment_id
                   AND g.status = 'SUBMITTED'
                   AND g.exam_type = 'REGULAR'
                   AND g.total_score IS NOT NULL
 GROUP BY ts.term_code, ts.section_id, c.course_code, c.course_name, ts.section_no;

-- 3. 学生课程最佳已提交成绩视图（补考/重修多条成绩时优先取已通过且最高分记录）
CREATE OR REPLACE VIEW v_student_best_grade AS
WITH ranked AS (
    SELECT e.student_no,
           s.student_name,
           s.class_no,
           ac.major_code,
           ac.entry_year,
           ts.term_code,
           ts.section_id,
           c.course_code,
           c.course_name,
           g.grade_id,
           g.exam_type,
           g.attempt_no,
           g.total_score,
           g.level_code,
           g.gpa,
           g.is_passed,
           g.credits_snapshot,
           g.submitted_at,
           ROW_NUMBER() OVER (
               PARTITION BY e.student_no, c.course_code
               ORDER BY g.is_passed DESC,
                        COALESCE(g.total_score, -1) DESC,
                        g.gpa DESC,
                        g.submitted_at DESC,
                        g.grade_id DESC
           ) AS rn
      FROM enrollment e
      JOIN student s           ON s.student_no  = e.student_no
      JOIN admin_class ac      ON ac.class_no   = s.class_no
      JOIN teaching_section ts ON ts.section_id = e.section_id
      JOIN course c            ON c.course_code = ts.course_code
      JOIN grade g             ON g.enrollment_id = e.enrollment_id
                              AND g.status = 'SUBMITTED'
)
SELECT student_no, student_name, class_no, major_code, entry_year,
       term_code, section_id, course_code, course_name,
       grade_id, exam_type, attempt_no, total_score, level_code,
       gpa, is_passed, credits_snapshot, submitted_at
  FROM ranked
 WHERE rn = 1;

-- 4. 教务不及格课程视图（补考/重修已通过的课程自动剔除）
CREATE OR REPLACE VIEW v_student_failed_courses AS
SELECT student_no,
       student_name,
       class_no,
       major_code,
       entry_year,
       course_code,
       course_name,
       total_score      AS best_failed_score,
       credits_snapshot AS failed_credits,
       term_code        AS latest_term_code
  FROM v_student_best_grade
 WHERE is_passed = 0;
