from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import models
from .database import Base, SessionLocal, checkpoint_database, engine
from .db_io import MINIMUM_KEY
from .input_schema import DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK
from .routes import data, lesson_blocks, timetable

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
STATIC_DIR = FRONTEND_DIR


def initialize_database() -> None:
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(text("BEGIN IMMEDIATE"))
        columns = connection.execute(text("PRAGMA table_info(lesson_block_rules)"))
        if "teacher_groups" not in {column[1] for column in columns}:
            connection.execute(text("ALTER TABLE lesson_block_rules ADD COLUMN teacher_groups JSON"))
        ts_columns = connection.execute(text("PRAGMA table_info(teacher_subjects)"))
        if "class_ids" not in {column[1] for column in ts_columns}:
            connection.execute(text("ALTER TABLE teacher_subjects ADD COLUMN class_ids JSON NOT NULL DEFAULT '[]'"))
        connection.execute(text("DROP TABLE IF EXISTS teaching_assignments"))
        connection.execute(text("DROP TABLE IF EXISTS lesson_options"))
        connection.execute(text("DROP TABLE IF EXISTS fixed_lessons"))
    with SessionLocal.begin() as session:
        if session.get(models.AppSetting, MINIMUM_KEY) is None:
            session.add(models.AppSetting(key=MINIMUM_KEY, value=str(DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    try:
        yield
    finally:
        timetable.shutdown_solve_runs()
        checkpoint_database()
        engine.dispose()


class RevalidatedStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="Project 3 Timetable", description="Quản lý dữ liệu và xếp thời khóa biểu THCS.", version="0.3.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=4)
app.mount("/static", RevalidatedStaticFiles(directory=STATIC_DIR), name="static")
app.include_router(data.router)
app.include_router(lesson_blocks.router)
app.include_router(timetable.router)

# Địa chỉ trang -> file HTML
PAGES = {
    "/": "index.html",               # trang chủ thống kê
    "/admin": "admin.html",          # sửa dữ liệu trên lưới
    "/timetable": "timetable.html",  # xếp lịch
}


def make_page(filename: str):
    def page():
        return FileResponse(STATIC_DIR / filename, headers={"Cache-Control": "no-cache"})
    return page


for url, filename in PAGES.items():
    app.add_api_route(url, make_page(filename), include_in_schema=False)


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
