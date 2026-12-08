import os
from contextlib import contextmanager
from typing import Annotated

import pymysql
from fastapi import Depends
from pymysql.cursors import DictCursor


@contextmanager
def transaction():
    connection = pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"), port=int(os.getenv("DB_PORT", "3306")),
        unix_socket=os.getenv("DB_SOCKET") or None,
        user=os.environ["DB_USER"], password=os.getenv("DB_PASSWORD", ""),
        database=os.environ["DB_NAME"], charset="utf8mb4", cursorclass=DictCursor,
        connect_timeout=4, init_command="SET time_zone = '+00:00', SESSION transaction_isolation = 'READ-COMMITTED'",
    )
    try:
        with connection.cursor() as cursor:
            yield cursor
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def request_db():
    with transaction() as cursor:
        yield cursor


DB = Annotated[
    DictCursor,
    Depends(request_db, scope="function", max_concurrency=int(os.getenv("DB_MAX_CONCURRENT", "24"))),
]
