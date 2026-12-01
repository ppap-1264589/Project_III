"""Cho phép hoặc ngăn cấm các tổ hợp lớp, môn, giáo viên trong tuần mẫu."""
from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, text

from ..database import SessionLocal
from ..helpers import slot_sort_key
from ..models import LessonOption
from .timetable import load_solver_input

router = APIRouter(prefix="/api/timetable/constraints/lesson-options")
Scope = Literal["class", "subject", "teacher"]
Mode = Literal["allow", "forbid"]
Assignment = tuple[str, str, str]
SCOPES = ("class", "subject", "teacher")


class OptionUpdate(BaseModel):
    assignments: set[Assignment]
    previous: set[Assignment]


OptionRow = tuple[Mode, str, str, str, str]


class BatchOptionUpdate(BaseModel):
    rows: set[OptionRow]
    previous: set[OptionRow]


def scope_rows(inputs, scope):
    return {row[1:] for row in inputs["lesson_options"] if row[0] == scope}


def busy_slot_ids(inputs, scope):
    busy_key = {"class": "class_busy", "teacher": "busy"}.get(scope)
    if busy_key is None:
        return {}
    slots = {(slot["weekday"], slot["session"], slot["period"]): slot["id"]
             for slot in inputs["slots"]}
    by_owner = defaultdict(list)
    for owner, day, session, period in sorted(inputs[busy_key]):
        slot_id = slots.get((day, session, period))
        if slot_id is not None:
            by_owner[owner].append(slot_id)
    return by_owner


def editor_data(inputs, scope, entity_id, slot_id, exclude_conflicts=True):
    index = SCOPES.index(scope)
    names = {kind: inputs[f"{kind}_names"] for kind in SCOPES}
    slots = sorted(inputs["slots"], key=slot_sort_key)
    slot = next((item for item in slots if item["id"] == slot_id), None)
    if entity_id not in names[scope] or slot is None:
        raise HTTPException(404, "Đối tượng hoặc tiết học không còn tồn tại.")

    saved = {"allow": set(), "forbid": set()}
    by_mode = {"allow": set(), "forbid": set()}
    for row_scope, mode, row_slot, *ids in inputs["lesson_options"]:
        if row_slot == slot_id and ids[index] == entity_id:
            assignment = tuple(ids)
            by_mode[mode].add(assignment)
            if row_scope == scope:
                saved[mode].add(assignment)

    teachers = defaultdict(list)
    for teacher_id, subject_id in inputs["qualified"]:
        teachers[subject_id].append(teacher_id)
    candidates = set()
    when = (slot["weekday"], slot["session"], slot["period"])
    for (class_id, subject_id), periods in inputs["demands"].items():
        if periods <= 0:
            continue
        for teacher_id in teachers[subject_id]:
            assignment = (class_id, subject_id, teacher_id)
            if assignment[index] != entity_id:
                continue
            if ((class_id, *when) not in inputs["class_busy"]
                    and (teacher_id, *when) not in inputs["busy"]):
                candidates.add(assignment)
    return saved, {
        "allow": candidates - by_mode["forbid"] if exclude_conflicts else candidates,
        "forbid": candidates - by_mode["allow"] if exclude_conflicts else candidates,
    }


@router.get("")
def read_options(scope: Scope | None = None, entity_id: str | None = None, slot_id: str | None = None):
    if scope is None and (entity_id is not None or slot_id is not None):
        raise HTTPException(422, "scope is required for lesson option details.")
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        inputs = load_solver_input(session)
    if entity_id is not None and slot_id is not None:
        saved, choices = editor_data(inputs, scope, entity_id, slot_id)
        _, candidates = editor_data(inputs, scope, entity_id, slot_id, exclude_conflicts=False)
        return {"saved": {mode: sorted(rows) for mode, rows in saved.items()},
                "choices": {mode: sorted(rows) for mode, rows in choices.items()},
                "candidates": {mode: sorted(rows) for mode, rows in candidates.items()},
                "rules": [row for row in inputs["lesson_options"]
                          if row[2] == slot_id and row[3 + SCOPES.index(scope)] == entity_id]}

    busy_by_kind = {kind: busy_slot_ids(inputs, kind) for kind in ("class", "teacher")}
    overview = {
        "names": {kind: inputs[f"{kind}_names"] for kind in SCOPES},
        "slots": sorted(inputs["slots"], key=slot_sort_key),
        "busy_slots_by_kind": busy_by_kind,
    }
    if scope is None:
        return {**overview, "rows_by_scope": {kind: sorted(scope_rows(inputs, kind)) for kind in SCOPES}}
    return {
        **overview,
        "busy_slots": busy_by_kind.get(scope, {}),
        "rows": sorted(scope_rows(inputs, scope)),
        "counts": [
            (mode, slot, (class_id, subject_id, teacher_id)[SCOPES.index(scope)])
            for row_scope, mode, slot, class_id, subject_id, teacher_id in inputs["lesson_options"]
            if row_scope == scope
        ],
    }


@router.put("")
def save_options(scope: Scope, entity_id: str, slot_id: str, mode: Mode, payload: OptionUpdate):
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        inputs = load_solver_input(session)
        saved, choices = editor_data(inputs, scope, entity_id, slot_id)
        if payload.previous != saved[mode]:
            raise HTTPException(409, "Danh sách đã thay đổi. Hãy mở lại tiết này để lấy dữ liệu mới.")
        if payload.assignments - saved[mode] - choices[mode]:
            raise HTTPException(409, "Có phương án xung đột hoặc không còn khả dụng. Hãy kiểm tra lại danh sách.")
        entity_column = getattr(LessonOption, f"{scope}_id")
        session.execute(delete(LessonOption).where(
            LessonOption.scope == scope, LessonOption.mode == mode,
            LessonOption.slot_id == slot_id, entity_column == entity_id,
        ))
        session.add_all(
            LessonOption(scope=scope, mode=mode, slot_id=slot_id,
                         class_id=class_id, subject_id=subject_id, teacher_id=teacher_id)
            for class_id, subject_id, teacher_id in payload.assignments
        )
    return {"saved": True}


@router.put("/batch")
def save_batch(scope: Scope, payload: BatchOptionUpdate, preview: bool = False):
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN" if preview else "BEGIN IMMEDIATE"))
        inputs = load_solver_input(session)
        current = scope_rows(inputs, scope)
        if payload.previous != current:
            raise HTTPException(409, "Cấu hình đã thay đổi trong cơ sở dữ liệu. Hãy tải lại trước khi lưu.")
        additions = payload.rows - current
        removals = current - payload.rows
        inputs["lesson_options"] = [row for row in inputs["lesson_options"] if row[0] != scope]
        choices_by_slot = {}
        slots = {slot["id"]: slot for slot in inputs["slots"]}
        index = SCOPES.index(scope)
        for mode, slot_id, *ids in sorted(additions):
            entity = ids[index]
            group = (entity, slot_id)
            if group not in choices_by_slot:
                _, choices_by_slot[group] = editor_data(inputs, scope, *group)
            opposite = "forbid" if mode == "allow" else "allow"
            if tuple(ids) not in choices_by_slot[group][mode] or (opposite, slot_id, *ids) in payload.rows:
                name = inputs[f"{scope}_names"][entity]
                slot = slots[slot_id]
                raise HTTPException(409, f"{name}, {slot['weekday']} · {slot['session']} · tiết {slot['period']}: "
                                         "có phương án xung đột hoặc không khả dụng.")
        if preview:
            return {"valid": True}
        for mode, slot_id, class_id, subject_id, teacher_id in removals:
            row = session.get(LessonOption, (scope, mode, slot_id, class_id, subject_id, teacher_id))
            session.delete(row)
        session.add_all(
            LessonOption(scope=scope, mode=mode, slot_id=slot_id,
                         class_id=class_id, subject_id=subject_id, teacher_id=teacher_id)
            for mode, slot_id, class_id, subject_id, teacher_id in additions
        )
    return {"saved": True}
