"""Run the exam HTTP smoke flow against Uvicorn and a disposable MySQL schema."""


from datetime import datetime, time, timedelta
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from backend.auth import hash_password
from backend.exam_common import now
from backend.exam_schema import render_schema
from database import sandbox, script
from db_settings import backend_environment, connection_options


class Http:
    def __init__(self, base):
        self.base = base
        self.requester = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        self.csrf = None

    def call(self, method, path, *, body=None, status=200, code=None, record=True):
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        req = Request(self.base + "/api/v1" + path, data=payload, headers=headers, method=method)
        try:
            response = self.requester.open(req, timeout=4)
        except HTTPError as error:
            response = error
        with response:
            data = json.load(response)
            got = data.get("error", {}).get("code")
            if response.status != status or got != code:
                raise AssertionError(f"{method} {path}: got {response.status} {got}; expected {status} {code}")
        if record:
            print(f"{method} {path} -> {response.status}" + (f" {got}" if got else ""), flush=True)
        return data.get("data")

    def login(self, name, password):
        result = self.call("POST", "/auth/login", body={"login_name": name, "password": password})
        self.csrf = result["csrf_token"]


def run_smoke(cn, stage):
    stamp = now()
    next_monday = stamp.date() + timedelta(days=7 - stamp.weekday())
    start = datetime.combine(next_monday, time(hour=9))
    end = start + timedelta(hours=2)
    begin = next_monday - timedelta(weeks=16)
    password = secrets.token_urlsafe(24)
    encoded = hash_password(password)
    with cn.cursor() as cur:
        cur.execute("DROP VIEW preflight_enrollment_result")
        cur.execute("UPDATE term SET starts_on=%s WHERE term_code='2026-2027-1'", (begin,))
        for login, role, teacher, student in (
            ("exam-wire-teacher-a", "TEACHER", "T-A", None), ("exam-wire-teacher-b", "TEACHER", "T-B", None),
            ("exam-wire-student", "STUDENT", None, "S1"), ("exam-wire-admin", "ADMIN", None, None),
        ):
            cur.execute("""INSERT INTO user_account(login_name,password_hash,teacher_no,student_no)
                           VALUES (%s,%s,%s,%s)""", (login, encoded, teacher, student))
            cur.execute("INSERT INTO user_role VALUES (%s,%s)", (cur.lastrowid, role))

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ | backend_environment(connection_options())
    env.update(DB_NAME=cn.database, COOKIE_SECURE="0", PYTHONDONTWRITEBYTECODE="1")
    with (stage / "uvicorn-smoke.log").open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", "-m", "uvicorn", "backend.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            guest = Http(base)
            deadline = monotonic() + 20
            while process.poll() is None and monotonic() < deadline:
                try:
                    if guest.call("GET", "/health", record=False)["connected"] == 1:
                        break
                except URLError:
                    sleep(0.2)
            else:
                raise RuntimeError("The test Uvicorn process did not come up")
            print("Uvicorn entrypoint backend.main:app running on loopback", flush=True)
            guest.call("GET", "/me/exams", status=401, code="SESSION_REQUIRED")
            a, b, s, admin = (Http(base) for _ in range(4))
            for client, name in ((a, "teacher-a"), (b, "teacher-b"), (s, "student"), (admin, "admin")):
                client.login("exam-wire-" + name, password)

            schedule = "/teacher/exam-courses/DB26/schedule"
            draft = {"term": "2026-2027-1", "exam_period": "FINAL", "attempt_kind": "REGULAR"}
            date = {"starts_at": start.isoformat(), "ends_at": end.isoformat()}
            rooms = [{"enrollment_id": 1, "room_code": "A101"}, {"enrollment_id": 2, "room_code": "A101"}]
            a.call("PUT", schedule, body=draft | {"time": date,
                   "assignments": [rooms[0], rooms[1] | {"room_code": "MISSING"}]}, status=409, code="DATA_CONFLICT")
            with cn.cursor() as cur:
                cur.execute("SELECT (SELECT COUNT(*) FROM exam), (SELECT COUNT(*) FROM exam_candidate)")
                assert cur.fetchone() == (0, 0)
            print("MySQL assertion: the failed batch left zero exam and candidate rows", flush=True)

            eid = a.call("PUT", schedule, body=draft | {"time": date, "assignments": rooms})["exam_id"]
            assert b.call("PUT", schedule, body=draft | {
                "assignments": [{"enrollment_id": 3, "room_code": "A102"}],
            })["exam_id"] == eid
            a.call("GET", "/teacher/exam-courses/DB26/roster?term=2026-2027-1&exam_period=FINAL")
            admin.call("POST", f"/admin/exams/{eid}/publish", status=409, code="EXAM_ROOM_WITHOUT_INVIGILATOR")
            admin.call("PUT", f"/admin/exams/{eid}/invigilators", body={
                "assignments": [{"teacher_no": "T-C", "room_code": "A101"}, {"teacher_no": "T-B", "room_code": "A102"}],
            })
            admin.call("POST", f"/admin/exams/{eid}/publish")
            assert [(row["exam_id"],row["room_code"]) for row in s.call("GET", "/me/exams")] == [(eid, "A101")]
            s.call("POST", f"/me/exams/{eid}/deferrals", body={"reason": "测试请假", "evidence_ref": "fixture/medical"},
                   status=201)
            a.call("GET", "/admin/exam-deferrals", status=403, code="FORBIDDEN")
            admin.call("PATCH", "/admin/exam-deferrals/1/FINAL", body={"state": "APPROVED"})
            sid = admin.call("POST", "/admin/exam-grade-scales", status=201, body={
                "scale_code": "WIRE", "version_no": 1, "scale_name": "接口实测", "value_kind": "NUMERIC",
                "rules": [{"min_score": 0, "max_score": 100, "gpa": 0, "passed": False}],
            })["scale_id"]
            admin.call("PUT", "/admin/exam-grade-windows/2026-2027-1/REGULAR", body={
                "opens_at": (end + timedelta(hours=1)).isoformat(),
                "closes_at": (end + timedelta(days=1)).isoformat(),
            })
            a.call("PUT", f"/teacher/exams/{eid}/grade-sheet", body={"scale_id": sid})
            b.call("PUT", f"/teacher/exams/{eid}/grades/2", body={"total_score": 85},
                   status=403, code="EXAM_GRADE_NOT_OWN_STUDENT")
            a.call("PUT", f"/teacher/exams/{eid}/grades/2", body={"total_score": 85},
                   status=409, code="EXAM_GRADE_WINDOW_CLOSED")
            with cn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM grade")
                assert cur.fetchone() == (0,)
            print("MySQL assertion: the rejected grade writes left zero grade rows", flush=True)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=12)
    print("Uvicorn TCP smoke passed and the owned test process stopped.", flush=True)


def main():
    with TemporaryDirectory(prefix="exam-http-smoke-") as directory:
        stage = Path(directory)
        install = stage / "exam-schema.sql"
        install.write_text(render_schema(), encoding="utf-8")
        try:
            with sandbox(schema=install) as cn:
                script(cn, Path(__file__).with_name("fixtures.sql").read_text(encoding="utf-8"))
                run_smoke(cn, stage)
        except Exception:
            log = stage / "uvicorn-smoke.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
