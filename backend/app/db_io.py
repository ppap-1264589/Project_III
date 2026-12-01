"""Đọc / ghi toàn bộ các bảng dữ liệu đầu vào với database."""
import datetime as dt

from sqlalchemy import delete, inspect, select
from sqlalchemy.orm import Session

from . import models
from .input_schema import DEFAULT_MIN_TEACHING_PERIODS_PER_WEEK

MINIMUM_KEY = "minimum_periods_per_teacher"
MAXIMUM_KEY = "maximum_periods_per_teacher"
DAILY_MINIMUM_KEY = "minimum_periods_per_teacher_per_day"
DAILY_MAXIMUM_KEY = "maximum_periods_per_teacher_per_day"

# Tên sheet Excel -> (model, {tên cột Excel: tên thuộc tính của model})
# THỨ TỰ QUAN TRỌNG: bảng cha (Lop, Mon, GiaoVien) phải đứng trước bảng con.
TABLES = {
    "Lop": (models.SchoolClass, {"lop_id": "id", "ten_lop": "name", "khoi": "grade"}),
    "Mon": (models.Subject, {"mon_id": "id", "ten_mon": "name"}),
    "GiaoVien": (models.Teacher, {"giao_vien_id": "id", "ten_hien_thi": "display_name"}),
    "GV_Mon": (models.TeacherSubject, {"giao_vien_id": "teacher_id", "mon_id": "subject_id"}),
    "NhuCau": (models.ClassSubjectDemand, {
        "lop_id": "class_id", "mon_id": "subject_id", "so_tiet_tuan": "periods_per_week"}),
    "PhanCong": (models.TeachingAssignment, {
        "phan_cong_id": "id", "lop_id": "class_id", "mon_id": "subject_id",
        "giao_vien_id": "teacher_id", "so_tiet_tuan": "periods_per_week"}),
    "KhungGio": (models.TimeSlot, {
        "khung_gio_id": "id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number",
        "gio_bat_dau": "start_time", "thoi_luong_phut": "duration_minutes",
        "nghi_sau_tiet_phut": "break_after_minutes", "loai_khung": "slot_type", "ghi_chu": "note"}),
    "GV_Ban": (models.TeacherUnavailableSlot, {
        "giao_vien_id": "teacher_id", "thu": "weekday", "buoi": "session",
        "tiet_so": "period_number", "ghi_chu": "note"}),
    "Lop_Ban": (models.ClassUnavailableSlot, {
        "lop_id": "class_id", "thu": "weekday", "buoi": "session", "tiet_so": "period_number"}),
    "HocKy": (models.SemesterConfig, {
        "hoc_ky_id": "id", "ten_hoc_ky": "name", "ngay_bat_dau": "start_date", "so_tuan": "duration_weeks"}),
    "NgayNghi": (models.SchoolHoliday, {"ngay_nghi_id": "id", "ngay": "date", "ten_ngay_nghi": "name"}),
}


def _to_python(model, attr, value):
    """Ép giá trị từ Excel/JSON về đúng kiểu của cột (int, date, str)."""
    kind = getattr(model, attr).type.python_type
    if kind is int:
        return int(value)
    if kind is dt.date:
        return dt.date.fromisoformat(str(value)[:10])
    return "" if value is None else str(value)


def _to_json(value):
    return value.isoformat() if isinstance(value, dt.date) else value


def replace_all(session: Session, data: dict[str, list[dict]]) -> None:
    """Xóa hết dữ liệu đầu vào rồi ghi lại từ `data` (cùng 1 transaction). Cài đặt app được giữ nguyên."""
    for model, _ in reversed(TABLES.values()):
        session.execute(delete(model))
    for sheet, (model, columns) in TABLES.items():
        session.add_all(
            model(**{attr: _to_python(model, attr, row[col]) for col, attr in columns.items()})
            for row in data[sheet]
        )
        session.flush()  # ghi bảng cha trước khi ghi bảng con
    prune_lesson_rules(session)


def apply_table_changes(session: Session, before: dict, after: dict) -> set[str]:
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
            session.delete(session.get(model, key))
        session.flush()
    for model, _, added, updated in changes.values():
        for key, values in updated.items():
            row = session.get(model, key)
            for attr, value in values.items():
                setattr(row, attr, value)
        session.add_all(model(**values) for values in added)
        session.flush()
    if changes.keys() & {"Lop", "Mon", "GiaoVien", "GV_Mon", "NhuCau", "KhungGio"}:
        prune_lesson_rules(session)
    return set(changes)


def prune_lesson_rules(session: Session) -> None:
    rules = models.LessonBlockRule
    options = models.LessonOption
    demand = models.ClassSubjectDemand
    qualified = models.TeacherSubject
    session.execute(delete(options).where(
        ~select(demand).where(demand.class_id == options.class_id,
                              demand.subject_id == options.subject_id,
                              demand.periods_per_week > 0).exists()
        | ~select(qualified).where(qualified.teacher_id == options.teacher_id,
                                   qualified.subject_id == options.subject_id).exists()
        | ~options.slot_id.in_(select(models.TimeSlot.id).where(models.TimeSlot.slot_type == "Tiết học"))
    ))
    session.execute(delete(rules).where(
        ~rules.class_id.in_(select(models.SchoolClass.id))
        | ~rules.subject_id.in_(select(models.Subject.id))
    ))


def read_all(session: Session, sheets: set[str] | None = None) -> dict[str, list[dict]]:
    """Đọc các bảng thành {tên sheet: [dòng]} với tên cột như trong Excel."""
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
    return int(item.value) if item is not None else None
