"""Kiểm tra đầu vào và tạo thông báo chẩn đoán cho bộ giải thời khóa biểu.

Các hàm ở đây nhận dữ liệu do solver.py chuẩn bị:
  data:        PreparedData
  limits:      Limits(min_week, max_week, min_day, max_day)
  names:       Names, tra tên lớp/môn/giáo viên theo mã
  block_rules: {(lớp, môn): BlockRule(sizes, distribution, same_teacher)}
  pins:        {(lớp, khung): (môn | None, giáo viên | None)}
Các hàm công khai cũng nhận tuple thường theo đúng thứ tự trường trên.
"""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import NamedTuple

from .helpers import slot_sort_key


class BlockRule(NamedTuple):
    """Cách chia số tiết/tuần của một cặp lớp–môn thành các cụm tiết liền nhau."""
    sizes: list          # độ dài từng cụm, ví dụ [2, 1, 1]
    distribution: str    # "same_session" | "different_sessions" | "different_days"
    same_teacher: bool   # tương thích với cấu hình cũ
    teacher_groups: list[list[int]] | None = None

    @property
    def groups(self):
        if self.teacher_groups is not None:
            return self.teacher_groups
        return [list(range(len(self.sizes)))] if self.same_teacher else []


class Limits(NamedTuple):
    """Giới hạn số tiết dạy của mỗi giáo viên. None nghĩa là không giới hạn."""
    min_week: int
    max_week: int | None
    min_day: int
    max_day: int | None


class Names(NamedTuple):
    """Tra tên hiển thị theo mã. Mã không có tên thì hiện chính mã đó."""
    teachers: dict
    classes: dict
    subjects: dict

    def teacher(self, teacher_id):
        return self.teachers.get(teacher_id, teacher_id)

    def class_(self, class_id):
        return self.classes.get(class_id, class_id)

    def subject(self, subject_id):
        return self.subjects.get(subject_id, subject_id)


def _named(block_rules=None, limits=None, names=None):
    """Chuyển tuple thường thành BlockRule/Limits/Names (tuple có tên giữ nguyên)."""
    return (
        {pair: BlockRule(*rule) for pair, rule in (block_rules or {}).items()},
        Limits(*limits) if limits is not None else None,
        Names(*names) if names is not None else None,
    )


DISTRIBUTION_TEXT = {
    "same_session": "được phép cùng buổi",
    "different_sessions": "khác buổi",
    "different_days": "khác ngày",
}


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


# ---------------------------------------------------------------------------
# Kiểm tra nhanh trước khi giải
# ---------------------------------------------------------------------------

def _check_weekly_totals(data, limits):
    """So tổng nhu cầu với tổng số tiết giáo viên phải/được phép dạy."""
    issues = []
    total_periods = sum(data.demands.values())
    teacher_count = len(data.all_teachers)
    minimum_total = teacher_count * limits.min_week
    if total_periods < minimum_total:
        issues.append(Diagnostic(
            "WEEKLY_MINIMUM_EXCEEDS_DEMAND",
            f"Tổng nhu cầu là {total_periods} tiết/tuần. Để {teacher_count} giáo viên đều dạy ít nhất "
            f"{limits.min_week} tiết/tuần, cần ít nhất {minimum_total} tiết/tuần.",
            "Hãy giảm mức tối thiểu trong Ràng buộc.",
        ))

    if limits.max_week is not None and total_periods > teacher_count * limits.max_week:
        issues.append(Diagnostic(
            "WEEKLY_MAXIMUM_BELOW_DEMAND",
            f"Tổng nhu cầu là {total_periods} tiết/tuần, nhưng {teacher_count} giáo viên chỉ có thể dạy "
            f"tối đa {teacher_count * limits.max_week} tiết/tuần với mức {limits.max_week} tiết mỗi người.",
            "Hãy tăng mức tối đa hoặc bổ sung giáo viên đủ chuyên môn.",
        ))
    return issues


def _check_teacher_minimum(data, min_periods, names):
    """Giáo viên chưa có môn hoặc không đủ giờ rảnh để đạt mức tối thiểu."""
    issues = []
    if min_periods <= 0:
        return issues
    for teacher_id in data.all_teachers:
        name = names.teacher(teacher_id)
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
    return issues


def _check_subjects_have_teachers(data, names):
    return [
        Diagnostic(
            "SUBJECT_WITHOUT_TEACHER",
            f"Môn {names.subject(subject_id)} chưa có giáo viên nào phụ trách.",
            "Hãy bổ sung người đủ chuyên môn vào bảng Giáo viên có thể dạy.",
        )
        for subject_id in sorted({subject_id for _, subject_id in data.demands})
        if not data.teachers_of_subject.get(subject_id)
    ]


def _check_class_capacity(data, names):
    """Lớp cần nhiều tiết hơn số khung lớp có thể học."""
    issues = []
    class_load = Counter()
    for (class_id, _), periods in data.demands.items():
        class_load[class_id] += periods
    for class_id, load in class_load.items():
        available = len(data.slots) - len(data.blocked_slots_of_class[class_id])
        if load > available:
            issues.append(Diagnostic(
                "CLASS_INSUFFICIENT_SLOTS",
                f"Lớp {names.class_(class_id)} cần {load} tiết/tuần "
                f"nhưng chỉ còn {available} khung có thể học.",
                f"Hãy mở thêm ít nhất {load - available} khung giờ cho lớp hoặc kiểm tra lại nhu cầu.",
            ))
    return issues


def _check_capacity(data, limits, names):
    return (_check_weekly_totals(data, limits)
            + _check_teacher_minimum(data, limits.min_week, names)
            + _check_subjects_have_teachers(data, names)
            + _check_class_capacity(data, names))


def _check_missing_data(data, block_rules, names):
    """Dữ liệu thiếu hoặc lệch nhau, cần sửa trước khi có thể giải."""
    issues = []
    for (class_id, subject_id), rule in block_rules.items():
        demand = data.demands.get((class_id, subject_id), 0)
        if sum(rule.sizes) != demand:
            issues.append(Diagnostic(
                "LESSON_BLOCK_DEMAND_MISMATCH",
                f"Lớp {names.class_(class_id)} · {names.subject(subject_id)}: "
                f"cụm {' + '.join(map(str, rule.sizes))}, nhu cầu {demand} tiết/tuần.",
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
    return issues


def check_input(data, block_rules, limits, names):
    """Trả về kết quả lỗi nếu dữ liệu chắc chắn không giải được, ngược lại trả về None."""
    block_rules, limits, names = _named(block_rules, limits, names)
    issues = _check_missing_data(data, block_rules, names)
    capacity_issues = _check_capacity(data, limits, names) if data.demands and data.slots else []
    if issues:
        return _failure("error", "Hãy bổ sung hoặc điều chỉnh dữ liệu trước khi xếp lịch.", issues + capacity_issues)
    for (class_id, subject_id), rule in block_rules.items():
        required = len(rule.groups)
        qualified = len(data.teachers_of_subject.get(subject_id, ()))
        if required > 1 and qualified < required:
            capacity_issues.append(Diagnostic(
                "LESSON_BLOCK_TEACHER_GROUPS",
                f"Lớp {names.class_(class_id)} · {names.subject(subject_id)} có {required} nhóm "
                f"cần giáo viên khác nhau, nhưng chỉ có {qualified} giáo viên có thể dạy.",
                "Giảm số nhóm giáo viên hoặc bổ sung giáo viên có thể dạy môn này.",
            ))
    if capacity_issues:
        return _failure("infeasible", "Dữ liệu hiện tại không đủ để đáp ứng các yêu cầu xếp lịch.", capacity_issues)
    return None


# ---------------------------------------------------------------------------
# Kiểm tra ô ghim
# ---------------------------------------------------------------------------

def pin_label(key, slots, class_names):
    class_id, slot_id = key
    slot = slots.get(slot_id)
    when = f"{slot['weekday']}, {slot['session']}, tiết {slot['period']}" if slot else f"khung {slot_id}"
    return f"Lớp {class_names.get(class_id, class_id)} · {when}"


def _invalid_pin_reason(data, key, subject, teacher, slots, names):
    """Lý do một ô ghim không hợp lệ khi xét riêng, hoặc None nếu ô ghim hợp lệ."""
    class_id, slot_id = key
    if slot_id not in slots:
        return "khung ghim đã bị xóa hoặc không còn là tiết học"
    if slot_id in data.blocked_slots_of_class.get(class_id, ()):
        return "lớp không thể học ở khung đã ghim"
    if subject is not None and (class_id, subject) not in data.demands:
        return f"môn {names.subject(subject)} không còn nhu cầu ở lớp"
    if teacher is None:
        return None
    if teacher not in names.teachers:
        return f"giáo viên {teacher} không còn trong danh sách"
    if subject is not None and teacher not in data.teachers_of_subject.get(subject, ()):
        return f"{names.teacher(teacher)} chưa được khai báo dạy môn {names.subject(subject)}"
    if not any(slot["id"] == slot_id for slot in data.free_slots_of_teacher.get(teacher, ())):
        return f"{names.teacher(teacher)} bận hoặc không có môn có thể dạy"
    return None


def check_pins(data, pins, names, block_rules):
    """Trả về kết quả lỗi nếu các ô ghim mâu thuẫn rõ ràng, ngược lại trả về None."""
    block_rules, _, names = _named(block_rules, names=names)
    slots = {slot["id"]: slot for slot in data.slots}
    issues = []
    pin_of_teacher_slot = {}                 # (giáo viên, khung) -> ô ghim đầu tiên dùng
    pinned_teachers = defaultdict(dict)      # (lớp, môn) -> {giáo viên: ô ghim đầu tiên}
    for key, (subject, teacher) in pins.items():
        class_id, slot_id = key
        label = pin_label(key, slots, names.classes)
        reason = _invalid_pin_reason(data, key, subject, teacher, slots, names)
        if reason:
            issues.append(Diagnostic("INVALID_PIN", f"{label} · {reason}.", "Sửa hoặc bỏ ghim ở ô này."))
            continue
        if teacher is None:
            continue

        other = pin_of_teacher_slot.setdefault((teacher, slot_id), key)
        if other != key:
            issues.append(Diagnostic(
                "PIN_TEACHER_OVERLAP",
                f"{names.teacher(teacher)} được ghim cùng giờ cho {pin_label(other, slots, names.classes)} và {label}.",
                "Chuyển một ô hoặc đổi giáo viên.",
            ))
        # Cặp lớp–môn chỉ có một giáo viên, trừ khi chia cụm và cho phép mỗi cụm một người.
        pair = (class_id, subject)
        rule = block_rules.get(pair)
        if subject is not None and (rule is None or rule.same_teacher):
            pinned_teachers[pair].setdefault(teacher, key)

    pinned_counts = Counter((class_id, subject) for (class_id, _), (subject, _) in pins.items()
                            if subject is not None)
    for (class_id, subject), count in pinned_counts.items():
        demand = data.demands.get((class_id, subject), 0)
        if demand and count > demand:
            issues.append(Diagnostic(
                "PIN_EXCEEDS_DEMAND",
                f"Lớp {names.class_(class_id)} đã ghim {count} tiết "
                f"{names.subject(subject)}, nhu cầu là {demand}.",
                f"Bỏ phần ghim môn ở ít nhất {count - demand} ô hoặc kiểm tra lại nhu cầu.",
            ))
    for (_, subject), teachers in pinned_teachers.items():
        if len(teachers) > 1:
            examples = ", ".join(f"{pin_label(key, slots, names.classes)} ({names.teacher(teacher)})"
                                 for teacher, key in teachers.items())
            issues.append(Diagnostic(
                "PIN_INCONSISTENT_TEACHER",
                f"Môn {names.subject(subject)} của lớp phải do cùng một giáo viên dạy. "
                f"Các ô đang ghim khác giáo viên gồm {examples}.",
                "Chọn cùng giáo viên hoặc bỏ phần ghim giáo viên ở các ô liên quan.",
            ))
    if issues:
        return _failure("infeasible", "Có ô ghim cần điều chỉnh.", issues)
    return None


# ---------------------------------------------------------------------------
# Giải thích khi vô nghiệm
# ---------------------------------------------------------------------------

def _describe_pin(key, pins, slots, names):
    subject, teacher = pins[key]
    choices = [label for value, label in
               ((subject, names.subject(subject)), (teacher, names.teacher(teacher))) if value is not None]
    return Diagnostic(
        "CONFLICT_FIXED_LESSON",
        f"{pin_label(key, slots, names.classes)} · ghim {', '.join(choices)}.",
        "Thử chuyển ô hoặc bỏ một phần ghim để bộ giải có thêm lựa chọn.",
    )


def _teacher_options(data, class_id, subject_id, names):
    """'Tên GV (n khung cùng rảnh · ...)' cho từng giáo viên dạy được môn."""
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
        options.append(f"{names.teacher(teacher_id)} ({availability})")
    return options


def _describe_demand(key, data, block_rules, names):
    class_id, subject_id = key
    options = _teacher_options(data, class_id, subject_id, names)
    message = (f"Lớp {names.class_(class_id)}, môn {names.subject(subject_id)} cần {data.demands[key]} tiết/tuần. "
               f"Giáo viên có thể dạy: {'; '.join(options)}.")
    rule = block_rules.get(key)
    if rule is None:
        return Diagnostic(
            "CONFLICT_DEMAND", message,
            "Kiểm tra giờ bận của lớp và giáo viên, hoặc bổ sung giáo viên có thể dạy môn này.",
        )

    size_text = " + ".join(map(str, rule.sizes))
    distribution_text = DISTRIBUTION_TEXT.get(rule.distribution, rule.distribution)
    teacher_text = ", cùng một giáo viên" if rule.same_teacher else ""
    if rule.groups and not rule.same_teacher:
        groups = [" + ".join(str(rule.sizes[index]) for index in group) for group in rule.groups]
        teacher_text = f", nhóm giáo viên: {' | '.join(groups)}"
    message += f" Cụm {size_text}, {distribution_text}{teacher_text}."
    action = "Kiểm tra khung liên tiếp còn trống hoặc điều chỉnh cách chia và phân bổ cụm."
    if rule.same_teacher:
        action += " Nếu chấp nhận nhiều người dạy, có thể bỏ yêu cầu cùng giáo viên."
    return Diagnostic("CONFLICT_LESSON_BLOCK", message, action)


def _describe_teacher_limit(kind, teacher_id, details, limits, names):
    teacher = names.teacher(teacher_id)
    if kind == "daily":
        bounds = []
        if limits.min_day > 1:
            bounds.append(f"tối thiểu {limits.min_day} tiết nếu có dạy")
        if limits.max_day is not None:
            bounds.append(f"tối đa {limits.max_day} tiết")
        day_name = details[0]
        return Diagnostic(
            "CONFLICT_DAILY_LIMIT", f"{teacher}, {day_name}: {', '.join(bounds)}.",
            "Kiểm tra giới hạn ngày và giờ bận hôm đó.",
        )
    if kind == "weekly_min":
        return Diagnostic(
            "CONFLICT_WEEKLY_MINIMUM", f"{teacher} cần ít nhất {limits.min_week} tiết/tuần.",
            "Kiểm tra môn có thể dạy, giờ bận hoặc giảm mức tối thiểu tuần.",
        )
    return Diagnostic(
        "CONFLICT_WEEKLY_MAXIMUM", f"{teacher} chỉ được dạy tối đa {limits.max_week} tiết/tuần.",
        "Cân nhắc tăng mức tối đa hoặc bổ sung người có thể dạy.",
    )


def _describe_conflict(conflict, data, block_rules, limits, names, pins):
    """Đổi mỗi nhóm yêu cầu trong tập xung đột thành một Diagnostic."""
    slots = {slot["id"]: slot for slot in data.slots}
    problems = []
    for kind, key, *details in conflict:
        if kind == "pin":
            problems.append(_describe_pin(key, pins, slots, names))
        elif kind == "demand":
            problems.append(_describe_demand(key, data, block_rules, names))
        else:
            problems.append(_describe_teacher_limit(kind, key, details, limits, names))
    return problems


def infeasible_result(conflict, data, block_rules, limits, names, pins):
    block_rules, limits, names = _named(block_rules, limits, names)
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


def missing_semester_result():
    return _failure("error", "Chưa thể xếp thời khóa biểu.", [Diagnostic(
        "MISSING_SEMESTER",
        "Chưa có cấu hình học kỳ đã lưu.",
        "Vào Quản trị dữ liệu → Cấu hình học kỳ, điền thông tin và bấm “Kiểm tra và lưu”. "
        "Bạn cũng có thể nhập bảng HocKy từ Excel ở trang chủ.",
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


# ---------------------------------------------------------------------------
# Mô tả lịch đã xếp
# ---------------------------------------------------------------------------

def describe_schedule(scheduled_count, teacher_loads, gaps, lower_bound):
    """Thông báo kết quả và danh sách cảnh báo về tiết trống.

    lower_bound: cận dưới số tiết trống khi lời giải chưa được chứng minh tối ưu, None nếu đã tối ưu.
    """
    total_gaps = sum(row["gaps"] for row in teacher_loads)
    message = f"Đã xếp {scheduled_count} tiết cho một tuần mẫu, tổng {total_gaps} tiết trống của giáo viên."
    warnings = []
    if lower_bound is None:
        return message, warnings

    message += " Lịch đáp ứng toàn bộ ràng buộc bắt buộc."
    if total_gaps > lower_bound:
        message += f" Bộ giải chưa chứng minh tối ưu. Cận dưới hiện tại là {lower_bound} tiết trống."
        warnings.append("Có thể dùng lịch này hoặc thử giải lại. Có thể tăng thời gian tìm kiếm nếu cần giảm tiết trống.")
    else:
        message += " Số tiết trống đã đạt cận dưới."
    for teacher in teacher_loads:
        periods_by_session = defaultdict(list)
        for slot in gaps[teacher["teacher_id"]]:
            periods_by_session[(slot["weekday"], slot["session"])].append(str(slot["period"]))
        for (day, session), periods in periods_by_session.items():
            warnings.append(f'{teacher["teacher"]} · {day} · {session} · trống tiết {", ".join(periods)}.')
    return message, warnings
