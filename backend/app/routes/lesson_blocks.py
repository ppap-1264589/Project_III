"""Cấu hình cụm tiết theo từng cặp lớp–môn."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert

from .. import models
from ..database import SessionLocal

router = APIRouter(prefix="/api/lesson-blocks")
PositiveSize = Annotated[int, Field(strict=True, ge=1)]
Distribution = Literal["same_session", "different_sessions", "different_days"]


def rule_data(rule):
    return {"class_id": rule.class_id, "subject_id": rule.subject_id, "sizes": rule.sizes,
            "distribution": rule.distribution, "same_teacher": rule.same_teacher}


class BlockChoice(BaseModel):
    class_id: str
    sizes: list[PositiveSize] = Field(max_length=40)
    same_teacher: bool = False


class BlockUpdate(BaseModel):
    subject_id: str
    classes: list[BlockChoice] = Field(min_length=1)


class DistributionUpdate(BaseModel):
    class_id: str
    subject_id: str
    distribution: Distribution


@router.get("")
def read_block_editor() -> dict:
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        return {
            "subjects": [{"id": row.id, "name": row.name}
                         for row in session.scalars(select(models.Subject).order_by(models.Subject.name))],
            "classes": [{"id": row.id, "name": row.name}
                        for row in session.scalars(select(models.SchoolClass).order_by(models.SchoolClass.name))],
            "demands": [{"class_id": row.class_id, "subject_id": row.subject_id, "periods": row.periods_per_week}
                        for row in session.scalars(select(models.ClassSubjectDemand))],
            "rules": [rule_data(row) for row in session.scalars(select(models.LessonBlockRule))],
        }


@router.put("")
def save_block_rules(payload: BlockUpdate) -> dict:
    if len({choice.class_id for choice in payload.classes}) != len(payload.classes):
        raise HTTPException(422, "Danh sách lớp có mục trùng.")
    saved_rules = []
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        if session.get(models.Subject, payload.subject_id) is None:
            raise HTTPException(422, "Môn học không còn tồn tại. Hãy tải lại trang.")
        for choice in payload.classes:
            school_class = session.get(models.SchoolClass, choice.class_id)
            if school_class is None:
                raise HTTPException(422, "Lớp không còn tồn tại. Hãy tải lại trang.")
            key = (choice.class_id, payload.subject_id)
            if not choice.sizes:
                rule = session.get(models.LessonBlockRule, key)
                if rule is not None:
                    session.delete(rule)
                continue
            demand = session.get(models.ClassSubjectDemand, key)
            if demand is None or sum(choice.sizes) != demand.periods_per_week:
                raise HTTPException(422, f"Tổng số tiết trong các cụm của lớp {school_class.name} "
                                    "phải bằng nhu cầu tiết học đã lưu. Hãy tải lại nếu nhu cầu vừa thay đổi.")
            sizes = sorted(choice.sizes, reverse=True)
            values = {
                "sizes": sizes,
                "same_teacher": len(sizes) > 1 and choice.same_teacher,
            }
            if len(sizes) == 1:
                values["distribution"] = "same_session"
            statement = insert(models.LessonBlockRule).values(
                class_id=choice.class_id, subject_id=payload.subject_id,
                **({"distribution": "same_session"} | values),
            )
            saved = session.scalars(statement.on_conflict_do_update(
                index_elements=["class_id", "subject_id"], set_=values,
            ).returning(models.LessonBlockRule)).one()
            saved_rules.append(rule_data(saved))
    return {"saved": True, "rules": saved_rules}


@router.put("/distribution")
def save_distribution(payload: DistributionUpdate) -> dict:
    with SessionLocal.begin() as session:
        session.execute(text("BEGIN IMMEDIATE"))
        key = (payload.class_id, payload.subject_id)
        rule = session.get(models.LessonBlockRule, key)
        demand = session.get(models.ClassSubjectDemand, key)
        if rule is None or len(rule.sizes) < 2 or demand is None or sum(rule.sizes) != demand.periods_per_week:
            raise HTTPException(422, "Hãy lưu cách chia hợp lệ có ít nhất hai cụm trước khi đổi phân bố.")
        rule.distribution = payload.distribution
        return {"saved": True, "rule": rule_data(rule)}
