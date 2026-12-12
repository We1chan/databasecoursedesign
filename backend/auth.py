import argparse
import hashlib
import hmac
import os
import secrets
from getpass import getpass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from pymysql import IntegrityError

from .db import DB, transaction

router = APIRouter(tags=["账号"])
COOKIE = "course_session"
COOKIE_PATH = "/api/v1"
TTL = 8 * 3600
LoginName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=256)]


def digest(value):
    return hashlib.sha256(value.encode()).digest()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"scrypt1${salt}${key.hex()}"


DUMMY_HASH = hash_password(secrets.token_hex(32))


def matches(password, encoded):
    try:
        version, salt, _ = encoded.split("$")
        return version == "scrypt1" and hmac.compare_digest(hash_password(password, salt), encoded)
    except ValueError:
        return False


def csrf(token):
    return digest("csrf/" + token).hex()


ACCOUNT_FIELDS = """a.account_id, a.login_name, a.role_code, a.student_no, a.teacher_no,
                    COALESCE(s.student_name,t.teacher_name,a.login_name) AS display_name"""
ACCOUNT_SOURCE = """user_account a
                    LEFT JOIN student s ON s.student_no=a.student_no
                    LEFT JOIN teacher t ON t.teacher_no=a.teacher_no
                    LEFT JOIN exam_account_credential c ON c.account_id=a.account_id"""
ACTIVE_ACCOUNT = """a.account_state='ACTIVE'
                    AND COALESCE(a.password_hash, c.password_hash) IS NOT NULL
                    AND (
                        (a.role_code='ADMIN' AND a.student_no IS NULL AND a.teacher_no IS NULL)
                        OR (a.role_code='STUDENT' AND s.student_no IS NOT NULL AND a.teacher_no IS NULL)
                        OR (a.role_code='TEACHER' AND t.is_active=1 AND a.student_no IS NULL)
                    )"""
STUDENT_FIELDS = """a.account_id,a.login_name,a.student_no,s.student_name,a.account_state,a.last_login_at,
                    (a.password_hash IS NOT NULL OR c.password_hash IS NOT NULL) AS has_password"""


def describe(account, token):
    return {**account, "roles": [account["role_code"]], "csrf_token": csrf(token)}


def cookie_options():
    return {"httponly": True, "samesite": "strict",
            "secure": os.getenv("COOKIE_SECURE", "1") != "0", "path": COOKIE_PATH}


def current(request: Request, db: DB):
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "SESSION_REQUIRED")
    db.execute(f"""SELECT {ACCOUNT_FIELDS} FROM {ACCOUNT_SOURCE}
                   JOIN api_session x ON x.account_id=a.account_id
                   WHERE x.token_hash=%s AND x.expires_at>UTC_TIMESTAMP(3) AND {ACTIVE_ACCOUNT}""",
               (digest(token),))
    account = db.fetchone()
    if account is None:
        raise HTTPException(401, "SESSION_REQUIRED")
    if request.method not in ("GET", "HEAD") and not hmac.compare_digest(
        csrf(token).encode(), request.headers.get("X-CSRF-Token", "").encode()
    ):
        raise HTTPException(403, "INVALID_CSRF")
    return account


Account = Annotated[dict, Depends(current)]


def require_role(role):
    def check(account: Account):
        if account["role_code"] != role:
            raise HTTPException(403, "FORBIDDEN")
        return account
    return check


Admin = Annotated[dict, Depends(require_role("ADMIN"))]


class Login(BaseModel):
    login_name: LoginName
    password: SecretStr = Field(min_length=1, max_length=256)


@router.post("/auth/login")
def login(body: Login, db: DB, response: Response):
    db.execute(f"""SELECT {ACCOUNT_FIELDS},COALESCE(a.password_hash,c.password_hash) AS password_hash
                   FROM {ACCOUNT_SOURCE}
                   WHERE a.login_name=%s AND {ACTIVE_ACCOUNT} FOR UPDATE OF a""", (body.login_name,))
    account = db.fetchone()
    valid = matches(body.password.get_secret_value(), account.pop("password_hash") if account else DUMMY_HASH)
    if not account or not valid:
        raise HTTPException(401, "INVALID_CREDENTIALS")

    account_id = account["account_id"]
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM api_session WHERE account_id=%s AND expires_at<=UTC_TIMESTAMP(3)", (account_id,))
    db.execute("""INSERT INTO api_session(token_hash,account_id,expires_at)
                  VALUES (%s,%s,UTC_TIMESTAMP(3)+INTERVAL %s SECOND)""", (digest(token), account_id, TTL))
    db.execute("UPDATE user_account SET last_login_at=UTC_TIMESTAMP(3) WHERE account_id=%s", (account_id,))
    response.set_cookie(COOKIE, token, max_age=TTL, **cookie_options())
    return {"data": describe(account, token)}


@router.get("/auth/me")
def me(account: Account, request: Request):
    return {"data": describe(account, request.cookies[COOKIE])}


@router.delete("/auth/session")
def logout(account: Account, request: Request, response: Response, db: DB):
    db.execute("DELETE FROM api_session WHERE token_hash=%s", (digest(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE, **cookie_options())
    return {"data": {"logged_out": True}}


def log_account_action(db, actor_id, action, account_id):
    db.execute("""INSERT INTO account_operation_log(actor_id,target_account_id,action_code)
                  VALUES (%s,%s,%s)""", (actor_id, account_id, action))


class PasswordChange(BaseModel):
    old_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: NewPassword


@router.patch("/auth/password")
def change_password(body: PasswordChange, account: Account, request: Request, response: Response, db: DB):
    account_id = account["account_id"]
    db.execute("""SELECT password_hash FROM user_account
                  WHERE account_id=%s AND account_state='ACTIVE' FOR UPDATE""", (account_id,))
    row = db.fetchone()
    db.execute("""SELECT password_hash FROM exam_account_credential
                  WHERE account_id=%s FOR UPDATE""", (account_id,))
    cred = db.fetchone()
    db.execute("""SELECT 1 FROM api_session WHERE token_hash=%s AND account_id=%s
                  AND expires_at>UTC_TIMESTAMP(3)""", (digest(request.cookies[COOKIE]), account_id))
    effective_hash = (row["password_hash"] if row and row["password_hash"] is not None else None) or (
        cred["password_hash"] if cred else None
    )
    if not row or effective_hash is None or not db.fetchone():
        raise HTTPException(401, "SESSION_REQUIRED")
    if not matches(body.old_password.get_secret_value(), effective_hash):
        raise HTTPException(403, "WRONG_CURRENT_PASSWORD")

    new_hash = hash_password(body.new_password.get_secret_value())
    db.execute("UPDATE user_account SET password_hash=%s WHERE account_id=%s", (new_hash, account_id))
    if cred is not None:
        db.execute("UPDATE exam_account_credential SET password_hash=%s WHERE account_id=%s",
                   (new_hash, account_id))
    db.execute("DELETE FROM api_session WHERE account_id=%s", (account_id,))
    log_account_action(db, account_id, "CHANGE_PASSWORD", account_id)
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,'CHANGE_PASSWORD','user_account',%s,'OK')""", (account_id, str(account_id)))
    response.delete_cookie(COOKIE, **cookie_options())
    return {"data": {"logged_out": True}}


def provision_account(db, login_name, role, identity, password_hash):
    student_no = identity if role == "STUDENT" else None
    teacher_no = identity if role == "TEACHER" else None
    db.execute("""SELECT a.account_id,a.role_code,a.student_no,a.teacher_no,
                         (a.password_hash IS NOT NULL OR c.password_hash IS NOT NULL) AS has_password
                  FROM user_account a
                  LEFT JOIN exam_account_credential c ON c.account_id=a.account_id
                  WHERE a.login_name=%s FOR UPDATE OF a""", (login_name,))
    account = db.fetchone()
    if account is None:
        db.execute("""INSERT INTO user_account(login_name,role_code,student_no,teacher_no,password_hash)
                      VALUES (%s,%s,%s,%s,%s)""", (login_name, role, student_no, teacher_no, password_hash))
        return db.lastrowid

    if (account["role_code"], account["student_no"], account["teacher_no"]) != (role, student_no, teacher_no):
        raise ValueError("ACCOUNT_IDENTITY_MISMATCH")
    if account["has_password"]:
        raise ValueError("ACCOUNT_ALREADY_PROVISIONED")
    db.execute("UPDATE user_account SET password_hash=%s WHERE account_id=%s", (password_hash, account["account_id"]))
    return account["account_id"]


def student_account(db, account_id, *, lock=False):
    sql = f"""SELECT {STUDENT_FIELDS} FROM user_account a
              JOIN student s USING(student_no)
              LEFT JOIN exam_account_credential c ON c.account_id=a.account_id
              WHERE a.account_id=%s AND a.role_code='STUDENT'"""
    db.execute(sql + (" FOR UPDATE OF a" if lock else ""), (account_id,))
    row = db.fetchone()
    if row is None:
        raise HTTPException(404, "STUDENT_ACCOUNT_NOT_FOUND")
    return row


@router.get("/admin/student-accounts")
def list_student_accounts(account: Admin, db: DB, student_no: str | None = None,
                          limit: Annotated[int, Field(ge=1, le=200)] = 50,
                          after_id: Annotated[int, Field(ge=0)] = 0):
    db.execute(f"""SELECT {STUDENT_FIELDS} FROM user_account a
                   JOIN student s USING(student_no)
                   LEFT JOIN exam_account_credential c ON c.account_id=a.account_id
                   WHERE a.role_code='STUDENT' AND a.account_id>%s
                     AND (%s IS NULL OR a.student_no=%s)
                   ORDER BY a.account_id LIMIT %s""", (after_id, student_no, student_no, limit))
    return {"data": db.fetchall()}


class StudentAccountCreate(BaseModel):
    login_name: LoginName
    student_no: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)]
    password: NewPassword


@router.post("/admin/student-accounts", status_code=201)
def create_student_account(body: StudentAccountCreate, account: Admin, db: DB):
    db.execute("SELECT student_no FROM student WHERE student_no=%s", (body.student_no,))
    student = db.fetchone()
    if not student:
        raise HTTPException(404, "STUDENT_NOT_FOUND")
    try:
        account_id = provision_account(db, body.login_name, "STUDENT", student["student_no"],
                                       hash_password(body.password.get_secret_value()))
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    log_account_action(db, account["account_id"], "CREATE_STUDENT_ACCOUNT", account_id)
    return {"data": student_account(db, account_id)}


class StudentAccountState(BaseModel):
    state: Literal["ACTIVE", "LOCKED"]


@router.patch("/admin/student-accounts/{account_id}/state")
def change_student_state(account_id: int, body: StudentAccountState, account: Admin, db: DB):
    row = student_account(db, account_id, lock=True)
    if row["account_state"] == "DISABLED":
        raise HTTPException(409, "ACCOUNT_DISABLED")
    if row["account_state"] != body.state:
        db.execute("UPDATE user_account SET account_state=%s WHERE account_id=%s", (body.state, account_id))
        db.execute("DELETE FROM api_session WHERE account_id=%s", (account_id,))
        action = "LOCK_STUDENT_ACCOUNT" if body.state == "LOCKED" else "UNLOCK_STUDENT_ACCOUNT"
        log_account_action(db, account["account_id"], action, account_id)
    return {"data": {**row, "account_state": body.state}}


def create_account():
    parser = argparse.ArgumentParser(description="创建教务账号或为已有的公共账号设置初始密码")
    parser.add_argument("login_name")
    parser.add_argument("role", choices=("STUDENT", "TEACHER", "ADMIN"))
    parser.add_argument("--identity", help="已有学号或工号")
    args = parser.parse_args()
    login_name = args.login_name.strip()
    if not 1 <= len(login_name) <= 64:
        parser.error("登录名须包含 1 至 64 个字符")
    if (args.role != "ADMIN") != bool(args.identity):
        parser.error("学生和教师须提供 --identity，管理员无需此项")
    if args.identity and len(args.identity) > (10 if args.role == "STUDENT" else 20):
        parser.error("学号长度不得超过 10 字符，工号长度不得超过 20 字符")

    password = getpass("初始密码（12 至 256 字符）：")
    if not 12 <= len(password) <= 256:
        parser.error("密码长度应为 12 至 256 字符")
    try:
        with transaction() as db:
            provision_account(db, login_name, args.role, args.identity, hash_password(password))
    except ValueError as error:
        parser.error(str(error))
    except IntegrityError:
        parser.error("账号或身份已被占用，或者学号或工号不存在")


if __name__ == "__main__":
    create_account()
