"""API kiểm tra và xác nhận nhập dữ liệu từ Excel."""
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from .. import models

from ..database import SessionLocal
from ..db_io import apply_table_changes, read_all
from ..excel_import import parse_and_validate
from ..input_schema import INPUT_SHEETS
from .data_storage import prune_removed_references

router = APIRouter(prefix="/api/timetable/input-data/imports")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
PREVIEW_TTL = timedelta(minutes=20)
PREVIEWS: dict[str, dict] = {}   # bản xem trước file Excel, giữ trong RAM 20 phút


PREVIEW_LOCK = Lock()
CONSTRAINT_MODELS = {
    "teacher_unavailability": models.TeacherUnavailableSlot,
    "class_unavailability": models.ClassUnavailableSlot,
    "lesson_options": models.LessonOption,
    "lesson_blocks": models.LessonBlockRule,
}


def clear_previews() -> None:
    with PREVIEW_LOCK:
        PREVIEWS.clear()


def constraint_keys(session):
    return {
        name: {tuple(row) for row in session.execute(select(*inspect(model).primary_key))}
        for name, model in CONSTRAINT_MODELS.items()
    }


def stage_import(session, data: dict) -> tuple[dict, dict]:
    """Stage input changes and report the constraints pruned by the same write."""
    before = read_all(session)
    after = before | {name: data[name] for name in INPUT_SHEETS} | {"PhanCong": []}
    prune_removed_references(after, before)
    old_keys = constraint_keys(session)
    apply_table_changes(session, before, after)
    new_keys = constraint_keys(session)
    removed = {
        name: [list(key) for key in sorted(keys - new_keys[name])]
        for name, keys in old_keys.items()
    }
    return {name: before[name] for name in INPUT_SHEETS}, removed


@router.post("")
def preview_input(file: Annotated[UploadFile, File(description="Workbook dữ liệu đầu vào")]) -> dict:
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(status_code=415, detail="Chỉ hỗ trợ tệp .xlsx.")
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Tệp vượt quá giới hạn 10 MB.")
    if not content.startswith(b"PK"):
        raise HTTPException(status_code=400, detail="Tệp tải lên không có định dạng XLSX hợp lệ.")

    result = parse_and_validate(content)
    result["filename"] = file.filename
    result["preview_id"] = None
    data = result.pop("data", None)
    if not result["valid"]:
        return result

    with PREVIEW_LOCK:
        try:
            with SessionLocal() as session:
                session.execute(text("BEGIN IMMEDIATE"))
                baseline, removed = stage_import(session, data)
                session.rollback()
        except IntegrityError as exc:
            raise HTTPException(409, "Dữ liệu Excel vi phạm khóa hoặc có dòng trùng.") from exc

        now = datetime.now(timezone.utc)
        for token, preview in list(PREVIEWS.items()):
            if preview["expires_at"] <= now:
                PREVIEWS.pop(token)
        preview_id = str(uuid4())
        PREVIEWS[preview_id] = {
            "data": data, "baseline": baseline, "removed": removed,
            "filename": file.filename, "expires_at": now + PREVIEW_TTL,
        }
    result["preview_id"] = preview_id
    result["removed_constraints"] = removed
    return result


@router.post("/{preview_id}/apply")
def confirm_input(preview_id: str) -> dict:
    with PREVIEW_LOCK:
        preview = PREVIEWS.get(preview_id)
        if preview is None or preview["expires_at"] <= datetime.now(timezone.utc):
            PREVIEWS.pop(preview_id, None)
            raise HTTPException(410, "Bản xem trước đã hết hạn. Hãy kiểm tra lại file.")
        try:
            with SessionLocal.begin() as session:
                session.execute(text("BEGIN IMMEDIATE"))
                baseline, removed = stage_import(session, preview["data"])
                if baseline != preview["baseline"] or removed != preview["removed"]:
                    raise HTTPException(409, "Dữ liệu hoặc ràng buộc liên quan đã đổi. Hãy kiểm tra lại file.")
        except IntegrityError as exc:
            raise HTTPException(409, "Dữ liệu Excel vi phạm khóa hoặc có dòng trùng.") from exc
        PREVIEWS.pop(preview_id)
    return {
        "saved": True, "filename": preview["filename"], "removed_constraints": removed,
        "message": "Đã cập nhật dữ liệu đầu vào từ Excel.",
    }
