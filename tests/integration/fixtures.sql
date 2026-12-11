INSERT INTO student(student_no,class_no,student_name)
SELECT students.student_no, classes.class_no, students.student_name
FROM (
    SELECT 'S1' AS student_no,'学生甲' AS student_name
    UNION ALL SELECT 'S2','学生乙'
    UNION ALL SELECT 'S3','学生丙'
    UNION ALL SELECT 'S4','学生丁'
) students
CROSS JOIN (SELECT MIN(class_no) AS class_no FROM admin_class) classes;

INSERT INTO teacher(teacher_no,teacher_name,department_code)
SELECT teachers.teacher_no,teachers.teacher_name,departments.department_code
FROM (
    SELECT 'T1' AS teacher_no,'教师甲' AS teacher_name
    UNION ALL SELECT 'T2','教师乙'
    UNION ALL SELECT 'T3','教师丙'
) teachers
CROSS JOIN (SELECT MIN(department_code) AS department_code FROM department) departments;

INSERT INTO user_account(login_name,role_code,student_no) VALUES ('S4','STUDENT','S4');

INSERT INTO graduation_topic(teacher_no,title,description)
VALUES ('T1','教室预约系统','初始课题'),
       ('T1','课程问答系统','同导师的备选课题'),
       ('T2','图书借阅系统','跨教师的目标课题');
