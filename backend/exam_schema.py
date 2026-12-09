"""Render an installable, fresh schema for the exam-enabled backend."""

import argparse
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
LEGACY_EXAM_TABLES = ("exam_room", "exam_seat", "invigilation", "deferral_req", "exam")
BACKEND_DDL = ("03-backend-access.sql", "04-schedule-break.sql", "05-campus-periods.sql",
               "06-request-queue-index.sql", "09-campus-lunch-break.sql")

GRADE_INTEGRATION = """
ALTER TABLE grade_input_window MODIFY attempt_kind ENUM('REGULAR','MAKEUP','DEFERRED','FOLLOW_UP') NOT NULL;
ALTER TABLE grade_sheet MODIFY section_id BIGINT UNSIGNED NULL,
    ADD CONSTRAINT ck_grade_sheet_source CHECK ((exam_id IS NULL) <> (section_id IS NULL));
"""


def compose_exam_tables(base, draft):
    base = base.replace("\r\n", "\n")
    for table in LEGACY_EXAM_TABLES:
        pattern = rf"^CREATE TABLE {table} \(\n.*?^\) ENGINE=InnoDB;\n"
        replacement = draft + "\n" if table == "exam" else ""
        base, count = re.subn(pattern, lambda _: replacement, base, flags=re.M | re.S)
        if count != 1:
            raise ValueError(f"Expected one legacy definition for {table}, found {count}")
    return base


def grade_view(schema):
    match = re.search(r"^CREATE VIEW v_student_grade AS\n.*?;", schema, re.M | re.S)
    legacy_join = "JOIN section AS s ON s.section_id = sh.section_id AND s.section_id = e.section_id"
    visibility = "WHERE sh.state = 'PUBLISHED'"
    if match is None or legacy_join not in match[0] or visibility not in match[0]:
        raise ValueError("Update the exam grade view to match the current grade schema")
    return (match[0].replace("CREATE VIEW", "CREATE OR REPLACE VIEW", 1)
            .replace(legacy_join, "JOIN section AS s ON s.section_id = e.section_id "
                     "AND (sh.exam_id IS NOT NULL OR sh.section_id = s.section_id)")
            .replace("LEFT JOIN gpa_rule AS r", """LEFT JOIN exam AS x ON x.exam_id=sh.exam_id
LEFT JOIN gpa_rule AS r""")
            .replace("       sh.published_at\n", """       sh.published_at,
       CASE WHEN x.attempt_kind='FOLLOW_UP' AND NOT EXISTS (
           SELECT 1 FROM deferral_req d WHERE d.enrollment_id=g.enrollment_id
             AND d.exam_period=x.exam_period AND d.state='APPROVED' AND d.reviewed_at<x.starts_at
       ) THEN 'MAKEUP' ELSE g.grade_flag END AS score_mark
""")
            .replace(visibility, visibility + """
  AND (sh.exam_id IS NULL OR EXISTS (
      SELECT 1 FROM exam_candidate k WHERE k.exam_id=sh.exam_id AND k.enrollment_id=g.enrollment_id))"""))


def render_schema(root=ROOT):
    sql = root / "sql"
    legacy = (sql / "02-schema.sql").read_text(encoding="utf-8")
    draft = (sql / "exam-module" / "01-schema.sql").read_text(encoding="utf-8")
    return "\n".join((compose_exam_tables(legacy, draft),
                      *((sql / filename).read_text(encoding="utf-8") for filename in BACKEND_DDL),
                      GRADE_INTEGRATION, grade_view(legacy), ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path for the installable SQL file")
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        file.write(render_schema())


if __name__ == "__main__":
    main()
