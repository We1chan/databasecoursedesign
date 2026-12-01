CREATE TABLE timetable_break (
    morning_end TIME PRIMARY KEY,
    afternoon_start TIME NOT NULL,
    CHECK (morning_end < afternoon_start)
) ENGINE=InnoDB;
INSERT INTO timetable_break VALUES ('12:15','13:00');
INSERT INTO permission VALUES ('schedule.manage','排课与调课');
INSERT INTO role_permission VALUES ('ADMIN','schedule.manage');

CREATE VIEW v_schedule_slot AS
SELECT m.schedule_id,m.section_id,s.term_code,m.room_code,m.day_of_week,w.week_no,
       c.campus_code,m.first_period,m.last_period,p.starts_at,q.ends_at
FROM schedule m JOIN section s USING(section_id) JOIN schedule_week w USING(schedule_id)
JOIN classroom c USING(room_code)
JOIN period_time p ON p.campus_code=c.campus_code AND p.period_no=m.first_period
JOIN period_time q ON q.campus_code=c.campus_code AND q.period_no=m.last_period
WHERE m.active;
