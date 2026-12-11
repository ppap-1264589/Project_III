"""Xử lý tham chiếu khi thay đổi dữ liệu đầu vào."""

from ..input_validation import LESSON, cell_text, row_key


def prune_removed_references(tables: dict, before: dict) -> tuple[dict, dict]:
    dependencies = [
        ("Lop", ("lop_id",), ("NhuCau", "Lop_Ban")),
        ("Mon", ("mon_id",), ("GV_Mon", "NhuCau", "Mon_Ban")),
        ("GiaoVien", ("giao_vien_id",), ("GV_Mon", "GV_Ban")),
        ("KhungGio", ("thu", "buoi", "tiet_so"), ("GV_Ban", "Lop_Ban", "Mon_Ban")),
    ]
    counts = {}
    filters = {}
    for source, columns, dependents in dependencies:
        def keys(rows):
            return {row_key(row, columns) for row in rows
                    if source != "KhungGio" or cell_text(row.get("loai_khung")) == LESSON}

        removed = keys(before[source]) - keys(tables[source])
        if not removed:
            continue
        for sheet in dependents:
            filters.setdefault(sheet, []).append({"columns": columns, "keys": sorted(removed)})
            rows = tables[sheet]
            tables[sheet] = [row for row in rows if row_key(row, columns) not in removed]
            count = len(rows) - len(tables[sheet])
            if count:
                counts[sheet] = counts.get(sheet, 0) + count
        if source == "Lop":
            removed_ids = {item[0] for item in removed}
            filters.setdefault("GV_Mon", []).append({
                "columns": ("lop_khong_day_ids",), "keys": sorted(removed_ids), "list_column": True,
            })
            updated = 0
            new_rows = []
            for row in tables["GV_Mon"]:
                raw = row.get("lop_khong_day_ids")
                if isinstance(raw, list):
                    cleaned = [cid for cid in raw if cell_text(cid) not in removed_ids]
                    if len(cleaned) != len(raw):
                        updated += len(raw) - len(cleaned)
                        row = {**row, "lop_khong_day_ids": cleaned}
                new_rows.append(row)
            tables["GV_Mon"] = new_rows
            if updated:
                counts["GV_Mon"] = counts.get("GV_Mon", 0) + updated
    return counts, filters
