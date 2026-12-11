"""Đọc / ghi toàn bộ các bảng dữ liệu đầu vào với database."""
import datetime as dt
import hashlib
import json

from sqlalchemy import JSON, delete, inspect, select
from sqlalchemy.orm import Session

from . import models

DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK = 19
MINIMUM_KEY = "minimum_periods_per_teacher"
MAXIMUM_KEY = "maximum_periods_per_teacher"
DAILY_MINIMUM_KEY = "minimum_periods_per_teacher_per_day"
DAILY_MAXIMUM_KEY = "maximum_periods_per_teacher_per_day"
OBJECTIVE_MODE_KEY = "objective_mode"

# THỨ TỰ QUAN TRỌNG: bảng cha (classes, subjects, teachers) phải đứng trước bảng con.
TABLE_MODELS = (
    models.SchoolClass,
    models.Subject,
    models.Teacher,
    models.TeacherSubject,
    models.ClassSubjectDemand,
    models.TimeSlot,
    models.TeacherUnavailableSlot,
    models.ClassUnavailableSlot,
    models.SubjectUnavailableSlot,
    models.SemesterConfig,
    models.SchoolHoliday,
)
TABLES = {model.__tablename__: model for model in TABLE_MODELS}
TABLE_COLUMNS = {
    model.__tablename__: tuple(attr.key for attr in inspect(model).column_attrs)
    for model in TABLE_MODELS
}
TABLE_PRIMARY_KEYS = {
    model.__tablename__: tuple(
        inspect(model).get_property_by_column(col).key for col in inspect(model).primary_key
    )
    for model in TABLE_MODELS
}


def _to_python(model, attr: str, value):
    """Ép giá trị từ JSON về đúng kiểu của cột (int, date, list, str)."""
    col_type = getattr(model, attr).type
    if isinstance(col_type, JSON):
        if not value:
            return []
        return sorted({str(item).strip() for item in value if str(item).strip()})
    kind = col_type.python_type
    if kind is int:
        return int(value)
    if kind is dt.date:
        return dt.date.fromisoformat(str(value)[:10])
    return "" if value is None else str(value)


def _to_json(value):
    return value.isoformat() if isinstance(value, dt.date) else value


def clear_all(session: Session) -> None:
    """Xóa hết dữ liệu đầu vào (cùng 1 transaction). Cài đặt app được giữ nguyên."""
    for model in reversed(TABLE_MODELS):
        session.execute(delete(model))


def apply_table_changes(session: Session, before: dict, after: dict) -> None:
    """Ghi các dòng đã thay đổi, theo thứ tự khóa ngoại."""
    changes = {}
    for table, model in TABLES.items():
        columns = TABLE_COLUMNS[table]
        key_cols = TABLE_PRIMARY_KEYS[table]

        def index(rows):
            values = [{col: _to_python(model, col, row[col]) for col in columns} for row in rows]
            return {tuple(row[col] for col in key_cols): row for row in values}

        old, new = index(before[table]), index(after[table])
        if old == new:
            continue
        removed = old.keys() - new.keys()
        added = new.keys() - old.keys()
        updated = {key for key in old.keys() & new.keys() if old[key] != new[key]}
        if table == "time_slots":
            # Xóa trước để các tiết đổi vị trí cho nhau không va vào khóa duy nhất.
            removed |= updated
            added |= updated
            updated.clear()
        changes[table] = model, removed, [new[key] for key in added], {
            key: {col: value for col, value in new[key].items() if old[key][col] != value}
            for key in updated
        }

    for model, removed, _, _ in reversed(changes.values()):
        for key in removed:
            row = session.get(model, key)
            if row is not None:
                session.delete(row)
        session.flush()
    for model, _, added, updated in changes.values():
        for key, values in updated.items():
            row = session.get(model, key)
            if row is None:
                continue
            for col, value in values.items():
                setattr(row, col, value)
        session.add_all(model(**values) for values in added)
        session.flush()


def read_all(session: Session, tables: set[str] | None = None) -> dict[str, list[dict]]:
    """Đọc các bảng thành {tên bảng: [dòng]}."""
    result = {}
    for table, model in TABLES.items():
        if tables is not None and table not in tables:
            continue
        columns = TABLE_COLUMNS[table]
        rows = session.scalars(select(model).order_by(*inspect(model).primary_key)).all()
        result[table] = [{col: _to_json(getattr(row, col)) for col in columns} for row in rows]
    return result


def get_minimum(session: Session) -> int | None:
    """Mức tiết tối thiểu mỗi giáo viên, hoặc None nếu đã bỏ giới hạn."""
    item = session.get(models.AppSetting, MINIMUM_KEY)
    if item is not None and item.value == "":
        return None
    try:
        return max(0, int(item.value)) if item else DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK
    except ValueError:
        return DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK


def get_objective_mode(session: Session) -> int:
    return 1 if (get_optional_limit(session, OBJECTIVE_MODE_KEY) or 0) >= 1 else 0


def get_optional_limit(session: Session, key: str) -> int | None:
    item = session.get(models.AppSetting, key)
    if item is None or item.value == "":
        return None
    try:
        return int(item.value)
    except ValueError:
        return None


def has_saved_timetable(session: Session) -> bool:
    """Kiểm tra xem đã có thời khóa biểu được lưu trong SQLite chưa."""
    return session.scalar(
        select(models.SavedTimetable.id).where(models.SavedTimetable.id == models.SAVED_TIMETABLE_ID)
    ) is not None


def compute_input_fingerprint(session: Session) -> str:
    """Mã băm SHA-256 của toàn bộ dữ liệu đầu vào, ràng buộc và hàm mục tiêu."""
    rules = [
        [r.class_id, r.subject_id, r.sizes, r.distribution, r.teacher_groups]
        for r in session.scalars(select(models.LessonBlockRule).order_by(models.LessonBlockRule.class_id, models.LessonBlockRule.subject_id))
    ]
    settings = {r.key: r.value for r in session.scalars(select(models.AppSetting).order_by(models.AppSetting.key))}
    raw = json.dumps({"t": read_all(session), "b": rules, "s": settings}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
