"""Các quy tắc kiểm tra dữ liệu sau khi đã đọc các bảng từ Excel."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import datetime as dt
from typing import Any, Iterator

from .helpers import weekday_index
from .input_schema import HEADER_ROW

LESSON = "Tiết học"
ACTIVITY = "Hoạt động"

# Các cột tạo thành khóa chính của từng bảng; hai dòng cùng khóa là trùng.
PRIMARY_KEYS = {
    "Lop": ("lop_id",), "Mon": ("mon_id",), "GiaoVien": ("giao_vien_id",),
    "PhanCong": ("phan_cong_id",), "KhungGio": ("khung_gio_id",),
    "GV_Mon": ("giao_vien_id", "mon_id"),
    "NhuCau": ("lop_id", "mon_id"),
    "GV_Ban": ("giao_vien_id", "thu", "buoi", "tiet_so"),
    "Lop_Ban": ("lop_id", "thu", "buoi", "tiet_so"),
    "HocKy": ("hoc_ky_id",), "NgayNghi": ("ngay_nghi_id",),
}


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    sheet: str | None = None
    row: int | None = None
    column: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_issue(code: str, message: str, sheet: str, row: int | None = None,
               column: str | None = None, severity: str = "error") -> Issue:
    return Issue(severity, code, message, sheet, row, column)


# ---------------------------------------------------------------------------
# Đọc giá trị ô
# ---------------------------------------------------------------------------

def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def cell_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _integer(value: Any) -> int | None:
    """Số nguyên từ ô Excel (int, float nguyên hoặc chuỗi số), ngược lại None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _date(value: Any) -> dt.date | None:
    """Ngày từ ô Excel (date, datetime hoặc chuỗi ISO), ngược lại None."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _json_value(value: Any) -> Any:
    if isinstance(value, dt.datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")
    if isinstance(value, dt.timedelta):
        total_minutes = int(value.total_seconds() // 60)
        return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"
    return value


def _numbered(rows: list[dict]) -> Iterator[tuple[int, dict]]:
    """(số dòng trong Excel, dòng); dữ liệu bắt đầu ngay dưới hàng tiêu đề."""
    return ((getattr(row, "excel_row", index), row)
            for index, row in enumerate(rows, start=HEADER_ROW + 1))


def _ids(rows: list[dict], column: str) -> set[str]:
    return {cell_text(row.get(column)) for row in rows if not is_empty(row.get(column))}


def _lesson_slot_keys(parsed) -> set[tuple[str, str, int | None]]:
    """(thứ, buổi, tiết) của các khung loại Tiết học."""
    return {
        (cell_text(row["thu"]), cell_text(row["buoi"]), _integer(row["tiet_so"]))
        for row in parsed["KhungGio"] if cell_text(row["loai_khung"]) == LESSON
    }


# ---------------------------------------------------------------------------
# Các nhóm quy tắc
# ---------------------------------------------------------------------------

def _validate_required_fields_and_keys(parsed, issues):
    for sheet_name, rows in parsed.items():
        for row_index, row in _numbered(rows):
            for col, value in row.items():
                if is_empty(value) and col != "ghi_chu":
                    issues.append(make_issue("REQUIRED_VALUE_MISSING", f"Thiếu giá trị ở cột {col}.",
                                             sheet_name, row_index, col))

        keys = PRIMARY_KEYS[sheet_name]
        seen: set[tuple[str, ...]] = set()
        for row_index, row in _numbered(rows):
            key = tuple(cell_text(row.get(col)) for col in keys)
            if any(not part for part in key):
                continue
            if key in seen:
                issues.append(make_issue("DUPLICATE_PRIMARY_KEY",
                                         f"Khóa {' + '.join(keys)} bị trùng: {' / '.join(key)}.",
                                         sheet_name, row_index))
            seen.add(key)


def _check_reference(issues, value, known, code, label, sheet, row_index, column):
    """Thêm lỗi nếu mã `value` không có trong `known`. Trả về True nếu mã hợp lệ."""
    if value in known:
        return True
    issues.append(make_issue(code, f"Không tìm thấy {label} {value}.", sheet, row_index, column))
    return False


def _positive_count(issues, row, sheet, row_index):
    """Số tiết/tuần của dòng, hoặc None (kèm lỗi) nếu không phải số nguyên dương."""
    count = _integer(row["so_tiet_tuan"])
    if count is None or count <= 0:
        issues.append(make_issue("INVALID_PERIOD_COUNT", "Số tiết phải là số nguyên dương.",
                                 sheet, row_index, "so_tiet_tuan"))
        return None
    return count


def _validate_demands_and_assignments(parsed, issues):
    class_ids = _ids(parsed["Lop"], "lop_id")
    subject_ids = _ids(parsed["Mon"], "mon_id")
    teacher_ids = _ids(parsed["GiaoVien"], "giao_vien_id")
    teacher_subjects: set[tuple[str, str]] = set()
    for row_index, row in _numbered(parsed["GV_Mon"]):
        teacher_id, subject_id = cell_text(row["giao_vien_id"]), cell_text(row["mon_id"])
        valid_teacher = _check_reference(issues, teacher_id, teacher_ids, "UNKNOWN_TEACHER", "giáo viên",
                                         "GV_Mon", row_index, "giao_vien_id")
        valid_subject = _check_reference(issues, subject_id, subject_ids, "UNKNOWN_SUBJECT", "môn",
                                         "GV_Mon", row_index, "mon_id")
        if valid_teacher and valid_subject:
            teacher_subjects.add((teacher_id, subject_id))

    demand_totals: dict[tuple[str, str], int] = {}
    for row_index, row in _numbered(parsed["NhuCau"]):
        class_id, subject_id = cell_text(row["lop_id"]), cell_text(row["mon_id"])
        _check_reference(issues, class_id, class_ids, "UNKNOWN_CLASS", "lớp", "NhuCau", row_index, "lop_id")
        _check_reference(issues, subject_id, subject_ids, "UNKNOWN_SUBJECT", "môn", "NhuCau", row_index, "mon_id")
        count = _positive_count(issues, row, "NhuCau", row_index)
        if count is not None:
            demand_totals[(class_id, subject_id)] = demand_totals.get((class_id, subject_id), 0) + count

    # PhanCong chỉ là dữ liệu tham khảo: kiểm tra mã và so số tiết với nhu cầu.
    assigned_totals: dict[tuple[str, str], int] = {}
    teacher_load: dict[str, int] = {teacher_id: 0 for teacher_id in teacher_ids}
    for row_index, row in _numbered(parsed["PhanCong"]):
        class_id, subject_id, teacher_id = map(cell_text, (row["lop_id"], row["mon_id"], row["giao_vien_id"]))
        _check_reference(issues, class_id, class_ids, "UNKNOWN_CLASS", "lớp", "PhanCong", row_index, "lop_id")
        _check_reference(issues, subject_id, subject_ids, "UNKNOWN_SUBJECT", "môn", "PhanCong", row_index, "mon_id")
        known_teacher = _check_reference(issues, teacher_id, teacher_ids, "UNKNOWN_TEACHER", "giáo viên",
                                         "PhanCong", row_index, "giao_vien_id")
        if known_teacher and (teacher_id, subject_id) not in teacher_subjects:
            issues.append(make_issue(
                "TEACHER_NOT_QUALIFIED", f"{teacher_id} chưa được khai báo chuyên môn {subject_id} trong GV_Mon.",
                "PhanCong", row_index, "giao_vien_id",
            ))
        count = _positive_count(issues, row, "PhanCong", row_index)
        if count is not None:
            assigned_totals[(class_id, subject_id)] = assigned_totals.get((class_id, subject_id), 0) + count
            if teacher_id in teacher_load:
                teacher_load[teacher_id] += count

    comparison_keys = demand_totals.keys() | assigned_totals.keys() if parsed["PhanCong"] else ()
    for key in sorted(comparison_keys):
        needed, assigned = demand_totals.get(key, 0), assigned_totals.get(key, 0)
        if needed != assigned:
            issues.append(make_issue(
                "REFERENCE_ASSIGNMENT_MISMATCH",
                f"Dữ liệu phân công tham khảo của lớp {key[0]}, môn {key[1]} là {assigned} tiết, "
                f"trong khi nhu cầu là {needed}. Thuật toán sẽ dùng nhu cầu lớp-môn làm đầu vào.",
                "PhanCong", severity="warning",
            ))

    return class_ids, subject_ids, teacher_ids, demand_totals, teacher_load


def _valid_slot_number(kind: str, period: int | None) -> bool:
    """Tiết học cần số tiết dương; hoạt động cần số tiết không âm."""
    if period is None:
        return False
    if kind == LESSON:
        return period > 0
    if kind == ACTIVITY:
        return period >= 0
    return False


def _parse_start_and_length(row) -> tuple[int, int]:
    """(phút bắt đầu tính từ 0:00, thời lượng phút). Ném ValueError/TypeError nếu sai định dạng."""
    raw_start = row["gio_bat_dau"]
    if isinstance(raw_start, dt.time):
        hour, minute = raw_start.hour, raw_start.minute
    elif isinstance(raw_start, dt.timedelta):
        total = int(raw_start.total_seconds() // 60)
        hour, minute = divmod(total, 60)
    else:
        parts = cell_text(raw_start).split(":")
        if len(parts) not in (2, 3):
            raise ValueError("Invalid time format")
        hour, minute = int(parts[0]), int(parts[1])
        if len(parts) == 3 and int(parts[2]) < 0:
            raise ValueError("Invalid seconds")
    length = _integer(row["thoi_luong_phut"])
    if not (0 <= hour <= 23 and 0 <= minute <= 59) or length is None or length <= 0:
        raise ValueError("Time out of range")
    begin = hour * 60 + minute
    if begin + length > 24 * 60:
        raise ValueError("Slot exceeds end of day")
    return begin, length


def _validate_integer_cell(issues, sheet, row_index, row, column, minimum, code, message):
    value = row[column]
    if is_empty(value):
        return
    number = _integer(value)
    if number is None or not minimum <= number <= 2**63 - 1:
        issues.append(make_issue(code, message, sheet, row_index, column))


def _validate_time_slots(parsed, teacher_ids, issues):
    for row_index, row in _numbered(parsed["KhungGio"]):
        _validate_integer_cell(
            issues, "KhungGio", row_index, row, "nghi_sau_tiet_phut", 0,
            "INVALID_SLOT_BREAK", "Số phút nghỉ sau tiết phải là số nguyên không âm và trong phạm vi lưu trữ.",
        )
        if not is_empty(row["thu"]) and weekday_index(row["thu"]) is None:
            issues.append(make_issue("INVALID_WEEKDAY", "Thứ không hợp lệ. Ví dụ: Thứ Hai, T2 hoặc Chủ nhật.",
                                     "KhungGio", row_index, "thu"))
        if not _valid_slot_number(cell_text(row["loai_khung"]), _integer(row["tiet_so"])):
            issues.append(make_issue(
                "INVALID_SLOT_TYPE_OR_NUMBER",
                "Tiết học cần số tiết dương; hoạt động có thể dùng tiết_so = 0 hoặc số tiết của khung sinh hoạt.",
                "KhungGio", row_index, "tiet_so",
            ))

    # Giáo viên chỉ đánh dấu bận ở khung dành cho tiết học.
    lesson_slots = {key for key in _lesson_slot_keys(parsed) if key[2] is not None}
    for row_index, row in _numbered(parsed["GV_Ban"]):
        teacher_id = cell_text(row["giao_vien_id"])
        key = (cell_text(row["thu"]), cell_text(row["buoi"]), _integer(row["tiet_so"]))
        _check_reference(issues, teacher_id, teacher_ids, "UNKNOWN_TEACHER", "giáo viên",
                         "GV_Ban", row_index, "giao_vien_id")
        if key not in lesson_slots:
            issues.append(make_issue("UNKNOWN_TIME_SLOT", "Khung bận không khớp một tiết học trong KhungGio.",
                                     "GV_Ban", row_index, "tiet_so"))

    # Hai khung trong cùng một ngày không được chồng giờ.
    spans_by_day: dict[str, list[tuple[int, int, int]]] = {}
    for row_index, row in _numbered(parsed["KhungGio"]):
        try:
            begin, length = _parse_start_and_length(row)
        except (ValueError, TypeError):
            issues.append(make_issue("INVALID_SLOT_TIME", "Giờ bắt đầu phải dạng HH:MM và thời lượng là số phút.",
                                     "KhungGio", row_index, "gio_bat_dau"))
            continue
        spans_by_day.setdefault(cell_text(row["thu"]), []).append((begin, begin + length, row_index))
    for day, spans in spans_by_day.items():
        spans.sort()
        for (_, end1, row1), (start2, _, row2) in zip(spans, spans[1:]):
            if start2 < end1:
                issues.append(make_issue("SLOT_OVERLAP", f"{day}: dòng {row1} và dòng {row2} bị chồng giờ.",
                                         "KhungGio", row2, "gio_bat_dau"))


def _validate_class_blocks(parsed, class_ids, issues):
    lesson_slots = {key for key in _lesson_slot_keys(parsed) if key[2] is not None}
    for row_index, row in _numbered(parsed["Lop_Ban"]):
        class_id = cell_text(row["lop_id"])
        key = (cell_text(row["thu"]), cell_text(row["buoi"]), _integer(row["tiet_so"]))
        _check_reference(issues, class_id, class_ids, "UNKNOWN_CLASS", "lớp", "Lop_Ban", row_index, "lop_id")
        if key not in lesson_slots:
            issues.append(make_issue("UNKNOWN_TIME_SLOT", "Khung bị chặn phải khớp với một tiết học.",
                                     "Lop_Ban", row_index, "tiet_so"))


def _validate_semester_and_holidays(parsed, issues):
    """Kiểm tra cấu hình học kỳ và định dạng ngày nghỉ. Trả về (ngày bắt đầu, ngày kết thúc) hoặc None."""
    semester_start = None
    semester_end = None
    semester_rows = parsed["HocKy"]
    if len(semester_rows) != 1:
        issues.append(make_issue("SEMESTER_ROW_COUNT", "Cần đúng một dòng cấu hình học kỳ đang sử dụng.", "HocKy"))
    else:
        semester = semester_rows[0]
        semester_start = _date(semester.get("ngay_bat_dau"))
        weeks = _integer(semester.get("so_tuan"))
        if semester_start is None:
            issues.append(make_issue("INVALID_SEMESTER_START_DATE", "Ngày bắt đầu học kỳ phải là một ngày hợp lệ.",
                                     "HocKy", HEADER_ROW + 1, "ngay_bat_dau"))
        if weeks is None or weeks <= 0 or weeks > 52:
            issues.append(make_issue("INVALID_SEMESTER_WEEKS", "Số tuần học kỳ phải là số nguyên từ 1 đến 52.",
                                     "HocKy", HEADER_ROW + 1, "so_tuan"))
        if semester_start is not None and weeks and weeks > 0:
            semester_end = semester_start + dt.timedelta(days=weeks * 7 - 1)

    for row_index, holiday in _numbered(parsed["NgayNghi"]):
        raw_date = holiday.get("ngay")
        if _date(raw_date) is None:
            message = ("Chưa nhập ngày nghỉ." if raw_date is None or raw_date == ""
                       else "Ngày nghỉ không tồn tại hoặc sai định dạng.")
            issues.append(make_issue("INVALID_HOLIDAY_DATE", message, "NgayNghi", row_index, "ngay"))

    return semester_start, semester_end


def _reference_load_warnings(parsed, teacher_load, min_periods):
    if not parsed["PhanCong"]:
        return []
    return [
        make_issue(
            "REFERENCE_TEACHER_LOAD_BELOW_MIN",
            f"Dữ liệu phân công tham khảo của {teacher_id} có {load} tiết; mức tối thiểu đang cấu hình "
            f"là {min_periods}. Đây chưa phải tải từ kết quả thuật toán.",
            "PhanCong", severity="warning",
        )
        for teacher_id, load in sorted(teacher_load.items()) if load < min_periods
    ]


# ---------------------------------------------------------------------------
# Hàm chính
# ---------------------------------------------------------------------------

def validate_input(parsed, issues: list[Issue], min_periods: int) -> dict[str, Any]:
    """Kiểm tra mọi bảng. `issues` chứa sẵn lỗi từ bước đọc file và được bổ sung thêm."""
    _validate_required_fields_and_keys(parsed, issues)
    for row_index, row in _numbered(parsed["Lop"]):
        _validate_integer_cell(
            issues, "Lop", row_index, row, "khoi", 1,
            "INVALID_CLASS_GRADE", "Khối phải là số nguyên dương và trong phạm vi lưu trữ.",
        )
    class_ids, subject_ids, teacher_ids, demand_totals, teacher_load = _validate_demands_and_assignments(parsed, issues)
    _validate_time_slots(parsed, teacher_ids, issues)
    _validate_class_blocks(parsed, class_ids, issues)
    warnings = [item for item in issues if item.severity == "warning"]
    warnings += _reference_load_warnings(parsed, teacher_load, min_periods)
    semester_start, semester_end = _validate_semester_and_holidays(parsed, issues)

    errors = [item for item in issues if item.severity == "error"]
    return {
        "valid": not errors,
        "errors": [item.as_dict() for item in errors],
        "warnings": [item.as_dict() for item in warnings],
        "summary": {
            "classes": len(class_ids),
            "subjects": len(subject_ids),
            "teachers": len(teacher_ids),
            "weekly_demand_periods": sum(demand_totals.values()),
            "teacher_loads": teacher_load,
            "minimum_periods_per_teacher": min_periods,
            "semester_start": semester_start.isoformat() if semester_start else None,
            "semester_end": semester_end.isoformat() if semester_end else None,
            "holiday_count": len(parsed["NgayNghi"]),
        },
        "data": {
            table: [{key: _json_value(value) for key, value in row.items()} for row in rows]
            for table, rows in parsed.items()
        },
    }
