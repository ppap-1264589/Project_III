"""Bộ giải CP-SAT: xếp thời khóa biểu cho MỘT TUẦN MẪU.

File này không đọc database nên có thể gọi và kiểm thử độc lập.
Việc đọc dữ liệu từ SQLite nằm ở `routes/timetable.py`.

Mô hình hóa bài toán
====================

1. Tập ký hiệu & miền hợp lệ
----------------------------
  c: lớp          m: môn          g: giáo viên          k: khung giờ loại "Tiết học"
  demand[c, m]:   số tiết/tuần lớp c phải học môn m (`NhuCau`, chỉ xét > 0)
  G(c, m):        tập giáo viên g dạy được môn m (`GV_Mon`) VÀ được phụ trách lớp c
                  (`GV_Mon.lop_ids`; rỗng nghĩa là phụ trách mọi lớp)
  K(c, m, g):     tập khung giờ k mà đồng thời:
                    - giáo viên g rảnh (`GV_Ban`),
                    - lớp c không bận (`Lop_Ban`),
                    - môn m được tổ chức (`Mon_Ban`).

  Nhờ chỉ sinh biến trên đúng miền G(c, m) và K(c, m, g), các ràng buộc về chuyên môn,
  lớp phụ trách và 3 bảng giờ bận được thỏa mãn ngay từ cấu trúc biến.

2. Biến quyết định (đều là 0/1)
-------------------------------
  (a) Cặp (c, m) KHÔNG chia cụm tiết liền nhau:
        assign[c, m, g]   = 1 nếu giao giáo viên g dạy môn m cho lớp c
        teach[c, m, g, k] = 1 nếu lớp c học môn m với g ở khung k  (k ∈ K(c, m, g))

  (b) Cặp (c, m) CÓ chia cụm (`LessonBlockRule`: độ dài cụm, phân bổ buổi/ngày, nhóm GV):
        block[c, m, g, k, s, r] = 1 nếu g dạy cụm dài s thuộc nhóm r bắt đầu tại k
                                    (mọi khung trong cửa sổ dài s đều liên tiếp và ∈ K(c, m, g))
        block_teacher[c, m, r, g] = 1 nếu giáo viên g phụ trách nhóm cụm r.

  Đặt `taught(g, k)` = tổng các biến `teach` và `block` mà g dạy ở khung k,
      `load(g)`      = tổng số tiết trong tuần được giao cho g.

3. Ràng buộc cứng (Tight Formulation)
-------------------------------------
  (1) Đủ tiết & phân công đúng cho từng cặp (c, m):
        - Không chia cụm: Σ_g assign[c, m, g] = 1,
                          Σ_k teach[c, m, g, k] = demand[c, m] · assign[c, m, g],
                          và teach[c, m, g, k] ≤ assign[c, m, g] (khi demand > 1).
        - Có chia cụm:    mỗi nhóm cụm r chọn đúng 1 GV: Σ_g block_teacher[c, m, r, g] = 1;
                          các nhóm r khác nhau dùng GV khác nhau;
                          liên kết chặt theo từng GV:
                            Σ_{k} block[c, m, g, k, s, r] = count(s, r) · block_teacher[c, m, r, g]
                          và bất đẳng thức phân rã theo ngày/buổi (hoặc khung giờ):
                            Σ_{cụm trong bucket} block ≤ block_teacher[c, m, r, g] (khi nhóm có > 1 cụm);
                          `different_days` / `different_sessions`: tối đa 1 cụm mỗi ngày / buổi;
                          `same_session`: hai cụm cùng (c, m) không được nằm chạm sát nhau.
  (2) Không trùng giờ lớp:       với mọi (c, k), tổng số tiết lớp c học ở k ≤ 1.
  (3) Không trùng giờ giáo viên: định nghĩa biến chỉ thị bận busy[g, k] ∈ {0, 1} bằng
                                 AddExactlyOne(các tiết của g ở k, ¬busy[g, k]).
  (4) Định mức tuần của giáo viên: min_week ≤ load(g) ≤ max_week, với load(g) gom gọn
                                   theo assign và block_teacher thay vì từng khung giờ.
  (5) Định mức ngày của giáo viên: daily_load(g, d) = Σ_{k ∈ ngày d} busy[g, k] (chỉ ~7 biến).
                                   Với min_day > 1, dùng biến chỉ thị ngày dạy work_day[g, d]:
                                     min_day · work_day ≤ daily_load ≤ upper · work_day
                                     và busy[g, k] ≤ work_day (siết chặt nới lỏng LP).

4. Hàm mục tiêu & chiến lược giải 2 pha
---------------------------------------
  - Pha 1 (tìm nghiệm hợp lệ): giải mô hình chỉ gồm các ràng buộc (1)–(5).
    Nếu `objective_mode == 0`, dừng và trả ngay nghiệm hợp lệ đầu tiên.
  - Pha 2 (khi `objective_mode == 1`): dùng nghiệm Pha 1 làm gợi ý (warm-start) và tối ưu
    giảm tổng số tiết trống của giáo viên bằng mô hình luồng khoảng (Span/Interval Flow):
      Trong mỗi buổi có thể xảy ra tiết trống, đặt start[i], end[i], in_span[i] ∈ {0, 1}:
        start[0] = in_span[0] = busy[0],   end[L-1] = in_span[L-1] = busy[L-1],
        in_span[i] = in_span[i-1] + start[i] − end[i-1]   (bảo toàn luồng O(L)),
        start[i] ≤ busy[i],  end[i] ≤ busy[i],  busy[i] ≤ in_span[i],
        Σ start[i] ≤ 1,  Σ end[i] ≤ 1.
      Tiết trống tại vị trí rảnh i là (in_span[i] − busy[i]), Minimize Σ (in_span[i] − busy[i]).
    Nếu Pha 2 hết thời gian trước khi chứng minh tối ưu, vẫn trả về lịch tốt nhất đã tìm được.

5. Chế độ chẩn đoán khi vô nghiệm
---------------------------------
  Dựng lại mô hình với literal giả định (`assumption`) cho từng nhóm yêu cầu (từng cặp lớp–môn,
  giới hạn tuần/ngày của từng giáo viên) để CP-SAT khoanh vùng tập yêu cầu xung đột.
"""
import logging
import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import ceil
from time import monotonic

from ortools.sat.python import cp_model

from . import timetable_diagnostics as diagnostics
from .helpers import fold, natural_sort_key, slot_sort_key, weekday_index
from .timetable_diagnostics import BlockRule, Limits, Names


# ---------------------------------------------------------------------------
# Cấu trúc dữ liệu trung gian
# ---------------------------------------------------------------------------

@dataclass
class PreparedData:
    """Dữ liệu đầu vào đã chuẩn hóa để tra cứu nhanh khi dựng mô hình và chẩn đoán."""
    demands: dict                   # {(class_id, subject_id): số tiết/tuần}, chỉ giữ > 0
    slots: list                     # [{"id", "weekday", "session", "period"}]
    subject_teachers: dict          # {subject_id: [teacher_id, ...]}
    pair_teachers: dict             # {(class_id, subject_id): [teacher_id, ...]}
    teacher_free_slots: dict        # {teacher_id: [slot, ...]}, khung giáo viên không bận
    class_blocked_slots: dict       # {class_id: {slot_id, ...}}, khung lớp không học được
    subject_blocked_slots: dict     # {subject_id: {slot_id, ...}}, khung môn không tổ chức được
    all_teachers: list              # mọi giáo viên, kể cả người chưa khai báo môn

    def eligible_teachers(self, class_id: str, subject_id: str) -> list[str]:
        """Các giáo viên vừa dạy được `subject_id` vừa được phép phụ trách `class_id`."""
        return self.pair_teachers.get((class_id, subject_id), [])

    def pair_blocked_slots(self, class_id: str, subject_id: str) -> set[str]:
        """Các khung giờ bị chặn bởi giờ bận của lớp HOẶC giờ cấm của môn."""
        return self.class_blocked_slots.get(class_id, set()) | self.subject_blocked_slots.get(subject_id, set())

    def common_free_slots(self, class_id: str, subject_id: str, teacher_id: str) -> list[dict]:
        """Các khung giờ mà giáo viên, lớp và môn đều mở cùng lúc."""
        blocked = self.pair_blocked_slots(class_id, subject_id)
        return [slot for slot in self.teacher_free_slots.get(teacher_id, ()) if slot["id"] not in blocked]


@dataclass
class Lesson:
    """Một biến 0/1 biểu diễn "lớp c học môn m với giáo viên g ở khung k" để đọc lời giải.

    Với cặp lớp–môn chia cụm, các khung trong cùng một cụm dùng chung một biến `var`.
    """
    var: cp_model.IntVar
    class_id: str
    subject_id: str
    teacher_id: str
    slot: dict


def _slot_coord(owner_id: str, slot: dict) -> tuple:
    """Tọa độ (đối tượng, thứ, buổi, tiết) dùng chung cho GV_Ban, Lop_Ban, Mon_Ban."""
    return (owner_id, slot["weekday"], slot["session"], slot["period"])


# ---------------------------------------------------------------------------
# Bước 1: chuẩn bị miền hợp lệ
# ---------------------------------------------------------------------------

def _prepare_data(
    demands,
    teacher_subjects,
    slots,
    teacher_busy,
    class_busy,
    teacher_names,
    teacher_subject_classes=None,
    subject_busy=(),
) -> PreparedData:
    subject_teachers = defaultdict(list)
    for teacher_id, subject_id in sorted(teacher_subjects):
        subject_teachers[subject_id].append(teacher_id)

    allowed_classes = {
        key: set(classes)
        for key, classes in (teacher_subject_classes or {}).items()
        if classes
    }
    pair_teachers = {
        (class_id, subject_id): [
            teacher_id
            for teacher_id in subject_teachers[subject_id]
            if (teacher_id, subject_id) not in allowed_classes
            or class_id in allowed_classes[teacher_id, subject_id]
        ]
        for class_id, subject_id in demands
    }

    teacher_busy_set = set(teacher_busy)
    qualified_teachers = {teacher_id for teacher_id, _ in teacher_subjects}
    teacher_free_slots = {
        teacher_id: [slot for slot in slots if _slot_coord(teacher_id, slot) not in teacher_busy_set]
        for teacher_id in qualified_teachers
    }

    class_busy_set = set(class_busy)
    class_blocked_slots = {
        class_id: {slot["id"] for slot in slots if _slot_coord(class_id, slot) in class_busy_set}
        for class_id in {class_id for class_id, _ in demands}
    }

    subject_busy_set = set(subject_busy)
    subject_blocked_slots = {
        subject_id: {slot["id"] for slot in slots if _slot_coord(subject_id, slot) in subject_busy_set}
        for subject_id in {subject_id for _, subject_id in demands}
    }

    return PreparedData(
        demands=demands,
        slots=slots,
        subject_teachers=subject_teachers,
        pair_teachers=pair_teachers,
        teacher_free_slots=teacher_free_slots,
        class_blocked_slots=class_blocked_slots,
        subject_blocked_slots=subject_blocked_slots,
        all_teachers=sorted(teacher_names.keys() | qualified_teachers, key=natural_sort_key),
    )


# ---------------------------------------------------------------------------
# Tiện ích về khung giờ
# ---------------------------------------------------------------------------

def _session_key(slot: dict) -> tuple:
    """Khóa (thứ, buổi) không phụ thuộc cách viết: 'Thứ Hai' và 'Thứ 2' là cùng một ngày."""
    day = weekday_index(slot["weekday"])
    return (fold(slot["weekday"]) if day is None else day, fold(slot["session"]))


def _day_key(slot: dict):
    return _session_key(slot)[0]


def _slots_by_session(slots: list[dict]) -> list[list[dict]]:
    """Nhóm khung giờ theo (thứ, buổi), mỗi nhóm sắp tăng dần theo số tiết."""
    groups = defaultdict(list)
    for slot in slots:
        groups[_session_key(slot)].append(slot)
    return [sorted(group, key=lambda slot: slot["period"]) for group in groups.values()]


def _consecutive_windows(session: list[dict], size: int, available_ids: set[str]):
    """Sinh mọi cửa sổ gồm `size` tiết liên tiếp (số tiết kề nhau) đều thuộc `available_ids`."""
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

    `assumptions`: None khi giải bình thường. Khi chẩn đoán, truyền vào dict rỗng để gắn
    mỗi nhóm yêu cầu với một literal giả định: {nhóm: literal}.
    """

    def __init__(self, data: PreparedData, limits: Limits, block_rules: dict, assumptions=None):
        self.model = cp_model.CpModel()
        self.data = data
        self.limits = limits
        self.block_rules = block_rules
        self.assumptions = assumptions
        self.sessions = _slots_by_session(data.slots)

        self.lessons: list[Lesson] = []
        self.class_slot_vars = defaultdict(list)    # (class_id, slot_id)   -> các biến dạy
        self.teacher_slot_vars = defaultdict(list)  # (teacher_id, slot_id) -> các biến dạy
        self.teacher_busy_vars = {}                 # (teacher_id, slot_id) -> biến 0/1 bận của GV
        self.teacher_period_terms = defaultdict(list)  # teacher_id -> các hạng tử tổng tiết tuần

    def build(self):
        for (class_id, subject_id), periods in sorted(self.data.demands.items()):
            rule = self.block_rules.get((class_id, subject_id))
            if rule is not None:
                self._add_lesson_blocks(class_id, subject_id, rule)
            else:
                self._add_single_lessons(class_id, subject_id, periods)

        self._add_no_double_booking()
        self._add_weekly_limits()
        if self.limits.min_day > 1 or self.limits.max_day is not None:
            self._add_daily_limits()
        return self.model, self.lessons

    # ---- tiện ích dựng biến & giả định ----

    def _require(self, constraint, group):
        """Ở chế độ chẩn đoán, chỉ kích hoạt `constraint` khi giả định của `group` đúng."""
        if self.assumptions is None:
            return
        if group not in self.assumptions:
            literal = self.model.NewBoolVar(f"require_{len(self.assumptions)}")
            self.model.AddAssumption(literal)
            self.assumptions[group] = literal
        constraint.OnlyEnforceIf(self.assumptions[group])

    def _register_lesson(self, var, class_id: str, subject_id: str, teacher_id: str, slot: dict):
        """Ghi nhận biến `var` biểu diễn lớp `class_id` học `subject_id` với `teacher_id` ở `slot`."""
        self.lessons.append(Lesson(var, class_id, subject_id, teacher_id, slot))
        self.class_slot_vars[class_id, slot["id"]].append(var)
        self.teacher_slot_vars[teacher_id, slot["id"]].append(var)

    # ---- (1a) cặp lớp–môn không chia cụm ----

    def _add_single_lessons(self, class_id: str, subject_id: str, periods: int):
        model = self.model
        assign_vars = []

        for teacher_id in self.data.eligible_teachers(class_id, subject_id):
            free_slots = self.data.common_free_slots(class_id, subject_id, teacher_id)
            if len(free_slots) < periods:
                continue
            assign = model.NewBoolVar(f"assign_{class_id}_{subject_id}_{teacher_id}")
            assign_vars.append(assign)
            self.teacher_period_terms[teacher_id].append(periods * assign)

            teach_vars = []
            for slot in free_slots:
                teach = model.NewBoolVar(f"teach_{class_id}_{subject_id}_{teacher_id}_{slot['id']}")
                teach_vars.append(teach)
                self._register_lesson(teach, class_id, subject_id, teacher_id, slot)
                if periods > 1:
                    model.AddImplication(teach, assign)

            model.Add(sum(teach_vars) == periods * assign)

        if self.assumptions is None:
            model.AddExactlyOne(assign_vars)
        else:
            self._require(model.Add(sum(assign_vars) == 1), ("demand", (class_id, subject_id)))

    # ---- (1b) cặp lớp–môn có chia cụm tiết liền nhau ----

    def _add_teacher_group_vars(self, class_id: str, subject_id: str, group_count: int, teachers: list[str]) -> dict:
        """Biến chọn giáo viên cho từng nhóm cụm: mỗi nhóm 1 người, các nhóm khác nhau dùng người khác nhau."""
        model = self.model
        chosen_teacher = {
            (group, teacher_id): model.NewBoolVar(f"block_teacher_{class_id}_{subject_id}_{group}_{teacher_id}")
            for group in range(group_count) for teacher_id in teachers
        }
        for group in range(group_count):
            group_vars = [chosen_teacher[group, teacher_id] for teacher_id in teachers]
            if self.assumptions is None:
                model.AddExactlyOne(group_vars)
            else:
                model.AddAtMostOne(group_vars)
                self._require(model.Add(sum(group_vars) == 1), ("demand", (class_id, subject_id)))
        if group_count > 1:
            for teacher_id in teachers:
                model.AddAtMostOne(chosen_teacher[group, teacher_id] for group in range(group_count))
        return chosen_teacher

    def _add_lesson_blocks(self, class_id: str, subject_id: str, rule: BlockRule):
        model = self.model
        teachers = self.data.eligible_teachers(class_id, subject_id)
        groups = [indices for indices in rule.groups if indices]
        group_of = {index: group for group, indices in enumerate(groups) for index in indices}
        group_block_counts = [len(indices) for indices in groups]
        group_periods = [sum(rule.sizes[index] for index in indices) for indices in groups]
        required_counts = Counter((size, group_of.get(index)) for index, size in enumerate(rule.sizes))
        chosen_teacher = self._add_teacher_group_vars(class_id, subject_id, len(groups), teachers)

        for group, periods in enumerate(group_periods):
            for teacher_id in teachers:
                self.teacher_period_terms[teacher_id].append(periods * chosen_teacher[group, teacher_id])

        ungrouped_placements = defaultdict(list)       # size -> các biến đặt cụm không gắn nhóm
        grouped_placements = defaultdict(list)         # (size, group, teacher_id) -> các biến đặt cụm
        group_teacher_bucket = defaultdict(list)       # (group, teacher_id, bucket) -> các biến đặt cụm
        group_teacher_slot = defaultdict(list)         # (group, teacher_id, slot_id) -> các biến đặt cụm
        placements_by_time = defaultdict(list)         # buổi hoặc ngày -> các biến đặt cụm
        starts_at = defaultdict(list)                  # slot_id -> các cụm bắt đầu ở khung này
        covers_slot = defaultdict(list)                # slot_id -> các cụm phủ qua khung này

        for teacher_id in teachers:
            available_ids = {slot["id"] for slot in self.data.common_free_slots(class_id, subject_id, teacher_id)}
            for session in self.sessions:
                session_key = _session_key(session[0])
                time_bucket = session_key[0] if rule.distribution == "different_days" else session_key
                for size, teacher_group in required_counts:
                    for window in _consecutive_windows(session, size, available_ids):
                        first_id = window[0]["id"]
                        placed = model.NewBoolVar(f"block_{class_id}_{subject_id}_{teacher_id}_{first_id}_{size}_{teacher_group}")
                        placements_by_time[time_bucket].append(placed)
                        if teacher_group is None:
                            ungrouped_placements[size].append(placed)
                            self.teacher_period_terms[teacher_id].append(size * placed)
                        else:
                            grouped_placements[size, teacher_group, teacher_id].append(placed)
                            if group_block_counts[teacher_group] > 1:
                                if rule.distribution != "same_session":
                                    group_teacher_bucket[teacher_group, teacher_id, time_bucket].append(placed)
                                else:
                                    for slot in window:
                                        group_teacher_slot[teacher_group, teacher_id, slot["id"]].append(placed)
                        starts_at[first_id].append(placed)
                        for slot in window:
                            covers_slot[slot["id"]].append(placed)
                            self._register_lesson(placed, class_id, subject_id, teacher_id, slot)

        # Liên kết chặt theo từng (cỡ cụm, nhóm GV, giáo viên) thay vì AddImplication rời rạc.
        for (size, teacher_group), count in required_counts.items():
            if teacher_group is None:
                self._require(
                    model.Add(sum(ungrouped_placements[size]) == count),
                    ("demand", (class_id, subject_id)),
                )
            else:
                for teacher_id in teachers:
                    model.Add(
                        sum(grouped_placements[size, teacher_group, teacher_id])
                        == count * chosen_teacher[teacher_group, teacher_id]
                    )

        # Cắt phân rã theo ngày/buổi (hoặc khung giờ) để siết nới lỏng LP khi nhóm có >= 2 cụm.
        for (teacher_group, teacher_id, _), bucket_vars in group_teacher_bucket.items():
            model.Add(sum(bucket_vars) <= chosen_teacher[teacher_group, teacher_id])
        for (teacher_group, teacher_id, _), slot_vars in group_teacher_slot.items():
            model.Add(sum(slot_vars) <= chosen_teacher[teacher_group, teacher_id])

        if rule.distribution != "same_session":
            for placements in placements_by_time.values():
                model.AddAtMostOne(placements)
        else:
            # Cùng buổi nhưng không được nằm sát nhau (tránh 2 cụm nối thành 1 cụm dài hơn).
            for session in self.sessions:
                for previous, current in zip(session, session[1:]):
                    if current["period"] == previous["period"] + 1:
                        model.AddAtMostOne(covers_slot[previous["id"]] + starts_at[current["id"]])

    # ---- (2), (3) không trùng giờ lớp & giáo viên ----

    def _add_no_double_booking(self):
        for class_vars in self.class_slot_vars.values():
            self.model.AddAtMostOne(class_vars)
        for (teacher_id, slot_id), teacher_vars in self.teacher_slot_vars.items():
            if len(teacher_vars) == 1:
                self.teacher_busy_vars[teacher_id, slot_id] = teacher_vars[0]
            else:
                busy = self.model.NewBoolVar(f"busy_{teacher_id}_{slot_id}")
                self.model.AddExactlyOne([*teacher_vars, busy.Not()])
                self.teacher_busy_vars[teacher_id, slot_id] = busy

    # ---- (4), (5) định mức tuần & định mức ngày ----

    def _add_weekly_limits(self):
        min_week, max_week = self.limits.min_week, self.limits.max_week
        for teacher_id in self.data.all_teachers:
            weekly_load = sum(self.teacher_period_terms[teacher_id])
            if min_week > 0:
                self._require(self.model.Add(weekly_load >= min_week), ("weekly_min", teacher_id))
            if max_week is not None and max_week < len(self.data.slots):
                self._require(self.model.Add(weekly_load <= max_week), ("weekly_max", teacher_id))

    def _add_daily_limits(self):
        """Mỗi ngày giáo viên nghỉ hẳn (0 tiết), hoặc dạy trong khoảng [min_day, max_day] tiết."""
        min_day, max_day = self.limits.min_day, self.limits.max_day
        day_of_slot = {slot["id"]: _day_key(slot) for slot in self.data.slots}
        day_names = {_day_key(slot): slot["weekday"] for slot in self.data.slots}
        daily_busy = defaultdict(list)       # (teacher_id, day) -> các biến busy[g, k] trong ngày

        for (teacher_id, slot_id), busy_var in self.teacher_busy_vars.items():
            daily_busy[teacher_id, day_of_slot[slot_id]].append(busy_var)

        for (teacher_id, day), busy_in_day in daily_busy.items():
            available = len(busy_in_day)
            upper = available if max_day is None else min(available, max_day)
            daily_load = sum(busy_in_day)
            group = ("daily", teacher_id, day_names[day])
            if upper < min_day or upper == 0:
                self._require(self.model.Add(daily_load == 0), group)
            elif min_day > 1:
                if self.assumptions is None:
                    work_day = self.model.NewBoolVar(f"work_day_{teacher_id}_{day}")
                    self.model.Add(daily_load >= min_day * work_day)
                    self.model.Add(daily_load <= upper * work_day)
                    for busy_var in busy_in_day:
                        self.model.AddImplication(busy_var, work_day)
                else:
                    domain = cp_model.Domain.FromIntervals([[0, 0], [min_day, upper]])
                    self._require(self.model.AddLinearExpressionInDomain(daily_load, domain), group)
            elif upper < available:
                self._require(self.model.Add(daily_load <= upper), group)

    # ---- Pha 2: hàm mục tiêu giảm tiết trống giáo viên (Span/Interval Flow) ----

    def minimize_teacher_gaps(self) -> tuple[list, list]:
        """Thêm mô hình luồng khoảng [first, last] theo buổi và mục tiêu Minimize Σ tiết trống."""
        model = self.model
        gap_exprs = []
        span_hints = []  # [(teacher_id, sub_slots, start_vars, end_vars, in_span_vars)]

        for teacher_id in sorted(self.data.teacher_free_slots):
            free_ids = {slot["id"] for slot in self.data.teacher_free_slots[teacher_id]}

            for session in self.sessions:
                teachable = [i for i, slot in enumerate(session) if (teacher_id, slot["id"]) in self.teacher_busy_vars]
                if len(teachable) < 2:
                    continue
                first_idx, last_idx = teachable[0], teachable[-1]
                if not any(session[i]["id"] in free_ids for i in range(first_idx + 1, last_idx)):
                    continue

                sub = session[first_idx:last_idx + 1]
                length = len(sub)
                busy = [self.teacher_busy_vars.get((teacher_id, slot["id"]), 0) for slot in sub]

                # Vị trí đầu/cuối buổi khả dĩ: start[0] == busy[0], end[L-1] == busy[L-1].
                start = [0] * length
                end = [0] * length
                in_span = [0] * length

                start[0] = in_span[0] = busy[0]
                end[length - 1] = in_span[length - 1] = busy[length - 1]

                end[0] = model.NewBoolVar(f"span_end_{teacher_id}_{sub[0]['id']}")
                model.AddImplication(end[0], busy[0])

                start[length - 1] = model.NewBoolVar(f"span_start_{teacher_id}_{sub[length - 1]['id']}")
                model.AddImplication(start[length - 1], busy[length - 1])

                for i in range(1, length - 1):
                    slot_id = sub[i]["id"]
                    in_span[i] = model.NewBoolVar(f"in_span_{teacher_id}_{slot_id}")
                    if not isinstance(busy[i], int):
                        start[i] = model.NewBoolVar(f"span_start_{teacher_id}_{slot_id}")
                        end[i] = model.NewBoolVar(f"span_end_{teacher_id}_{slot_id}")
                        model.AddImplication(start[i], busy[i])
                        model.AddImplication(end[i], busy[i])
                        model.AddImplication(busy[i], in_span[i])
                    if slot_id in free_ids:
                        gap_exprs.append(in_span[i] - busy[i])

                for i in range(1, length):
                    model.Add(in_span[i] == in_span[i - 1] + start[i] - end[i - 1])

                model.AddAtMostOne([var for var in start if not isinstance(var, int)])
                model.AddAtMostOne([var for var in end if not isinstance(var, int)])
                span_hints.append((teacher_id, sub, start, end, in_span))

        model.Minimize(sum(gap_exprs))
        return gap_exprs, span_hints


def _find_conflict(data: PreparedData, limits: Limits, block_rules: dict, time_limit: float) -> list:
    """Tìm một tập yêu cầu tối thiểu gây vô nghiệm để giải thích cho người dùng."""
    deadline = monotonic() + min(5.0, time_limit)
    assumptions = {}
    model, _ = _ModelBuilder(data, limits, block_rules, assumptions).build()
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
# Bước 3: đọc kết quả & pha tối ưu tiết trống
# ---------------------------------------------------------------------------

def _read_schedule(solver: cp_model.CpSolver, lessons: list[Lesson], names: Names) -> list[dict]:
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


def _find_teacher_gaps(schedule: list[dict], data: PreparedData) -> dict:
    """Các khung là tiết trống của từng giáo viên trong lịch đã xếp."""
    taught_periods = defaultdict(set)  # (teacher_id, (day, session)) -> các số tiết có dạy
    for row in schedule:
        taught_periods[row["teacher_id"], _session_key(row)].add(row["period"])

    free_ids_by_teacher = {
        teacher_id: {slot["id"] for slot in free_slots}
        for teacher_id, free_slots in data.teacher_free_slots.items()
    }
    gaps = defaultdict(list)
    for session in _slots_by_session(data.slots):
        key = _session_key(session[0])
        for teacher_id, free_ids in free_ids_by_teacher.items():
            taught = taught_periods.get((teacher_id, key))
            if not taught:
                continue
            first, last = min(taught), max(taught)
            gaps[teacher_id].extend(
                slot for slot in session
                if first < slot["period"] < last
                and slot["period"] not in taught and slot["id"] in free_ids
            )
    return gaps


def _count_teacher_loads(schedule: list[dict], data: PreparedData, names: Names, gaps: dict) -> list[dict]:
    """Tổng số tiết, số tiết từng môn và số tiết trống của mọi giáo viên."""
    loads = Counter(row["teacher_id"] for row in schedule)
    subjects = defaultdict(Counter)
    for row in schedule:
        subjects[row["teacher_id"]][row["subject"]] += 1
    return [
        {
            "teacher_id": teacher_id,
            "teacher": names.teacher(teacher_id),
            "periods": loads[teacher_id],
            "gaps": len(gaps[teacher_id]),
            "subject_periods": dict(subjects[teacher_id]),
        }
        for teacher_id in data.all_teachers
    ]


def _improve_schedule(builder, solver, schedule, gaps, gap_count, deadline, workers):
    """Pha 2: tối ưu giảm tiết trống từ lịch hợp lệ Pha 1 trong thời gian còn lại."""
    model = builder.model
    original_var_count = len(model.Proto().variables)
    gap_exprs, span_hints = builder.minimize_teacher_gaps()

    known_taught = {(row["teacher_id"], row["slot_id"]) for row in schedule}
    for index in range(original_var_count):
        var = model.GetBoolVarFromProtoIndex(index)
        model.AddHint(var, solver.Value(var))
    for teacher_id, sub, start, end, in_span in span_hints:
        taught_idx = [i for i, slot in enumerate(sub) if (teacher_id, slot["id"]) in known_taught]
        first_i = taught_idx[0] if taught_idx else None
        last_i = taught_idx[-1] if taught_idx else None
        for i in range(len(sub)):
            if i > 0 and not isinstance(start[i], int):
                model.AddHint(start[i], int(first_i == i))
            if i < len(sub) - 1 and not isinstance(end[i], int):
                model.AddHint(end[i], int(last_i == i))
            if 0 < i < len(sub) - 1 and not isinstance(in_span[i], int):
                model.AddHint(in_span[i], int(first_i is not None and first_i <= i <= last_i))
    model.Add(sum(gap_exprs) <= gap_count)

    remaining = deadline - monotonic()
    if remaining <= 0:
        return None, 0
    optimizer = cp_model.CpSolver()
    optimizer.parameters.max_time_in_seconds = remaining
    optimizer.parameters.num_workers = int(workers)
    status = optimizer.Solve(model)
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None, 0
    bound = max(0, ceil(optimizer.BestObjectiveBound() - 1e-6))
    return optimizer, bound


def _resolve_workers(workers: int | None) -> int:
    cpu_count = os.cpu_count()
    resolved = (cpu_count or 1) if workers is None else int(workers)
    logging.getLogger("uvicorn.error").info(
        "CP-SAT | CPU logic=%s | workers=%s",
        cpu_count if cpu_count is not None else "không xác định",
        "tự động" if resolved == 0 else resolved,
    )
    return resolved


# ---------------------------------------------------------------------------
# Hàm chính
# ---------------------------------------------------------------------------

def solve_timetable(
    *,
    demands,                    # {(class_id, subject_id): số tiết/tuần}            (NhuCau)
    teacher_subjects,           # {(teacher_id, subject_id)}                         (GV_Mon)
    slots,                      # [{"id", "weekday", "session", "period"}]           (KhungGio: Tiết học)
    teacher_busy=(),            # {(teacher_id, weekday, session, period)}           (GV_Ban)
    class_busy=(),              # {(class_id, weekday, session, period)}             (Lop_Ban)
    subject_busy=(),            # {(subject_id, weekday, session, period)}           (Mon_Ban)
    teacher_subject_classes=None,  # {(teacher_id, subject_id): {class_id, ...}}     (GV_Mon.lop_ids, rỗng = mọi lớp)
    teacher_names, class_names, subject_names,
    min_periods=0,              # số tiết tối thiểu mỗi giáo viên / tuần
    max_periods=None,           # số tiết tối đa mỗi giáo viên / tuần
    min_daily_periods=0,        # số tiết tối thiểu mỗi ngày có dạy
    max_daily_periods=None,     # số tiết tối đa mỗi ngày
    block_rules=None,           # {(class_id, subject_id): (sizes, distribution, same_teacher[, teacher_groups])}
    objective_mode=1,           # 0: chỉ tìm lịch hợp lệ, 1: giảm tiết trống giáo viên
    time_limit=30.0,
    workers=None,
) -> dict:
    objective_mode = 1 if objective_mode else 0
    deadline = monotonic() + time_limit
    block_rules = {pair: BlockRule(*rule) for pair, rule in (block_rules or {}).items()}
    demands = {key: periods for key, periods in demands.items() if periods > 0}
    data = _prepare_data(
        demands, teacher_subjects, slots, teacher_busy, class_busy,
        teacher_names, teacher_subject_classes, subject_busy,
    )
    names = Names(teacher_names, class_names, subject_names)
    limits = Limits(min_periods, max_periods, min_daily_periods, max_daily_periods)

    failure = diagnostics.check_input(data, block_rules, limits, names)
    if failure:
        return failure

    builder = _ModelBuilder(data, limits, block_rules)
    model, lessons = builder.build()
    remaining = deadline - monotonic()
    if remaining <= 0:
        return diagnostics.timeout_result(time_limit)

    num_workers = _resolve_workers(workers)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = remaining
    solver.parameters.num_workers = num_workers
    status = solver.Solve(model)

    if status == cp_model.INFEASIBLE:
        remaining = deadline - monotonic()
        conflict = _find_conflict(data, limits, block_rules, remaining) if remaining > 0 else []
        return diagnostics.infeasible_result(conflict, data, block_rules, limits, names)
    if status == cp_model.MODEL_INVALID:
        return diagnostics.model_error()
    if status == cp_model.UNKNOWN:
        return diagnostics.timeout_result(time_limit)

    schedule = _read_schedule(solver, lessons, names)
    gaps = _find_teacher_gaps(schedule, data)
    gap_count = sum(map(len, gaps.values()))
    lower_bound = 0
    if objective_mode and gap_count and monotonic() < deadline:
        optimizer, lower_bound = _improve_schedule(
            builder, solver, schedule, gaps, gap_count, deadline, num_workers,
        )
        if optimizer is not None:
            schedule = _read_schedule(optimizer, lessons, names)
            gaps = _find_teacher_gaps(schedule, data)
            gap_count = sum(map(len, gaps.values()))

    teacher_loads = _count_teacher_loads(schedule, data, names, gaps)
    optimal = bool(objective_mode and gap_count == lower_bound)
    message, warnings = diagnostics.describe_schedule(
        len(schedule), teacher_loads, gaps, lower_bound if objective_mode and not optimal else None,
    )
    if not objective_mode:
        message += " Lịch đáp ứng các ràng buộc bắt buộc."
    elif not optimal:
        message += " Đây là lịch tốt nhất bộ giải tìm được trong thời gian đã cấp."
    return {
        "status": "optimal" if optimal else "feasible",
        "objective_mode": objective_mode,
        "message": message,
        "schedule": schedule,
        "teacher_loads": teacher_loads,
        "problems": [],
        "warnings": warnings,
    }
