START TRANSACTION;
INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at)
 VALUES (8901,'FINAL','REGULAR','2027-03-09 09:00:00.000','2027-03-09 09:00:00.000');
INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at)
 VALUES (8902,'FINAL','REGULAR','2027-03-09 09:00:00.000','2027-03-09 09:00:00.001');
SELECT exam_id,starts_at,ends_at FROM exam WHERE exam_id IN (8901,8902);
ROLLBACK;
