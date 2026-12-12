from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymysql import IntegrityError, OperationalError
from redis.exceptions import RedisError

from . import auth, exam_deferrals, exam_schedule, exams, graduation
from .db import DB

app = FastAPI(title="教务系统 API", version="2.0.0")
api = APIRouter(prefix="/api/v1")


@app.exception_handler(RequestValidationError)
def invalid_input(request, error):
    fields = [".".join(map(str, item["loc"])) for item in error.errors()]
    return JSONResponse({"error": {"code": "INVALID_INPUT", "fields": fields}}, status_code=422)


@app.exception_handler(HTTPException)
def http_error(request, error):
    return JSONResponse({"error": {"code": error.detail}}, status_code=error.status_code)


@app.exception_handler(IntegrityError)
def integrity_error(request, error):
    return JSONResponse({"error": {"code": "DATA_CONFLICT"}}, status_code=409)


@app.exception_handler(OperationalError)
def database_error(request, error):
    return JSONResponse({"error": {"code": "DATABASE_UNAVAILABLE"}}, status_code=503)


@app.exception_handler(RedisError)
def pending_store_error(request, error):
    return JSONResponse({"error": {"code": "GRADUATION_PENDING_UNAVAILABLE"}}, status_code=503)


@app.middleware("http")
async def prevent_caching(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@api.get("/health")
def health(db: DB):
    db.execute("SELECT 1 AS connected")
    return {"data": db.fetchone()}


@api.get("/catalog/terms")
def terms(account: auth.Account, db: DB):
    db.execute(
        "SELECT term_code,start_date,start_date AS starts_on,week_count,is_current "
        "FROM term ORDER BY start_date DESC"
    )
    return {"data": db.fetchall()}


api.include_router(auth.router)
api.include_router(graduation.router)
api.include_router(exams.router)
api.include_router(exam_schedule.router)
api.include_router(exam_deferrals.router)
app.include_router(api)
