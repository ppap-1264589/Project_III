"""Xử lý tham chiếu khi thay đổi dữ liệu đầu vào."""

from ..input_validation import LESSON, _integer, cell_text

def prune_removed_references(tables: dict, before: dict) -> tuple[dict, dict]:
    def key(row, columns):
        return tuple(
            str(period) if column == "tiet_so" and (period := _integer(row.get(column))) is not None
            else cell_text(row.get(column))
            for column in columns
        )

    dependencies = [
        ("Lop", ("lop_id",), ("NhuCau", "Lop_Ban", "PhanCong")),
        ("Mon", ("mon_id",), ("GV_Mon", "NhuCau", "PhanCong")),
        ("GiaoVien", ("giao_vien_id",), ("GV_Mon", "GV_Ban", "PhanCong")),
        ("KhungGio", ("thu", "buoi", "tiet_so"), ("GV_Ban", "Lop_Ban")),
        ("GV_Mon", ("giao_vien_id", "mon_id"), ("PhanCong",)),
    ]
    counts = {}
    filters = {}
    for source, columns, dependents in dependencies:
        def keys(rows):
            return {key(row, columns) for row in rows
                    if source != "KhungGio" or cell_text(row.get("loai_khung")) == LESSON}

        removed = keys(before[source]) - keys(tables[source])
        if not removed:
            continue
        for sheet in dependents:
            filters.setdefault(sheet, []).append({"columns": columns, "keys": sorted(removed)})
            rows = tables[sheet]
            tables[sheet] = [row for row in rows if key(row, columns) not in removed]
            count = len(rows) - len(tables[sheet])
            if count:
                counts[sheet] = counts.get(sheet, 0) + count
    return counts, filters
