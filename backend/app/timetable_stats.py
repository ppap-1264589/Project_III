"""Tính toán các bảng thống kê dùng chung cho Trang chủ và trang Xếp lịch."""
from collections import Counter, defaultdict

from .helpers import fold, natural_sort_key, session_order, teacher_subject_periods, weekday_index

DAY_LABELS = [
    "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật",
]


def _format_teacher(teacher_id: str, name: str) -> str:
    return f"{name} ({teacher_id})" if name and name != teacher_id else str(teacher_id or "")


def extract_sample_week(result: dict) -> list[dict]:
    """Khôi phục các tiết của tuần mẫu từ danh sách tiết cả học kỳ."""
    seen = set()
    sample = []
    for row in result.get("lessons") or []:
        slot_key = row.get("slot_id") or (row.get("weekday"), row.get("session"), row.get("period"))
        key = (row.get("class_id"), slot_key)
        if key in seen:
            continue
        seen.add(key)
        sample.append(row)
    return sample


def build_timetable_stats(
    *,
    schedule: list[dict],
    teacher_loads: list[dict],
    classes: dict[str, str],
    slots: list[dict],
    subject_order: list[str] | None = None,
) -> dict:
    """Tổng hợp thống kê giáo viên, ma trận lớp–môn và phân bố buổi/tiết theo ngày của giáo viên."""
    teacher_classes: dict[str, set[tuple[str, str]]] = defaultdict(set)
    teacher_subjects: dict[str, Counter] = defaultdict(Counter)
    cell_teachers: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    class_teachers: dict[str, set[tuple[str, str]]] = defaultdict(set)
    # teacher_day_sessions[(teacher_id, day)][session] -> list[period]
    teacher_day_sessions: dict[tuple[str, int], dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))

    all_classes: dict[str, str] = dict(classes or {})
    seen_subjects: set[str] = set()
    seen_days: set[int] = set()

    for slot in slots or []:
        day = slot.get("day")
        if day is None:
            day = weekday_index(slot.get("weekday"))
        if day is not None and 0 <= int(day) < len(DAY_LABELS):
            seen_days.add(int(day))

    for row in schedule or []:
        tid = str(row.get("teacher_id") or "")
        tname = str(row.get("teacher") or tid)
        cid = str(row.get("class_id") or "")
        cname = str(row.get("class") or all_classes.get(cid) or cid)
        subj = str(row.get("subject") or "")

        if cid and cid not in all_classes:
            all_classes[cid] = cname
        if subj:
            seen_subjects.add(subj)
        if tid and cid:
            teacher_classes[tid].add((cid, cname))
            class_teachers[cid].add((tid, tname))
        if tid and subj:
            teacher_subjects[tid][subj] += 1
        if cid and subj and tid:
            cell_teachers[(cid, subj)].add((tid, tname))

        day = weekday_index(row.get("weekday"))
        if tid and day is not None and 0 <= day < len(DAY_LABELS):
            seen_days.add(day)
            session = str(row.get("session") or "")
            period = row.get("period")
            if period is not None:
                teacher_day_sessions[(tid, day)][session].append(int(period))

    # 1. Thống kê theo giáo viên
    sorted_loads = sorted(teacher_loads or [], key=lambda item: natural_sort_key(item.get("teacher_id", "")))
    teachers_stats = []
    for item in sorted_loads:
        tid = str(item.get("teacher_id") or "")
        tname = str(item.get("teacher") or tid)
        subjects = item.get("subject_periods")
        if subjects is None:
            subjects = dict(teacher_subjects[tid])
        class_names = sorted(
            {all_classes.get(cid, cname) for cid, cname in teacher_classes[tid]},
            key=natural_sort_key,
        )
        teachers_stats.append({
            "id": tid,
            "name": tname,
            "assigned_periods": int(item.get("periods") or 0),
            "gaps": item.get("gaps"),
            "subject_periods": subjects,
            "class_count": len(class_names),
            "classes": class_names,
        })

    # 2. Ma trận lớp – môn (số giáo viên từng ô & tổng số giáo viên khác nhau mỗi lớp)
    sorted_classes = sorted(
        all_classes.items(),
        key=lambda item: (natural_sort_key(item[1]), natural_sort_key(item[0])),
    )
    ordered_subjects = []
    seen_ordered = set()
    for name in subject_order or ():
        if name in seen_subjects and name not in seen_ordered:
            ordered_subjects.append(name)
            seen_ordered.add(name)
    for name in sorted(seen_subjects - seen_ordered, key=natural_sort_key):
        ordered_subjects.append(name)

    matrix_rows = []
    for cid, cname in sorted_classes:
        distinct_for_class = sorted(class_teachers[cid], key=lambda item: natural_sort_key(item[0]))
        row_cells = []
        for subj in ordered_subjects:
            pair_teachers = sorted(cell_teachers[(cid, subj)], key=lambda item: natural_sort_key(item[0]))
            row_cells.append({
                "count": len(pair_teachers),
                "teachers": [_format_teacher(tid, tname) for tid, tname in pair_teachers],
            })
        matrix_rows.append({
            "class_id": cid,
            "class_name": cname,
            "total_teachers": len(distinct_for_class),
            "teachers": [_format_teacher(tid, tname) for tid, tname in distinct_for_class],
            "cells": row_cells,
        })

    # 3. Phân bố buổi và tiết theo ngày của từng giáo viên
    days = sorted(seen_days)
    daily_rows = []
    total_single_sessions = 0
    day_period_totals = [0 for _ in days]
    day_session_totals: list[Counter] = [Counter() for _ in days]
    for item in sorted_loads:
        tid = str(item.get("teacher_id") or "")
        tname = str(item.get("teacher") or tid)
        cells = []
        day_totals = []
        sessions_taught = 0
        single_period_sessions = 0
        for day_idx, day in enumerate(days):
            by_session = teacher_day_sessions.get((tid, day), {})
            ordered_sessions = sorted(
                by_session.items(),
                key=lambda pair: (session_order(pair[0]), fold(pair[0])),
            )
            session_entries = []
            day_total = 0
            for session_name, periods in ordered_sessions:
                sorted_periods = sorted(periods)
                count = len(sorted_periods)
                if count <= 0:
                    continue
                day_total += count
                day_session_totals[day_idx][session_name] += count
                sessions_taught += 1
                if count == 1:
                    single_period_sessions += 1
                session_entries.append({
                    "session": session_name,
                    "count": count,
                    "periods": sorted_periods,
                })
            if day_total > 0:
                day_totals.append(day_total)
                day_period_totals[day_idx] += day_total
            cells.append({"total": day_total, "sessions": session_entries})
        total_single_sessions += single_period_sessions
        daily_rows.append({
            "id": tid,
            "name": tname,
            "days_taught": len(day_totals),
            "sessions_taught": sessions_taught,
            "single_period_sessions": single_period_sessions,
            "min_per_day": min(day_totals) if day_totals else None,
            "max_per_day": max(day_totals) if day_totals else None,
            "cells": cells,
        })

    day_column_totals = [
        {
            "total": day_period_totals[idx],
            "sessions": [
                {"session": session_name, "count": count}
                for session_name, count in sorted(
                    day_session_totals[idx].items(),
                    key=lambda pair: (session_order(pair[0]), fold(pair[0])),
                )
            ],
        }
        for idx in range(len(days))
    ]

    return {
        "teachers": teachers_stats,
        "class_subject_matrix": {
            "subjects": ordered_subjects,
            "rows": matrix_rows,
        },
        "teacher_daily_distribution": {
            "days": [{"day": day, "label": DAY_LABELS[day]} for day in days],
            "day_totals": day_column_totals,
            "total_single_sessions": total_single_sessions,
            "rows": daily_rows,
        },
    }


def _compute_day_totals_from_rows(days: list[dict], rows: list[dict]) -> list[dict]:
    totals = [0 for _ in days]
    session_counts: list[Counter] = [Counter() for _ in days]
    for row in rows or []:
        for idx, cell in enumerate(row.get("cells") or []):
            if idx >= len(days) or not cell:
                continue
            totals[idx] += int(cell.get("total") or 0)
            for entry in cell.get("sessions") or []:
                count = int(entry.get("count") or 0)
                if count > 0:
                    session_counts[idx][str(entry.get("session") or "")] += count
    return [
        {
            "total": totals[idx],
            "sessions": [
                {"session": name, "count": count}
                for name, count in sorted(
                    session_counts[idx].items(),
                    key=lambda pair: (session_order(pair[0]), fold(pair[0])),
                )
            ],
        }
        for idx in range(len(days))
    ]


def build_timetable_stats_from_result(result: dict, subject_order: list[str] | None = None) -> dict:
    """Dựng thống kê từ JSON lời giải đã lưu (tương thích cả lịch lưu cũ chưa có `stats`)."""
    existing = result.get("stats")
    if (
        isinstance(existing, dict)
        and "teachers" in existing
        and "class_subject_matrix" in existing
        and "teacher_daily_distribution" in existing
    ):
        daily = existing.get("teacher_daily_distribution")
        if isinstance(daily, dict) and "day_totals" not in daily:
            enriched_daily = {
                **daily,
                "day_totals": _compute_day_totals_from_rows(daily.get("days") or [], daily.get("rows") or []),
            }
            return {**existing, "teacher_daily_distribution": enriched_daily}
        return existing

    loads = result.get("teacher_loads") or []
    subjects = teacher_subject_periods(result) if loads and "lessons" in result else {}
    enriched_loads = [
        {**teacher, "subject_periods": subjects.get(teacher.get("teacher_id"), teacher.get("subject_periods"))}
        for teacher in loads
    ]
    return build_timetable_stats(
        schedule=extract_sample_week(result),
        teacher_loads=enriched_loads,
        classes=result.get("classes") or {},
        slots=result.get("slots") or [],
        subject_order=subject_order,
    )
