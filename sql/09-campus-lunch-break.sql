-- Run once after 05-campus-periods.sql, before starting the updated backend.
CREATE TABLE campus_lunch_break (
    campus_code VARCHAR(10) PRIMARY KEY,
    morning_end TIME NOT NULL DEFAULT '12:15',
    afternoon_start TIME NOT NULL DEFAULT '13:00',
    FOREIGN KEY (campus_code) REFERENCES campus(campus_code) ON UPDATE CASCADE ON DELETE CASCADE,
    CHECK (morning_end < afternoon_start)
) ENGINE=InnoDB;

-- Existing campuses inherit the previous rule. Hainan uses its own period times.
INSERT INTO campus_lunch_break (campus_code, morning_end, afternoon_start)
SELECT c.campus_code, IF(c.campus_code='HAINAN','11:25',b.morning_end),
       IF(c.campus_code='HAINAN','14:00',b.afternoon_start)
FROM campus c CROSS JOIN timetable_break b;

RENAME TABLE timetable_break TO timetable_break_global, campus_lunch_break TO timetable_break;
DROP TABLE timetable_break_global;

-- A newly added campus starts with the original default until its times are configured.
CREATE TRIGGER campus_default_lunch AFTER INSERT ON campus FOR EACH ROW
    INSERT INTO timetable_break (campus_code) VALUES (NEW.campus_code);
