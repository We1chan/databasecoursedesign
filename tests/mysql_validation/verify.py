from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import uuid

here = Path(__file__).resolve().parent
repo = here.parents[1]
temporary = tempfile.TemporaryDirectory(prefix='main-mysql-')
run = Path(temporary.name)
data = run / 'data'
pipe = 'main_' + uuid.uuid4().hex
print('Starting isolated MySQL instance', flush=True)
sp.run(['mysqld','--no-defaults','--initialize-insecure',f'--datadir={data}'],check=True)
server = sp.Popen(['mysqld','--no-defaults',f'--datadir={data}','--skip-networking','--mysqlx=OFF','--shared-memory',f'--shared-memory-base-name={pipe}'])
connection = ['--no-defaults','--protocol=MEMORY',f'--shared-memory-base-name={pipe}','-uroot']
client = ['mysql',*connection,'--default-character-set=utf8mb4','-BN']
def sql(statement, db=True, error=None):
    proc = sp.run(client + (['validation'] if db else []),input=statement,encoding='utf8',capture_output=True)
    if error and proc.returncode and f'ERROR {error} (' in proc.stderr:
        print('PASS expected rejection', error, statement)
    elif proc.returncode or error:
        raise RuntimeError((statement[:120],proc.stderr,error))
    return proc.stdout.strip()
def check(label, query, expected):
    actual = sql(query)
    if actual != expected:
        raise AssertionError((label,expected,actual))
    print('PASS',label,repr(actual))
try:
    for _ in range(120):
        if server.poll() is not None: raise RuntimeError('server startup failed')
        if sp.run(client+['-e','SELECT 1'],capture_output=True).returncode == 0: break
        time.sleep(.5)
    commit = sp.check_output(['git','-C',repo,'rev-parse','HEAD:sql/02-schema.sql'],text=True).strip()
    ddl = sp.check_output(['git','-C',repo,'show',commit]).decode('utf8')
    print('Schema blob:',commit,'MySQL:',sql('SELECT VERSION()',False))
    sql('CREATE DATABASE validation CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci',False)
    sql(ddl)
    check('tables/views',"select sum(table_type='BASE TABLE'), sum(table_type='VIEW') from information_schema.tables where table_schema=database()", '63\t3')
    check('foreign keys/check constraints',"select sum(constraint_type='FOREIGN KEY'),sum(constraint_type='CHECK') from information_schema.table_constraints where constraint_schema=database()", '103\t60')
    sql((here/'seed.sql').read_text(encoding='utf-8-sig'))
    check('teacher roster',"select student_name from v_teacher_roster where teacher_no='T1' order by student_no",'学生甲\n学生乙')
    sql("update enrollment set state='DROPPED' where enrollment_id=2")
    check('drop removes from roster','select count(*) from v_teacher_roster','1')
    sql("update enrollment set state='ENROLLED' where enrollment_id=2")
    check('reselect restores original row','select enrollment_id from enrollment where student_no=\'S2\'','2')
    sql("insert into term(term_code,starts_on,week_count,is_current) values('other','2027-01-01',16,1)",error=1062)
    sql("insert into enrollment(section_id,student_no,round_id,state) values(1,'S1',1,'ENROLLED')",error=1062)
    sql("insert into round_section values(99,1)",error=1452)
    sql("update section set enrolled_count=capacity+1",error=3819)
    sql("update grade set total_score=101",error=3819)
    check('draft grade hidden','select count(*) from v_student_grade','0')
    sql("update grade_sheet set state='PUBLISHED',submitted_at=now(),published_at=now()")
    check('pending evaluation hides published grade','select count(*) from v_student_grade','0')
    sql("insert into evaluation(assignment_id,total_score) values(1,90)")
    check('released grade',"select total_score from v_student_grade where student_no='S1'",'85.00')
    sql("insert into evaluation(assignment_id,total_score) values(1,90)",error=1062)
    sql("insert into eval_result(target_id,eligible_count,response_count,average_score) values(1,1,1,90)")
    check('unpublished evaluation summary hidden','select count(*) from v_teacher_eval_result','0')
    sql("update eval_batch set state='AGGREGATED'")
    check('published evaluation summary',"select average_score from v_teacher_eval_result where teacher_no='T1'",'90.00')
    if '--scale' in sys.argv:
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        sql((here/'scale.sql').read_text(encoding='utf-8-sig'))
        check('students / enrollments before contention','select (select count(*) from student),count(*) from enrollment','500\t2990')
        check('six courses for each bulk student',"select count(*) from (select student_no from enrollment where student_no like 'B%' group by student_no having count(*)=6) x",'498')
        roster = "select student_no from v_teacher_roster where teacher_no='T1' and section_id=105"
        check('section roster size','select count(*) from ('+roster+') q','126')
        print('Roster execution plan and timing:',sql('explain analyze '+roster))
        barrier = Barrier(20)
        def claim(i):
            barrier.wait(timeout=30)
            return sql(f"""START TRANSACTION;
                UPDATE section SET enrolled_count=enrolled_count+1
                  WHERE section_id=124 AND enrolled_count<capacity;
                SET @won=ROW_COUNT();
                INSERT INTO enrollment(section_id,student_no,round_id,state)
                  SELECT 124,'B{i:04}',1,'ENROLLED' WHERE @won=1;
                SELECT @won;
                COMMIT;""")
        with ThreadPoolExecutor(max_workers=20) as pool:
            wins = list(pool.map(claim,range(20)))
        if sorted(wins) != ['0']*19+['1']: raise AssertionError(wins)
        print('PASS 20 simultaneous clients, 1 winner and 19 misses')
        check('seat count and enrollment detail','select enrolled_count,(select count(*) from enrollment where section_id=124) from section where section_id=124','1\t1')
        check('inconsistent section totals','select count(*) from section s where enrolled_count<>(select count(*) from enrollment e where e.section_id=s.section_id and state="ENROLLED")','0')
        check('total final enrollments','select count(*) from enrollment','2991')

finally:
    if server.poll() is None:
        sp.run(['mysqladmin',*connection,'shutdown'])
        server.wait(timeout=30)
    temporary.cleanup()
