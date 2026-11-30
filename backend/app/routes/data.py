"""API quản lý dữ liệu đầu vào: sửa trên lưới, cài đặt, thống kê."""
import re
from datetime import timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from .. import models
from ..database import SessionLocal
from ..db_io import (
    DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, MAXIMUM_KEY, MINIMUM_KEY,
    OBJECTIVE_MODE_KEY, apply_table_changes, get_maximum, get_minimum, get_objective_mode,
    get_optional_limit, read_all, replace_all,
)
from ..excel_import import validate_tables
from ..helpers import teacher_subject_periods
from ..input_schema import SHEETS
from .data_storage import save_tables
from .excel import clear_previews

router = APIRouter(prefix="/api")

class SettingsUpdate(BaseModel):
    objective_mode: int = Field(default=0, ge=0, le=2)
    minimum_periods_per_teacher: int | None = Field(default=None, ge=0, le=40)
    maximum_periods_per_teacher: int | None = Field(default=None, ge=0)
    minimum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0)
    maximum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0)


# ---------- Cài đặt ----------

def read_settings(session) -> dict:
    return {
        OBJECTIVE_MODE_KEY: get_objective_mode(session),
        MINIMUM_KEY: get_minimum(session),
        MAXIMUM_KEY: get_maximum(session),
        DAILY_MINIMUM_KEY: get_optional_limit(session, DAILY_MINIMUM_KEY),
        DAILY_MAXIMUM_KEY: get_optional_limit(session, DAILY_MAXIMUM_KEY),
    }


@router.get("/settings")
def get_settings() -> dict:
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        return read_settings(session)


@router.put("/settings")
def update_settings(payload: SettingsUpdate) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        settings = read_settings(session) | changes
        for min_key, max_key, unit in [
            (MINIMUM_KEY, MAXIMUM_KEY, "tuần"),
            (DAILY_MINIMUM_KEY, DAILY_MAXIMUM_KEY, "ngày"),
        ]:
            minimum, maximum = settings[min_key], settings[max_key]
            if minimum is not None and maximum is not None and minimum > maximum:
                raise HTTPException(422, f"Mức tối thiểu theo {unit} không được lớn hơn mức tối đa.")
        for key, value in changes.items():
            item = session.get(models.AppSetting, key)
            if key == MINIMUM_KEY and value is None:
                value = ""  # Phân biệt bỏ giới hạn với chưa từng cấu hình.
            if value is None:
                if item is not None:
                    session.delete(item)
            elif item is None:
                session.add(models.AppSetting(key=key, value=str(value)))
            else:
                item.value = str(value)
    return settings


# ---------- Thống kê trang chủ ----------

@router.get("/data/summary")
def data_summary() -> dict:
    with SessionLocal() as session:
        def count(model):
            return session.scalar(select(func.count()).select_from(model)) or 0

        semester = session.scalars(select(models.SemesterConfig)).first()
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        return {
            "counts": {
                "classes": count(models.SchoolClass), "subjects": count(models.Subject),
                "teachers": count(models.Teacher), "teacher_subjects": count(models.TeacherSubject),
                "demands": count(models.ClassSubjectDemand), "reference_assignments": count(models.TeachingAssignment),
                "time_slots": count(models.TimeSlot), "teacher_unavailable_slots": count(models.TeacherUnavailableSlot),
                "school_holidays": count(models.SchoolHoliday),
            },
            "semester": None if semester is None else {
                "id": semester.id, "name": semester.name,
                "start_date": semester.start_date.isoformat(), "duration_weeks": semester.duration_weeks,
                "end_date": (semester.start_date + timedelta(days=semester.duration_weeks * 7 - 1)).isoformat(),
            },
            "holiday_count": count(models.SchoolHoliday),
            "has_saved_timetable": saved is not None,
        }


@router.get("/teachers")
def list_teachers() -> list[dict]:
    """Số tiết trong tuần mẫu của thời khóa biểu đã lưu."""
    with SessionLocal() as session:
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None:
            loads = sorted(saved.result["teacher_loads"], key=lambda item: item["teacher_id"])
            subjects = teacher_subject_periods(saved.result)
            return [
                {"id": t["teacher_id"], "name": t["teacher"], "assigned_periods": t["periods"],
                 "subject_periods": subjects[t["teacher_id"]]}
                for t in loads
            ]
        teachers = session.scalars(select(models.Teacher).order_by(models.Teacher.id))
        return [{"id": t.id, "name": t.display_name, "assigned_periods": 0} for t in teachers]


# ---------- Sửa dữ liệu trên lưới (/admin) ----------

@router.get("/admin/data")
def get_admin_data() -> dict:
    with SessionLocal() as session:
        tables = read_all(session)
        has_clearable_data = any(tables.values()) or session.get(
            models.SavedTimetable, models.SAVED_TIMETABLE_ID
        ) is not None
        return {
            "tables": tables,
            "has_clearable_data": has_clearable_data,
            "columns": {name: list(columns) for name, columns in SHEETS.items()},
            "minimum_periods_per_teacher": get_minimum(session),
        }


# Bảng -> (cột mã, tiền tố) cho những bảng mà mã do hệ thống tự sinh.
AUTO_ID = {
    "Lop": ("lop_id", "CLS-"),
    "Mon": ("mon_id", "SUB-"),
    "GiaoVien": ("giao_vien_id", "TCH-"),
}


def fill_auto_ids(tables: dict) -> None:
    """Dòng nào để trống mã thì sinh mã tiếp theo: CLS-01, CLS-02, ... (không trùng mã đang có)."""
    for sheet, (column, prefix) in AUTO_ID.items():
        rows = tables[sheet]
        used = {str(row.get(column) or "").strip() for row in rows}
        pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
        numbers = [int(m.group(1)) for value in used if (m := pattern.match(value))]
        next_number = max(numbers, default=0) + 1
        for row in rows:
            if str(row.get(column) or "").strip():
                continue
            while f"{prefix}{next_number:02d}" in used:
                next_number += 1
            row[column] = f"{prefix}{next_number:02d}"
            used.add(row[column])
            next_number += 1


@router.put("/admin/data")
def save_admin_data(payload: dict) -> dict:
    tables = payload.get("tables")
    if not isinstance(tables, dict) or set(tables) != set(SHEETS):
        raise HTTPException(status_code=422, detail="Dữ liệu phải có đủ và đúng các bảng đầu vào.")
    for name, rows in tables.items():
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(status_code=422, detail=f"Bảng {name} phải là danh sách các dòng dữ liệu.")

    fill_auto_ids(tables)
    with SessionLocal() as session:
        minimum = get_minimum(session) or 0
    validation = validate_tables(tables, minimum)
    if not validation["valid"]:
        raise HTTPException(status_code=422, detail={
            "message": "Có lỗi dữ liệu. Chưa lưu thay đổi.",
            "errors": validation["errors"], "warnings": validation["warnings"],
        })
    save_tables(validation["data"])
    return {"saved": True, "message": "Đã lưu các bảng dữ liệu vào cơ sở dữ liệu.", "warnings": validation["warnings"]}


def prune_removed_references(tables: dict, before: dict) -> tuple[dict, dict]:
    def key(row, columns):
        return tuple(str(row.get(column, "")).strip() for column in columns)

    dependencies = [
        ("Lop", ("lop_id",), ("NhuCau", "Lop_Ban", "PhanCong")),
        ("Mon", ("mon_id",), ("GV_Mon", "NhuCau", "PhanCong")),
        ("GiaoVien", ("giao_vien_id",), ("GV_Mon", "GV_Ban", "PhanCong")),
        ("KhungGio", ("thu", "buoi", "tiet_so"), ("GV_Ban", "Lop_Ban")),
        ("GV_Mon", ("giao_vien_id", "mon_id"), ("PhanCong",)),
    ]
    counts = {}
    filters = {}
    for source, columns, dependents in dependencies:
        def keys(rows):
            return {key(row, columns) for row in rows
                    if source != "KhungGio" or row.get("loai_khung") == "Tiết học"}

        removed = keys(before[source]) - keys(tables[source])
        if not removed:
            continue
        for sheet in dependents:
            filters.setdefault(sheet, []).append({"columns": columns, "keys": sorted(removed)})
            rows = tables[sheet]
            tables[sheet] = [row for row in rows if key(row, columns) not in removed]
            count = len(rows) - len(tables[sheet])
            if count:
                counts[sheet] = counts.get(sheet, 0) + count
    return counts, filters


@router.patch("/admin/data")
def save_admin_changes(payload: dict) -> dict:
    changes = payload.get("tables")
    if not isinstance(changes, dict) or not changes or set(changes) - set(SHEETS):
        raise HTTPException(422, "Cần gửi ít nhất một bảng đầu vào hợp lệ.")
    for name, rows in changes.items():
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(422, f"Bảng {name} phải là danh sách các dòng dữ liệu.")
    changes = {
        name: [row for row in rows if any(str(value).strip() for value in row.values() if value is not None)]
        for name, rows in changes.items()
    }

    try:
        with SessionLocal.begin() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            before = read_all(session)
            tables = before | changes
            fill_auto_ids(tables)
            removed, removed_references = prune_removed_references(tables, before)
            validation = validate_tables(tables, get_minimum(session) or 0)
            errors = validation["errors"]
            if "HocKy" not in changes and not before["HocKy"]:
                errors = [issue for issue in errors if issue["code"] != "SEMESTER_ROW_COUNT"]
            if errors:
                raise HTTPException(422, detail={
                    "message": "Có lỗi dữ liệu. Chưa lưu thay đổi.",
                    "errors": errors, "warnings": validation["warnings"],
                })
            affected = changes.keys() | removed.keys()
            after = before | {name: validation["data"][name] for name in affected}
            apply_table_changes(session, before, after)
            return {
                "tables": read_all(session, affected),
                "removed": removed,
                "removed_references": removed_references,
                "warnings": validation["warnings"],
                "has_clearable_data": any(after.values()) or session.get(
                    models.SavedTimetable, models.SAVED_TIMETABLE_ID
                ) is not None,
            }
    except IntegrityError as exc:
        raise HTTPException(409, "Không thể lưu do dữ liệu trùng hoặc vi phạm khóa.") from exc


@router.delete("/admin/data")
def clear_all_data() -> dict:
    """Xóa sạch dữ liệu đầu vào và các ràng buộc cụm theo lớp–môn."""
    with SessionLocal.begin() as session:
        replace_all(session, {name: [] for name in SHEETS})
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None:
            session.delete(saved)
    clear_previews()
    return {"cleared": True, "message": "Đã xóa toàn bộ dữ liệu khỏi hệ thống."}
