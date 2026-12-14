SELECT sh.exam_id, sh.sheet_id, n.student_no, n.teaching_teacher,
       d.state AS deferral_state, g.total_score,
       CASE WHEN d.enrollment_id IS NULL THEN 'MAKEUP' ELSE g.grade_flag END AS score_mark
FROM grade_sheet sh JOIN exam x USING (exam_id) JOIN exam_candidate k USING (exam_id)
JOIN preflight_enrollment_result n USING (enrollment_id)
JOIN grade g ON g.sheet_id=sh.sheet_id AND g.enrollment_id=k.enrollment_id
LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period=x.exam_period
 AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
WHERE sh.exam_id=102 ORDER BY n.student_no;
