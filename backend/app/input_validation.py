"""Kiểm tra và chuẩn hóa dữ liệu biểu mẫu trên trang quản trị trước khi lưu SQLite."""
from __future__ import annotations

import datetime as dt
from typing import Any

from .input_schema import SHEETS

LESSON = "Tiết học"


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

    class_ids = {cell_text(r["lop_id"]) for r in parsed["Lop"] if not is_empty(r["lop_id"])}
    subject_ids = {cell_text(r["mon_id"]) for r in parsed["Mon"] if not is_empty(r["mon_id"])}
    teacher_ids = {cell_text(r["giao_vien_id"]) for r in parsed["GiaoVien"] if not is_empty(r["giao_vien_id"])}

    for i, row in enumerate(parsed["Lop"], 1):
        require("Lop", i, row, "ten_lop")
        require("Lop", i, row, "khoi")
        if not is_empty(row["khoi"]):
            grade = _integer(row["khoi"])
            if grade is None or grade < 1:
                errors.append(_error("INVALID_CLASS_GRADE", "Khối phải là số nguyên dương.", "Lop", i, "khoi"))

    for i, row in enumerate(parsed["Mon"], 1):
        require("Mon", i, row, "ten_mon")

    for i, row in enumerate(parsed["GiaoVien"], 1):
        require("GiaoVien", i, row, "ten_hien_thi")

    for i, row in enumerate(parsed["GV_Mon"], 1):
        if cell_text(row["giao_vien_id"]) not in teacher_ids:
            errors.append(_error("UNKNOWN_TEACHER", f"Không tìm thấy giáo viên {cell_text(row['giao_vien_id'])}.",
                                 "GV_Mon", i, "giao_vien_id"))
        if cell_text(row["mon_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['mon_id'])}.",
                                 "GV_Mon", i, "mon_id"))
        raw_classes = row.get("lop_ids")
        if raw_classes is None or raw_classes == "":
            row["lop_ids"] = []
        elif not isinstance(raw_classes, list):
            errors.append(_error("INVALID_CLASS_LIST", "Danh sách lớp phụ trách không hợp lệ.", "GV_Mon", i, "lop_ids"))
            row["lop_ids"] = []
        else:
            normalized = sorted({cell_text(cid) for cid in raw_classes if not is_empty(cid)})
            for cid in normalized:
                if cid not in class_ids:
                    errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cid}.", "GV_Mon", i, "lop_ids"))
            row["lop_ids"] = normalized

    for i, row in enumerate(parsed["NhuCau"], 1):
        if cell_text(row["lop_id"]) not in class_ids:
            errors.append(_error("UNKNOWN_CLASS", f"Không tìm thấy lớp {cell_text(row['lop_id'])}.", "NhuCau", i, "lop_id"))
        if cell_text(row["mon_id"]) not in subject_ids:
            errors.append(_error("UNKNOWN_SUBJECT", f"Không tìm thấy môn {cell_text(row['mon_id'])}.", "NhuCau", i, "mon_id"))
        count = _integer(row["so_tiet_tuan"])
        if count is None or count <= 0:
            errors.append(_error("INVALID_PERIOD_COUNT", "Số tiết phải là số nguyên dương.", "NhuCau", i, "so_tiet_tuan"))

    semester_rows = parsed["HocKy"]
    if len(semester_rows) != 1:
        errors.append(_error("SEMESTER_ROW_COUNT", "Cần đúng một dòng cấu hình học kỳ đang sử dụng.", "HocKy"))
    else:
        sem = semester_rows[0]
        require("HocKy", 1, sem, "ten_hoc_ky")
        if not _valid_iso_date(sem.get("ngay_bat_dau")):
            errors.append(_error("INVALID_SEMESTER_START_DATE", "Ngày bắt đầu học kỳ phải là một ngày hợp lệ.",
                                 "HocKy", 1, "ngay_bat_dau"))
        weeks = _integer(sem.get("so_tuan"))
        if weeks is None or not 1 <= weeks <= 52:
            errors.append(_error("INVALID_SEMESTER_WEEKS", "Số tuần học kỳ phải là số nguyên từ 1 đến 52.",
                                 "HocKy", 1, "so_tuan"))

    for i, row in enumerate(parsed["NgayNghi"], 1):
        require("NgayNghi", i, row, "ten_ngay_nghi")
        if not _valid_iso_date(row.get("ngay")):
            msg = "Chưa nhập ngày nghỉ." if is_empty(row.get("ngay")) else "Ngày nghỉ không tồn tại hoặc sai định dạng."
            errors.append(_error("INVALID_HOLIDAY_DATE", msg, "NgayNghi", i, "ngay"))

    return {"valid": not errors, "errors": errors, "data": parsed}
