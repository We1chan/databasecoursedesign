-- 虚构数据，仅用于 v2 考试模块的隔离回归库。
START TRANSACTION;
INSERT INTO department (department_code,department_name) VALUES ('CS','计算机学院');
INSERT INTO major (major_code,department_code,major_name,study_years)
VALUES ('SE','CS','软件工程',4);
INSERT INTO admin_class (class_no,major_code,entry_year,class_name)
VALUES ('CLS','SE',2025,'软件一班');
INSERT INTO student (student_no,class_no,student_name,academic_state) VALUES
('S1','CLS','学生甲','ACTIVE'),('S2','CLS','学生乙','ACTIVE'),
('S3','CLS','学生丙','ACTIVE'),('S4','CLS','学生丁','ACTIVE'),
('S5','CLS','学生戊','ACTIVE'),('S6','CLS','学生己','ACTIVE');

INSERT INTO user_account (account_id,login_name,role_code) VALUES (1,'fixture-reviewer','ADMIN');
INSERT INTO term (term_code,term_name,start_date,week_count,is_current) VALUES
('2025-2026-1','2025 秋季学期','2025-09-01',18,0),
('2026-2027-1','2026 秋季学期','2026-08-31',18,1),
('2026-2027-2','2027 春季学期','2027-02-22',18,0);
INSERT INTO period_time (period_no,start_time,end_time,day_part) VALUES
(1,'09:00','09:45','MORNING'),(2,'09:50','10:35','MORNING'),
(3,'11:00','11:45','MORNING'),(4,'11:50','12:35','MORNING');
INSERT INTO campus (campus_code,campus_name) VALUES
('MAIN','海淀校本部'),('SHAHE','沙河校区');
INSERT INTO timetable_break (campus_code,morning_end,afternoon_start) VALUES
('MAIN','12:35','13:00'),('SHAHE','12:35','13:00');
INSERT INTO classroom (room_code,campus_code,building,room_name,seat_count,exam_capacity) VALUES
('A101','MAIN','教学楼','A101',4,2),('A102','SHAHE','教学楼','A102',4,2),('A103','MAIN','教学楼','A103',4,2);
INSERT INTO teacher (teacher_no,teacher_name,department_code) VALUES
('T-A','A老师','CS'),('T-B','B老师','CS'),('T-C','C老师','CS'),('T-D','合讲教师','CS'),
('T-N','未授权录分教师','CS'),('T-S','代课教师','CS');

INSERT INTO course
    (course_code,course_name,department_code,credits,lecture_hours,lab_hours,assessment_type,course_category)
VALUES
('DB26','数据库原理','CS',3,2,0,'EXAM','专业课'),
('DB25','数据库原理','CS',3,2,0,'EXAM','专业课'),
('LAB26','数据库实践','CS',1,0,2,'ASSESSMENT','专业课');
INSERT INTO teaching_section (section_id,term_code,course_code,section_no,planned_capacity) VALUES
(1,'2026-2027-1','DB26','01',30),
(2,'2026-2027-1','DB26','02',30),
(3,'2026-2027-1','LAB26','01',30),
(4,'2025-2026-1','DB25','01',30);
INSERT INTO section_teacher (section_id,teacher_no,role,can_enter_score) VALUES
(1,'T-A','LEAD',1),(1,'T-D','CO_LEAD',1),(1,'T-N','CO_LEAD',0),(1,'T-S','SUBSTITUTE',1),
(2,'T-B','LEAD',1),(3,'T-A','LEAD',1),(4,'T-A','LEAD',1);
INSERT INTO course_schedule
    (schedule_id,section_id,term_code,teacher_no,room_code,segment_type,day_of_week,start_period,end_period,week_mask,week_desc)
VALUES
(1,1,'2026-2027-1','T-A','A103','THEORY',1,1,2,512,'第10周'),
(2,2,'2026-2027-1','T-B','A103','THEORY',2,3,4,1,'第1周'),
(3,3,'2026-2027-1','T-A','A103','LAB',6,1,2,1,'第1周'),
(4,4,'2025-2026-1','T-A','A103','THEORY',6,1,2,1,'第1周');
CALL sp_publish_section(1);
CALL sp_publish_section(2);
CALL sp_publish_section(3);
CALL sp_publish_section(4);

-- 正式选课触发器负责状态校验、人数和日志。
INSERT INTO enrollment (enrollment_id,section_id,student_no) VALUES
(1,1,'S1'),(2,1,'S2'),(3,2,'S3'),(4,2,'S4'),(5,3,'S5'),(6,4,'S6');
UPDATE enrollment SET state='DROPPED' WHERE enrollment_id=4;
UPDATE enrollment SET state='COMPLETED' WHERE enrollment_id IN (3,6);
UPDATE teaching_section SET status='COMPLETED' WHERE section_id=4;
COMMIT;
