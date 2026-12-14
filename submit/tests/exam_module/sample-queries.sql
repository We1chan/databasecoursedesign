-- Connect to the dedicated sample database before running these read-only queries.

-- E03。学生 S1 的已发布考试。秋季课程的期末补缓考在次年春季举行。
SELECT x.exam_id,n.origin_term,n.course_code,x.exam_period,x.attempt_kind,x.starts_at,x.ends_at,
       c.campus_code,k.room_code
FROM exam x
JOIN exam_candidate k USING (exam_id)
JOIN preflight_enrollment_result n USING (enrollment_id)
JOIN classroom c USING (room_code)
WHERE x.state='PUBLISHED' AND n.student_no='S1'
ORDER BY x.starts_at;

-- E04。教师 T-C 本人的监考安排。
SELECT x.exam_id,x.starts_at,x.ends_at,i.room_code
FROM invigilation i
JOIN exam x USING (exam_id)
WHERE i.teacher_no='T-C' AND x.state='PUBLISHED'
ORDER BY x.starts_at;

-- G03。期末补考、缓考用同一张成绩单。最后一列是按人区分的成绩标记。
SELECT x.exam_id,sh.sheet_id,n.student_no,n.teaching_teacher,k.room_code,g.total_score,
       CASE WHEN d.enrollment_id IS NOT NULL THEN 'NORMAL' ELSE 'MAKEUP' END AS score_mark
FROM exam x
JOIN grade_sheet sh USING (exam_id)
JOIN exam_candidate k USING (exam_id)
JOIN preflight_enrollment_result n USING (enrollment_id)
JOIN grade g ON g.sheet_id=sh.sheet_id AND g.enrollment_id=k.enrollment_id
LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=x.exam_period
    AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
WHERE x.exam_period='FINAL' AND x.attempt_kind='FOLLOW_UP'
ORDER BY sh.sheet_id,n.student_no;

-- 数据对账。前四列为保留样例数量，最后两列预期为 0。
SELECT (SELECT COUNT(*) FROM exam) AS exams,
       (SELECT COUNT(*) FROM exam_candidate) AS candidates,
       (SELECT COUNT(*) FROM invigilation) AS invigilators,
       (SELECT COUNT(*) FROM grade_sheet) AS grade_sheets,
       (SELECT COUNT(*) FROM (
           SELECT k.exam_id,k.room_code FROM exam_candidate k JOIN classroom c USING (room_code)
           GROUP BY k.exam_id,k.room_code,c.exam_capacity HAVING COUNT(*)>c.exam_capacity
       ) AS overbooked) AS capacity_violations,
       (SELECT COUNT(DISTINCT k.exam_id,k.room_code) FROM exam_candidate k WHERE NOT EXISTS (
           SELECT 1 FROM invigilation i WHERE i.exam_id=k.exam_id AND i.room_code=k.room_code
       )) AS rooms_without_invigilators;
