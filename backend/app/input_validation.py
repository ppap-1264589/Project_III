"""Kiểm tra và chuẩn hóa dữ liệu biểu mẫu trên trang quản trị trước khi lưu SQLite."""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from typing import Any

from .helpers import weekday_index
from .input_schema import SHEETS

LESSON = "Tiết học"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
PK_COLUMNS = {
    "Lop": ("lop_id",), "Mon": ("mon_id",), "GiaoVien": ("giao_vien_id",),
    "GV_Mon": ("giao_vien_id", "mon_id"), "NhuCau": ("lop_id", "mon_id"),
    "KhungGio": ("khung_gio_id",),
    "GV_Ban": ("giao_vien_id", "thu", "buoi", "tiet_so"),
    "Lop_Ban": ("lop_id", "thu", "buoi", "tiet_so"),
    "Mon_Ban": ("mon_id", "thu", "buoi", "tiet_so"),
    "HocKy": ("hoc_ky_id",), "NgayNghi": ("ngay_nghi_id",),
}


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
    """Tạo khóa so sánh chuẩn hóa cho một dòng bảng (ép `tiet_so` về số nguyên nếu hợp lệ)."""
    return tuple(
        str(period) if column == "tiet_so" and (period := _integer(row.get(column))) is not None
        else cell_text(row.get(column))
        for column in columns
    )


def _valid_iso_date(value: Any) -> bool:
    try:
        dt.date.fromisoformat(cell_text(value))
        return True
    except ValueError:
        return False


def _error(code: str, message: str, sheet: str, row: int | None = None, column: str | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "sheet": sheet, "row": row, "column": column}


def validate_tables(tables: dict[str, list[dict]]) -> dict[str, Any]:
    """Kiểm tra các trường người dùng nhập trên web và chuẩn hóa cột theo `SHEETS`."""
    parsed = {
        table: [{column: row.get(column) for column in columns} for row in tables[table]]
        for table, columns in SHEETS.items()
    }
    errors: list[dict[str, Any]] = []

    def require(table: str, row_index: int, row: dict, column: str) -> None:
        if is_empty(row.get(column)):
            errors.append(_error("REQUIRED_VALUE_MISSING", f"Thiếu giá trị ở cột {column}.", table, row_index, column))

    for table, key_cols in PK_COLUMNS.items():
        seen = set()
        for i, row in enumerate(parsed[table], 1):
            key = row_key(row, key_cols)
            if any(not part for part in key):
                continue
            if key in seen:
                errors.append(_error("DUPLICATE_PRIMARY_KEY", f"Trùng khóa chính ({', '.join(key)}).", table, i, key_cols[0]))
            seen.add(key)

    class_ids = {cell_text(r["lop_id"]) for r in parsed["Lop"] if not is_empty(r["lop_id"])}
    subject_ids = {cell_text(r["mon_id"]) for r in parsed["Mon"] if not is_empty(r["mon_id"])}
    teacher_ids = {cell_text(r["giao_vien_id"]) for r in parsed["GiaoVien"] if not is_empty(r["giao_vien_id"])}

    for i, row in enumerate(parsed["Lop"], 1):
        require("Lop", i, row, "ten_lop")
        require("Lop", i, row, "khoi")
        if not is_empty(row["khoi"]) and ((grade := _integer(row["khoi"])) is None or grade < 1):
            errors.append(_error("INVALID_CLASS_GRADE", "Khối phải là số nguyên dương.", "Lop", i, "khoi"))

    for i, row in enumerate(parsed["Mon"], 1):
        require("Mon", i, row, "ten_mon")

    for i, row in enumerate(parsed["GiaoVien"], 1):
        require("GiaoVien", i, row, "ten_hien_thi")

    for i, row in enumerate(parsed["GV_Mon"], 1):
        if cell_text(row["giao_vien_id"]) not in teacher_ids:
            errors.append(_error("UNKNOWN_TEACHER", f"Không tìm thấy giáo viên {cell_text(row['giao_vien_id'])}.", "GV_Mon", i, "giao_vien_id"))
        if cell_text(row["mon_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['mon_id'])}.", "GV_Mon", i, "mon_id"))
        raw_classes = row.get("lop_khong_day_ids")
        if raw_classes is None or raw_classes == "":
            row["lop_khong_day_ids"] = []
        elif not isinstance(raw_classes, list):
            errors.append(_error("INVALID_CLASS_LIST", "Danh sách lớp không phụ trách không hợp lệ.", "GV_Mon", i, "lop_khong_day_ids"))
            row["lop_khong_day_ids"] = []
        else:
            normalized = sorted({cell_text(cid) for cid in raw_classes if not is_empty(cid)})
            for cid in normalized:
                if cid not in class_ids:
                    errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cid}.", "GV_Mon", i, "lop_khong_day_ids"))
            row["lop_khong_day_ids"] = normalized

    for i, row in enumerate(parsed["NhuCau"], 1):
        if cell_text(row["lop_id"]) not in class_ids:
            errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cell_text(row['lop_id'])}.", "NhuCau", i, "lop_id"))
        if cell_text(row["mon_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['mon_id'])}.", "NhuCau", i, "mon_id"))
        if (count := _integer(row["so_tiet_tuan"])) is None or not 1 <= count <= 40:
            errors.append(_error("INVALID_PERIOD_COUNT", "Số tiết phải là số nguyên từ 1 đến 40.", "NhuCau", i, "so_tiet_tuan"))

    lesson_slots, seen_slots, day_spans = set(), set(), defaultdict(list)
    for i, row in enumerate(parsed["KhungGio"], 1):
        for col in ("khung_gio_id", "thu", "buoi", "loai_khung"):
            require("KhungGio", i, row, col)
        thu, buoi, kind = cell_text(row["thu"]), cell_text(row["buoi"]), cell_text(row["loai_khung"])
        period = _integer(row["tiet_so"])
        dur = _integer(row["thoi_luong_phut"])
        brk = _integer(row["nghi_sau_tiet_phut"])
        match = TIME_RE.fullmatch(cell_text(row["gio_bat_dau"]))
        if thu and weekday_index(thu) is None:
            errors.append(_error("INVALID_TIME_SLOT", f"Không nhận diện được thứ “{thu}”.", "KhungGio", i, "thu"))
        if kind and kind not in (LESSON, "Hoạt động"):
            errors.append(_error("INVALID_TIME_SLOT", "Loại khung phải là “Tiết học” hoặc “Hoạt động”.", "KhungGio", i, "loai_khung"))
        if period is None or period < 1:
            errors.append(_error("INVALID_TIME_SLOT", "Số tiết phải là số nguyên dương.", "KhungGio", i, "tiet_so"))
        if not match:
            errors.append(_error("INVALID_TIME_SLOT", "Giờ bắt đầu phải theo định dạng HH:MM.", "KhungGio", i, "gio_bat_dau"))
        if dur is None or not 1 <= dur <= 720:
            errors.append(_error("INVALID_TIME_SLOT", "Thời lượng phải từ 1 đến 720 phút.", "KhungGio", i, "thoi_luong_phut"))
        if brk is None or not 0 <= brk <= 720:
            errors.append(_error("INVALID_TIME_SLOT", "Thời gian nghỉ phải từ 0 đến 720 phút.", "KhungGio", i, "nghi_sau_tiet_phut"))
        if thu and buoi and kind in (LESSON, "Hoạt động") and period and period >= 1:
            slot_key = (thu, buoi, kind, period)
            if slot_key in seen_slots:
                errors.append(_error("DUPLICATE_TIME_SLOT", f"Trùng khung {thu} · {buoi} · Tiết {period}.", "KhungGio", i, "tiet_so"))
            seen_slots.add(slot_key)
            if kind == LESSON:
                lesson_slots.add((thu, buoi, period))
        if thu and match and dur and dur >= 1:
            start = int(match.group(1)) * 60 + int(match.group(2))
            if any(start < prev_end and prev_start < start + dur for prev_start, prev_end in day_spans[thu]):
                errors.append(_error("OVERLAPPING_TIME_SLOT", f"Khung giờ {thu} bị chồng lấn thời gian.", "KhungGio", i, "gio_bat_dau"))
            day_spans[thu].append((start, start + dur))

    for table, col, ids, code, label in (
        ("GV_Ban", "giao_vien_id", teacher_ids, "UNKNOWN_TEACHER", "giáo viên"),
        ("Lop_Ban", "lop_id", class_ids, "UNKNOWN_CLASS", "lớp"),
        ("Mon_Ban", "mon_id", subject_ids, "UNKNOWN_SUBJECT", "môn"),
    ):
        for i, row in enumerate(parsed[table], 1):
            if cell_text(row[col]) not in ids:
                errors.append(_error(code, f"Không tìm thấy {label} {cell_text(row[col])}.", table, i, col))
            period = _integer(row["tiet_so"])
            if period is None or (cell_text(row["thu"]), cell_text(row["buoi"]), period) not in lesson_slots:
                errors.append(_error("UNKNOWN_TIME_SLOT", "Không tìm thấy khung Tiết học tương ứng.", table, i, "tiet_so"))

    semester_rows = parsed["HocKy"]
    if len(semester_rows) != 1:
        errors.append(_error("SEMESTER_ROW_COUNT", "Cần đúng một dòng cấu hình học kỳ đang sử dụng.", "HocKy"))
    else:
        sem = semester_rows[0]
        require("HocKy", 1, sem, "hoc_ky_id")
        require("HocKy", 1, sem, "ten_hoc_ky")
        if not _valid_iso_date(sem.get("ngay_bat_dau")):
            errors.append(_error("INVALID_SEMESTER_START_DATE", "Ngày bắt đầu học kỳ phải là một ngày hợp lệ.", "HocKy", 1, "ngay_bat_dau"))
        if (weeks := _integer(sem.get("so_tuan"))) is None or not 1 <= weeks <= 52:
            errors.append(_error("INVALID_SEMESTER_WEEKS", "Số tuần học kỳ phải là số nguyên từ 1 đến 52.", "HocKy", 1, "so_tuan"))

    for i, row in enumerate(parsed["NgayNghi"], 1):
        require("NgayNghi", i, row, "ngay_nghi_id")
        require("NgayNghi", i, row, "ten_ngay_nghi")
        if not _valid_iso_date(row.get("ngay")):
            msg = "Chưa nhập ngày nghỉ." if is_empty(row.get("ngay")) else "Ngày nghỉ không tồn tại hoặc sai định dạng."
            errors.append(_error("INVALID_HOLIDAY_DATE", msg, "NgayNghi", i, "ngay"))

    return {"valid": not errors, "errors": errors, "data": parsed}
