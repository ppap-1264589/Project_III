"""Đọc / ghi toàn bộ các bảng dữ liệu đầu vào với database."""
import datetime as dt
import hashlib
import json

from sqlalchemy import JSON, delete, inspect, select
from sqlalchemy.orm import Session

from . import models
from .input_schema import DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK

MINIMUM_KEY = "minimum_periods_per_teacher"
MAXIMUM_KEY = "maximum_periods_per_teacher"
DAILY_MINIMUM_KEY = "minimum_periods_per_teacher_per_day"
DAILY_MAXIMUM_KEY = "maximum_periods_per_teacher_per_day"

# Tên bảng nghiệp vụ -> (model, {tên trường API: tên thuộc tính của model})
# THỨ TỰ QUAN TRỌNG: bảng cha (Lop, Mon, GiaoVien) phải đứng trước bảng con.
TABLES = {
    "Lop": (models.SchoolClass, {"lop_id": "id", "ten_lop": "name", "khoi": "grade"}),
    "Mon": (models.Subject, {"mon_id": "id", "ten_mon": "name"}),
    "GiaoVien": (models.Teacher, {"giao_vien_id": "id", "ten_hien_thi": "display_name"}),
    "GV_Mon": (models.TeacherSubject, {"giao_vien_id": "teacher_id", "mon_id": "subject_id", "lop_ids": "class_ids"}),
    "NhuCau": (models.ClassSubjectDemand, {
        "lop_id": "class_id", "mon_id": "subject_id", "so_tiet_tuan": "periods_per_week"}),
    "KhungGio": (models.TimeSlot, {
        "khung_gio_id": "id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number",
        "gio_bat_dau": "start_time", "thoi_luong_phut": "duration_minutes",
        "nghi_sau_tiet_phut": "break_after_minutes", "loai_khung": "slot_type"}),
    "GV_Ban": (models.TeacherUnavailableSlot, {
        "giao_vien_id": "teacher_id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number"}),
    "Lop_Ban": (models.ClassUnavailableSlot, {
        "lop_id": "class_id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number"}),
    "Mon_Ban": (models.SubjectUnavailableSlot, {
        "mon_id": "subject_id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number"}),
    "HocKy": (models.SemesterConfig, {
        "hoc_ky_id": "id", "ten_hoc_ky": "name", "ngay_bat_dau": "start_date", "so_tuan": "duration_weeks"}),
    "NgayNghi": (models.SchoolHoliday, {"ngay_nghi_id": "id", "ngay": "date", "ten_ngay_nghi": "name"}),
}


def _to_python(model, attr, value):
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
    for model, _ in reversed(TABLES.values()):
        session.execute(delete(model))


def apply_table_changes(session: Session, before: dict, after: dict) -> None:
    """Ghi các dòng đã thay đổi, theo thứ tự khóa ngoại."""
    changes = {}
    for sheet, (model, columns) in TABLES.items():
        mapper = inspect(model)
        key_attrs = [mapper.get_property_by_column(col).key for col in mapper.primary_key]

        def index(rows):
            values = [
                {attr: _to_python(model, attr, row[col]) for col, attr in columns.items()}
                for row in rows
            ]
            return {tuple(row[attr] for attr in key_attrs): row for row in values}

        old, new = index(before[sheet]), index(after[sheet])
        if old == new:
            continue
        removed = old.keys() - new.keys()
        added = new.keys() - old.keys()
        updated = {key for key in old.keys() & new.keys() if old[key] != new[key]}
        if sheet == "KhungGio":
            # Xóa trước để các tiết đổi vị trí cho nhau không va vào khóa duy nhất.
            removed |= updated
            added |= updated
            updated.clear()
        changes[sheet] = model, removed, [new[key] for key in added], {
            key: {attr: value for attr, value in new[key].items() if old[key][attr] != value}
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
            for attr, value in values.items():
                setattr(row, attr, value)
        session.add_all(model(**values) for values in added)
        session.flush()


def read_all(session: Session, sheets: set[str] | None = None) -> dict[str, list[dict]]:
    """Đọc các bảng thành {tên bảng: [dòng]}."""
    result = {}
    for sheet, (model, columns) in TABLES.items():
        if sheets is not None and sheet not in sheets:
            continue
        rows = session.scalars(select(model).order_by(*inspect(model).primary_key)).all()
        result[sheet] = [{col: _to_json(getattr(r, attr)) for col, attr in columns.items()} for r in rows]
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


OBJECTIVE_MODE_KEY = "objective_mode"


def get_objective_mode(session: Session) -> int:
    return 1 if (get_optional_limit(session, OBJECTIVE_MODE_KEY) or 0) >= 1 else 0


def get_maximum(session: Session) -> int | None:
    return get_optional_limit(session, MAXIMUM_KEY)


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
        [r.class_id, r.subject_id, r.sizes, r.distribution, r.same_teacher, r.assigned_teacher_groups]
        for r in session.scalars(select(models.LessonBlockRule).order_by(models.LessonBlockRule.class_id, models.LessonBlockRule.subject_id))
    ]
    settings = {r.key: r.value for r in session.scalars(select(models.AppSetting).order_by(models.AppSetting.key))}
    raw = json.dumps({"t": read_all(session), "b": rules, "s": settings}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
