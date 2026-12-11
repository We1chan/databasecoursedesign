import argparse
import hashlib
import hmac
import os
import secrets
from getpass import getpass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pymysql import IntegrityError

from .db import DB, transaction

router = APIRouter()
COOKIE = "course_session"
COOKIE_PATH = "/api/v1"
TTL = 8 * 3600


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
                    JOIN exam_account_credential c ON c.account_id=a.account_id"""
ACTIVE_ACCOUNT = """a.account_state='ACTIVE' AND (
                       (a.role_code='ADMIN' AND a.student_no IS NULL AND a.teacher_no IS NULL)
                       OR (a.role_code='STUDENT' AND s.student_no IS NOT NULL AND a.teacher_no IS NULL)
                       OR (a.role_code='TEACHER' AND t.is_active=1 AND a.student_no IS NULL)
                   )"""


def describe(account, token):
    return {
        "account_id": account["account_id"],
        "login_name": account["login_name"],
        "student_no": account["student_no"],
        "teacher_no": account["teacher_no"],
        "display_name": account["display_name"],
        "roles": [account["role_code"]],
        "csrf_token": csrf(token),
    }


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


class Login(BaseModel):
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@router.post("/auth/login")
def login(body: Login, db: DB, response: Response):
    db.execute(f"""SELECT {ACCOUNT_FIELDS},c.password_hash FROM {ACCOUNT_SOURCE}
                   WHERE a.login_name=%s AND {ACTIVE_ACCOUNT} FOR UPDATE OF a,c""", (body.login_name,))
    account = db.fetchone()
    valid = matches(body.password, account["password_hash"] if account else DUMMY_HASH)
    if not account or not valid:
        raise HTTPException(401, "INVALID_CREDENTIALS")

    account_id = account["account_id"]
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM api_session WHERE account_id=%s AND expires_at<=UTC_TIMESTAMP(3)", (account_id,))
    db.execute("""INSERT INTO api_session(token_hash,account_id,expires_at)
                  VALUES (%s,%s,UTC_TIMESTAMP(3)+INTERVAL %s SECOND)""", (digest(token), account_id, TTL))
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


class PasswordChange(BaseModel):
    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


@router.patch("/auth/password")
def change_password(body: PasswordChange, account: Account, response: Response, db: DB):
    aid = account["account_id"]
    # Match login's account-then-credential locking order before writing the audit row.
    db.execute("SELECT account_id FROM user_account WHERE account_id=%s AND account_state='ACTIVE' FOR UPDATE", (aid,))
    if db.fetchone() is None:
        raise HTTPException(401, "SESSION_REQUIRED")
    db.execute("SELECT password_hash FROM exam_account_credential WHERE account_id=%s FOR UPDATE", (aid,))
    credential = db.fetchone()
    if credential is None or not matches(body.old_password, credential["password_hash"]):
        raise HTTPException(403, "WRONG_CURRENT_PASSWORD")

    db.execute("UPDATE exam_account_credential SET password_hash=%s WHERE account_id=%s",
               (hash_password(body.new_password), aid))
    db.execute("DELETE FROM api_session WHERE account_id=%s", (aid,))
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,'CHANGE_PASSWORD','user_account',%s,'OK')""", (aid, str(aid)))
    response.delete_cookie(COOKIE, **cookie_options())
    return {"data": {"logged_out": True}}


def provision_account(login_name, role, identity, password_hash):
    student_no = identity if role == "STUDENT" else None
    teacher_no = identity if role == "TEACHER" else None
    with transaction() as db:
        db.execute("""SELECT account_id,role_code,student_no,teacher_no
                      FROM user_account WHERE login_name=%s FOR UPDATE""", (login_name,))
        account = db.fetchone()
        if account is None:
            db.execute("""INSERT INTO user_account(login_name,role_code,student_no,teacher_no)
                          VALUES (%s,%s,%s,%s)""", (login_name, role, student_no, teacher_no))
            account_id = db.lastrowid
        else:
            if (account["role_code"], account["student_no"], account["teacher_no"]) != (role, student_no, teacher_no):
                raise ValueError("已有账号的角色或身份与参数不一致")
            account_id = account["account_id"]
            db.execute("SELECT 1 FROM exam_account_credential WHERE account_id=%s", (account_id,))
            if db.fetchone():
                raise ValueError("账号已设置密码，请登录后使用修改密码接口")

        db.execute("INSERT INTO exam_account_credential(account_id,password_hash) VALUES (%s,%s)",
                   (account_id, password_hash))


def create_account():
    parser = argparse.ArgumentParser(description="为 v2 教务账号设置考试服务的登录凭据，也可创建新账号")
    parser.add_argument("login_name")
    parser.add_argument("role", choices=("STUDENT", "TEACHER", "ADMIN"))
    parser.add_argument("--identity", help="已有学号或工号")
    args = parser.parse_args()
    if not 1 <= len(args.login_name) <= 64 or not args.login_name.strip():
        parser.error("登录名须包含非空白内容，且长度不超过 64 字符")
    if (args.role != "ADMIN") != bool(args.identity):
        parser.error("学生和教师须提供 --identity，管理员无需此项")
    if args.identity and len(args.identity) > (10 if args.role == "STUDENT" else 20):
        parser.error("学号长度不得超过 10 字符，工号长度不得超过 20 字符")

    password = getpass("初始密码（12 至 256 字符）：")
    if not 12 <= len(password) <= 256:
        parser.error("密码长度应为 12 至 256 字符")
    try:
        provision_account(args.login_name, args.role, args.identity, hash_password(password))
    except ValueError as error:
        parser.error(str(error))
    except IntegrityError:
        parser.error("账号或身份已被占用，或者学号或工号不存在")


if __name__ == "__main__":
    create_account()
