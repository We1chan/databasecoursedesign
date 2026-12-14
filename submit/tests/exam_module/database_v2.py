"""Install the production v2 exam schema and fixtures in a disposable MySQL database."""

from contextlib import contextmanager
import os
from pathlib import Path
from uuid import uuid4

import mysql.connector
import pytest

from backend.exam_schema import render_schema


FIXTURES = Path(__file__).with_name("fixtures_v2.sql")


def connection_options():
    keys = ("USER", "PASSWORD", "HOST", "PORT", "SOCKET")
    legacy = any("TEST_DB_" + key in os.environ for key in keys)
    canonical = any("DB_TEST_" + key in os.environ for key in keys)
    prefix = "TEST_DB_" if legacy and not canonical else "DB_TEST_"
    user = os.environ[prefix + "USER"]
    password = os.environ.get(prefix + "PASSWORD", "")
    socket = os.environ.get(prefix + "SOCKET")
    if socket:
        return {"user": user, "password": password, "unix_socket": socket}
    return {
        "user": user, "password": password,
        "host": os.environ.get(prefix + "HOST", "127.0.0.1"),
        "port": int(os.environ.get(prefix + "PORT", "3306")),
    }


def backend_environment(options):
    return {
        "DB_USER": options["user"], "DB_PASSWORD": options["password"],
        "DB_HOST": options.get("host", "127.0.0.1"), "DB_PORT": str(options.get("port", 3306)),
        "DB_SOCKET": options.get("unix_socket", ""),
    }


def connect(options, database=None):
    return mysql.connector.connect(
        **options, database=database, charset="utf8mb4", time_zone="+00:00",
        autocommit=True, connection_timeout=10,
    )


def execute(connection, statement, args=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, args)
        result = cursor.fetchall() if cursor.with_rows else cursor.lastrowid
        while cursor.nextset():
            if cursor.with_rows:
                cursor.fetchall()
        return result


@contextmanager
def sandbox(options):
    database = "exam_test_" + uuid4().hex
    with connect(options) as server:
        execute(server, f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        try:
            with connect(options, database) as connection:
                execute(connection, render_schema())
                execute(connection, FIXTURES.read_text(encoding="utf-8"))
                yield connection
        finally:
            execute(server, f"DROP DATABASE `{database}`")


def seed_accounts(connection, encoded_password, accounts):
    with connection.cursor() as cursor:
        for login, role, student_no, teacher_no in accounts:
            # ck_user_login_identity：没关联学号/工号的学生、教师账号不能设口令，因此登录必然失败
            linked = role == "ADMIN" or (role == "STUDENT" and student_no) or (role == "TEACHER" and teacher_no)
            cursor.execute(
                "INSERT INTO user_account(login_name,role_code,student_no,teacher_no,password_hash) "
                "VALUES (%s,%s,%s,%s,%s)",
                (login, role, student_no, teacher_no, encoded_password if linked else None),
            )


@pytest.fixture
def exam_sandbox(monkeypatch):
    try:
        options = connection_options()
    except KeyError as missing:
        pytest.skip(f"设置 {missing.args[0]} 后运行真实 MySQL 测试")
    for key, value in backend_environment(options).items():
        monkeypatch.setenv(key, value)
    with sandbox(options) as connection:
        monkeypatch.setenv("DB_NAME", connection.database)
        yield connection
