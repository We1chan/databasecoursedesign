-- 虚构数据。供 verify.py 生成的隔离数据库使用。
START TRANSACTION;
INSERT INTO department (department_code,department_name) VALUES ('CS','计算机学院');
INSERT INTO major (major_code,department_code,major_name,study_years) VALUES ('SE','CS','软件工程',4);
INSERT INTO admin_class (class_no,major_code,entry_year,class_name) VALUES ('CLS','SE',2025,'软件一班');
INSERT INTO import_batch (batch_id,source_system,source_batch_no,content_sha256)
VALUES (1,'fixture','EXAM1',UNHEX(SHA2('exam-preflight',256)));
INSERT INTO student (student_no,class_no,batch_id,student_name,admitted_on) VALUES
('S1','CLS',1,'学生甲','2025-09-01'),('S2','CLS',1,'学生乙','2025-09-01'),
('S3','CLS',1,'学生丙','2025-09-01'),('S4','CLS',1,'学生丁','2025-09-01'),
('S5','CLS',1,'学生戊','2025-09-01'),('S6','CLS',1,'学生己','2025-09-01');
INSERT INTO user_account (account_id,login_name,password_hash) VALUES (1,'fixture-reviewer','fixture-only');
INSERT INTO term (term_code,starts_on,week_count,is_current) VALUES
('2025-2026-1','2025-09-01',18,0),('2026-2027-1','2026-09-01',18,1),('2026-2027-2','2027-02-22',18,0);
INSERT INTO campus (campus_code,campus_name) VALUES ('CP','样例校区');
INSERT INTO period_time (campus_code,period_no,starts_at,ends_at) VALUES
('CP',1,'09:00','09:45'),('CP',2,'09:50','10:35');
INSERT INTO classroom (room_code,campus_code,building,room_name,seat_count,exam_capacity,source_system,synced_at) VALUES
('A101','CP','教学楼','A101',4,2,'fixture','2026-09-01'),('A102','CP','教学楼','A102',4,2,'fixture','2026-09-01'),
('A103','CP','教学楼','A103',4,2,'fixture','2026-09-01');
INSERT INTO teacher (teacher_no,teacher_name,department_code,source_system,synced_at) VALUES
('T-A','A老师','CS','fixture','2026-09-01'),('T-B','B老师','CS','fixture','2026-09-01'),
('T-C','C老师','CS','fixture','2026-09-01');
INSERT INTO course (course_code,course_name,department_code,credits,assessment,course_nature) VALUES
('DB26','数据库原理','CS',3,'EXAM','专业课'),('DB25','数据库原理','CS',3,'EXAM','专业课'),
('LAB26','数据库实践','CS',1,'ASSESSMENT','专业课');
INSERT INTO section (section_id,offering_no,course_code,term_code,section_no,campus_code,
                     offered_credits,offered_hours,offered_nature,offered_assessment,capacity,enrolled_count,state) VALUES
(1,'DB26-A','DB26','2026-2027-1','01','CP',3,48,'专业课','EXAM',30,2,'LOCKED'),
(2,'DB26-B','DB26','2026-2027-1','02','CP',3,48,'专业课','EXAM',30,1,'LOCKED'),
(3,'LAB26-A','LAB26','2026-2027-1','01','CP',1,16,'专业课','ASSESSMENT',30,1,'LOCKED'),
(4,'DB25-A','DB25','2025-2026-1','01','CP',3,48,'专业课','EXAM',30,1,'COMPLETED');
INSERT INTO section_teacher (section_id,teacher_no,duty) VALUES
(1,'T-A','LEAD'),(2,'T-B','LEAD'),(3,'T-A','LEAD'),(4,'T-A','LEAD');
INSERT INTO schedule (schedule_id,section_id,room_code,day_of_week,first_period,last_period) VALUES
(1,1,'A103',1,1,2),(2,2,'A103',2,3,4);
INSERT INTO schedule_week (schedule_id,week_no) VALUES (1,10);
INSERT INTO schedule_teacher (schedule_id,teacher_no) VALUES (1,'T-A'),(2,'T-B');
INSERT INTO selection_round (round_id,term_code,round_name,round_kind,starts_at,ends_at,state) VALUES
(1,'2026-2027-1','正选','MAIN','2026-09-01','2026-09-10','CLOSED'),
(2,'2025-2026-1','正选','MAIN','2025-09-01','2025-09-10','CLOSED');
INSERT INTO round_section (round_id,section_id) VALUES (1,1),(1,2),(1,3),(2,4);
INSERT INTO enrollment (enrollment_id,section_id,student_no,round_id,state) VALUES
(1,1,'S1',1,'ENROLLED'),(2,1,'S2',1,'ENROLLED'),(3,2,'S3',1,'COMPLETED'),
(4,2,'S4',1,'DROPPED'),(5,3,'S5',1,'ENROLLED'),(6,4,'S6',2,'COMPLETED');
COMMIT;

-- 模拟选课侧输出，每行对应一个学生、一门当期开课课程和一位授课老师。
-- 隔离测试用旧库的排课和主讲关系取值，模拟学生选课时对应的教师。
CREATE VIEW preflight_enrollment_result AS
SELECT n.enrollment_id,n.student_no,n.state AS enrollment_state,s.course_code,
       s.term_code AS origin_term,s.offered_assessment AS assessment,
       t.teacher_no AS teaching_teacher
FROM enrollment n JOIN section s USING (section_id)
JOIN section_teacher t ON t.section_id=s.section_id AND t.duty='LEAD';
