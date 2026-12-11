from datetime import datetime

from mysql.connector import Error as MySQLError
import pytest

from exam_module.database_v2 import exam_sandbox, execute


DROP_ENROLLMENT = "UPDATE enrollment SET state='DROPPED' WHERE enrollment_id=%s"
AUTUMN_BEFORE_DEADLINE = "2026-09-13 15:59:59.999"


def set_database_time(connection, utc_time):
    execute(connection, "SET SESSION timestamp = UNIX_TIMESTAMP(CONVERT_TZ(%s,'+00:00',@@session.time_zone))",
            (utc_time,))
    assert execute(connection, "SELECT UTC_TIMESTAMP(3)") == [(datetime.fromisoformat(utc_time),)]


def test_students_in_one_teaching_section_follow_their_own_program(exam_sandbox):
    execute(exam_sandbox, """INSERT INTO admin_class(class_no,major_code,entry_year,class_name)
                             VALUES ('CLS24','SE',2024,'软件 2024 级')""")
    execute(exam_sandbox, "UPDATE student SET class_no='CLS24' WHERE student_no='S2'")
    execute(exam_sandbox, """INSERT INTO program(program_id,major_code,entry_year,program_name,required_total_credits)
                             VALUES (1,'SE',2025,'软件 2025 级',150),(2,'SE',2024,'软件 2024 级',150)""")
    execute(exam_sandbox, """INSERT INTO program_course(program_id,course_code,course_attr,suggested_term)
                             VALUES (1,'DB26','REQUIRED',1),(2,'DB26','ELECTIVE',3)""")
    set_database_time(exam_sandbox, AUTUMN_BEFORE_DEADLINE)

    with pytest.raises(MySQLError, match="ENROLLMENT_REQUIRED_CANNOT_DROP") as rejected:
        execute(exam_sandbox, DROP_ENROLLMENT, (1,))

    assert rejected.value.sqlstate == "45000"
    execute(exam_sandbox, DROP_ENROLLMENT, (2,))
    assert execute(exam_sandbox, """SELECT enrollment_id,state FROM enrollment
                                    WHERE enrollment_id IN (1,2) ORDER BY enrollment_id""") == [
        (1, "ENROLLED"), (2, "DROPPED"),
    ]


def test_mandatory_binding_applies_to_the_students_own_class(exam_sandbox):
    execute(exam_sandbox, """INSERT INTO admin_class(class_no,major_code,entry_year,class_name)
                             VALUES ('CLS2','SE',2025,'软件二班')""")
    execute(exam_sandbox, "UPDATE student SET class_no='CLS2' WHERE student_no='S1'")
    program_id = execute(exam_sandbox, """INSERT INTO program(major_code,entry_year,program_name,required_total_credits)
                                          VALUES ('SE',2025,'软件 2025 级',150)""")
    execute(exam_sandbox, """INSERT INTO program_course(program_id,course_code,course_attr,suggested_term)
                             VALUES (%s,'DB26','ELECTIVE',1)""", (program_id,))
    execute(exam_sandbox, "INSERT INTO section_class VALUES (1,'CLS2','MANDATORY')")
    set_database_time(exam_sandbox, AUTUMN_BEFORE_DEADLINE)

    with pytest.raises(MySQLError, match="ENROLLMENT_REQUIRED_CANNOT_DROP"):
        execute(exam_sandbox, DROP_ENROLLMENT, (1,))

    execute(exam_sandbox, DROP_ENROLLMENT, (2,))
    assert execute(exam_sandbox, """SELECT enrollment_id,state FROM enrollment
                                    WHERE enrollment_id IN (1,2) ORDER BY enrollment_id""") == [
        (1, "ENROLLED"), (2, "DROPPED"),
    ]


def test_public_elective_can_be_dropped_without_a_program_classification(exam_sandbox):
    execute(exam_sandbox, """UPDATE teaching_section SET offering_kind='PUBLIC_ELECTIVE',min_enrollment=1
                             WHERE section_id=3""")
    set_database_time(exam_sandbox, AUTUMN_BEFORE_DEADLINE)

    with pytest.raises(MySQLError, match="ENROLLMENT_DROP_COURSE_TYPE_UNKNOWN"):
        execute(exam_sandbox, DROP_ENROLLMENT, (1,))

    execute(exam_sandbox, DROP_ENROLLMENT, (5,))
    assert execute(exam_sandbox, """SELECT enrollment_id,state FROM enrollment
                                    WHERE enrollment_id IN (1,5) ORDER BY enrollment_id""") == [
        (1, "ENROLLED"), (5, "DROPPED"),
    ]


def test_elective_cutoff_is_derived_from_the_sections_term_and_beijing_time(exam_sandbox):
    program_id = execute(exam_sandbox, """INSERT INTO program(major_code,entry_year,program_name,required_total_credits)
                                          VALUES ('SE',2025,'软件 2025 级',150)""")
    execute(exam_sandbox, """INSERT INTO program_course(program_id,course_code,course_attr,suggested_term)
                             VALUES (%s,'DB26','FREE_ELECTIVE',2)""", (program_id,))
    section_id = execute(exam_sandbox, """INSERT INTO teaching_section
        (term_code,course_code,section_no,planned_capacity,effective_capacity,enrolled_count,status)
        VALUES ('2026-2027-2','DB26','01',30,4,3,'OPEN')""")
    execute(exam_sandbox, """INSERT INTO enrollment(section_id,student_no)
                             VALUES (%s,'S1'),(%s,'S2'),(%s,'S3')""", (section_id,) * 3)
    enrollments = dict(execute(exam_sandbox, "SELECT student_no,enrollment_id FROM enrollment WHERE section_id=%s",
                               (section_id,)))
    execute(exam_sandbox, "SET SESSION time_zone = '-05:00'")

    set_database_time(exam_sandbox, "2027-03-07 15:59:59.999")
    execute(exam_sandbox, DROP_ENROLLMENT, (enrollments["S1"],))
    for student, utc_time in (("S2", "2027-03-07 16:00:00"), ("S3", "2027-03-07 16:00:01")):
        set_database_time(exam_sandbox, utc_time)
        with pytest.raises(MySQLError, match="ENROLLMENT_DROP_DEADLINE_PASSED"):
            execute(exam_sandbox, DROP_ENROLLMENT, (enrollments[student],))

    assert execute(exam_sandbox, """SELECT student_no,state FROM enrollment
                                    WHERE section_id=%s ORDER BY student_no""", (section_id,)) == [
        ("S1", "DROPPED"), ("S2", "ENROLLED"), ("S3", "ENROLLED"),
    ]


def test_imported_withdrawals_and_other_state_changes_keep_working(exam_sandbox):
    program_id = execute(exam_sandbox, """INSERT INTO program(major_code,entry_year,program_name,required_total_credits)
                                          VALUES ('SE',2025,'软件 2025 级',150)""")
    execute(exam_sandbox, """INSERT INTO program_course(program_id,course_code,course_attr,suggested_term)
                             VALUES (%s,'DB26','REQUIRED',1)""", (program_id,))
    set_database_time(exam_sandbox, "2026-09-14 16:00:00")

    history_id = execute(exam_sandbox, """INSERT INTO enrollment(section_id,student_no,state)
                                          VALUES (1,'S5','DROPPED')""")
    execute(exam_sandbox, "UPDATE enrollment SET state='DROPPED' WHERE enrollment_id IN (4,%s)", (history_id,))
    execute(exam_sandbox, "UPDATE enrollment SET state='COMPLETED' WHERE enrollment_id=1")
    with pytest.raises(MySQLError, match="ENROLLMENT_REQUIRED_CANNOT_DROP"):
        execute(exam_sandbox, DROP_ENROLLMENT, (1,))

    assert execute(exam_sandbox, """SELECT enrollment_id,state FROM enrollment
                                    WHERE enrollment_id IN (1,4,%s) ORDER BY enrollment_id""", (history_id,)) == [
        (1, "COMPLETED"), (4, "DROPPED"), (history_id, "DROPPED"),
    ]
