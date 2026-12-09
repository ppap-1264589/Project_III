"""API quản lý dữ liệu đầu vào: sửa trên lưới, cài đặt, thống kê."""
import re
from datetime import timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from .. import models
from ..database import SessionLocal
from ..db_io import (
    DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, MAXIMUM_KEY, MINIMUM_KEY,
    OBJECTIVE_MODE_KEY, apply_table_changes, clear_all, get_maximum, get_minimum, get_objective_mode,
    get_optional_limit, read_all,
)
from ..input_schema import SHEETS
from ..input_validation import validate_tables
from .data_storage import prune_removed_references

router = APIRouter(prefix="/api")
TEACHING_LOAD_PATH = "/timetable/constraints/teaching-load"
OBJECTIVE_PATH = "/timetable/objective"
ADMIN_DATA_PATH = "/timetable/admin-data"


class TeachingLoadUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    minimum_periods_per_teacher: int | None = Field(default=None, ge=0, le=40)
    maximum_periods_per_teacher: int | None = Field(default=None, ge=0, le=100)
    minimum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0, le=40)
    maximum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0, le=40)


# ---------- Cài đặt ----------

def read_teaching_load(session) -> dict:
    return {
        MINIMUM_KEY: get_minimum(session),
        MAXIMUM_KEY: get_maximum(session),
        DAILY_MINIMUM_KEY: get_optional_limit(session, DAILY_MINIMUM_KEY),
        DAILY_MAXIMUM_KEY: get_optional_limit(session, DAILY_MAXIMUM_KEY),
    }


@router.get(TEACHING_LOAD_PATH)
def get_teaching_load() -> dict:
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        return read_teaching_load(session)


@router.patch(TEACHING_LOAD_PATH)
def update_teaching_load(payload: TeachingLoadUpdate) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        settings = read_teaching_load(session) | changes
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


class ObjectiveUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective_mode: int = Field(ge=0, le=1)


@router.get(OBJECTIVE_PATH)
def get_objective() -> dict:
    with SessionLocal() as session:
        return {OBJECTIVE_MODE_KEY: get_objective_mode(session)}


@router.put(OBJECTIVE_PATH)
def update_objective(payload: ObjectiveUpdate) -> dict:
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        session.merge(models.AppSetting(key=OBJECTIVE_MODE_KEY, value=str(payload.objective_mode)))
    return payload.model_dump()


def has_saved_timetable(session) -> bool:
    return session.scalar(
        select(models.SavedTimetable.id).where(models.SavedTimetable.id == models.SAVED_TIMETABLE_ID)
    ) is not None


# ---------- Thống kê trang chủ ----------

@router.get("/data/summary")
def data_summary() -> dict:
    with SessionLocal() as session:
        def count(model):
            return session.scalar(select(func.count()).select_from(model)) or 0

        semester = session.scalars(select(models.SemesterConfig)).first()
        saved_exists = has_saved_timetable(session)
        return {
            "counts": {
                "classes": count(models.SchoolClass), "subjects": count(models.Subject),
                "teachers": count(models.Teacher), "teacher_subjects": count(models.TeacherSubject),
                "demands": count(models.ClassSubjectDemand),
                "time_slots": count(models.TimeSlot),
                "teacher_unavailable_slots": count(models.TeacherUnavailableSlot),
                "class_unavailable_slots": count(models.ClassUnavailableSlot),
                "subject_unavailable_slots": count(models.SubjectUnavailableSlot),
                "school_holidays": count(models.SchoolHoliday),
            },
            "semester": None if semester is None else {
                "id": semester.id, "name": semester.name,
                "start_date": semester.start_date.isoformat(), "duration_weeks": semester.duration_weeks,
                "end_date": (semester.start_date + timedelta(days=semester.duration_weeks * 7 - 1)).isoformat(),
            },
            "has_saved_timetable": saved_exists,
        }


# ---------- Sửa dữ liệu trên lưới (/admin) ----------

@router.get(ADMIN_DATA_PATH)
def get_admin_data() -> dict:
    """Trả toàn bộ bảng dữ liệu và giờ bận trong một request cho trang /admin."""
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        tables = read_all(session)
        has_clearable_data = any(tables.values()) or has_saved_timetable(session)
        return {
            "tables": tables,
            "has_clearable_data": has_clearable_data,
            "columns": {name: list(columns) for name, columns in SHEETS.items()},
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


@router.patch(ADMIN_DATA_PATH)
def save_admin_changes(payload: dict) -> dict:
    """Kiểm tra và lưu một hoặc nhiều bảng dữ liệu/giờ bận trong cùng một giao dịch."""
    changes = payload.get("tables")
    if not isinstance(changes, dict) or not changes or set(changes) - SHEETS.keys():
        raise HTTPException(422, "Cần gửi ít nhất một bảng dữ liệu hợp lệ.")
    for name, rows in changes.items():
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(422, f"Bảng {name} phải là danh sách các dòng dữ liệu.")
    changes = {
        name: [
            row for row in rows
            if any(
                (bool(value) if isinstance(value, list) else str(value).strip())
                for value in row.values() if value is not None
            )
        ]
        for name, rows in changes.items()
    }

    try:
        with SessionLocal.begin() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            before = read_all(session)
            tables = before | changes
            fill_auto_ids(tables)
            removed, removed_references = prune_removed_references(tables, before)
            validation = validate_tables(tables)
            errors = validation["errors"]
            if "HocKy" not in changes and not before["HocKy"]:
                errors = [issue for issue in errors if issue["code"] != "SEMESTER_ROW_COUNT"]
            if errors:
                raise HTTPException(422, detail={
                    "message": "Có lỗi dữ liệu. Chưa lưu thay đổi.",
                    "errors": errors,
                })
            affected = changes.keys() | removed.keys()
            after = before | {name: validation["data"][name] for name in affected}

            after_classes = {r["lop_id"] for r in after["Lop"]}
            after_subjects = {r["mon_id"] for r in after["Mon"]}
            before_demands = {(r["lop_id"], r["mon_id"]): int(r["so_tiet_tuan"]) for r in before["NhuCau"]}
            after_demands = {(r["lop_id"], r["mon_id"]): int(r["so_tiet_tuan"]) for r in after["NhuCau"]}
            removed_blocks = outdated_blocks = 0
            for rule in session.scalars(select(models.LessonBlockRule)):
                key = (rule.class_id, rule.subject_id)
                if rule.class_id not in after_classes or rule.subject_id not in after_subjects:
                    removed_blocks += 1
                elif key in before_demands and key not in after_demands:
                    session.delete(rule)
                    removed_blocks += 1
                elif "NhuCau" in affected and key in after_demands and sum(rule.sizes) != after_demands[key]:
                    outdated_blocks += 1
            if removed_blocks:
                session.flush()
                removed["CumTiet"] = removed_blocks

            apply_table_changes(session, before, after)
            return {
                "tables": read_all(session, affected),
                "removed": removed,
                "removed_references": removed_references,
                "outdated_block_rules": outdated_blocks,
                "has_clearable_data": any(after.values()) or has_saved_timetable(session),
            }
    except IntegrityError as exc:
        raise HTTPException(409, "Không thể lưu do dữ liệu trùng hoặc vi phạm khóa.") from exc


@router.delete(ADMIN_DATA_PATH)
def clear_all_data() -> dict:
    """Xóa sạch dữ liệu đầu vào và các ràng buộc cụm theo lớp–môn."""
    with SessionLocal.begin() as session:
        clear_all(session)
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None:
            session.delete(saved)
    return {"cleared": True, "message": "Đã xóa toàn bộ dữ liệu khỏi hệ thống."}
