-- 可选演示数据，仅导入刚建好的空业务库。账号用 python -m backend.auth 创建。
SET NAMES utf8mb4;
START TRANSACTION;
INSERT INTO department VALUES ('CS','计算机学院');
INSERT INTO major(major_code,department_code,major_name,study_years) VALUES ('SE','CS','软件工程',4);
INSERT INTO admin_class VALUES ('C1','SE',2026,'软件一班'),('C2','SE',2026,'软件二班');
INSERT INTO import_batch(source_system,source_batch_no,content_sha256,state)
VALUES ('DEMO','NEW',UNHEX(SHA2('demo',256)),'IMPORTED');
INSERT INTO student(student_no,class_no,batch_id,student_name,admitted_on)
VALUES ('S1','C1',1,'学生甲','2026-09-01'),('S2','C1',1,'学生乙','2026-09-01');
INSERT INTO term(term_code,starts_on,week_count,is_current) VALUES ('2026-FALL','2026-09-07',18,1);
INSERT INTO campus VALUES ('A','主校区');
INSERT INTO period_time VALUES ('A',1,'08:00','08:45'),('A',2,'08:55','09:40');
INSERT INTO classroom(room_code,campus_code,building,room_name,seat_count,exam_capacity,is_active,source_system,synced_at)
VALUES ('101','A','教学楼','101',30,15,1,'DEMO',UTC_TIMESTAMP());
INSERT INTO teacher(teacher_no,teacher_name,department_code,source_system,synced_at)
VALUES ('T1','教师甲','CS','DEMO',UTC_TIMESTAMP());
INSERT INTO course(course_code,course_name,department_code,credits,assessment,course_nature)
VALUES ('DB','数据库原理','CS',3,'EXAM','专业必修');
INSERT INTO section(offering_no,course_code,term_code,section_no,campus_code,offered_credits,
                    offered_hours,offered_nature,offered_assessment,capacity,state)
VALUES ('DB-01','DB','2026-FALL','01','A',3,48,'专业必修','EXAM',1,'OPEN');
INSERT INTO section_class VALUES (1,'C1');
INSERT INTO section_teacher VALUES (1,'T1','LEAD',DEFAULT);
INSERT INTO schedule(section_id,room_code,day_of_week,first_period,last_period) VALUES (1,'101',1,1,2);
INSERT INTO schedule_week VALUES (1,1),(1,2);
INSERT INTO schedule_teacher VALUES (1,'T1');
COMMIT;
