"""从仓库根目录运行 python -m tests.bench_selection，在独立测试库压测选课 HTTP 接口。"""

import asyncio
from collections import Counter
from contextlib import contextmanager
from math import ceil
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from time import perf_counter, sleep
from uuid import uuid4

import httpx2
import pymysql

from backend.auth import csrf, digest


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def benchmark_database():
    db = pymysql.connect(host=os.getenv("TEST_DB_HOST", "127.0.0.1"), port=int(os.getenv("TEST_DB_PORT", "3306")),
                         user=os.environ["TEST_DB_USER"], password=os.getenv("TEST_DB_PASSWORD", ""), autocommit=True)
    name = "backend_bench_" + uuid4().hex
    try:
        with db.cursor() as cursor:
            cursor.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
        try:
            db.select_db(name)
            with db.cursor() as cursor:
                for filename in ("sql/02-schema.sql", "sql/03-backend-access.sql", "sql/04-schedule-break.sql",
                                 "sql/05-campus-periods.sql", "sql/07-campus-lunch-break.sql", "backend/demo.sql"):
                    lines = (ROOT / filename).read_text(encoding="utf-8").splitlines()
                    for stmt in "\n".join(line for line in lines if not line.lstrip().startswith("--")).split(";"):
                        if stmt.strip():
                            cursor.execute(stmt)
            yield db, name
        finally:
            with db.cursor() as cursor:
                cursor.execute(f"DROP DATABASE `{name}`")
    finally:
        db.close()


def prepare(cursor, n):
    ids = [f"L{i:04d}" for i in range(n)]
    tokens = [secrets.token_urlsafe(32) for _ in ids]
    cursor.executemany("""INSERT INTO student(student_no,class_no,batch_id,student_name,admitted_on)
                          VALUES (%s,'C1',1,%s,'2026-09-01')""", [(s, s) for s in ids])
    cursor.executemany("""INSERT INTO user_account(account_id,login_name,student_no,password_hash)
                          VALUES (%s,%s,%s,'already_authenticated')""", [(i, s, s) for i, s in enumerate(ids, 1)])
    cursor.executemany("INSERT INTO user_role VALUES (%s,'STUDENT')", [(i,) for i in range(1, n+1)])
    cursor.executemany("INSERT INTO api_session VALUES (%s,%s,UTC_TIMESTAMP()+INTERVAL 1 HOUR)",
                       [(digest(t), i) for i, t in enumerate(tokens, 1)])
    cursor.execute("""INSERT INTO selection_round(term_code,round_name,round_kind,starts_at,ends_at,state)
                      VALUES ('2026-FALL','Bench','MAIN',UTC_TIMESTAMP()-INTERVAL 1 HOUR,
                              UTC_TIMESTAMP()+INTERVAL 1 HOUR,'OPEN')""")
    cursor.execute("INSERT INTO round_section VALUES (1,1)")
    return tokens


@contextmanager
def serve(name):
    env = os.environ.copy()
    for key, default in (("HOST","127.0.0.1"), ("PORT","3306"), ("PASSWORD",""), ("USER","")):
        env["DB_" + key] = os.environ.get("TEST_DB_" + key, default)
    env.update(DB_NAME=name, COOKIE_SECURE="0")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/api/v1/"
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port),
                               "--no-access-log"], cwd=ROOT, env=env)
    try:
        for _ in range(50):
            if server.poll() is not None:
                raise RuntimeError("Uvicorn 已退出")
            try:
                if httpx2.get(url + "health", trust_env=False, timeout=2).status_code == 200:
                    break
            except httpx2.TransportError:
                pass
            sleep(0.2)
        else:
            raise RuntimeError("等待健康检查超时")
        yield url
    finally:
        server.terminate()
        server.wait(timeout=15)


async def burst(url, tokens):
    gate = asyncio.Event()
    limits = httpx2.Limits(max_connections=len(tokens), max_keepalive_connections=0)
    async with httpx2.AsyncClient(base_url=url, trust_env=False, timeout=50, limits=limits) as client:
        async def choose(token):
            await gate.wait()
            started = perf_counter()
            try:
                response = await client.put("selection/rounds/1/sections/1/enrollment", json={"action": "SELECT"},
                                            headers={"Cookie": "course_session=" + token, "X-CSRF-Token": csrf(token)})
                status = f"{response.status_code}:{response.json().get('error', {}).get('code', 'OK')}"
            except httpx2.TransportError as exc:
                status = type(exc).__name__
            return status, perf_counter() - started

        tasks = [asyncio.create_task(choose(token)) for token in tokens]
        await asyncio.sleep(0)
        started = perf_counter()
        gate.set()
        results = await asyncio.gather(*tasks)
        return results, perf_counter() - started


def main():
    ok = True
    with benchmark_database() as (db, name), db.cursor() as cursor:
        tokens = prepare(cursor, 500)
        with serve(name) as url:
            for n, capacity in [(50, 10), (200, 40), (500, 100)]:
                cursor.execute("DELETE FROM enroll_log")
                cursor.execute("DELETE FROM enrollment")
                cursor.execute("UPDATE section SET capacity=%s,enrolled_count=0 WHERE section_id=1", (capacity,))
                results, elapsed = asyncio.run(burst(url, tokens[:n]))
                cursor.execute("""SELECT enrolled_count,(SELECT COUNT(DISTINCT student_no) FROM enrollment WHERE state='ENROLLED'),
                                         (SELECT COUNT(*) FROM enroll_log) FROM section WHERE section_id=1""")
                counts = cursor.fetchone()
                statuses = Counter(status for status, _ in results)
                p95 = sorted(t for _, t in results)[ceil(0.95*n)-1]
                print(f"requests={n} capacity={capacity} responses={dict(statuses)} db={counts} elapsed={elapsed:.3f}s p95={p95:.3f}s", flush=True)
                ok &= counts == (capacity, capacity, capacity) and statuses == {"200:OK": capacity, "409:SECTION_FULL": n-capacity}
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
