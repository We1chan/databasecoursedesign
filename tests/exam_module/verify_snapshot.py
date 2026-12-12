"""Restore the checked-in synthetic database snapshot on isolated MySQL."""

import argparse

from verify import HERE, REPO, create_database, isolated_mysql, native_mysql_output


RESTORE_SCHEMA = "exam_snapshot_restore"
EXPECTED_COUNTS = "4\t11\t7\t4\t3\t10"
SQL_DIR = REPO / "sql" / "exam-module"
COUNTS_QUERY = """
    SELECT (SELECT COUNT(*) FROM exam),
           (SELECT COUNT(*) FROM exam_candidate),
           (SELECT COUNT(*) FROM invigilation),
           (SELECT COUNT(*) FROM deferral_req),
           (SELECT COUNT(*) FROM grade_sheet),
           (SELECT COUNT(*) FROM grade);
"""
REFERENCE_QUERY = """
    SELECT
      (SELECT COUNT(*) FROM information_schema.key_column_usage
       WHERE table_schema=DATABASE() AND referenced_table_schema<>DATABASE()),
      (SELECT COUNT(*) FROM information_schema.view_table_usage
       WHERE view_schema=DATABASE() AND table_schema<>DATABASE());
"""
RAW_CASES = (
    ("01-ddl.sql", ()),
    ("02-grades.sql", ()),
    ("03-time.sql", (3819,)),
    ("04-blank.sql", (3819, 3819)),
    ("05-fk.sql", (1452,)),
    ("06-duplicate.sql", (1062,)),
    ("07-score.sql", (3819, 3819)),
)


def verify_restore(sql):
    actual = sql(COUNTS_QUERY)
    if actual != EXPECTED_COUNTS:
        raise AssertionError(f"Expected synthetic record counts {EXPECTED_COUNTS!r}, got {actual!r}")
    if sql(REFERENCE_QUERY) != "0\t0":
        raise AssertionError("Snapshot has a foreign key or view dependency outside its own schema")
    check = sql("""
        SELECT GROUP_CONCAT(table_name ORDER BY table_name)
        FROM information_schema.tables
        WHERE table_schema=DATABASE()
          AND table_name IN ('exam','exam_room','exam_seat','invigilation','deferral_req','exam_candidate');
    """)
    if check != "deferral_req,exam,exam_candidate,invigilation":
        raise AssertionError(f"Expected the four new exam tables, got {check!r}")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-mysql", action="store_true", help="show the client SQL echo, success messages and errors")
    args = parser.parse_args()

    with isolated_mysql() as instance:
        create_database(instance, RESTORE_SCHEMA)

        def sql(statement, database=RESTORE_SCHEMA):
            return instance(statement, database)

        sql((SQL_DIR / "test-snapshot.sql").read_text(encoding="utf-8"))
        print(f"MySQL {sql('SELECT VERSION()', None)}")
        counts = verify_restore(sql)
        print("表\t场次\t考生\t监考\t缓考\t成绩单\t成绩")
        print(f"恢复后\t{counts}")
        print("考试四表与同库外键、视图依赖检查通过")

        for name, errors in RAW_CASES:
            query = (HERE / "raw_mysql" / name).read_text(encoding="utf-8")
            output = native_mysql_output(sql, query, expected_errors=errors)
            if args.raw_mysql:
                print(f"\n{name}\n{output}")

        verify_restore(sql)
        if sql("SELECT COUNT(*) FROM exam WHERE exam_id IN (8901,8902,8999);") != "0":
            raise AssertionError("The raw SQL cases left a test exam after rollback")
        if sql("SELECT room_code FROM exam_candidate WHERE exam_id=101 AND enrollment_id=1;") != "A101":
            raise AssertionError("A duplicate write changed the original exam assignment")
        if sql("SELECT total_score FROM grade WHERE sheet_id=3 AND enrollment_id=1;") != "55.00":
            raise AssertionError("An invalid write changed the original score")
        print(f"原始 SQL 样例 {len(RAW_CASES)}/{len(RAW_CASES)} 组通过，写入回滚和原记录复查通过")
    print("隔离实例已关闭，临时数据已清理")


if __name__ == "__main__":
    main()
