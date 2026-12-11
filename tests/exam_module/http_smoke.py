"""Run the v2 exam HTTP smoke flow against Uvicorn and a disposable MySQL schema."""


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
from exam_module.database_v2 import backend_environment, connection_options, execute, sandbox, seed_accounts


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


def run_smoke(cn, stage, options):
    stamp = now()
    next_monday = stamp.date() + timedelta(days=7 - stamp.weekday())
    start = datetime.combine(next_monday, time(hour=9))
    end = start + timedelta(hours=2)
    begin = next_monday - timedelta(weeks=16)
    password = secrets.token_urlsafe(24)
    execute(cn, "UPDATE term SET start_date=%s WHERE term_code='2026-2027-1'", (begin,))
    seed_accounts(cn, hash_password(password), (
        ("exam-wire-teacher-a", "TEACHER", None, "T-A"),
        ("exam-wire-teacher-b", "TEACHER", None, "T-B"),
        ("exam-wire-student", "STUDENT", "S1", None),
        ("exam-wire-admin", "ADMIN", None, None),
    ))

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ | backend_environment(options)
    env.update(DB_NAME=cn.database, COOKIE_SECURE="0", PYTHONDONTWRITEBYTECODE="1")
    with (stage / "uvicorn-smoke.log").open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", "-m", "uvicorn", "backend.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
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
            window_path = "/admin/exam-grade-windows/2026-2027-1/REGULAR"
            closes = (stamp + timedelta(days=1)).isoformat()
            admin.call("PUT", window_path, body={
                "opens_at": (stamp + timedelta(hours=1)).isoformat(), "closes_at": closes,
            })
            a.call("PUT", f"/teacher/exams/{eid}/grade-sheet", body={"scale_id": sid},
                   status=409, code="EXAM_NOT_FINISHED")
            assert execute(cn, "SELECT COUNT(*) FROM grade_sheet WHERE exam_id=%s", (eid,)) == [(0,)]

            past = draft | {"exam_period": "MIDTERM"}
            past_time = {"starts_at": (stamp - timedelta(hours=3)).isoformat(),
                         "ends_at": (stamp - timedelta(hours=1)).isoformat()}
            finished = a.call("PUT", schedule, body=past | {"time": past_time, "assignments": rooms})["exam_id"]
            assert b.call("PUT", schedule, body=past | {
                "assignments": [{"enrollment_id": 3, "room_code": "A102"}],
            })["exam_id"] == finished
            admin.call("PUT", f"/admin/exams/{finished}/invigilators", body={"assignments": [
                {"teacher_no": "T-C", "room_code": "A101"}, {"teacher_no": "T-B", "room_code": "A102"},
            ]})
            admin.call("POST", f"/admin/exams/{finished}/publish")
            a.call("PUT", f"/teacher/exams/{finished}/grade-sheet", body={"scale_id": sid})
            b.call("PUT", f"/teacher/exams/{finished}/grades/2", body={"total_score": 85},
                   status=403, code="EXAM_GRADE_NOT_OWN_STUDENT")
            a.call("PUT", f"/teacher/exams/{finished}/grades/2", body={"total_score": 85},
                   status=409, code="EXAM_GRADE_WINDOW_CLOSED")
            assert execute(cn, "SELECT COUNT(*) FROM grade") == [(0,)]
            print("MySQL assertion: the rejected grade writes left zero grade rows", flush=True)

            admin.call("PUT", window_path, body={
                "opens_at": (stamp - timedelta(minutes=30)).isoformat(), "closes_at": closes,
            })
            for teacher, enrollment, score in ((a, 1, 85), (a, 2, 76), (b, 3, 88)):
                teacher.call("PUT", f"/teacher/exams/{finished}/grades/{enrollment}", body={"total_score": score})
            assert s.call("GET", "/me/exam-grades") == []
            assert b.call("POST", f"/teacher/exams/{finished}/grade-sheet/submit")["state"] == "PUBLISHED"
            assert [(row["exam_id"], row["total_score"]) for row in s.call("GET", "/me/exam-grades")] == [(finished, 85)]
            print("MySQL and HTTP assertion: teacher submission published the complete sheet", flush=True)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=12)
    print("Uvicorn TCP smoke passed and the owned test process stopped.", flush=True)


def main():
    with TemporaryDirectory(prefix="exam-http-smoke-") as directory:
        stage = Path(directory)
        options = connection_options()
        try:
            with sandbox(options) as cn:
                run_smoke(cn, stage, options)
        except Exception:
            log = stage / "uvicorn-smoke.log"
            if log.is_file():
                print(log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
