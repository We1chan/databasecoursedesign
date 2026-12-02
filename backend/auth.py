import argparse
import hashlib
import hmac
import os
import secrets
from getpass import getpass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .db import DB, transaction

router = APIRouter()
COOKIE = "course_session"
TTL = 8 * 3600
MIN_NEW_PASSWORD = 8
MAX_NEW_PASSWORD = 64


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


def describe(db, account, token):
    db.execute("SELECT role_code FROM user_role WHERE account_id=%s ORDER BY role_code", (account["account_id"],))
    return {**account, "roles": [r["role_code"] for r in db.fetchall()], "csrf_token": csrf(token),
            "password_policy": {"min_length": MIN_NEW_PASSWORD, "max_length": MAX_NEW_PASSWORD}}


ACCOUNT = """SELECT a.account_id, a.login_name, a.student_no, a.teacher_no,
                    COALESCE(s.student_name,t.teacher_name,a.login_name) AS display_name
             FROM user_account a LEFT JOIN student s ON s.student_no=a.student_no
             LEFT JOIN teacher t ON t.teacher_no=a.teacher_no"""


def current(request: Request, db: DB):
    token = request.cookies.get(COOKIE, "")
    db.execute(ACCOUNT + """ JOIN api_session x ON x.account_id=a.account_id
               WHERE x.token_hash=%s AND x.expires_at>UTC_TIMESTAMP(3) AND a.account_state='ACTIVE'""", (digest(token),))
    account = db.fetchone()
    if not account:
        raise HTTPException(401, "SESSION_REQUIRED")
    if request.method not in ("GET", "HEAD") and not hmac.compare_digest(
        csrf(token).encode(), request.headers.get("X-CSRF-Token", "").encode()
    ):
        raise HTTPException(403, "INVALID_CSRF")
    return account


Account = Annotated[dict, Depends(current)]


def require(permission):
    def check(account: Account, db: DB):
        db.execute("""SELECT 1 FROM user_role ur JOIN role_permission rp USING(role_code)
                      WHERE ur.account_id=%s AND rp.permission_code=%s LIMIT 1""",
                   (account["account_id"], permission))
        if not db.fetchone():
            raise HTTPException(403, "FORBIDDEN")
        return account
    return check


class Login(BaseModel):
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@router.post("/auth/login")
def login(body: Login, db: DB, response: Response):
    db.execute("SELECT account_id,password_hash,account_state FROM user_account WHERE login_name=%s FOR UPDATE",
               (body.login_name,))
    row = db.fetchone()
    valid = matches(body.password, row["password_hash"] if row else DUMMY_HASH)
    if not row or not valid or row["account_state"] != "ACTIVE":
        raise HTTPException(401, "INVALID_CREDENTIALS")
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM api_session WHERE account_id=%s AND expires_at<=UTC_TIMESTAMP(3)", (row["account_id"],))
    db.execute("INSERT INTO api_session VALUES (%s,%s,UTC_TIMESTAMP(3)+INTERVAL 8 HOUR)",
               (digest(token), row["account_id"]))
    db.execute("UPDATE user_account SET last_login_at=UTC_TIMESTAMP(3) WHERE account_id=%s", (row["account_id"],))
    db.execute(ACCOUNT + " WHERE a.account_id=%s", (row["account_id"],))
    response.set_cookie(COOKIE, token, max_age=TTL, httponly=True, samesite="strict",
                        secure=os.getenv("COOKIE_SECURE", "1") != "0", path="/api/v1")
    return {"data": describe(db, db.fetchone(), token)}


@router.get("/auth/me")
def me(account: Account, request: Request, db: DB):
    return {"data": describe(db, account, request.cookies[COOKIE])}


@router.delete("/auth/session")
def logout(account: Account, request: Request, response: Response, db: DB):
    db.execute("DELETE FROM api_session WHERE token_hash=%s", (digest(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE, path="/api/v1")
    return {"data": {"logged_out": True}}


class PasswordChange(BaseModel):
    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=MIN_NEW_PASSWORD, max_length=MAX_NEW_PASSWORD)


@router.patch("/auth/password")
def change_password(body: PasswordChange, account: Account, response: Response, db: DB):
    aid = account["account_id"]
    db.execute("SELECT password_hash FROM user_account WHERE account_id=%s FOR UPDATE", (aid,))
    if not matches(body.old_password, db.fetchone()["password_hash"]):
        raise HTTPException(403, "WRONG_CURRENT_PASSWORD")
    db.execute("UPDATE user_account SET password_hash=%s WHERE account_id=%s", (hash_password(body.new_password), aid))
    db.execute("DELETE FROM api_session WHERE account_id=%s", (aid,))
    db.execute("""INSERT INTO operation_log(actor_id,action_code,target_kind,target_ref,result_code)
                  VALUES (%s,'CHANGE_PASSWORD','user_account',%s,'OK')""", (aid, str(aid)))
    response.delete_cookie(COOKIE, path="/api/v1")
    return {"data": {"logged_out": True}}


def create_account():
    parser = argparse.ArgumentParser(description="创建教务账号并赋予角色")
    parser.add_argument("login_name")
    parser.add_argument("role", choices=("STUDENT", "TEACHER", "ADMIN"))
    parser.add_argument("--identity", help="已有学号或工号")
    args = parser.parse_args()
    if (args.role != "ADMIN") != bool(args.identity):
        parser.error("学生和教师须提供 --identity，管理员无需此项")
    length_hint = f"{MIN_NEW_PASSWORD} 至 {MAX_NEW_PASSWORD} 个字符"
    password = getpass(f"初始密码（{length_hint}）：")
    if not MIN_NEW_PASSWORD <= len(password) <= MAX_NEW_PASSWORD:
        parser.error(f"密码长度应为 {length_hint}")
    with transaction() as db:
        db.execute("""INSERT INTO user_account(login_name,password_hash,student_no,teacher_no)
                      VALUES (%s,%s,%s,%s)""", (args.login_name, hash_password(password),
                      args.identity if args.role == "STUDENT" else None, args.identity if args.role == "TEACHER" else None))
        db.execute("INSERT INTO user_role VALUES (%s,%s)", (db.lastrowid, args.role))


if __name__ == "__main__":
    create_account()
