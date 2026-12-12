"""Cấu hình cụm tiết theo từng cặp lớp–môn."""
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .. import models
from ..database import SessionLocal, read_session, write_session

router = APIRouter(prefix="/api/timetable/constraints/lesson-blocks")
PositiveSize = Annotated[int, Field(strict=True, ge=1)]
Distribution = Literal["different_sessions", "different_days"]
DEFAULT_DISTRIBUTION: Distribution = "different_sessions"


def rule_data(rule):
    return {"class_id": rule.class_id, "subject_id": rule.subject_id, "sizes": rule.sizes,
            "distribution": rule.distribution, "teacher_groups": rule.teacher_groups}


class BlockChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_id: str
    subject_id: str
    sizes: list[PositiveSize] = Field(max_length=40)
    teacher_groups: list[list[Annotated[int, Field(strict=True, ge=0)]]] = Field(default_factory=list)
    distribution: Distribution | None = None


class BlockBatchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[BlockChoice] = Field(min_length=1)


def _rule_values(choice):
    """Giá trị cần ghi cho một cách chia cụm hợp lệ.

    Cụm sắp từ dài đến ngắn, chỉ số trong nhóm được chuyển theo thứ tự mới và sắp ổn định.
    Mọi cụm đều bắt buộc nằm trong đúng một nhóm giáo viên (không có cụm tự do hay nhóm rỗng).
    Không gửi distribution thì giữ phân bố đang lưu (dòng mới mặc định "different_sessions").
    """
    order = sorted(range(len(choice.sizes)), key=choice.sizes.__getitem__, reverse=True)
    sizes = [choice.sizes[index] for index in order]
    groups = choice.teacher_groups
    if not groups or any(not group for group in groups):
        raise HTTPException(422, "Mọi cụm phải hợp lệ và nằm trong đúng một nhóm giáo viên (không có nhóm rỗng).")
    members = [index for group in groups for index in group]
    if len(members) != len(order) or set(members) != set(range(len(order))):
        raise HTTPException(422, "Mọi cụm phải hợp lệ và nằm trong đúng một nhóm giáo viên.")
    new_index = {old: new for new, old in enumerate(order)}
    normalized_groups = sorted(
        (sorted(new_index[index] for index in group) for group in groups),
        key=lambda group: group[0],
    )
    values = {"sizes": sizes, "teacher_groups": normalized_groups}
    if len(sizes) == 1:
        values["distribution"] = DEFAULT_DISTRIBUTION
    elif choice.distribution is not None:
        values["distribution"] = choice.distribution
    return values


def apply_block_rules_in_session(session, choices: list[BlockChoice]) -> list[dict]:
    """Ghi danh sách quy tắc cụm tiết trong phiên đang mở (dùng chung cho PUT lẻ và lưu tất cả)."""
    if len({(choice.class_id, choice.subject_id) for choice in choices}) != len(choices):
        raise HTTPException(422, "Danh sách có cặp lớp và môn bị trùng.")
    saved_rules = []
    for choice in choices:
        if session.get(models.Subject, choice.subject_id) is None:
            raise HTTPException(422, "Môn học không còn tồn tại. Hãy tải lại trang.")
        school_class = session.get(models.SchoolClass, choice.class_id)
        if school_class is None:
            raise HTTPException(422, "Lớp không còn tồn tại. Hãy tải lại trang.")
        key = (choice.class_id, choice.subject_id)
        if not choice.sizes:
            rule = session.get(models.LessonBlockRule, key)
            if rule is not None:
                session.delete(rule)
            continue
        values = _rule_values(choice)
        demand = session.get(models.ClassSubjectDemand, key)
        if demand is None or sum(choice.sizes) != demand.periods_per_week:
            raise HTTPException(422, f"Tổng số tiết trong các cụm của lớp {school_class.name} "
                                "phải bằng nhu cầu tiết học đã lưu. Hãy tải lại nếu nhu cầu vừa thay đổi.")
        statement = insert(models.LessonBlockRule).values(
            class_id=choice.class_id, subject_id=choice.subject_id,
            **({"distribution": DEFAULT_DISTRIBUTION} | values),
        )
        saved = session.scalars(statement.on_conflict_do_update(
            index_elements=["class_id", "subject_id"], set_=values,
        ).returning(models.LessonBlockRule)).one()
        saved_rules.append(rule_data(saved))
    return saved_rules


@router.get("")
def read_block_editor() -> dict:
    with read_session(SessionLocal) as session:
        return {
            "subjects": [{"id": row.subject_id, "name": row.name}
                         for row in session.scalars(select(models.Subject).order_by(models.Subject.subject_id))],
            "classes": [{"id": row.class_id, "name": row.name, "grade": row.grade}
                        for row in session.scalars(select(models.SchoolClass).order_by(models.SchoolClass.name))],
            "demands": [{"class_id": row.class_id, "subject_id": row.subject_id, "periods": row.periods_per_week}
                        for row in session.scalars(select(models.ClassSubjectDemand))],
            "rules": [rule_data(row) for row in session.scalars(select(models.LessonBlockRule))],
        }


@router.put("")
def save_block_rules(payload: BlockBatchUpdate) -> dict:
    with write_session(SessionLocal) as session:
        saved_rules = apply_block_rules_in_session(session, payload.rules)
    return {"saved": True, "rules": saved_rules}
