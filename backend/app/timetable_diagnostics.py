"""Kiểm tra đầu vào và tạo thông báo chẩn đoán cho bộ giải thời khóa biểu."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from .helpers import slot_sort_key


@dataclass(frozen=True)
class Diagnostic:
    code: str
    cause: str
    action: str


def _failure(status, message, issues):
    return {
        "status": status,
        "message": message,
        "diagnostics": [asdict(issue) for issue in issues],
        "problems": [f"{issue.cause} {issue.action}" for issue in issues],
        "warnings": [],
    }


def _check_capacity(data, min_periods, max_periods, teacher_names, class_names, subject_names):
    issues = []
    total_periods = sum(data.demands.values())
    teacher_count = len(data.all_teachers)
    minimum_total = teacher_count * min_periods
    if total_periods < minimum_total:
        issues.append(Diagnostic(
            "WEEKLY_MINIMUM_EXCEEDS_DEMAND",
            f"Tổng nhu cầu là {total_periods} tiết/tuần. Để {teacher_count} giáo viên đều dạy ít nhất "
            f"{min_periods} tiết/tuần, cần ít nhất {minimum_total} tiết/tuần.",
            "Hãy giảm mức tối thiểu trong Ràng buộc.",
        ))

    if max_periods is not None and total_periods > teacher_count * max_periods:
        issues.append(Diagnostic(
            "WEEKLY_MAXIMUM_BELOW_DEMAND",
            f"Tổng nhu cầu là {total_periods} tiết/tuần, nhưng {teacher_count} giáo viên chỉ có thể dạy "
            f"tối đa {teacher_count * max_periods} tiết/tuần với mức {max_periods} tiết mỗi người.",
            "Hãy tăng mức tối đa hoặc bổ sung giáo viên đủ chuyên môn.",
        ))

    if min_periods > 0:
        for teacher_id in data.all_teachers:
            name = teacher_names.get(teacher_id, teacher_id)
            free_slots = data.free_slots_of_teacher.get(teacher_id)
            if free_slots is None:
                issues.append(Diagnostic(
                    "TEACHER_WITHOUT_SUBJECT",
                    f"Giáo viên {name} chưa được khai báo môn có thể dạy, nên không thể đạt {min_periods} tiết/tuần.",
                    "Hãy bổ sung môn giáo viên có thể dạy.",
                ))
            elif len(free_slots) < min_periods:
                issues.append(Diagnostic(
                    "TEACHER_INSUFFICIENT_SLOTS",
                    f"Giáo viên {name} chỉ có {len(free_slots)} khung giờ dạy còn trống, "
                    f"nên không thể đạt {min_periods} tiết/tuần.",
                    "Hãy mở thêm giờ dạy hoặc giảm mức tối thiểu.",
                ))

    for subject_id in sorted({subject_id for _, subject_id in data.demands}):
        if not data.teachers_of_subject.get(subject_id):
            issues.append(Diagnostic(
                "SUBJECT_WITHOUT_TEACHER",
                f"Môn {subject_names.get(subject_id, subject_id)} chưa có giáo viên nào phụ trách.",
                "Hãy bổ sung người đủ chuyên môn vào bảng Giáo viên có thể dạy.",
            ))

    class_load = Counter()
    for (class_id, _), periods in data.demands.items():
        class_load[class_id] += periods
    for class_id, load in class_load.items():
        available = len(data.slots) - len(data.blocked_slots_of_class[class_id])
        if load > available:
            issues.append(Diagnostic(
                "CLASS_INSUFFICIENT_SLOTS",
                f"Lớp {class_names.get(class_id, class_id)} cần {load} tiết/tuần "
                f"nhưng chỉ còn {available} khung có thể học.",
                f"Hãy mở thêm ít nhất {load - available} khung giờ cho lớp hoặc kiểm tra lại nhu cầu.",
            ))
    return issues


def check_input(data, block_rules, limits, names):
    teacher_names, class_names, subject_names = names
    issues = []
    for (class_id, subject_id), (sizes, _, _) in block_rules.items():
        demand = data.demands.get((class_id, subject_id), 0)
        if sum(sizes) != demand:
            issues.append(Diagnostic(
                "LESSON_BLOCK_DEMAND_MISMATCH",
                f"Lớp {class_names.get(class_id, class_id)} · {subject_names.get(subject_id, subject_id)}: "
                f"cụm {' + '.join(map(str, sizes))}, nhu cầu {demand} tiết/tuần.",
                "Hãy cập nhật ràng buộc Tiết liền nhau theo môn cho khớp nhu cầu.",
            ))
    if not data.demands:
        issues.append(Diagnostic(
            "MISSING_DEMAND", "Chưa có nhu cầu tiết học.",
            "Hãy nhập số tiết/tuần trong bảng Nhu cầu tiết học.",
        ))
    if not data.slots:
        issues.append(Diagnostic(
            "MISSING_LESSON_SLOTS", "Chưa có khung giờ loại Tiết học.",
            "Hãy thêm khung giờ học trong trang Quản trị dữ liệu.",
        ))
    min_week, max_week, _, _ = limits
    capacity_issues = []
    if data.demands and data.slots:
        capacity_issues = _check_capacity(data, min_week, max_week, teacher_names, class_names, subject_names)
    if issues:
        return _failure("error", "Hãy bổ sung hoặc điều chỉnh dữ liệu trước khi xếp lịch.", issues + capacity_issues)
    if capacity_issues:
        return _failure("infeasible", "Dữ liệu hiện tại không đủ để đáp ứng các yêu cầu xếp lịch.", capacity_issues)
    return None


def pin_label(key, slots, class_names):
    class_id, slot_id = key
    slot = slots.get(slot_id)
    when = f"{slot['weekday']}, {slot['session']}, tiết {slot['period']}" if slot else f"khung {slot_id}"
    return f"Lớp {class_names.get(class_id, class_id)} · {when}"


def check_pins(data, pins, names, block_rules):
    teacher_names, class_names, subject_names = names
    slots = {slot["id"]: slot for slot in data.slots}
    issues = []
    teacher_pins = {}
    assignments = defaultdict(dict)
    for key, (subject, teacher) in pins.items():
        class_id, slot_id = key
        label = pin_label(key, slots, class_names)
        if slot_id not in slots:
            reason = "khung ghim đã bị xóa hoặc không còn là tiết học"
        elif slot_id in data.blocked_slots_of_class.get(class_id, ()):
            reason = "lớp không thể học ở khung đã ghim"
        elif subject is not None and (class_id, subject) not in data.demands:
            reason = f"môn {subject_names.get(subject, subject)} không còn nhu cầu ở lớp"
        elif teacher is not None and teacher not in teacher_names:
            reason = f"giáo viên {teacher} không còn trong danh sách"
        elif teacher is not None and subject is not None and teacher not in data.teachers_of_subject.get(subject, ()):
            reason = f"{teacher_names[teacher]} chưa được khai báo dạy môn {subject_names.get(subject, subject)}"
        elif teacher is not None and not any(slot["id"] == slot_id for slot in data.free_slots_of_teacher.get(teacher, ())):
            reason = f"{teacher_names[teacher]} bận hoặc không có môn có thể dạy"
        else:
            if teacher is not None:
                other = teacher_pins.setdefault((teacher, slot_id), key)
                if other != key:
                    issues.append(Diagnostic(
                        "PIN_TEACHER_OVERLAP",
                        f"{teacher_names[teacher]} được ghim cùng giờ cho {pin_label(other, slots, class_names)} và {label}.",
                        "Chuyển một ô hoặc đổi giáo viên.",
                    ))
                pair = (class_id, subject)
                rule = block_rules.get(pair)
                if subject is not None and (rule is None or rule[2]):
                    assignments[pair].setdefault(teacher, key)
            continue
        issues.append(Diagnostic("INVALID_PIN", f"{label} · {reason}.", "Sửa hoặc bỏ ghim ở ô này."))

    counts = Counter((class_id, subject) for (class_id, _), (subject, _) in pins.items() if subject is not None)
    for (class_id, subject), count in counts.items():
        demand = data.demands.get((class_id, subject), 0)
        if demand and count > demand:
            issues.append(Diagnostic(
                "PIN_EXCEEDS_DEMAND",
                f"Lớp {class_names.get(class_id, class_id)} đã ghim {count} tiết "
                f"{subject_names.get(subject, subject)}, nhu cầu là {demand}.",
                f"Bỏ phần ghim môn ở ít nhất {count - demand} ô hoặc kiểm tra lại nhu cầu.",
            ))
    for (_, subject), teachers in assignments.items():
        if len(teachers) > 1:
            examples = ", ".join(f"{pin_label(key, slots, class_names)} ({teacher_names[teacher]})"
                                 for teacher, key in teachers.items())
            issues.append(Diagnostic(
                "PIN_INCONSISTENT_TEACHER",
                f"Môn {subject_names.get(subject, subject)} của lớp phải do cùng một giáo viên dạy. "
                f"Các ô đang ghim khác giáo viên gồm {examples}.",
                "Chọn cùng giáo viên hoặc bỏ phần ghim giáo viên ở các ô liên quan.",
            ))
    if issues:
        return _failure("infeasible", "Có ô ghim cần điều chỉnh.", issues)
    return None


def _describe_conflict(conflict, data, block_rules, limits, names, pins):
    min_week, max_week, min_day, max_day = limits
    teacher_names, class_names, subject_names = names
    problems = []
    slots = {slot["id"]: slot for slot in data.slots}
    for group in conflict:
        kind, key, *details = group
        if kind == "pin":
            subject, teacher = pins[key]
            choices = [labels.get(value, value) for value, labels in
                       ((subject, subject_names), (teacher, teacher_names)) if value is not None]
            problems.append(Diagnostic(
                "CONFLICT_FIXED_LESSON",
                f"{pin_label(key, slots, class_names)} · ghim {', '.join(choices)}.",
                "Thử chuyển ô hoặc bỏ một phần ghim để bộ giải có thêm lựa chọn.",
            ))
            continue
        if kind == "demand":
            class_id, subject_id = key
            class_name = class_names.get(class_id, class_id)
            subject_name = subject_names.get(subject_id, subject_id)
            blocked = data.blocked_slots_of_class[class_id]
            options = []
            for teacher_id in data.teachers_of_subject[subject_id]:
                common = [slot for slot in data.free_slots_of_teacher[teacher_id] if slot["id"] not in blocked]
                availability = f"{len(common)} khung cùng rảnh"
                if 0 < len(common) <= 3:
                    availability += " · " + ", ".join(
                        f"{slot['weekday']} {slot['session'].lower()} tiết {slot['period']}"
                        for slot in sorted(common, key=slot_sort_key)
                    )
                options.append(f"{teacher_names.get(teacher_id, teacher_id)} ({availability})")
            message = (f"Lớp {class_name}, môn {subject_name} cần {data.demands[key]} tiết/tuần. "
                       f"Giáo viên có thể dạy: {'; '.join(options)}.")
            if key in block_rules:
                sizes, distribution, same_teacher = block_rules[key]
                size_text = " + ".join(map(str, sizes))
                distribution_text = {
                    "same_session": "được phép cùng buổi",
                    "different_sessions": "khác buổi",
                    "different_days": "khác ngày",
                }.get(distribution, distribution)
                teacher_text = ", cùng một giáo viên" if same_teacher else ""
                message += f" Cụm {size_text}, {distribution_text}{teacher_text}."
                code = "CONFLICT_LESSON_BLOCK"
                action = "Kiểm tra khung liên tiếp còn trống hoặc điều chỉnh cách chia và phân bổ cụm."
                if same_teacher:
                    action += " Nếu chấp nhận nhiều người dạy, có thể bỏ yêu cầu cùng giáo viên."
            else:
                code = "CONFLICT_DEMAND"
                action = "Kiểm tra giờ bận của lớp và giáo viên, hoặc bổ sung giáo viên có thể dạy môn này."
        else:
            teacher = teacher_names.get(key, key)
            if kind == "daily":
                bounds = []
                if min_day > 1:
                    bounds.append(f"tối thiểu {min_day} tiết nếu có dạy")
                if max_day is not None:
                    bounds.append(f"tối đa {max_day} tiết")
                code = "CONFLICT_DAILY_LIMIT"
                message = f"{teacher}, {details[0]}: {', '.join(bounds)}."
                action = "Kiểm tra giới hạn ngày và giờ bận hôm đó."
            elif kind == "weekly_min":
                code = "CONFLICT_WEEKLY_MINIMUM"
                message = f"{teacher} cần ít nhất {min_week} tiết/tuần."
                action = "Kiểm tra môn có thể dạy, giờ bận hoặc giảm mức tối thiểu tuần."
            else:
                code = "CONFLICT_WEEKLY_MAXIMUM"
                message = f"{teacher} chỉ được dạy tối đa {max_week} tiết/tuần."
                action = "Cân nhắc tăng mức tối đa hoặc bổ sung người có thể dạy."
        problems.append(Diagnostic(code, message, action))
    return problems

def infeasible_result(conflict, data, block_rules, limits, names, pins):
    if conflict:
        return _failure(
            "infeasible",
            "Không thể xếp lịch. Các yêu cầu dưới đây xung đột khi áp dụng cùng nhau "
            "với giờ bận và chuyên môn hiện tại.",
            _describe_conflict(conflict, data, block_rules, limits, names, pins),
        )
    return _failure("infeasible", "Bộ giải xác nhận không có lịch thỏa mọi ràng buộc.", [Diagnostic(
        "CONFLICT_NOT_LOCALIZED",
        "Chưa khoanh vùng được nhóm yêu cầu gây xung đột.",
        "Hãy kiểm tra giờ bận, cách chia cụm và giới hạn tiết dạy trong trang Quản trị.",
    )])


def model_error():
    return _failure("error", "Không thể chạy bộ giải.", [Diagnostic(
        "INVALID_MODEL", "Mô hình xếp lịch bị lỗi.", "Hãy kiểm tra nhật ký ứng dụng.",
    )])


def timeout_result(time_limit):
    return _failure("timeout", f"Chưa tìm được lịch trong {time_limit:g} giây. "
                    "Chưa đủ thông tin để kết luận dữ liệu mâu thuẫn.", [Diagnostic(
        "SEARCH_TIMEOUT", "Bộ giải đã hết thời gian tìm kiếm.",
        "Thử giải lại. Nếu vẫn hết giờ, có thể tăng thời gian tìm kiếm.",
    )])


def describe_schedule(scheduled_count, teacher_loads, gaps, lower_bound):
    total_gaps = sum(row["gaps"] for row in teacher_loads)
    message = f"Đã xếp {scheduled_count} tiết cho một tuần mẫu, tổng {total_gaps} tiết trống của giáo viên."
    warnings = []
    if lower_bound is not None:
        message += " Lịch đáp ứng toàn bộ ràng buộc bắt buộc."
        if total_gaps > lower_bound:
            message += f" Bộ giải chưa chứng minh tối ưu. Cận dưới hiện tại là {lower_bound} tiết trống."
            warnings.append("Có thể dùng lịch này hoặc thử giải lại. Có thể tăng thời gian tìm kiếm nếu cần giảm tiết trống.")
        else:
            message += " Số tiết trống đã đạt cận dưới."
        for teacher in teacher_loads:
            by_session = defaultdict(list)
            for slot in gaps[teacher["teacher_id"]]:
                by_session[(slot["weekday"], slot["session"])].append(str(slot["period"]))
            for (day, session), periods in by_session.items():
                warnings.append(f'{teacher["teacher"]} · {day} · {session} · trống tiết {", ".join(periods)}.')
    return message, warnings
