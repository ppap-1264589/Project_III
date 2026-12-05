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


LEGACY_COLUMN_RENAMES: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("classes", (("lop_id", "class_id"), ("id", "class_id"), ("ten_lop", "name"), ("khoi", "grade"))),
    ("subjects", (("mon_id", "subject_id"), ("id", "subject_id"), ("ten_mon", "name"))),
    ("teachers", (("giao_vien_id", "teacher_id"), ("id", "teacher_id"), ("ten_hien_thi", "display_name"))),
    ("semester_config", (
        ("hoc_ky_id", "semester_id"), ("id", "semester_id"), ("ten_hoc_ky", "name"),
        ("ngay_bat_dau", "start_date"), ("so_tuan", "duration_weeks"),
    )),
    ("school_holidays", (("ngay_nghi_id", "holiday_id"), ("id", "holiday_id"), ("ngay", "date"), ("ten_ngay_nghi", "name"))),
    ("time_slots", (
        ("khung_gio_id", "time_slot_id"), ("id", "time_slot_id"), ("thu", "weekday"), ("buoi", "session"),
        ("tiet_so", "period_number"), ("gio_bat_dau", "start_time"), ("thoi_luong_phut", "duration_minutes"),
        ("nghi_sau_tiet_phut", "break_after_minutes"), ("loai_khung", "slot_type"),
    )),
    ("teacher_unavailable_slots", (("thu", "weekday"), ("buoi", "session"), ("tiet_so", "period_number"))),
)

DROPPED_COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("teacher_unavailable_slots", ("ghi_chu", "note")),
    ("time_slots", ("ghi_chu", "note")),
)


def initialize_database() -> None:
    with engine.begin() as connection:
        connection.execute(text("BEGIN IMMEDIATE"))
        for table, pairs in LEGACY_COLUMN_RENAMES:
            existing = {column[1] for column in connection.execute(text(f"PRAGMA table_info({table})"))}
            if not existing:
                continue
            for old_name, new_name in pairs:
                if old_name in existing and new_name not in existing:
                    connection.execute(text(f"ALTER TABLE {table} RENAME COLUMN {old_name} TO {new_name}"))
                    existing.remove(old_name)
                    existing.add(new_name)
        for table, removed_columns in DROPPED_COLUMNS:
            existing = {column[1] for column in connection.execute(text(f"PRAGMA table_info({table})"))}
            for removed_column in removed_columns:
                if removed_column in existing:
                    connection.execute(text(f"ALTER TABLE {table} DROP COLUMN {removed_column}"))
        lbr_columns = {column[1] for column in connection.execute(text("PRAGMA table_info(lesson_block_rules)"))}
        if lbr_columns and "teacher_groups" not in lbr_columns:
            connection.execute(text("ALTER TABLE lesson_block_rules ADD COLUMN teacher_groups JSON"))
        ts_columns = {column[1] for column in connection.execute(text("PRAGMA table_info(teacher_subjects)"))}
        if ts_columns and "class_ids" not in ts_columns:
            connection.execute(text("ALTER TABLE teacher_subjects ADD COLUMN class_ids JSON NOT NULL DEFAULT '[]'"))
        connection.execute(text("DROP TABLE IF EXISTS teaching_assignments"))
        connection.execute(text("DROP TABLE IF EXISTS lesson_options"))
        connection.execute(text("DROP TABLE IF EXISTS fixed_lessons"))
    Base.metadata.create_all(bind=engine)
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
