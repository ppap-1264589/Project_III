"""Kiểm tra và chuẩn hóa dữ liệu biểu mẫu trên trang quản trị trước khi lưu SQLite."""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any

from .db_io import TABLE_COLUMNS, TABLE_PRIMARY_KEYS
from .helpers import weekday_index

LESSON = "Tiết học"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def cell_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def row_key(row: dict, columns: tuple[str, ...]) -> tuple[str, ...]:
    """Tạo khóa so sánh chuẩn hóa cho một dòng bảng (ép `period_number` về số nguyên nếu hợp lệ)."""
    return tuple(
        str(period) if column == "period_number" and (period := _integer(row.get(column))) is not None
        else cell_text(row.get(column))
        for column in columns
    )


def _valid_iso_date(value: Any) -> bool:
    try:
        dt.date.fromisoformat(cell_text(value))
        return True
    except ValueError:
        return False


def _error(code: str, message: str, table: str, row: int | None = None, column: str | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "table": table, "row": row, "column": column}


def validate_tables(tables: dict[str, list[dict]]) -> dict[str, Any]:
    """Kiểm tra các trường người dùng nhập trên web và chuẩn hóa cột theo `TABLE_COLUMNS`."""
    parsed = {
        table: [{column: row.get(column) for column in columns} for row in tables[table]]
        for table, columns in TABLE_COLUMNS.items()
    }
    errors: list[dict[str, Any]] = []

    def require(table: str, row_index: int, row: dict, column: str) -> None:
        if is_empty(row.get(column)):
            errors.append(_error("REQUIRED_VALUE_MISSING", f"Thiếu giá trị ở cột {column}.", table, row_index, column))

    for table, key_cols in TABLE_PRIMARY_KEYS.items():
        seen = set()
        for i, row in enumerate(parsed[table], 1):
            key = row_key(row, key_cols)
            if any(not part for part in key):
                continue
            if key in seen:
                errors.append(_error("DUPLICATE_PRIMARY_KEY", f"Trùng khóa chính ({', '.join(key)}).", table, i, key_cols[0]))
            seen.add(key)

    class_ids = {cell_text(r["class_id"]) for r in parsed["classes"] if not is_empty(r["class_id"])}
    subject_ids = {cell_text(r["subject_id"]) for r in parsed["subjects"] if not is_empty(r["subject_id"])}
    teacher_ids = {cell_text(r["teacher_id"]) for r in parsed["teachers"] if not is_empty(r["teacher_id"])}

    for i, row in enumerate(parsed["classes"], 1):
        require("classes", i, row, "name")
        require("classes", i, row, "grade")
        if not is_empty(row["grade"]) and ((grade := _integer(row["grade"])) is None or grade < 1):
            errors.append(_error("INVALID_CLASS_GRADE", "Khối phải là số nguyên dương.", "classes", i, "grade"))

    for i, row in enumerate(parsed["subjects"], 1):
        require("subjects", i, row, "name")

    for i, row in enumerate(parsed["teachers"], 1):
        require("teachers", i, row, "display_name")

    for i, row in enumerate(parsed["teacher_subjects"], 1):
        if cell_text(row["teacher_id"]) not in teacher_ids:
            errors.append(_error("UNKNOWN_TEACHER", f"Không tìm thấy giáo viên {cell_text(row['teacher_id'])}.", "teacher_subjects", i, "teacher_id"))
        if cell_text(row["subject_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['subject_id'])}.", "teacher_subjects", i, "subject_id"))
        raw_classes = row.get("excluded_class_ids")
        if raw_classes is None or raw_classes == "":
            row["excluded_class_ids"] = []
        elif not isinstance(raw_classes, list):
            errors.append(_error("INVALID_CLASS_LIST", "Danh sách lớp không phụ trách không hợp lệ.", "teacher_subjects", i, "excluded_class_ids"))
            row["excluded_class_ids"] = []
        else:
            normalized = sorted({cell_text(cid) for cid in raw_classes if not is_empty(cid)})
            for cid in normalized:
                if cid not in class_ids:
                    errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cid}.", "teacher_subjects", i, "excluded_class_ids"))
            row["excluded_class_ids"] = normalized

    for i, row in enumerate(parsed["class_subject_demands"], 1):
        if cell_text(row["class_id"]) not in class_ids:
            errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cell_text(row['class_id'])}.", "class_subject_demands", i, "class_id"))
        if cell_text(row["subject_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['subject_id'])}.", "class_subject_demands", i, "subject_id"))
        if (count := _integer(row["periods_per_week"])) is None or not 1 <= count <= 40:
            errors.append(_error("INVALID_PERIOD_COUNT", "Số tiết phải là số nguyên từ 1 đến 40.", "class_subject_demands", i, "periods_per_week"))

    lesson_slots, seen_slots, day_spans = set(), set(), defaultdict(list)
    for i, row in enumerate(parsed["time_slots"], 1):
        for col in ("time_slot_id", "weekday", "session", "slot_type"):
            require("time_slots", i, row, col)
        weekday, session, kind = cell_text(row["weekday"]), cell_text(row["session"]), cell_text(row["slot_type"])
        period = _integer(row["period_number"])
        dur = _integer(row["duration_minutes"])
        brk = _integer(row["break_after_minutes"])
        match = TIME_RE.fullmatch(cell_text(row["start_time"]))
        if weekday and weekday_index(weekday) is None:
            errors.append(_error("INVALID_TIME_SLOT", f"Không nhận diện được thứ “{weekday}”.", "time_slots", i, "weekday"))
        if kind and kind not in (LESSON, "Hoạt động"):
            errors.append(_error("INVALID_TIME_SLOT", "Loại khung phải là “Tiết học” hoặc “Hoạt động”.", "time_slots", i, "slot_type"))
        if period is None or period < 1:
            errors.append(_error("INVALID_TIME_SLOT", "Số tiết phải là số nguyên dương.", "time_slots", i, "period_number"))
        if not match:
            errors.append(_error("INVALID_TIME_SLOT", "Giờ bắt đầu phải theo định dạng HH:MM.", "time_slots", i, "start_time"))
        if dur is None or not 1 <= dur <= 720:
            errors.append(_error("INVALID_TIME_SLOT", "Thời lượng phải từ 1 đến 720 phút.", "time_slots", i, "duration_minutes"))
        if brk is None or not 0 <= brk <= 720:
            errors.append(_error("INVALID_TIME_SLOT", "Thời gian nghỉ phải từ 0 đến 720 phút.", "time_slots", i, "break_after_minutes"))
        if weekday and session and kind in (LESSON, "Hoạt động") and period and period >= 1:
            day_key = weekday_index(weekday)
            day_bucket = day_key if day_key is not None else weekday
            slot_key = (day_bucket, session, kind, period)
            if slot_key in seen_slots:
                errors.append(_error("DUPLICATE_TIME_SLOT", f"Trùng khung {weekday} · {session} · Tiết {period}.", "time_slots", i, "period_number"))
            seen_slots.add(slot_key)
            if kind == LESSON:
                lesson_slots.add((weekday, session, period))
        if weekday and match and dur and dur >= 1:
            start = int(match.group(1)) * 60 + int(match.group(2))
            day_key = weekday_index(weekday)
            day_bucket = day_key if day_key is not None else weekday
            if any(start < prev_end and prev_start < start + dur for prev_start, prev_end in day_spans[day_bucket]):
                errors.append(_error("OVERLAPPING_TIME_SLOT", f"Khung giờ {weekday} bị chồng lấn thời gian.", "time_slots", i, "start_time"))
            day_spans[day_bucket].append((start, start + dur))

    for table, col, ids, code, label in (
        ("teacher_unavailable_slots", "teacher_id", teacher_ids, "UNKNOWN_TEACHER", "giáo viên"),
        ("class_unavailable_slots", "class_id", class_ids, "UNKNOWN_CLASS", "lớp"),
        ("subject_unavailable_slots", "subject_id", subject_ids, "UNKNOWN_SUBJECT", "môn"),
    ):
        for i, row in enumerate(parsed[table], 1):
            if cell_text(row[col]) not in ids:
                errors.append(_error(code, f"Không tìm thấy {label} {cell_text(row[col])}.", table, i, col))
            period = _integer(row["period_number"])
            if period is None or (cell_text(row["weekday"]), cell_text(row["session"]), period) not in lesson_slots:
                errors.append(_error("UNKNOWN_TIME_SLOT", "Không tìm thấy khung Tiết học tương ứng.", table, i, "period_number"))

    semester_rows = parsed["semester_config"]
    if len(semester_rows) != 1:
        errors.append(_error("SEMESTER_ROW_COUNT", "Cần đúng một dòng cấu hình học kỳ đang sử dụng.", "semester_config"))
    else:
        sem = semester_rows[0]
        require("semester_config", 1, sem, "semester_id")
        require("semester_config", 1, sem, "name")
        if not _valid_iso_date(sem.get("start_date")):
            errors.append(_error("INVALID_SEMESTER_START_DATE", "Ngày bắt đầu học kỳ phải là một ngày hợp lệ.", "semester_config", 1, "start_date"))
        if (weeks := _integer(sem.get("duration_weeks"))) is None or not 1 <= weeks <= 52:
            errors.append(_error("INVALID_SEMESTER_WEEKS", "Số tuần học kỳ phải là số nguyên từ 1 đến 52.", "semester_config", 1, "duration_weeks"))

    for i, row in enumerate(parsed["school_holidays"], 1):
        require("school_holidays", i, row, "holiday_id")
        require("school_holidays", i, row, "name")
        if not _valid_iso_date(row.get("date")):
            msg = "Chưa nhập ngày nghỉ." if is_empty(row.get("date")) else "Ngày nghỉ không tồn tại hoặc sai định dạng."
            errors.append(_error("INVALID_HOLIDAY_DATE", msg, "school_holidays", i, "date"))

    return {"valid": not errors, "errors": errors, "data": parsed}
