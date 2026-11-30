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

Ràng buộc bổ sung (tùy cấu hình)
--------------------------------
  - Cụm tiết liền nhau (LessonBlockRule): thay biến teach bằng biến "đặt cụm" place,
    xem _ModelBuilder._add_lesson_blocks.
  - Ô ghim (FixedLesson): khung k của lớp c phải có đúng một tiết khớp môn/giáo viên đã ghim.
  - Số tiết tối đa mỗi tuần, số tiết tối thiểu/tối đa mỗi ngày của giáo viên.

Chế độ chẩn đoán
----------------
  Khi vô nghiệm, mô hình được dựng lại và mỗi nhóm yêu cầu (một cặp lớp–môn, một ô ghim,
  giới hạn của một giáo viên...) được gắn với một literal giả định (assumption).
  CP-SAT trả về tập giả định đủ gây vô nghiệm, dùng để giải thích cho người dùng.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil
from time import monotonic

from ortools.sat.python import cp_model

from . import timetable_diagnostics as diagnostics
from .timetable_diagnostics import BlockRule, Limits, Names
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
    """Một biến 0/1 "lớp c học môn m với giáo viên g ở khung k" cùng thông tin để đọc kết quả.

    Với cặp lớp–môn chia cụm, nhiều Lesson (mỗi khung trong cụm một Lesson) dùng chung một biến.
    """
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
# Tiện ích về khung giờ
# ---------------------------------------------------------------------------

def _session_key(slot):
    """Khóa (thứ, buổi) không phụ thuộc cách viết: 'Thứ Hai' và 'Thứ 2' là cùng một ngày."""
    day = weekday_index(slot["weekday"])
    return (fold(slot["weekday"]) if day is None else day, fold(slot["session"]))


def _day_key(slot):
    return _session_key(slot)[0]


def _slots_by_session(slots):
    """Nhóm khung giờ theo (thứ, buổi), mỗi nhóm sắp theo số tiết."""
    groups = defaultdict(list)
    for slot in slots:
        groups[_session_key(slot)].append(slot)
    return [sorted(group, key=lambda slot: slot["period"]) for group in groups.values()]


def _consecutive_windows(session, size, available_ids):
    """Các dãy `size` khung liên tiếp (không đứt số tiết) trong một buổi, đều thuộc available_ids."""
    for start in range(len(session) - size + 1):
        window = session[start:start + size]
        if window[-1]["period"] - window[0]["period"] != size - 1:
            continue
        if all(slot["id"] in available_ids for slot in window):
            yield window


# ---------------------------------------------------------------------------
# Bước 2: dựng mô hình CP-SAT
# ---------------------------------------------------------------------------

class _ModelBuilder:
    """Dựng mô hình CP-SAT cho một tuần mẫu.

    assumptions: None khi giải bình thường. Khi chẩn đoán, truyền vào một dict rỗng;
    mỗi nhóm yêu cầu sẽ được gắn với một literal giả định và ghi vào dict này
    dưới dạng {nhóm: literal}. Nhóm là tuple, ví dụ ("demand", (lớp, môn)),
    ("pin", (lớp, khung)), ("weekly_min", giáo viên), ("daily", giáo viên, tên thứ).
    """

    def __init__(self, data, limits, block_rules, fixed_lessons, assumptions=None, lesson_options=()):
        self.model = cp_model.CpModel()
        self.data = data
        self.limits = limits
        self.block_rules = block_rules
        self.fixed_lessons = fixed_lessons
        self.assumptions = assumptions
        self.allowed = defaultdict(set)
        self.forbidden = set()
        for scope, mode, slot_id, class_id, subject_id, teacher_id in lesson_options:
            lesson = (class_id, subject_id, teacher_id)
            if mode == "allow":
                entity_id = lesson[("class", "subject", "teacher").index(scope)]
                self.allowed[scope, slot_id, entity_id].add(lesson)
            else:
                self.forbidden.add((slot_id, lesson))
        self.sessions = _slots_by_session(data.slots)

        self.lessons = []
        self.lessons_of_class_slot = defaultdict(list)    # (lớp, khung)       -> các biến teach
        self.lessons_of_teacher_slot = defaultdict(list)  # (giáo viên, khung) -> các biến teach
        self.periods_of_teacher = defaultdict(list)       # giáo viên -> biểu thức số tiết được giao
        self.pin_matches = defaultdict(list)               # (lớp, khung) ghim -> biến teach khớp ghim

    def build(self):
        for (class_id, subject_id), periods in sorted(self.data.demands.items()):
            pair = (class_id, subject_id)
            if pair in self.block_rules:
                self._add_lesson_blocks(pair, self.block_rules[pair])
            else:
                self._add_single_lessons(pair, periods)

        self._add_pins()
        self._add_no_double_booking()
        self._add_weekly_limits()
        if self.limits.min_day > 1 or self.limits.max_day is not None:
            self._add_daily_limits()
        return self.model, self.lessons

    # ---- công cụ chung ----

    def _require(self, constraint, group):
        """Ở chế độ chẩn đoán, chỉ áp dụng `constraint` khi giả định của `group` đúng."""
        if self.assumptions is None:
            return
        if group not in self.assumptions:
            literal = self.model.NewBoolVar(f"require_{len(self.assumptions)}")
            self.model.AddAssumption(literal)
            self.assumptions[group] = literal
        constraint.OnlyEnforceIf(self.assumptions[group])

    def _add_lesson(self, var, class_id, subject_id, teacher_id, slot):
        """Ghi nhận biến `var` = lớp học môn với giáo viên ở khung `slot`."""
        self.lessons.append(Lesson(var, class_id, subject_id, teacher_id, slot))
        key = (class_id, slot["id"])
        self.lessons_of_class_slot[key].append(var)
        if key in self.fixed_lessons:
            subject, teacher = self.fixed_lessons[key]
            if subject in (None, subject_id) and teacher in (None, teacher_id):
                self.pin_matches[key].append(var)
        self.lessons_of_teacher_slot[(teacher_id, slot["id"])].append(var)

    # ---- (1), (2): xếp từng tiết lẻ ----

    def _permits_lesson(self, class_id, subject_id, teacher_id, slot_id):
        if not self.allowed and not self.forbidden:
            return True
        lesson = (class_id, subject_id, teacher_id)
        if (slot_id, lesson) in self.forbidden:
            return False
        for scope, entity_id in zip(("class", "subject", "teacher"), lesson):
            allowed = self.allowed.get((scope, slot_id, entity_id))
            if allowed is not None and lesson not in allowed:
                return False
        return True

    def _add_single_lessons(self, pair, periods):
        class_id, subject_id = pair
        model = self.model
        blocked = self.data.blocked_slots_of_class[class_id]
        assign_vars = []

        for teacher_id in self.data.teachers_of_subject[subject_id]:
            assign = model.NewBoolVar(f"assign_{class_id}_{subject_id}_{teacher_id}")
            assign_vars.append(assign)
            self.periods_of_teacher[teacher_id].append(periods * assign)

            teach_vars = []
            for slot in self.data.free_slots_of_teacher[teacher_id]:
                if slot["id"] in blocked or not self._permits_lesson(class_id, subject_id, teacher_id, slot["id"]):
                    continue
                teach = model.NewBoolVar(f"teach_{class_id}_{subject_id}_{teacher_id}_{slot['id']}")
                teach_vars.append(teach)
                self._add_lesson(teach, class_id, subject_id, teacher_id, slot)

            model.Add(sum(teach_vars) == periods * assign)  # (2)

        if self.assumptions is None:
            model.AddExactlyOne(assign_vars)  # (1)
        else:
            self._require(model.Add(sum(assign_vars) == 1), ("demand", pair))

    # ---- cụm tiết liền nhau ----

    def _add_lesson_blocks(self, pair, rule):
        """Chọn vị trí và giáo viên cho từng cụm.

        place[g, k, s] = 1 nếu giáo viên g dạy một cụm dài s bắt đầu ở khung k.
          - Với mỗi độ dài s: Σ place[·, ·, s] = số cụm dài s.
          - "different_sessions"/"different_days": mỗi buổi/ngày có tối đa một cụm.
          - Các cụm đã nhóm dùng chung giáo viên, mỗi nhóm dùng một người khác nhau.
          - Hai cụm không được nằm sát nhau (nếu không chúng thành một cụm dài hơn).
        """
        class_id, subject_id = pair
        model = self.model
        group_of = {index: group for group, indices in enumerate(rule.groups) for index in indices}
        required_counts = Counter((size, group_of.get(index)) for index, size in enumerate(rule.sizes))
        placements_by_kind = defaultdict(list)
        placements_by_group = defaultdict(list)   # buổi hoặc ngày -> các biến place
        starts_at = defaultdict(list)              # khung -> các cụm bắt đầu ở khung đó
        covers_slot = defaultdict(list)            # khung -> các cụm phủ khung đó
        teachers = self.data.teachers_of_subject[subject_id]
        blocked = self.data.blocked_slots_of_class[class_id]

        chosen_teacher = {
            (group, teacher_id): model.NewBoolVar(f"block_teacher_{class_id}_{subject_id}_{group}_{teacher_id}")
            for group in range(len(rule.groups)) for teacher_id in teachers
        }
        for group in range(len(rule.groups)):
            model.AddAtMostOne(chosen_teacher[group, teacher_id] for teacher_id in teachers)
        if len(rule.groups) > 1:
            for teacher_id in teachers:
                model.AddAtMostOne(chosen_teacher[group, teacher_id] for group in range(len(rule.groups)))

        for teacher_id in teachers:
            available = {slot["id"] for slot in self.data.free_slots_of_teacher[teacher_id]} - blocked
            for session in self.sessions:
                session_key = _session_key(session[0])
                time_group = session_key[0] if rule.distribution == "different_days" else session_key
                for size, teacher_group in required_counts:
                    for window in _consecutive_windows(session, size, available):
                        if not all(self._permits_lesson(class_id, subject_id, teacher_id, s["id"]) for s in window):
                            continue
                        first = window[0]
                        placed = model.NewBoolVar(f"block_{class_id}_{subject_id}_{teacher_id}_{first['id']}_{size}_{teacher_group}")
                        placements_by_kind[size, teacher_group].append(placed)
                        placements_by_group[time_group].append(placed)
                        self.periods_of_teacher[teacher_id].append(size * placed)
                        if teacher_group is not None:
                            model.AddImplication(placed, chosen_teacher[teacher_group, teacher_id])
                        starts_at[first["id"]].append(placed)
                        for slot in window:
                            covers_slot[slot["id"]].append(placed)
                            self._add_lesson(placed, class_id, subject_id, teacher_id, slot)

        for kind, count in required_counts.items():
            self._require(model.Add(sum(placements_by_kind[kind]) == count), ("demand", pair))
        if rule.distribution != "same_session":
            for placements in placements_by_group.values():
                model.AddAtMostOne(placements)

        # Một cụm phủ khung trước và một cụm bắt đầu ở khung ngay sau thì hai cụm chạm nhau.
        for session in self.sessions:
            for previous, current in zip(session, session[1:]):
                if current["period"] == previous["period"] + 1:
                    model.AddAtMostOne(covers_slot[previous["id"]] + starts_at[current["id"]])

    # ---- ô ghim, (3), (4) ----

    def _add_pins(self):
        for key in self.fixed_lessons:
            self._require(self.model.Add(sum(self.pin_matches[key]) == 1), ("pin", key))

    def _add_no_double_booking(self):
        for same_class_slot in self.lessons_of_class_slot.values():
            self.model.AddAtMostOne(same_class_slot)  # (3)
        for same_teacher_slot in self.lessons_of_teacher_slot.values():
            self.model.AddAtMostOne(same_teacher_slot)  # (4)

    # ---- (5) và giới hạn số tiết ----

    def _add_weekly_limits(self):
        min_week, max_week = self.limits.min_week, self.limits.max_week
        for teacher_id in self.data.all_teachers:
            periods = sum(self.periods_of_teacher[teacher_id])
            if min_week > 0:
                self._require(self.model.Add(periods >= min_week), ("weekly_min", teacher_id))  # (5)
            if max_week is not None and max_week < len(self.data.slots):
                self._require(self.model.Add(periods <= max_week), ("weekly_max", teacher_id))

    def _add_daily_limits(self):
        """Mỗi ngày giáo viên nghỉ hẳn, hoặc dạy trong khoảng [min_day, max_day] tiết."""
        minimum, maximum = self.limits.min_day, self.limits.max_day
        day_of_slot = {slot["id"]: _day_key(slot) for slot in self.data.slots}
        day_names = {_day_key(slot): slot["weekday"] for slot in self.data.slots}
        daily_lessons = defaultdict(list)   # (giáo viên, ngày) -> các biến teach
        teachable_slots = Counter()         # (giáo viên, ngày) -> số khung có thể dạy
        for (teacher_id, slot_id), lessons in self.lessons_of_teacher_slot.items():
            key = (teacher_id, day_of_slot[slot_id])
            daily_lessons[key].extend(lessons)
            teachable_slots[key] += 1

        for key, lessons in daily_lessons.items():
            teacher_id, day = key
            available = teachable_slots[key]
            upper = available if maximum is None else min(available, maximum)
            load = sum(lessons)
            group = ("daily", teacher_id, day_names[day])
            if upper < minimum or upper == 0:
                self._require(self.model.Add(load == 0), group)
            elif minimum > 1:
                allowed = cp_model.Domain.FromIntervals([[0, 0], [minimum, upper]])
                self._require(self.model.AddLinearExpressionInDomain(load, allowed), group)
            elif upper < available:
                self._require(self.model.Add(load <= upper), group)

    # ---- (6) và hàm mục tiêu ----

    def add_teacher_gaps(self):
        """Thêm biến gap và ràng buộc (6)."""
        model = self.model
        gap_vars = {}
        for teacher_id in sorted(self.data.free_slots_of_teacher):
            free_ids = {slot["id"] for slot in self.data.free_slots_of_teacher[teacher_id]}

            for session in self.sessions:
                # busy[i] = Σ teach của giáo viên ở khung thứ i trong buổi (0 nếu không thể dạy ở đó)
                teach_lists = [self.lessons_of_teacher_slot.get((teacher_id, slot["id"]), [])
                               for slot in session]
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
                    gap_vars[teacher_id, slot["id"]] = gap

        return gap_vars

    def add_subject_balance(self):
        """Đo độ lệch so với chia đều tiết giữa các môn có thể phân công cho từng giáo viên."""
        by_teacher = defaultdict(lambda: defaultdict(list))
        for lesson in self.lessons:
            by_teacher[lesson.teacher_id][lesson.subject_id].append(lesson.var)
        deviations = []
        upper_bound = 0
        for teacher_id, subjects in by_teacher.items():
            count = len(subjects)
            if count < 2:
                continue
            total = sum(var for variables in subjects.values() for var in variables)
            limit = (count - 1) * len(self.data.free_slots_of_teacher[teacher_id])
            for subject_id, variables in subjects.items():
                deviation = self.model.NewIntVar(0, limit, f"balance_{teacher_id}_{subject_id}")
                self.model.AddAbsEquality(deviation, count * sum(variables) - total)
                deviations.append(deviation)
                upper_bound += limit
        return sum(deviations), upper_bound


def _find_conflict(data, limits, block_rules, fixed_lessons, time_limit, lesson_options=()):
    """Tìm một nhóm yêu cầu đủ gây vô nghiệm với giờ rảnh và chuyên môn hiện tại."""
    deadline = monotonic() + min(5.0, time_limit)
    assumptions = {}
    model, _ = _ModelBuilder(data, limits, block_rules, fixed_lessons, assumptions, lesson_options).build()
    remaining = deadline - monotonic()
    if remaining <= 0:
        return []
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_workers = 1
    if solver.Solve(model) != cp_model.INFEASIBLE:
        return []

    core = set(solver.SufficientAssumptionsForInfeasibility())
    return [group for group, literal in assumptions.items() if literal.Index() in core]


# ---------------------------------------------------------------------------
# Bước 3: đọc kết quả
# ---------------------------------------------------------------------------

def _read_schedule(solver, lessons, names):
    chosen = [lesson for lesson in lessons if solver.Value(lesson.var)]
    chosen.sort(key=lambda lesson: (slot_sort_key(lesson.slot), lesson.class_id))
    return [
        {
            "class": names.class_(lesson.class_id),
            "subject": names.subject(lesson.subject_id),
            "teacher": names.teacher(lesson.teacher_id),
            "weekday": lesson.slot["weekday"],
            "session": lesson.slot["session"],
            "period": lesson.slot["period"],
            "class_id": lesson.class_id,
            "teacher_id": lesson.teacher_id,
            "slot_id": lesson.slot["id"],
        }
        for lesson in chosen
    ]


def _find_teacher_gaps(schedule, data):
    """Các khung là tiết trống của từng giáo viên trong lịch đã xếp, theo định nghĩa ở đầu file."""
    taught_periods = defaultdict(set)  # (giáo viên, (thứ, buổi)) -> các số tiết có dạy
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


def _count_teacher_loads(schedule, data, names, gaps):
    """Số tiết và số tiết trống của từng giáo viên. Giáo viên không được giao lớp nào vẫn hiện với 0 tiết."""
    loads = Counter(row["teacher_id"] for row in schedule)
    subjects = defaultdict(Counter)
    for row in schedule:
        subjects[row["teacher_id"]][row["subject"]] += 1
    return [
        {"teacher_id": teacher_id, "teacher": names.teacher(teacher_id),
         "periods": loads[teacher_id], "gaps": len(gaps[teacher_id]),
         "subject_periods": dict(subjects[teacher_id])}
        for teacher_id in data.all_teachers
    ]


def _improve_schedule(builder, solver, gaps, gap_count, deadline, workers, balance_subjects):
    """Tối ưu từ lịch hợp lệ đã tìm được, trong phần thời gian còn lại."""
    model = builder.model
    original_variables = len(model.Proto().variables)
    gap_vars = builder.add_teacher_gaps()
    known_gaps = {(teacher_id, slot["id"]) for teacher_id, slots in gaps.items() for slot in slots}
    gap_values = {var.Index(): int(key in known_gaps) for key, var in gap_vars.items()}
    for index in range(original_variables):
        var = model.GetBoolVarFromProtoIndex(index)
        model.AddHint(var, solver.Value(var))
    for var in gap_vars.values():
        model.AddHint(var, gap_values[var.Index()])
    gap_total = sum(gap_vars.values())
    model.Add(gap_total <= gap_count)
    balance, balance_bound = builder.add_subject_balance() if balance_subjects else (0, 0)
    # Một tiết trống có trọng số lớn hơn toàn bộ mức phạt cân bằng có thể có.
    gap_weight = balance_bound + 1
    model.Minimize(gap_weight * gap_total + balance)

    remaining = deadline - monotonic()
    if remaining <= 0:
        return None, 0, False
    optimizer = cp_model.CpSolver()
    optimizer.parameters.max_time_in_seconds = remaining
    optimizer.parameters.num_workers = int(workers)
    status = optimizer.Solve(model)
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None, 0, False
    bound = max(0, ceil((optimizer.BestObjectiveBound() - balance_bound) / gap_weight - 1e-6))
    return optimizer, bound, status == cp_model.OPTIMAL or not balance_bound


# ---------------------------------------------------------------------------
# Hàm chính
# ---------------------------------------------------------------------------

def check_fixed_lessons(**inputs):
    """Chỉ kiểm tra có lịch thỏa các ô ghim hay không (không tối ưu, giới hạn thời gian ngắn)."""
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
    block_rules=None,  # {(class_id, subject_id): (sizes, distribution, same_teacher)}
    min_daily_periods=0,
    max_daily_periods=None,
    fixed_lessons=None,  # {(class_id, slot_id): (subject_id | None, teacher_id | None)}
    lesson_options=(),
    check_only=False,  # True: chỉ kiểm tra có lời giải, không tối ưu và không trả lịch
    objective_mode=1,  # 0: tìm lịch hợp lệ, 1: giảm tiết trống, 2: thêm cân bằng môn
):
    deadline = monotonic() + time_limit
    block_rules = {pair: BlockRule(*rule) for pair, rule in (block_rules or {}).items()}
    fixed_lessons = fixed_lessons or {}
    demands = {key: periods for key, periods in demands.items() if periods > 0}
    data = _prepare_data(demands, qualified, slots, busy, class_busy, teacher_names)
    names = Names(teacher_names, class_names, subject_names)
    limits = Limits(min_periods, max_periods, min_daily_periods, max_daily_periods)

    failure = (diagnostics.check_pins(data, fixed_lessons, names, block_rules)
               or diagnostics.check_input(data, block_rules, limits, names))
    if failure:
        return failure

    builder = _ModelBuilder(data, limits, block_rules, fixed_lessons, lesson_options=lesson_options)
    model, lessons = builder.build()
    remaining = deadline - monotonic()
    if remaining <= 0:
        return diagnostics.timeout_result(time_limit)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_workers = int(workers)
    status = solver.Solve(model)

    if status == cp_model.INFEASIBLE:
        remaining = deadline - monotonic()
        diagnostic_limit = min(0.5, remaining) if check_only else remaining
        conflict = (_find_conflict(data, limits, block_rules, fixed_lessons, diagnostic_limit, lesson_options)
                    if diagnostic_limit > 0 else [])
        return diagnostics.infeasible_result(conflict, data, block_rules, limits, names, fixed_lessons)
    if status == cp_model.MODEL_INVALID:
        return diagnostics.model_error()
    if status == cp_model.UNKNOWN:
        return diagnostics.timeout_result(time_limit)
    if check_only:
        return {"status": "feasible", "diagnostics": []}

    schedule = _read_schedule(solver, lessons, names)
    gaps = _find_teacher_gaps(schedule, data)
    gap_count = sum(map(len, gaps.values()))
    lower_bound = 0
    balance_proven = objective_mode != 2
    if objective_mode and (gap_count or objective_mode == 2) and monotonic() < deadline:
        optimizer, lower_bound, balance_proven = _improve_schedule(
            builder, solver, gaps, gap_count, deadline, workers, objective_mode == 2
        )
        if optimizer is not None:
            schedule = _read_schedule(optimizer, lessons, names)
            gaps = _find_teacher_gaps(schedule, data)
            gap_count = sum(map(len, gaps.values()))
    teacher_loads = _count_teacher_loads(schedule, data, names, gaps)
    gap_proven = gap_count == lower_bound
    optimal = bool(objective_mode and gap_proven and balance_proven)
    message, warnings = diagnostics.describe_schedule(
        len(schedule), teacher_loads, gaps, lower_bound if objective_mode and not gap_proven else None
    )
    if not objective_mode:
        message += " Lịch đáp ứng các ràng buộc bắt buộc."
    elif not optimal:
        message += " Đây là lịch tốt nhất bộ giải tìm được trong thời gian đã cấp."
    if objective_mode == 2 and gap_proven:
        message += (" Đã tối ưu cân bằng chuyên môn ở mức tiết trống này." if balance_proven
                    else " Chưa chứng minh được mức cân bằng chuyên môn tốt nhất.")
    return {
        "status": "optimal" if optimal else "feasible",
        "objective_mode": objective_mode,
        "message": message,
        "schedule": schedule,
        "teacher_loads": teacher_loads,
        "problems": [],
        "warnings": warnings,
    }
