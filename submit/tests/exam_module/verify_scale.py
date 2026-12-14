"""Reconcile exam assignments and grades at several data sizes in isolated MySQL."""

import argparse
from statistics import median
import subprocess
from time import perf_counter

from verify import BASE_REF, GRADE_SHEET_SOURCE_DDL, HERE, REPO, isolated_mysql, load_database, native_mysql_output


SEATS_PER_ROOM = 200


def load_case(sql, case, size):
    rooms = (size + SEATS_PER_ROOM - 1) // SEATS_PER_ROOM
    group_a = (size + 1) // 2
    section_a = 200 + 2 * case
    section_b = section_a + 1
    date = f"2026-12-{20 + case}"
    sql(f"""
        SET SESSION cte_max_recursion_depth={size + 1};
        CREATE TEMPORARY TABLE load_numbers (n INT PRIMARY KEY) ENGINE=MEMORY;
        INSERT INTO load_numbers (n)
        WITH RECURSIVE series AS (SELECT 1 AS n UNION ALL SELECT n+1 FROM series WHERE n<{size})
        SELECT n FROM series;

        START TRANSACTION;
        INSERT INTO course (course_code,course_name,department_code,credits,assessment,course_nature)
        VALUES ('LOAD{case}','考试规模验证','CS',3,'EXAM','专业课');
        INSERT INTO section (
            section_id,offering_no,course_code,term_code,section_no,campus_code,offered_credits,
            offered_hours,offered_nature,offered_assessment,capacity,enrolled_count,state
        ) VALUES
        ({section_a},'LOAD{case}-A','LOAD{case}','2026-2027-1','01','CP',3,48,'专业课','EXAM',{group_a},{group_a},'LOCKED'),
        ({section_b},'LOAD{case}-B','LOAD{case}','2026-2027-1','02','CP',3,48,'专业课','EXAM',{size-group_a},{size-group_a},'LOCKED');
        INSERT INTO section_teacher (section_id,teacher_no,duty)
        VALUES ({section_a},'T-A','LEAD'),({section_b},'T-B','LEAD');
        INSERT INTO round_section (round_id,section_id) VALUES (1,{section_a}),(1,{section_b});
        INSERT INTO student (student_no,class_no,batch_id,student_name,admitted_on)
        SELECT CONCAT('L{case}',LPAD(n,8,'0')),'CLS',1,CONCAT('样例考生',n),'2025-09-01'
        FROM load_numbers;
        INSERT INTO enrollment (section_id,student_no,round_id,state)
        SELECT IF(n<={group_a},{section_a},{section_b}),CONCAT('L{case}',LPAD(n,8,'0')),1,'ENROLLED'
        FROM load_numbers;
        INSERT INTO classroom (room_code,campus_code,building,room_name,seat_count,exam_capacity,source_system,synced_at)
        SELECT CONCAT('L{case}R',LPAD(n,3,'0')),'CP','样例楼',CONCAT('规模考场',n),
               {SEATS_PER_ROOM},{SEATS_PER_ROOM},'fixture','2026-09-01'
        FROM load_numbers WHERE n<={rooms};
        INSERT INTO teacher (teacher_no,teacher_name,department_code,source_system,synced_at)
        SELECT CONCAT('L{case}P',LPAD(n,3,'0')),CONCAT('样例监考',n),'CS','fixture','2026-09-01'
        FROM load_numbers WHERE n<={rooms};
        INSERT INTO exam (exam_id,exam_period,attempt_kind,starts_at,ends_at,state)
        VALUES ({case},'FINAL','REGULAR','{date} 09:00','{date} 11:00','PUBLISHED');
        INSERT INTO exam_candidate (exam_id,enrollment_id,room_code)
        SELECT {case},e.enrollment_id,CONCAT('L{case}R',LPAD((n-1) DIV {SEATS_PER_ROOM}+1,3,'0'))
        FROM load_numbers JOIN enrollment e ON e.student_no=CONCAT('L{case}',LPAD(n,8,'0'))
        WHERE e.section_id IN ({section_a},{section_b});
        INSERT INTO invigilation (exam_id,teacher_no,room_code)
        SELECT {case},CONCAT('L{case}P',LPAD(n,3,'0')),CONCAT('L{case}R',LPAD(n,3,'0'))
        FROM load_numbers WHERE n<={rooms};
        INSERT INTO deferral_req (enrollment_id,exam_period,reason,evidence_ref,requested_at,state,reviewed_by,reviewed_at)
        SELECT e.enrollment_id,'FINAL','规模测试','fixture-proof','2026-12-01',
               IF(MOD(n,20)=0,'APPROVED','PENDING'),
               IF(MOD(n,20)=0,1,NULL),IF(MOD(n,20)=0,'2026-12-02',NULL)
        FROM load_numbers JOIN enrollment e ON e.student_no=CONCAT('L{case}',LPAD(n,8,'0'))
        WHERE e.section_id IN ({section_a},{section_b}) AND MOD(n,10)=0;
        INSERT INTO grade_sheet (sheet_id,window_id,exam_id,scale_id,state,submitted_at,published_at)
        VALUES ({case},1,{case},1,'PUBLISHED','2026-12-28 09:00','2026-12-28 10:00');
        INSERT INTO grade (sheet_id,enrollment_id,total_score,grade_flag,credits_snapshot,hours_snapshot,nature_snapshot)
        SELECT {case},k.enrollment_id,IF(d.state='APPROVED',NULL,MOD(k.enrollment_id,101)),
               IF(d.state='APPROVED','DEFERRED','NORMAL'),3,48,'专业课'
        FROM exam_candidate k LEFT JOIN deferral_req d ON d.enrollment_id=k.enrollment_id AND d.exam_period='FINAL'
        WHERE k.exam_id={case};
        COMMIT;
    """)
    return rooms


def audit_case(sql, case, size, rooms):
    counts = sql(f"""
        SELECT COUNT(*),COUNT(DISTINCT n.student_no),COUNT(DISTINCT k.room_code),
               COUNT(DISTINCT n.course_code),COUNT(DISTINCT n.teaching_teacher),
               COUNT(g.grade_id),SUM(g.grade_flag='DEFERRED')
        FROM exam_candidate k JOIN preflight_enrollment_result n USING (enrollment_id)
        LEFT JOIN grade g ON g.sheet_id={case} AND g.enrollment_id=k.enrollment_id
        WHERE k.exam_id={case};
        SELECT COUNT(*),COALESCE(SUM(people>cap OR NOT monitored),0),MAX(people)
        FROM (
            SELECT k.room_code,COUNT(*) AS people,c.exam_capacity AS cap,
                   EXISTS (SELECT 1 FROM invigilation i WHERE i.exam_id={case} AND i.room_code=k.room_code) AS monitored
            FROM exam_candidate k JOIN classroom c USING (room_code)
            WHERE k.exam_id={case} GROUP BY k.room_code,c.exam_capacity
        ) AS usage_by_room;
        SELECT COUNT(*) FROM deferral_req d JOIN exam_candidate k USING (enrollment_id)
        WHERE k.exam_id={case} AND d.exam_period='FINAL' AND d.state='PENDING';
        SELECT COUNT(*) FROM (
            SELECT n.student_no FROM exam_candidate k JOIN preflight_enrollment_result n USING (enrollment_id)
            WHERE k.exam_id={case} ORDER BY n.student_no LIMIT {max(size - 50, 0)},50
        ) AS tail_page;
    """)
    expected = "\n".join(
        "\t".join(map(str, row)) for row in (
            (size, size, rooms, 1, 2, size, size//20),
            (rooms, 0, min(SEATS_PER_ROOM, size)),
            (size//10 - size//20,),
            (min(size, 50),),
        )
    )
    if counts != expected:
        raise AssertionError(f"Expected {expected!r}, got {counts!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default=BASE_REF)
    parser.add_argument("--sizes", nargs="+", type=int, default=(500, 3000, 20000, 65535))
    parser.add_argument("--raw-mysql", action="store_true", help="show direct MySQL output for the final size")
    args = parser.parse_args()
    if len(args.sizes) > 7 or any(not 2 <= size <= 65535 for size in args.sizes):
        parser.error("choose up to seven case sizes in the range 2–65535")
    repo = REPO
    commit = subprocess.check_output(["git", "-C", repo, "rev-parse", f"{args.ref}^{{commit}}"], text=True).strip()
    with isolated_mysql() as sql:
        print(f"MySQL {sql('SELECT VERSION()', None)}，基线 {commit}", flush=True)
        load_database(sql, repo, commit)
        sql(GRADE_SHEET_SOURCE_DDL)
        sql("""
            INSERT INTO grade_input_window (window_id,term_code,attempt_kind,opens_at,closes_at)
            VALUES (1,'2026-2027-1','REGULAR','2026-12-28','2027-01-30');
            INSERT INTO grade_scale (scale_id,scale_code,version_no,scale_name,value_kind,state)
            VALUES (1,'NUM',1,'百分制','NUMERIC','PUBLISHED');
        """)
        for case, size in enumerate(args.sizes, start=1):
            started = perf_counter()
            rooms = load_case(sql, case, size)
            loaded = perf_counter() - started
            samples = []
            for _ in range(3):
                started = perf_counter()
                audit_case(sql, case, size, rooms)
                samples.append(perf_counter() - started)
            print(f"通过 {size} 人，{rooms} 个考场，{size} 条成绩，漏排、重复、超容量、缺监考均为 0。"
                  f"写入 {loaded:.3f}s，对账 3 次中位数 {median(samples):.3f}s", flush=True)
        if args.raw_mysql:
            raw_query = (HERE / "raw_mysql" / "08-scale.sql").read_text(encoding="utf-8")
            print(native_mysql_output(sql, f"SET @scale_case={len(args.sizes)};\n{raw_query}"), flush=True)
    print(f"规模验证 {len(args.sizes)}/{len(args.sizes)} 档通过，数据已随隔离实例清理", flush=True)


if __name__ == "__main__":
    main()
