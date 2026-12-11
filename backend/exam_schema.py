"""Render the v2 schema used by the exam API for an empty MySQL database."""

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILES = (
    "00-base-schema.sql",
    "01-course-schema.sql",
    "02-selection-placeholder.sql",
    "03-course-routines.sql",
    "04-course-views.sql",
    "05-exam-schema.sql",
    "05-exam-auth.sql",
    "05-exam-calendar.sql",
    "05-exam-conflicts.sql",
    "05-exam-withdrawal.sql",
    "06-exam-grading.sql",
    "06-exam-correction-window.sql",
)


def render_schema(root=ROOT):
    sql = root / "sql"
    return "\n".join((sql / name).read_text(encoding="utf-8") for name in SCHEMA_FILES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path for the installable SQL file")
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        output.write(render_schema())


if __name__ == "__main__":
    main()
