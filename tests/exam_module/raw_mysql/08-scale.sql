SET @scale_case=COALESCE(@scale_case,4);

SELECT COUNT(*) AS candidates,COUNT(DISTINCT enrollment_id) AS unique_students,
       COUNT(DISTINCT room_code) AS rooms,
       (SELECT COUNT(*) FROM grade WHERE sheet_id=@scale_case) AS grades
FROM exam_candidate WHERE exam_id=@scale_case;

SELECT COUNT(*) AS rooms,MAX(people) AS peak_room_load,
       SUM(people>cap) AS over_capacity,SUM(NOT covered) AS without_invigilator
FROM (
    SELECT k.room_code,COUNT(*) AS people,c.exam_capacity AS cap,
           EXISTS (SELECT 1 FROM invigilation i WHERE i.exam_id=@scale_case AND i.room_code=k.room_code) AS covered
    FROM exam_candidate k JOIN classroom c USING (room_code)
    WHERE k.exam_id=@scale_case GROUP BY k.room_code,c.exam_capacity
) AS room_usage;
