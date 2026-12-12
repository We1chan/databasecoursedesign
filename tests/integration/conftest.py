import importlib.util
import os
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from backend.auth import hash_password, provision_account
from backend.db import transaction
from backend.main import app

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "example-test-password"

spec = importlib.util.spec_from_file_location(
    "course_management_verify", ROOT / "tests/course_management/run_verify.py"
)
course_management = importlib.util.module_from_spec(spec)
spec.loader.exec_module(course_management)


@pytest.fixture
def database(monkeypatch):
    name = f"accounts_thesis_{uuid4().hex}"
    password = os.environ.get("DB_TEST_PASSWORD", "devpass123")
    host, port = os.getenv("DB_TEST_HOST", "127.0.0.1"), int(os.getenv("DB_TEST_PORT", "13306"))
    user = os.getenv("DB_TEST_USER", "root")
    container = os.getenv("DB_TEST_CONTAINER", "dbcd-mysql8") or None
    runner = course_management.MySQLRunner(container, host, port, user, password, name)
    for variable, value in {
        "DB_HOST": host, "DB_PORT": str(port), "DB_USER": user, "DB_PASSWORD": password,
        "DB_NAME": name, "DB_SOCKET": "",
    }.items():
        monkeypatch.setenv(variable, value)

    runner.must_ok(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci", use_db=False)
    try:
        for filename in [*course_management.SQL_FILES, "tests/integration/fixtures.sql"]:
            runner.load_file(ROOT / filename)
        encoded = hash_password(PASSWORD)
        with transaction() as db:
            for login, role, identity in (
                ("jw_admin", "ADMIN", None), ("S1", "STUDENT", "S1"), ("S2", "STUDENT", "S2"),
                ("T1", "TEACHER", "T1"), ("T2", "TEACHER", "T2"), ("T3", "TEACHER", "T3"),
            ):
                provision_account(db, login, role, identity, encoded)
        yield
    finally:
        runner.must_ok(f"DROP DATABASE `{name}`", use_db=False)


@pytest.fixture
def client(database):
    with ExitStack() as stack:
        def open_client(identity=None, password=PASSWORD):
            browser = stack.enter_context(TestClient(app, base_url="https://testserver"))
            if identity:
                response = browser.post("/api/v1/auth/login", json={"login_name": identity, "password": password})
                assert response.status_code == 200, response.text
                browser.headers["X-CSRF-Token"] = response.json()["data"]["csrf_token"]
            return browser
        yield open_client


@pytest.fixture
def redis_store(database):
    with Redis.from_url(os.environ["GRADUATION_REDIS_URL"], socket_connect_timeout=2, socket_timeout=2) as store:
        assert store.ping()
        try:
            yield store
        finally:
            keys = list(store.scan_iter(match=f"graduation:{os.environ['DB_NAME']}:*"))
            if keys:
                store.delete(*keys)
