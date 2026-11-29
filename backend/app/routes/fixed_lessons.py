"""Đọc, kiểm tra và lưu ô ghim của tuần mẫu."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, text

from .. import models
from ..database import SessionLocal
from ..helpers import slot_sort_key
from ..solver import check_fixed_lessons
from .timetable import load_solver_input

router = APIRouter(prefix="/api/fixed-lessons")


class Pin(BaseModel):
    class_id: str = Field(min_length=1, max_length=40)
    slot_id: str = Field(min_length=1, max_length=60)
    subject_id: str | None = Field(default=None, min_length=1, max_length=40)
    teacher_id: str | None = Field(default=None, min_length=1, max_length=40)


class PinBatch(BaseModel):
    pins: list[Pin] = Field(min_length=1)

@router.get("")
def read_editor(class_id: str | None = None):
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        inputs = load_solver_input(session)
    classes = inputs["class_names"]
    if class_id not in classes:
        class_id = min(classes, key=classes.get, default=None)
    subjects = inputs["subject_names"]
    teachers = inputs["teacher_names"]
    pins = inputs["fixed_lessons"]
    slots = []
    for slot in sorted(inputs["slots"], key=slot_sort_key):
        slot_id = slot["id"]
        when = (slot["weekday"], slot["session"], slot["period"])
        blocked = (class_id, *when) in inputs["class_busy"]
        options = {}
        if not blocked:
            for teacher, subject in sorted(inputs["qualified"]):
                if inputs["demands"].get((class_id, subject), 0) > 0 and (teacher, *when) not in inputs["busy"]:
                    options.setdefault(subject, []).append(teacher)
        slots.append({**slot, "blocked": blocked, "options": options})
    return {
        "classes": classes, "class_id": class_id, "subjects": subjects, "teachers": teachers,
        "slots": slots,
        "pins": {slot: {"subject_id": subject, "teacher_id": teacher}
                 for (cls, slot), (subject, teacher) in pins.items() if cls == class_id},
    }


@router.delete("")
def delete_pins(scope: Literal["class", "all"], class_id: Annotated[str, Field(min_length=1)] | None = None):
    statement = delete(models.FixedLesson)
    if scope == "class":
        if not class_id:
            raise HTTPException(422, "Cần chọn lớp để bỏ ghim.")
        statement = statement.where(models.FixedLesson.class_id == class_id)
    with SessionLocal.begin() as session:
        session.execute(statement)
    return {"saved": True}


@router.post("/check")
def check_pin(payload: Pin | PinBatch):
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        return _check_candidates(session, _updates(payload))


def _updates(payload):
    choices = payload.pins if isinstance(payload, PinBatch) else [payload]
    updates = {(choice.class_id, choice.slot_id): (choice.subject_id, choice.teacher_id) for choice in choices}
    if len(updates) != len(choices):
        raise HTTPException(422, "Danh sách có ô ghim bị trùng.")
    return updates


def _check_candidates(session, updates):
    # Allow deleting pins even while fixing other invalid data.
    if all(values == (None, None) for values in updates.values()):
        return {"status": "feasible", "diagnostics": []}
    inputs = load_solver_input(session)
    for key, values in updates.items():
        if values == (None, None):
            inputs["fixed_lessons"].pop(key, None)
        elif key[0] not in inputs["class_names"]:
            raise HTTPException(422, "Lớp không còn tồn tại. Hãy tải lại bảng.")
        else:
            inputs["fixed_lessons"][key] = values
    return check_fixed_lessons(**inputs)


@router.put("")
def save_pin(payload: Pin | PinBatch):
    updates = _updates(payload)
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        result = _check_candidates(session, updates)
        if result["status"] not in ("feasible", "timeout"):
            return {**result, "saved": False}
        for key, values in updates.items():
            saved = session.get(models.FixedLesson, key)
            if values == (None, None):
                if saved is not None:
                    session.delete(saved)
                continue
            if saved is None:
                saved = models.FixedLesson(class_id=key[0], slot_id=key[1])
                session.add(saved)
            saved.subject_id, saved.teacher_id = values
        return {**result, "saved": True}
