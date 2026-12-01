CREATE TEMPORARY TABLE seq (n INT PRIMARY KEY);
INSERT INTO seq WITH RECURSIVE nums(n) AS
(SELECT 0 UNION ALL SELECT n+1 FROM nums WHERE n<497) SELECT n FROM nums;
START TRANSACTION;
INSERT INTO admin_class SELECT CONCAT('K',n),'SE',2026,CONCAT('班',n) FROM seq WHERE n<10;
INSERT INTO student(student_no,class_no,batch_id,student_name,admitted_on)
SELECT CONCAT('B',LPAD(n,4,'0')),CONCAT('K',MOD(n,10)),1,CONCAT('模拟学生',n),'2026-09-01' FROM seq;
INSERT INTO course(course_code,course_name,department_code,credits,assessment,course_nature)
SELECT CONCAT('C',n),CONCAT('模拟课程',n),'CS',3,'EXAM','专业课' FROM seq WHERE n<25;
INSERT INTO section(section_id,offering_no,course_code,term_code,section_no,campus_code,offered_credits,offered_hours,offered_nature,offered_assessment,capacity,state)
SELECT 100+n,CONCAT('OFF',n),CONCAT('C',n),'2026-FALL','01','A',3,48,'专业课','EXAM',IF(n=24,1,160),'OPEN' FROM seq WHERE n<25;
INSERT INTO round_class SELECT 1,class_no FROM admin_class WHERE class_no LIKE 'K%';
INSERT INTO round_section SELECT 1,section_id FROM section WHERE section_id>=100;
INSERT INTO section_teacher(section_id,teacher_no,duty) SELECT section_id,'T1','LEAD' FROM section WHERE section_id>=100;
CREATE TEMPORARY TABLE offsets AS SELECT n FROM seq WHERE n<6;
INSERT INTO enrollment(section_id,student_no,round_id,state)
SELECT 100+MOD(s.n+o.n,24),CONCAT('B',LPAD(s.n,4,'0')),1,'ENROLLED' FROM seq s CROSS JOIN offsets o;
UPDATE section s SET enrolled_count=(SELECT COUNT(*) FROM enrollment e WHERE e.section_id=s.section_id AND e.state='ENROLLED') WHERE s.section_id>=100;
COMMIT;
