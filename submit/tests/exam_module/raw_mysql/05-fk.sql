START TRANSACTION;
INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at)
 VALUES (8999,'MIDTERM','REGULAR','2026-11-12 09:00','2026-11-12 11:00');
INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES (8999,1,'A-404');
ROLLBACK;
SELECT (SELECT COUNT(*) FROM exam WHERE exam_id=8999) AS exams_after_rollback,
       (SELECT COUNT(*) FROM exam_candidate WHERE exam_id=8999) AS candidates_after_rollback;
