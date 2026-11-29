"""Bộ giải CP-SAT: xếp thời khóa biểu cho MỘT TUẦN MẪU.

File này không đọc database, nên có thể gọi và kiểm thử độc lập.
Việc đọc dữ liệu nằm ở routes/timetable.py.

Ký hiệu
-------
  c: lớp    m: môn    g: giáo viên    k: khung giờ "Tiết học"
  nhu_cau[c, m]: số tiết/tuần lớp c phải học môn m (bảng NhuCau)

Biến quyết định (đều là 0/1)
----------------------------
  assign[c, m, g]   = 1 nếu giáo viên g được giao dạy môn m cho lớp c
  teach[c, m, g, k] = 1 nếu lớp c học môn m với giáo viên g ở khung k

  Biến teach chỉ được tạo khi g dạy được m, g rảnh ở k và lớp c không bị chặn ở k.
  Nhờ vậy giờ bận của giáo viên và lớp được thỏa mãn mà không cần thêm ràng buộc.

Ràng buộc
---------
  (1) Mỗi (lớp, môn) có đúng một giáo viên:   Σ_g assign[c, m, g] = 1
  (2) Giáo viên được giao dạy đủ số tiết, giáo viên không được giao dạy 0 tiết:
                                               Σ_k teach[c, m, g, k] = nhu_cau[c, m] · assign[c, m, g]
  (3) Một lớp học tối đa một tiết mỗi khung:   Σ_{m, g} teach[c, m, g, k] ≤ 1
  (4) Một giáo viên dạy tối đa một tiết mỗi khung: Σ_{c, m} teach[c, m, g, k] ≤ 1
  (5) Mỗi giáo viên dạy ít nhất min_periods tiết:  Σ_{c, m} nhu_cau[c, m] · assign[c, m, g] ≥ min_periods

Hàm mục tiêu: giảm tổng số tiết trống của giáo viên
---------------------------------------------------
  Trong một buổi (cùng thứ, cùng buổi), khung k là "tiết trống" của giáo viên g nếu
  g rảnh ở k, không dạy ở k, nhưng có dạy ở một khung j trước k và một khung l sau k.
  Ví dụ: dạy tiết 1 và tiết 4, rảnh tiết 2, 3 -> 2 tiết trống.
  Khung giáo viên bận (GV_Ban) không tính là tiết trống.

  Đặt busy[g, k] = Σ_{c, m} teach[c, m, g, k] (bằng 0 hoặc 1 nhờ ràng buộc (4)).
  Với mỗi khung k và mỗi cặp j < k < l trong cùng buổi, thêm biến 0/1 gap[g, k] với:
  (6)  gap[g, k] ≥ busy[g, j] + busy[g, l] − busy[g, k] − 1
  Vế phải bằng 1 chỉ khi g dạy ở j và l nhưng không dạy ở k, ngược lại ≤ 0.

  Minimize Σ gap[g, k]

  Khi tổng nhỏ nhất, gap[g, k] = 1 đúng khi k là tiết trống.
  Hàm mục tiêu không ảnh hưởng ràng buộc (1)-(5). Khung giờ vẫn được phép để trống.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil

from ortools.sat.python import cp_model

from . import timetable_diagnostics as diagnostics
from .helpers import fold, slot_sort_key, weekday_index


# ---------------------------------------------------------------------------
# Cấu trúc dữ liệu
# ---------------------------------------------------------------------------

@dataclass
class PreparedData:
    """Dữ liệu đầu vào đã được sắp xếp lại để tra cứu nhanh khi dựng mô hình."""
    demands: dict               # {(class_id, subject_id): số tiết/tuần}, chỉ giữ số tiết > 0
    slots: list                 # [{"id", "weekday", "session", "period"}]
    teachers_of_subject: dict   # {subject_id: [teacher_id, ...]}
    free_slots_of_teacher: dict  # {teacher_id: [slot, ...]}, khung giáo viên không bận
    blocked_slots_of_class: dict  # {class_id: {slot_id, ...}}, khung lớp không học được
    all_teachers: list          # mọi giáo viên, kể cả người chưa khai báo môn


@dataclass
class Lesson:
    """Một biến teach[c, m, g, k] cùng thông tin để đọc kết quả."""
    var: cp_model.IntVar
    class_id: str
    subject_id: str
    teacher_id: str
    slot: dict


def _time_key(teacher_or_class_id, slot):
    """Khóa (đối tượng, thứ, buổi, tiết) dùng trong GV_Ban và Lop_Ban."""
    return (teacher_or_class_id, slot["weekday"], slot["session"], slot["period"])


# ---------------------------------------------------------------------------
# Bước 1: chuẩn bị dữ liệu
# ---------------------------------------------------------------------------

def _prepare_data(demands, qualified, slots, busy, class_busy, teacher_names):
    teachers_of_subject = defaultdict(list)
    for teacher_id, subject_id in sorted(qualified):
        teachers_of_subject[subject_id].append(teacher_id)

    qualified_teachers = {teacher_id for teacher_id, _ in qualified}
    free_slots_of_teacher = {
        teacher_id: [slot for slot in slots if _time_key(teacher_id, slot) not in busy]
        for teacher_id in qualified_teachers
    }

    class_busy = set(class_busy)
    classes_with_demand = {class_id for class_id, _ in demands}
    blocked_slots_of_class = {
        class_id: {slot["id"] for slot in slots if _time_key(class_id, slot) in class_busy}
        for class_id in classes_with_demand
    }

    return PreparedData(
        demands=demands,
        slots=slots,
        teachers_of_subject=teachers_of_subject,
        free_slots_of_teacher=free_slots_of_teacher,
        blocked_slots_of_class=blocked_slots_of_class,
        all_teachers=sorted(teacher_names.keys() | qualified_teachers),
    )


# ---------------------------------------------------------------------------
# Bước 2: dựng mô hình CP-SAT
# ---------------------------------------------------------------------------

def _session_key(slot):
    """Khóa (thứ, buổi) không phụ thuộc cách viết: 'Thứ Hai' và 'Thứ 2' là cùng một ngày."""
    day = weekday_index(slot["weekday"])
    return (fold(slot["weekday"]) if day is None else day, fold(slot["session"]))


def _slots_by_session(slots):
    """Nhóm khung giờ theo (thứ, buổi), mỗi nhóm sắp theo số tiết."""
    groups = defaultdict(list)
    for slot in slots:
        groups[_session_key(slot)].append(slot)
    return [sorted(group, key=lambda slot: slot["period"]) for group in groups.values()]


def _add_lesson_blocks(model, data, pair, rule, sessions, add_lesson, periods_of_teacher, require):
    """Chọn vị trí và giáo viên cho từng cụm bằng các biến đặt cụm."""
    class_id, subject_id = pair
    sizes, distribution, same_teacher = rule
    required_counts = Counter(sizes)
    placements_by_size = defaultdict(list)
    placements_by_group = defaultdict(list)
    starts_at = defaultdict(list)
    covers_slot = defaultdict(list)
    teachers = data.teachers_of_subject[subject_id]
    blocked = data.blocked_slots_of_class[class_id]
    teacher_choices = {}
    if same_teacher:
        teacher_choices = {
            teacher_id: model.NewBoolVar(f"block_teacher_{class_id}_{subject_id}_{teacher_id}")
            for teacher_id in teachers
        }
        model.AddExactlyOne(teacher_choices.values())

    for teacher_id in teachers:
        available = {slot["id"] for slot in data.free_slots_of_teacher[teacher_id]} - blocked
        for session in sessions:
            session_key = _session_key(session[0])
            group = session_key[0] if distribution == "different_days" else session_key
            for size in required_counts:
                for start in range(len(session) - size + 1):
                    window = session[start:start + size]
                    first = window[0]
                    if window[-1]["period"] - first["period"] != size - 1:
                        continue
                    if any(slot["id"] not in available for slot in window):
                        continue
                    placed = model.NewBoolVar(f"block_{class_id}_{subject_id}_{teacher_id}_{first['id']}_{size}")
                    placements_by_size[size].append(placed)
                    placements_by_group[group].append(placed)
                    periods_of_teacher[teacher_id].append(size * placed)
                    if same_teacher:
                        model.AddImplication(placed, teacher_choices[teacher_id])
                    starts_at[first["id"]].append(placed)
                    for slot in window:
                        covers_slot[slot["id"]].append(placed)
                        add_lesson(placed, class_id, subject_id, teacher_id, slot)

    for size, count in required_counts.items():
        require(model.Add(sum(placements_by_size[size]) == count), ("demand", pair))
    if distribution != "same_session":
        for placements in placements_by_group.values():
            model.AddAtMostOne(placements)

    # Hai cụm của cùng một lớp–môn không được chạm nhau trong một buổi.
    for session in sessions:
        for previous, current in zip(session, session[1:]):
            if current["period"] == previous["period"] + 1:
                model.AddAtMostOne(covers_slot[previous["id"]] + starts_at[current["id"]])


def _limit_daily_loads(model, slots, lessons_of_teacher_slot, minimum, maximum, require):
    day_by_slot = {slot["id"]: _session_key(slot)[0] for slot in slots}
    day_names = {_session_key(slot)[0]: slot["weekday"] for slot in slots}
    daily_lessons = defaultdict(list)
    available_slots = Counter()
    for (teacher_id, slot_id), lessons in lessons_of_teacher_slot.items():
        key = (teacher_id, day_by_slot[slot_id])
        daily_lessons[key].extend(lessons)
        available_slots[key] += 1

    for key, lessons in daily_lessons.items():
        upper = available_slots[key] if maximum is None else min(available_slots[key], maximum)
        load = sum(lessons)
        teacher_id, day = key
        group = ("daily", teacher_id, day_names[day])
        if upper < minimum or upper == 0:
            require(model.Add(load == 0), group)
        elif minimum > 1:
            # Một ngày có thể để trống hoặc đạt mức tối thiểu.
            allowed = cp_model.Domain.FromIntervals([[0, 0], [minimum, upper]])
            require(model.AddLinearExpressionInDomain(load, allowed), group)
        elif upper < available_slots[key]:
            require(model.Add(load <= upper), group)


def _build_model(data, min_periods, max_periods, block_rules, min_daily_periods, max_daily_periods,
                 assumptions=None, fixed_lessons=None, *, optimize=True):
    """Dựng mô hình cho cả các cặp lớp–môn có cụm và các cặp xếp theo từng tiết."""
    model = cp_model.CpModel()
    def require(constraint, group):
        if assumptions is None:
            return
        if group not in assumptions:
            literal = model.NewBoolVar(f"require_{len(assumptions)}")
            model.AddAssumption(literal)
            assumptions[group] = literal
        constraint.OnlyEnforceIf(assumptions[group])

    lessons = []
    lessons_of_class_slot = defaultdict(list)    # (lớp, khung)       -> các biến teach
    lessons_of_teacher_slot = defaultdict(list)  # (giáo viên, khung) -> các biến teach
    periods_of_teacher = defaultdict(list)       # giáo viên -> các biểu thức nhu_cau · assign

    fixed_lessons = fixed_lessons or {}
    matching_pins = defaultdict(list)
    sessions = _slots_by_session(data.slots)

    def add_lesson(var, class_id, subject_id, teacher_id, slot):
        lessons.append(Lesson(var, class_id, subject_id, teacher_id, slot))
        key = (class_id, slot["id"])
        lessons_of_class_slot[key].append(var)
        if key in fixed_lessons:
            subject, teacher = fixed_lessons[key]
            if subject in (None, subject_id) and teacher in (None, teacher_id):
                matching_pins[key].append(var)
        lessons_of_teacher_slot[(teacher_id, slot["id"])].append(var)

    for (class_id, subject_id), periods in sorted(data.demands.items()):
        pair = (class_id, subject_id)
        if pair in block_rules:
            _add_lesson_blocks(
                model, data, pair, block_rules[pair], sessions, add_lesson, periods_of_teacher, require
            )
            continue
        blocked = data.blocked_slots_of_class[class_id]
        assign_vars = []

        for teacher_id in data.teachers_of_subject[subject_id]:
            assign = model.NewBoolVar(f"assign_{class_id}_{subject_id}_{teacher_id}")
            assign_vars.append(assign)
            periods_of_teacher[teacher_id].append(periods * assign)

            teach_vars = []
            for slot in data.free_slots_of_teacher[teacher_id]:
                if slot["id"] in blocked:
                    continue
                teach = model.NewBoolVar(f"teach_{class_id}_{subject_id}_{teacher_id}_{slot['id']}")
                teach_vars.append(teach)
                add_lesson(teach, class_id, subject_id, teacher_id, slot)

            model.Add(sum(teach_vars) == periods * assign)  # (2)

        if assumptions is None:
            model.AddExactlyOne(assign_vars)  # (1)
        else:
            require(model.Add(sum(assign_vars) == 1), ("demand", pair))

    for key in fixed_lessons:
        require(model.Add(sum(matching_pins[key]) == 1), ("pin", key))

    for same_class_slot in lessons_of_class_slot.values():
        model.AddAtMostOne(same_class_slot)  # (3)
    for same_teacher_slot in lessons_of_teacher_slot.values():
        model.AddAtMostOne(same_teacher_slot)  # (4)

    for teacher_id in data.all_teachers:
        periods = sum(periods_of_teacher[teacher_id])
        if min_periods > 0:
            require(model.Add(periods >= min_periods), ("weekly_min", teacher_id))  # (5)
        if max_periods is not None and max_periods < len(data.slots):
            require(model.Add(periods <= max_periods), ("weekly_max", teacher_id))

    if min_daily_periods > 1 or max_daily_periods is not None:
        _limit_daily_loads(
            model, data.slots, lessons_of_teacher_slot, min_daily_periods, max_daily_periods, require
        )
    if assumptions is None and optimize:
        _minimize_teacher_gaps(model, data, lessons_of_teacher_slot)
    return model, lessons


def _find_conflict(data, block_rules, limits, time_limit, fixed_lessons):
    """Tìm một nhóm yêu cầu đủ gây vô nghiệm với giờ rảnh và chuyên môn hiện tại."""
    min_week, max_week, min_day, max_day = limits
    assumptions = {}
    model, _ = _build_model(data, min_week, max_week, block_rules, min_day, max_day, assumptions, fixed_lessons)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = min(5.0, time_limit)
    solver.parameters.num_workers = 1
    if solver.Solve(model) != cp_model.INFEASIBLE:
        return []

    core = set(solver.SufficientAssumptionsForInfeasibility())
    return [group for group, literal in assumptions.items() if literal.Index() in core]


def _minimize_teacher_gaps(model, data, lessons_of_teacher_slot):
    """Thêm biến gap, ràng buộc (6) và hàm mục tiêu Minimize Σ gap."""
    gap_vars = []
    for teacher_id in sorted(data.free_slots_of_teacher):
        free_ids = {slot["id"] for slot in data.free_slots_of_teacher[teacher_id]}

        for session in _slots_by_session(data.slots):
            # busy[i] = Σ teach của giáo viên ở khung thứ i trong buổi (0 nếu không thể dạy ở đó)
            teach_lists = [lessons_of_teacher_slot.get((teacher_id, slot["id"]), []) for slot in session]
            busy = [sum(teach_vars) for teach_vars in teach_lists]

            for k, slot in enumerate(session):
                if slot["id"] not in free_ids:
                    continue
                # chỉ xét các cặp (j, l) mà giáo viên có thể dạy ở cả hai khung
                pairs = [(j, l) for j in range(k) for l in range(k + 1, len(session))
                         if teach_lists[j] and teach_lists[l]]
                if not pairs:
                    continue
                gap = model.NewBoolVar(f"gap_{teacher_id}_{slot['id']}")
                for j, l in pairs:
                    model.Add(gap >= busy[j] + busy[l] - busy[k] - 1)  # (6)
                gap_vars.append(gap)

    model.Minimize(sum(gap_vars))


# ---------------------------------------------------------------------------
# Bước 3: đọc kết quả
# ---------------------------------------------------------------------------

def _read_schedule(solver, lessons, teacher_names, class_names, subject_names):
    chosen = [lesson for lesson in lessons if solver.Value(lesson.var)]
    chosen.sort(key=lambda lesson: (slot_sort_key(lesson.slot), lesson.class_id))
    return [
        {
            "class": class_names.get(lesson.class_id, lesson.class_id),
            "subject": subject_names.get(lesson.subject_id, lesson.subject_id),
            "teacher": teacher_names.get(lesson.teacher_id, lesson.teacher_id),
            "weekday": lesson.slot["weekday"],
            "session": lesson.slot["session"],
            "period": lesson.slot["period"],
            "class_id": lesson.class_id,
            "teacher_id": lesson.teacher_id,
            "slot_id": lesson.slot["id"],
        }
        for lesson in chosen
    ]


def _count_teacher_gaps(schedule, data):
    """Đếm tiết trống của từng giáo viên trong lịch đã xếp, theo định nghĩa ở đầu file."""
    taught_periods = defaultdict(set)  # (giáo viên, thứ, buổi) -> các số tiết có dạy
    for row in schedule:
        taught_periods[(row["teacher_id"], _session_key(row))].add(row["period"])

    gaps = defaultdict(list)
    for session in _slots_by_session(data.slots):
        key = _session_key(session[0])
        for teacher_id, free_slots in data.free_slots_of_teacher.items():
            taught = taught_periods.get((teacher_id, key))
            if not taught:
                continue
            free_ids = {slot["id"] for slot in free_slots}
            gaps[teacher_id].extend(
                slot for slot in session
                if min(taught) < slot["period"] < max(taught)
                and slot["period"] not in taught and slot["id"] in free_ids
            )
    return gaps


def _count_teacher_loads(schedule, data, teacher_names, gaps):
    """Số tiết và số tiết trống của từng giáo viên. Giáo viên không được giao lớp nào vẫn hiện với 0 tiết."""
    loads = defaultdict(int)
    for row in schedule:
        loads[row["teacher_id"]] += 1
    return [
        {"teacher_id": teacher_id, "teacher": teacher_names.get(teacher_id, teacher_id),
         "periods": loads[teacher_id], "gaps": len(gaps[teacher_id])}
        for teacher_id in data.all_teachers
    ]


# ---------------------------------------------------------------------------
# Hàm chính
# ---------------------------------------------------------------------------

def check_fixed_lessons(**inputs):
    return solve_timetable(**inputs, time_limit=3.0, workers=4, check_only=True)


def solve_timetable(
    *,
    demands,          # {(class_id, subject_id): số tiết/tuần}               (NhuCau)
    qualified,        # {(teacher_id, subject_id)}                            (GV_Mon)
    slots,            # [{"id", "weekday", "session", "period"}], chỉ "Tiết học" (KhungGio)
    busy,             # {(teacher_id, weekday, session, period)}              (GV_Ban)
    teacher_names, class_names, subject_names,   # {id: tên}, dùng trong thông báo và kết quả
    class_busy=(),    # {(class_id, weekday, session, period)}                (Lop_Ban)
    min_periods=0,    # số tiết tối thiểu mỗi giáo viên trong tuần mẫu
    max_periods=None, # số tiết tối đa mỗi giáo viên trong tuần mẫu
    time_limit=30.0,
    workers=8,
    block_rules=None,
    min_daily_periods=0,
    max_daily_periods=None,
    fixed_lessons=None,
    check_only=False,
):
    block_rules = block_rules or {}
    fixed_lessons = fixed_lessons or {}
    demands = {key: periods for key, periods in demands.items() if periods > 0}
    data = _prepare_data(demands, qualified, slots, busy, class_busy, teacher_names)
    names = (teacher_names, class_names, subject_names)
    limits = (min_periods, max_periods, min_daily_periods, max_daily_periods)
    pin_failure = diagnostics.check_pins(data, fixed_lessons, names, block_rules)
    if pin_failure:
        return pin_failure
    input_failure = diagnostics.check_input(data, block_rules, limits, names)
    if input_failure:
        return input_failure

    model, lessons = _build_model(data, min_periods, max_periods, block_rules, min_daily_periods,
                                  max_daily_periods, fixed_lessons=fixed_lessons, optimize=not check_only)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_workers = int(workers)
    status = solver.Solve(model)

    if status == cp_model.INFEASIBLE:
        diagnostic_limit = min(0.5, time_limit) if check_only else time_limit
        conflict = _find_conflict(data, block_rules, limits, float(diagnostic_limit), fixed_lessons)
        return diagnostics.infeasible_result(conflict, data, block_rules, limits, names, fixed_lessons)
    if status == cp_model.MODEL_INVALID:
        return diagnostics.model_error()
    if status == cp_model.UNKNOWN:
        return diagnostics.timeout_result(time_limit)
    if check_only:
        return {"status": "feasible", "diagnostics": []}

    schedule = _read_schedule(solver, lessons, teacher_names, class_names, subject_names)
    gaps = _count_teacher_gaps(schedule, data)
    teacher_loads = _count_teacher_loads(schedule, data, teacher_names, gaps)
    lower_bound = None
    if status == cp_model.FEASIBLE:
        lower_bound = max(0, ceil(solver.BestObjectiveBound() - 1e-6))
    message, warnings = diagnostics.describe_schedule(len(schedule), teacher_loads, gaps, lower_bound)
    return {
        "status": "optimal" if status == cp_model.OPTIMAL else "feasible",
        "message": message,
        "schedule": schedule,
        "teacher_loads": teacher_loads,
        "problems": [],
        "warnings": warnings,
    }
