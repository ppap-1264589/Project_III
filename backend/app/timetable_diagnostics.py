"""Kiểm tra đầu vào và tạo thông báo chẩn đoán cho bộ giải thời khóa biểu.

Các hàm ở đây nhận dữ liệu do solver.py chuẩn bị:
  data:        PreparedData
  limits:      Limits(min_week, max_week, min_day, max_day)
  names:       Names, tra tên lớp/môn/giáo viên theo mã
  block_rules: {(lớp, môn): BlockRule(sizes, distribution, teacher_groups)}
Các hàm công khai cũng nhận tuple thường theo đúng thứ tự trường trên.
"""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import NamedTuple

from .helpers import slot_sort_key


class BlockRule(NamedTuple):
    """Cách chia số tiết/tuần của một cặp lớp–môn thành các cụm tiết liền nhau."""
    sizes: list          # độ dài từng cụm, ví dụ [2, 1, 1]
    distribution: str    # "different_sessions" | "different_days"
    teacher_groups: list[list[int]]

    @property
    def groups(self) -> list[list[int]]:
        return [list(group) for group in self.teacher_groups if group]

    @property
    def all_same_teacher(self) -> bool:
        return len(self.sizes) > 1 and len(self.groups) == 1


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


def _named(block_rules, limits, names):
    """Chuyển tuple thường thành BlockRule/Limits/Names (tuple có tên giữ nguyên)."""
    return (
        {pair: BlockRule(*rule) for pair, rule in (block_rules or {}).items()},
        Limits(*limits),
        Names(*names),
    )


DISTRIBUTION_TEXT = {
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
    """Giáo viên chưa có môn hoặc không đủ giờ rảnh thực tế để đạt mức tối thiểu."""
    issues = []
    if min_periods <= 0:
        return issues
    for teacher_id in data.all_teachers:
        name = names.teacher(teacher_id)
        free_slots = data.teacher_free_slots.get(teacher_id)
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
        else:
            usable_slots = {
                slot["id"]
                for class_id, subject_id in data.demands
                if teacher_id in data.eligible_teachers(class_id, subject_id)
                for slot in data.common_free_slots(class_id, subject_id, teacher_id)
            }
            if len(usable_slots) < min_periods:
                issues.append(Diagnostic(
                    "TEACHER_INSUFFICIENT_USABLE_SLOTS",
                    f"Giáo viên {name} còn {len(free_slots)} khung giờ rảnh cá nhân, nhưng sau khi gộp giờ bận "
                    f"của các lớp và giờ cấm của các môn phụ trách chỉ còn {len(usable_slots)} khung thực tế "
                    f"có thể đứng lớp (thấp hơn mức tối thiểu {min_periods} tiết/tuần).",
                    "Hãy mở thêm giờ ở bảng giờ bận giáo viên/lớp/môn, bổ sung lớp–môn phụ trách hoặc giảm mức tối thiểu.",
                ))
    return issues


def _check_subjects_have_teachers(data, names):
    missing_subjects = {
        subject_id
        for subject_id in {subject_id for _, subject_id in data.demands}
        if not data.subject_teachers.get(subject_id)
    }
    issues = [
        Diagnostic(
            "SUBJECT_WITHOUT_TEACHER",
            f"Môn {names.subject(subject_id)} chưa có giáo viên nào phụ trách.",
            "Hãy bổ sung người đủ chuyên môn vào bảng Môn giáo viên có thể dạy.",
        )
        for subject_id in sorted(missing_subjects)
    ]
    for class_id, subject_id in sorted(data.demands):
        if subject_id in missing_subjects:
            continue
        if not data.eligible_teachers(class_id, subject_id):
            issues.append(Diagnostic(
                "CLASS_SUBJECT_WITHOUT_TEACHER",
                f"Lớp {names.class_(class_id)}, môn {names.subject(subject_id)} chưa có giáo viên nào phụ trách lớp này.",
                "Hãy bật lại lớp này cho giáo viên trong bảng Môn giáo viên có thể dạy.",
            ))
    return issues


def _check_class_capacity(data, names):
    """Lớp hoặc cặp lớp–môn cần nhiều tiết hơn số khung có thể học."""
    issues = []
    class_load = Counter()
    for (class_id, _), periods in data.demands.items():
        class_load[class_id] += periods
    for class_id, load in class_load.items():
        available = len(data.slots) - len(data.class_blocked_slots[class_id])
        if load > available:
            issues.append(Diagnostic(
                "CLASS_INSUFFICIENT_SLOTS",
                f"Lớp {names.class_(class_id)} cần {load} tiết/tuần "
                f"nhưng chỉ còn {available} khung có thể học.",
                f"Hãy mở thêm ít nhất {load - available} khung giờ cho lớp hoặc kiểm tra lại nhu cầu.",
            ))
    for (class_id, subject_id), periods in sorted(data.demands.items()):
        if not data.subject_blocked_slots.get(subject_id):
            continue
        available = len(data.slots) - len(data.pair_blocked_slots(class_id, subject_id))
        if periods > available:
            issues.append(Diagnostic(
                "CLASS_SUBJECT_INSUFFICIENT_SLOTS",
                f"Lớp {names.class_(class_id)}, môn {names.subject(subject_id)} cần {periods} tiết/tuần "
                f"nhưng sau khi gộp giờ bận của lớp và môn chỉ còn {available} khung mở.",
                "Hãy bỏ bớt giờ chặn ở bảng Giờ lớp không thể học hoặc Giờ môn không thể tổ chức.",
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
        has_empty_group = not rule.teacher_groups or any(not group for group in rule.teacher_groups)
        members = [index for group in rule.teacher_groups for index in group]
        if has_empty_group or len(members) != len(rule.sizes) or set(members) != set(range(len(rule.sizes))):
            issues.append(Diagnostic(
                "LESSON_BLOCK_INVALID_GROUPS",
                f"Lớp {names.class_(class_id)} · {names.subject(subject_id)}: "
                "mọi cụm phải thuộc đúng một nhóm giáo viên và không được trùng lặp hoặc để nhóm rỗng.",
                "Hãy kiểm tra và lưu lại ràng buộc Tiết liền nhau theo môn.",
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
        eligible_count = len(data.eligible_teachers(class_id, subject_id))
        if required > 1 and eligible_count < required:
            capacity_issues.append(Diagnostic(
                "LESSON_BLOCK_TEACHER_GROUPS",
                f"Lớp {names.class_(class_id)} · {names.subject(subject_id)} có {required} nhóm "
                f"cần giáo viên khác nhau, nhưng chỉ có {eligible_count} giáo viên có thể dạy.",
                "Giảm số nhóm giáo viên hoặc bổ sung giáo viên phụ trách lớp và môn này.",
            ))
    if capacity_issues:
        return _failure("infeasible", "Dữ liệu hiện tại không đủ để đáp ứng các yêu cầu xếp lịch.", capacity_issues)
    return None


# ---------------------------------------------------------------------------
# Giải thích khi vô nghiệm
# ---------------------------------------------------------------------------

def _teacher_options(data, class_id, subject_id, names):
    """'Tên GV (n khung cùng rảnh · ...)' cho từng giáo viên dạy được lớp và môn."""
    options = []
    for teacher_id in data.eligible_teachers(class_id, subject_id):
        common = data.common_free_slots(class_id, subject_id, teacher_id)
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
    if len(rule.sizes) <= 1:
        teacher_text = ""
    elif rule.all_same_teacher:
        teacher_text = ", cùng một giáo viên"
    else:
        groups = [" + ".join(str(rule.sizes[index]) for index in group) for group in rule.groups]
        teacher_text = f", nhóm giáo viên: {' | '.join(groups)}"
    message += f" Cụm {size_text}, {distribution_text}{teacher_text}."
    action = "Kiểm tra khung liên tiếp còn trống hoặc điều chỉnh cách chia và phân bổ cụm."
    if rule.all_same_teacher:
        action += " Nếu chấp nhận nhiều người dạy, có thể tách các cụm sang nhiều nhóm giáo viên khác nhau."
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


def _describe_conflict(conflict, data, block_rules, limits, names):
    """Đổi mỗi nhóm yêu cầu trong tập xung đột thành một Diagnostic."""
    problems = []
    for kind, key, *details in conflict:
        if kind == "demand":
            problems.append(_describe_demand(key, data, block_rules, names))
        else:
            problems.append(_describe_teacher_limit(kind, key, details, limits, names))
    return problems


def infeasible_result(conflict, data, block_rules, limits, names):
    block_rules, limits, names = _named(block_rules, limits, names)
    if conflict:
        return _failure(
            "infeasible",
            "Không thể xếp lịch. Các yêu cầu dưới đây xung đột khi áp dụng cùng nhau "
            "với giờ bận và chuyên môn hiện tại.",
            _describe_conflict(conflict, data, block_rules, limits, names),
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
        "Vào Quản trị dữ liệu → Cấu hình học kỳ, điền thông tin và bấm “Kiểm tra và lưu”.",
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

def describe_schedule(scheduled_count, teacher_loads, gaps, lower_bound, single_sessions):
    """Thông báo kết quả và danh sách cảnh báo về tiết trống xen kẽ và buổi 1 tiết.

    lower_bound: cận dưới tổng điểm phạt (tiết trống xen kẽ + buổi 1 tiết) khi chưa chứng minh tối ưu, None nếu đã tối ưu.
    """
    total_gaps = sum(row["gaps"] for row in teacher_loads)
    total_singles = sum(len(rows) for rows in single_sessions.values())
    message = (
        f"Đã xếp {scheduled_count} tiết cho một tuần mẫu, tổng {total_gaps} tiết trống xen kẽ "
        f"và {total_singles} buổi 1 tiết của giáo viên."
    )
    warnings = []
    if lower_bound is None:
        return message, warnings

    message += (
        " Lịch đáp ứng toàn bộ ràng buộc bắt buộc."
        f" Bộ giải chưa chứng minh tối ưu. Cận dưới hiện tại là {lower_bound} "
        "(tiết trống xen kẽ + buổi 1 tiết)."
    )
    warnings.append("Có thể dùng lịch này hoặc thử giải lại. Có thể tăng thời gian tìm kiếm nếu cần giảm tiết trống xen kẽ và buổi 1 tiết.")
    for teacher in teacher_loads:
        periods_by_session = defaultdict(list)
        for slot in gaps[teacher["teacher_id"]]:
            periods_by_session[(slot["weekday"], slot["session"])].append(str(slot["period"]))
        for (day, session), periods in periods_by_session.items():
            warnings.append(f'{teacher["teacher"]} · {day} · {session} · trống tiết {", ".join(periods)}.')
        for row in single_sessions.get(teacher["teacher_id"], ()):
            warnings.append(f'{teacher["teacher"]} · {row["weekday"]} · {row["session"]} · buổi 1 tiết (tiết {row["period"]}).')
    return message, warnings
