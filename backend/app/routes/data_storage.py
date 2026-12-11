"""Xử lý tham chiếu khi thay đổi dữ liệu đầu vào."""

from ..input_validation import LESSON, cell_text, row_key


def prune_removed_references(tables: dict, before: dict) -> tuple[dict, dict]:
    dependencies = [
        ("classes", ("class_id",), ("class_subject_demands", "class_unavailable_slots")),
        ("subjects", ("subject_id",), ("teacher_subjects", "class_subject_demands", "subject_unavailable_slots")),
        ("teachers", ("teacher_id",), ("teacher_subjects", "teacher_unavailable_slots")),
        ("time_slots", ("weekday", "session", "period_number"),
         ("teacher_unavailable_slots", "class_unavailable_slots", "subject_unavailable_slots")),
    ]
    counts = {}
    filters = {}
    for source, columns, dependents in dependencies:
        def keys(rows):
            return {row_key(row, columns) for row in rows
                    if source != "time_slots" or cell_text(row.get("slot_type")) == LESSON}

        removed = keys(before[source]) - keys(tables[source])
        if not removed:
            continue
        for table in dependents:
            filters.setdefault(table, []).append({"columns": columns, "keys": sorted(removed)})
            rows = tables[table]
            tables[table] = [row for row in rows if row_key(row, columns) not in removed]
            count = len(rows) - len(tables[table])
            if count:
                counts[table] = counts.get(table, 0) + count
        if source == "classes":
            removed_ids = {item[0] for item in removed}
            filters.setdefault("teacher_subjects", []).append({
                "columns": ("excluded_class_ids",), "keys": sorted(removed_ids), "list_column": True,
            })
            updated = 0
            new_rows = []
            for row in tables["teacher_subjects"]:
                raw = row.get("excluded_class_ids")
                if isinstance(raw, list):
                    cleaned = [cid for cid in raw if cell_text(cid) not in removed_ids]
                    if len(cleaned) != len(raw):
                        updated += len(raw) - len(cleaned)
                        row = {**row, "excluded_class_ids": cleaned}
                new_rows.append(row)
            tables["teacher_subjects"] = new_rows
            if updated:
                counts["teacher_subjects"] = counts.get("teacher_subjects", 0) + updated
    return counts, filters
