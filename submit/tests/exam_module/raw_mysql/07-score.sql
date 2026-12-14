START TRANSACTION;
UPDATE grade SET total_score=-0.01 WHERE sheet_id=3 AND enrollment_id=1;
UPDATE grade SET total_score=100.01 WHERE sheet_id=3 AND enrollment_id=1;
SELECT sheet_id,enrollment_id,total_score FROM grade WHERE sheet_id=3 AND enrollment_id=1;
ROLLBACK;
