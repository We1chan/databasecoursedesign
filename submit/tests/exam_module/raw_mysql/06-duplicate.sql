INSERT INTO exam_candidate (exam_id,enrollment_id,room_code) VALUES (101,1,'A102');
SELECT exam_id,enrollment_id,room_code FROM exam_candidate WHERE exam_id=101 AND enrollment_id=1;
