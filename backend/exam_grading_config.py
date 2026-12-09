from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import exam_common as exam
from .auth import Account


router = APIRouter(tags=["考试录分配置"])
Mark = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Gpa = Annotated[Decimal, Field(ge=0, le=4, max_digits=3, decimal_places=2)]
ScopeTerm = Annotated[str, Path(min_length=1, max_length=11)]


class InputWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opens_at: datetime
    closes_at: datetime

    @field_validator("opens_at", "closes_at")
    @classmethod
    def campus_time(cls, value):
        return exam.local_time(value)

    @model_validator(mode="after")
    def validate_order(self):
        if self.opens_at >= self.closes_at:
            raise ValueError("录分截止时间须晚于开放时间")
        return self


class NumericRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_score: Mark
    max_score: Mark
    gpa: Gpa
    passed: bool


class LevelRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    level_code: str = Field(min_length=1, max_length=12, pattern=r"^[A-Za-z0-9+_-]+$")
    comparable_score: Mark
    gpa: Gpa
    passed: bool


class ScoreScale(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scale_code: str = Field(min_length=1, max_length=20)
    version_no: int = Field(ge=1, le=65535)
    scale_name: str = Field(min_length=1, max_length=60)
    value_kind: Literal["NUMERIC", "LEVEL"]
    rules: list[NumericRule | LevelRule] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_rules(self):
        if self.value_kind == "NUMERIC":
            if any(not isinstance(row, NumericRule) for row in self.rules):
                raise ValueError("百分制须使用分数区间规则")
            last = Decimal("-0.01")
            for row in sorted(self.rules, key=lambda rule: rule.min_score):
                if row.min_score != last + Decimal("0.01") or row.max_score < row.min_score:
                    raise ValueError("分数区间须连续且不得重叠")
                last = row.max_score
            if last != 100:
                raise ValueError("分数区间须覆盖 0 至 100")
        else:
            if any(not isinstance(row, LevelRule) for row in self.rules):
                raise ValueError("等级制须使用等级规则")
            if len({row.level_code.casefold() for row in self.rules}) != len(self.rules):
                raise ValueError("同一等级不得重复")
        return self


@router.put("/admin/exam-grade-windows/{term}/{attempt_kind}")
def save_window(term: ScopeTerm, attempt_kind: exam.AttemptKind, body: InputWindow,
                admin: exam.Admin, db: exam.ExamDB):
    exam.lock_calendar(db)
    db.execute("SELECT 1 FROM term WHERE term_code=%s", (term,))
    if not db.fetchone():
        raise HTTPException(404, "TERM_NOT_FOUND")
    db.execute("""INSERT INTO grade_input_window(term_code,attempt_kind,opens_at,closes_at) VALUES (%s,%s,%s,%s) AS incoming
                  ON DUPLICATE KEY UPDATE opens_at=incoming.opens_at,closes_at=incoming.closes_at""",
               (term, attempt_kind, body.opens_at, body.closes_at))
    db.execute("SELECT * FROM grade_input_window WHERE term_code=%s AND attempt_kind=%s", (term, attempt_kind))
    window = db.fetchone()
    exam.audit(db, admin, "EXAM_GRADE_WINDOW_SAVE", "grade_input_window", window["window_id"])
    return {"data": window}


@router.post("/admin/exam-grade-scales", status_code=201)
def publish_scale(body: ScoreScale, admin: exam.Admin, db: exam.ExamDB):
    db.execute("""INSERT INTO grade_scale(scale_code,version_no,scale_name,value_kind,state)
                  VALUES (%s,%s,%s,%s,'PUBLISHED')""",
               (body.scale_code, body.version_no, body.scale_name, body.value_kind))
    sid = db.lastrowid
    db.executemany("""INSERT INTO gpa_rule(scale_id,min_score,max_score,level_code,comparable_score,gpa,passed)
                      VALUES (%s,%s,%s,%s,%s,%s,%s)""", [
        (sid, row.min_score, row.max_score, None, None, row.gpa, row.passed)
        if isinstance(row, NumericRule) else
        (sid, None, None, row.level_code, row.comparable_score, row.gpa, row.passed)
        for row in body.rules
    ])
    exam.audit(db, admin, "EXAM_GRADE_SCALE_PUBLISH", "grade_scale", sid)
    return {"data": {"scale_id": sid, "state": "PUBLISHED"}}


@router.get("/exam-grade-configuration")
def configuration(account: Account, db: exam.ExamDB):
    if not exam.has_role(db, account, "ADMIN"):
        exam.role_identity(db, account, "TEACHER", "teacher_no")
    db.execute("""SELECT * FROM grade_input_window WHERE attempt_kind IN ('REGULAR','FOLLOW_UP')
                  ORDER BY term_code DESC,attempt_kind""")
    windows = db.fetchall()
    db.execute("""SELECT scale_id,scale_code,version_no,scale_name,value_kind FROM grade_scale
                  WHERE state='PUBLISHED' ORDER BY scale_code,version_no DESC""")
    return {"data": {"windows": windows, "scales": db.fetchall()}}
