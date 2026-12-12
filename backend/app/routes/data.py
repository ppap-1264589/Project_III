"""API quản lý dữ liệu đầu vào: sửa trên lưới, cài đặt, thống kê."""
import re
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .. import models
from ..database import SessionLocal, read_session, write_session
from ..db_io import (
    DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, MAXIMUM_KEY, MINIMUM_KEY,
    OBJECTIVE_MODE_KEY, TABLE_COLUMNS, apply_table_changes, clear_all,
    get_objective_mode, get_optional_limit, has_saved_timetable, read_all,
)
from ..input_validation import validate_tables
from .data_storage import prune_removed_references
from .lesson_blocks import BlockChoice, apply_block_rules_in_session

router = APIRouter(prefix="/api")
TEACHING_LOAD_PATH = "/timetable/constraints/teaching-load"
OBJECTIVE_PATH = "/timetable/objective"
ADMIN_DATA_PATH = "/timetable/admin-data"
ADMIN_SAVE_ALL_PATH = "/timetable/admin-save-all"


class TeachingLoadUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    minimum_periods_per_teacher: int | None = Field(default=None, ge=0, le=40)
    maximum_periods_per_teacher: int | None = Field(default=None, ge=0, le=100)
    minimum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0, le=40)
    maximum_periods_per_teacher_per_day: int | None = Field(default=None, ge=0, le=40)


# ---------- Cài đặt ----------

def read_teaching_load(session) -> dict:
    return {
        MINIMUM_KEY: get_optional_limit(session, MINIMUM_KEY),
        MAXIMUM_KEY: get_optional_limit(session, MAXIMUM_KEY),
        DAILY_MINIMUM_KEY: get_optional_limit(session, DAILY_MINIMUM_KEY),
        DAILY_MAXIMUM_KEY: get_optional_limit(session, DAILY_MAXIMUM_KEY),
    }


def _apply_teaching_load_in_session(session, changes: dict) -> dict:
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


@router.get(TEACHING_LOAD_PATH)
def get_teaching_load() -> dict:
    with read_session(SessionLocal) as session:
        return read_teaching_load(session)


@router.patch(TEACHING_LOAD_PATH)
def update_teaching_load(payload: TeachingLoadUpdate) -> dict:
    changes = payload.model_dump(exclude_unset=True)
    with write_session(SessionLocal) as session:
        return _apply_teaching_load_in_session(session, changes)


class ObjectiveUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objective_mode: int = Field(ge=0, le=1)


@router.get(OBJECTIVE_PATH)
def get_objective() -> dict:
    with read_session(SessionLocal) as session:
        return {OBJECTIVE_MODE_KEY: get_objective_mode(session)}


@router.put(OBJECTIVE_PATH)
def update_objective(payload: ObjectiveUpdate) -> dict:
    with write_session(SessionLocal) as session:
        session.merge(models.AppSetting(key=OBJECTIVE_MODE_KEY, value=str(payload.objective_mode)))
    return payload.model_dump()


# ---------- Thống kê trang chủ ----------

@router.get("/data/summary")
def data_summary() -> dict:
    with read_session(SessionLocal) as session:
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
                "id": semester.semester_id, "name": semester.name,
                "start_date": semester.start_date.isoformat(), "duration_weeks": semester.duration_weeks,
                "end_date": (semester.start_date + timedelta(days=semester.duration_weeks * 7 - 1)).isoformat(),
            },
            "has_saved_timetable": saved_exists,
        }


# ---------- Sửa dữ liệu trên lưới (/admin) ----------

@router.get(ADMIN_DATA_PATH)
def get_admin_data() -> dict:
    """Trả toàn bộ bảng dữ liệu và giờ bận trong một request cho trang /admin."""
    with read_session(SessionLocal) as session:
        tables = read_all(session)
        has_clearable_data = any(tables.values()) or has_saved_timetable(session)
        return {
            "tables": tables,
            "has_clearable_data": has_clearable_data,
            "columns": {name: list(columns) for name, columns in TABLE_COLUMNS.items()},
        }


# Bảng -> (cột khóa chính, tiền tố mã tự sinh).
AUTO_ID = {
    "classes": ("class_id", "CLS-"),
    "subjects": ("subject_id", "SUB-"),
    "teachers": ("teacher_id", "TCH-"),
    "semester_config": ("semester_id", "HK-"),
    "school_holidays": ("holiday_id", "NN-"),
}


class AdminDataPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tables: dict[str, list[dict[str, Any]]] = Field(min_length=1)


class AdminSaveAllPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tables: dict[str, list[dict[str, Any]]] | None = None
    teaching_load: TeachingLoadUpdate | None = None
    lesson_blocks: list[BlockChoice] | None = None
    objective_mode: int | None = Field(default=None, ge=0, le=1)


def fill_auto_ids(tables: dict) -> None:
    """Dòng nào để trống mã thì sinh mã tiếp theo: CLS-01, CLS-02, ... (không trùng mã đang có)."""
    for table, (column, prefix) in AUTO_ID.items():
        rows = tables[table]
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


def _normalize_table_changes(changes: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(changes, dict) or not changes or set(changes) - TABLE_COLUMNS.keys():
        raise HTTPException(422, "Cần gửi ít nhất một bảng dữ liệu hợp lệ.")
    for name, rows in changes.items():
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(422, f"Bảng {name} phải là danh sách các dòng dữ liệu.")
    return {
        name: [
            row for row in rows
            if any(
                (bool(value) if isinstance(value, list) else str(value).strip())
                for value in row.values() if value is not None
            )
        ]
        for name, rows in changes.items()
    }


def _apply_admin_tables_in_session(
    session,
    changes: dict[str, list[dict[str, Any]]],
    *,
    upcoming_block_keys: set[tuple[str, str]] | None = None,
) -> dict:
    before = read_all(session)
    tables = before | changes
    fill_auto_ids(tables)
    removed, removed_references = prune_removed_references(tables, before)
    validation = validate_tables(tables)
    errors = validation["errors"]
    if "semester_config" not in changes and not before["semester_config"]:
        errors = [issue for issue in errors if issue["code"] != "SEMESTER_ROW_COUNT"]
    if errors:
        raise HTTPException(422, detail={
            "message": "Có lỗi dữ liệu. Chưa lưu thay đổi.",
            "errors": errors,
        })
    affected = changes.keys() | removed.keys()
    after = before | {name: validation["data"][name] for name in affected}

    after_classes = {r["class_id"] for r in after["classes"]}
    after_subjects = {r["subject_id"] for r in after["subjects"]}
    before_demands = {(r["class_id"], r["subject_id"]): int(r["periods_per_week"]) for r in before["class_subject_demands"]}
    after_demands = {(r["class_id"], r["subject_id"]): int(r["periods_per_week"]) for r in after["class_subject_demands"]}
    pending_keys = upcoming_block_keys or set()
    removed_blocks = outdated_blocks = 0
    for rule in session.scalars(select(models.LessonBlockRule)):
        key = (rule.class_id, rule.subject_id)
        if rule.class_id not in after_classes or rule.subject_id not in after_subjects:
            removed_blocks += 1
        elif key in before_demands and key not in after_demands:
            session.delete(rule)
            removed_blocks += 1
        elif "class_subject_demands" in affected and key in after_demands and key not in pending_keys and sum(rule.sizes) != after_demands[key]:
            outdated_blocks += 1
    if removed_blocks:
        session.flush()
        removed["lesson_block_rules"] = removed_blocks

    apply_table_changes(session, before, after)
    return {
        "tables": read_all(session, affected),
        "removed": removed,
        "removed_references": removed_references,
        "outdated_block_rules": outdated_blocks,
        "has_clearable_data": any(after.values()) or has_saved_timetable(session),
    }


@router.patch(ADMIN_DATA_PATH)
def save_admin_changes(payload: AdminDataPatch) -> dict:
    """Kiểm tra và lưu một hoặc nhiều bảng dữ liệu/giờ bận trong cùng một giao dịch."""
    raw_changes = payload.tables if isinstance(payload, AdminDataPatch) else payload.get("tables")
    changes = _normalize_table_changes(raw_changes)
    try:
        with write_session(SessionLocal) as session:
            return _apply_admin_tables_in_session(session, changes)
    except IntegrityError as exc:
        raise HTTPException(409, "Không thể lưu do dữ liệu trùng hoặc vi phạm khóa.") from exc


@router.post(ADMIN_SAVE_ALL_PATH)
def save_all_admin_changes(payload: AdminSaveAllPayload) -> dict:
    """Lưu nguyên tử (1 giao dịch) toàn bộ bảng dữ liệu, định mức tiết, cụm tiết và hàm mục tiêu."""
    if (
        payload.tables is None
        and payload.teaching_load is None
        and payload.lesson_blocks is None
        and payload.objective_mode is None
    ):
        raise HTTPException(422, "Không có thay đổi nào để lưu.")

    normalized_tables = _normalize_table_changes(payload.tables) if payload.tables is not None else None
    teaching_load_changes = (
        payload.teaching_load.model_dump(exclude_unset=True)
        if payload.teaching_load is not None else None
    )
    upcoming_block_keys = {
        (choice.class_id, choice.subject_id)
        for choice in (payload.lesson_blocks or ())
    }

    try:
        with write_session(SessionLocal) as session:
            result: dict[str, Any] = {}
            if normalized_tables is not None:
                result["grid"] = _apply_admin_tables_in_session(
                    session, normalized_tables, upcoming_block_keys=upcoming_block_keys,
                )
            if teaching_load_changes is not None:
                result["teaching_load"] = _apply_teaching_load_in_session(session, teaching_load_changes)
            if payload.lesson_blocks is not None:
                result["lesson_blocks"] = apply_block_rules_in_session(session, payload.lesson_blocks)
            if payload.objective_mode is not None:
                session.merge(models.AppSetting(key=OBJECTIVE_MODE_KEY, value=str(payload.objective_mode)))
                result["objective_mode"] = payload.objective_mode
            return result
    except IntegrityError as exc:
        raise HTTPException(409, "Không thể lưu do dữ liệu trùng hoặc vi phạm khóa.") from exc


@router.delete(ADMIN_DATA_PATH)
def clear_all_data() -> dict:
    """Xóa sạch dữ liệu đầu vào và các ràng buộc cụm theo lớp–môn."""
    with write_session(SessionLocal) as session:
        clear_all(session)
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None:
            session.delete(saved)
    return {"cleared": True, "message": "Đã xóa toàn bộ dữ liệu khỏi hệ thống."}
