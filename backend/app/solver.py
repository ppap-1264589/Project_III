"""Bộ giải CP-SAT (phiên bản đơn giản, dễ hiểu): xếp thời khóa biểu cho MỘT TUẦN MẪU.

File này không đọc database nên có thể gọi và kiểm thử độc lập.
Việc đọc dữ liệu từ SQLite nằm ở `routes/timetable.py`.

Mô hình hóa bài toán (thuần biến nhị phân 0/1, không dùng mẹo LP phức tạp)
=========================================================================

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
  lớp phụ trách và 3 bảng giờ bận được thỏa mãn ngay từ cấu trúc biến (tương đương gán = 0).

2. Biến quyết định (đều là 0/1)
-------------------------------
  (a) Cặp (c, m) KHÔNG chia cụm tiết liền nhau (không gian 4D):
        assign[c, m, g]   = 1 nếu giao giáo viên g dạy môn m cho lớp c
        teach[c, m, g, k] = 1 nếu lớp c học môn m với g ở khung k  (k ∈ K(c, m, g))

  (b) Cặp (c, m) CÓ chia cụm tiết liền nhau (`LessonBlockRule`, không gian 6D):
        block[c, m, g, k, s, r] = 1 nếu g dạy cụm dài s thuộc nhóm r bắt đầu tại k
                                    (mọi khung trong cửa sổ dài s đều liên tiếp và ∈ K(c, m, g))
        block_teacher[c, m, r, g] = 1 nếu giáo viên g phụ trách nhóm cụm r.

3. Năm nhóm ràng buộc cứng
--------------------------
  (1) Đủ tiết & đúng giáo viên phụ trách cho từng cặp (c, m):
        - Không chia cụm: chọn đúng 1 GV (Σ assign = 1),
                          và tổng số tiết của GV đó bằng đúng nhu cầu (Σ teach = demand · assign).
        - Có chia cụm:    mỗi nhóm cụm r chọn đúng 1 GV (Σ block_teacher = 1);
                          các nhóm khác nhau dùng GV khác nhau (Σ_r block_teacher ≤ 1);
                          tổng số cụm đặt của GV bằng đúng số cụm yêu cầu (Σ block = count · block_teacher);
                          `different_days` / `different_sessions`: tối đa 1 cụm mỗi ngày / buổi;
                          `same_session`: hai cụm cùng (c, m) không nằm chạm sát nhau.
  (2) Không trùng giờ lớp:       tại mỗi (c, k), tổng số tiết lớp c học ở k ≤ 1.
  (3) Không trùng giờ giáo viên: tại mỗi (g, k), tổng số tiết GV g dạy ở k ≤ 1,
                                 và đặt biến chỉ thị bận `busy[g, k] = tổng số tiết của g ở k`.
  (4) Định mức tuần của giáo viên: min_week ≤ load(g) ≤ max_week (tính gọn từ assign và block_teacher).
  (5) Định mức ngày của giáo viên: daily_load(g, d) = Σ_{k ∈ ngày d} busy[g, k].
                                   Dùng biến chỉ thị ngày dạy `work[g, d] ∈ {0, 1}`:
                                   min_day · work ≤ daily_load ≤ max_day · work
                                   (hoặc nghỉ hẳn cả ngày, hoặc dạy trong [min_day, max_day] tiết).

4. Hàm mục tiêu & chiến lược giải 2 pha
---------------------------------------
  - Pha 1 (tìm lịch hợp lệ): giải mô hình chỉ gồm 5 nhóm ràng buộc cứng.
    Nếu `objective_mode == 0`, dừng và trả ngay lịch hợp lệ đầu tiên.
  - Pha 2 (khi `objective_mode == 1`): tối ưu giảm tổng số tiết trống xen kẽ của giáo viên.
    Định nghĩa trực tiếp tiết trống xen kẽ tại vị trí rảnh i trong một buổi:
      has_before = max(các tiết dạy trước i)
      has_after  = max(các tiết dạy sau i)
      gap[i] ≥ has_before + has_after − busy[i] − 1
      (chỉ bằng 1 khi có dạy trước, có dạy sau, và tiết i không dạy)
    Minimize Σ gap[i]. Nếu Pha 2 hết giờ, vẫn giữ lịch hợp lệ tốt nhất đã tìm được.

5. Chế độ chẩn đoán khi vô nghiệm
---------------------------------
  Dựng lại mô hình với biến giả định (`assumption`) cho từng nhóm yêu cầu (từng cặp lớp–môn,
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
# Cấu trúc dữ liệu trung gian & tiện ích khung giờ
# ---------------------------------------------------------------------------

@dataclass
class PreparedData:
    """Dữ liệu đầu vào đã chuẩn hóa để tra cứu nhanh khi dựng mô hình và chẩn đoán."""
    demands: dict                   # {(class_id, subject_id): số tiết/tuần}, chỉ giữ > 0
    slots: list                     # [{"id", "weekday", "session", "period"}]
    subject_teachers: dict          # {subject_id: [teacher_id, ...]}
    pair_teachers: dict             # {(class_id, subject_id): [teacher_id, ...]}
    teacher_free_slots: dict        # {teacher_id: [slot, ...]}, khung GV không bận (GV_Ban)
    class_blocked_slots: dict       # {class_id: {slot_id, ...}}, khung lớp bị chặn (Lop_Ban)
    subject_blocked_slots: dict     # {subject_id: {slot_id, ...}}, khung môn bị cấm (Mon_Ban)
    all_teachers: list              # mọi giáo viên, kể cả người chưa khai báo môn

    def eligible_teachers(self, class_id: str, subject_id: str) -> list[str]:
        """Các giáo viên vừa dạy được `subject_id` vừa được phép phụ trách `class_id`."""
        return self.pair_teachers.get((class_id, subject_id), [])

    def pair_blocked_slots(self, class_id: str, subject_id: str) -> set[str]:
        """Các khung giờ bị chặn bởi giờ bận của lớp HOẶC giờ cấm của môn."""
        return self.class_blocked_slots.get(class_id, set()) | self.subject_blocked_slots.get(subject_id, set())

    def common_free_slots(self, class_id: str, subject_id: str, teacher_id: str) -> list[dict]:
        """Các khung giờ mà cả giáo viên, lớp và môn đều mở cùng lúc."""
        blocked = self.pair_blocked_slots(class_id, subject_id)
        return [slot for slot in self.teacher_free_slots.get(teacher_id, ()) if slot["id"] not in blocked]


@dataclass
class Lesson:
    """Ánh xạ một biến 0/1 sang một tiết học cụ thể để đọc lại kết quả (các tiết cùng cụm dùng chung `var`)."""
    var: cp_model.IntVar
    class_id: str
    subject_id: str
    teacher_id: str
    slot: dict


def _slot_coord(owner_id: str, slot: dict) -> tuple:
    """Tọa độ (đối tượng, thứ, buổi, tiết) dùng chung cho GV_Ban, Lop_Ban, Mon_Ban."""
    return (owner_id, slot["weekday"], slot["session"], slot["period"])


def _day_key(slot: dict):
    """Quy 'Thứ Hai' và 'Thứ 2' về cùng một khóa ngày."""
    index = weekday_index(slot["weekday"])
    return index if index is not None else fold(slot["weekday"])


def _session_key(slot: dict) -> tuple:
    return (_day_key(slot), fold(slot["session"]))


def _slots_by_session(slots: list[dict]) -> list[list[dict]]:
    """Nhóm khung giờ theo từng buổi (thứ, buổi), sắp tăng dần theo số tiết."""
    groups = defaultdict(list)
    for slot in slots:
        groups[_session_key(slot)].append(slot)
    return [sorted(group, key=lambda slot: slot["period"]) for group in groups.values()]


def _consecutive_windows(session: list[dict], size: int, available_ids: set[str]):
    """Sinh mọi cửa sổ gồm `size` tiết liền kề trong cùng một buổi đều thuộc `available_ids`."""
    for start in range(len(session) - size + 1):
        window = session[start:start + size]
        if window[-1]["period"] - window[0]["period"] != size - 1:
            continue
        if all(slot["id"] in available_ids for slot in window):
            yield window


# ---------------------------------------------------------------------------
# Bước 1: tiền xử lý miền hợp lệ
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

    # Nếu (GV, môn) không giới hạn lớp thì dạy được mọi lớp; ngược lại chỉ dạy các lớp đã chọn.
    allowed_classes = {key: set(classes) for key, classes in (teacher_subject_classes or {}).items() if classes}
    pair_teachers = {}
    for class_id, subject_id in demands:
        pair_teachers[class_id, subject_id] = [
            teacher_id for teacher_id in subject_teachers[subject_id]
            if (teacher_id, subject_id) not in allowed_classes or class_id in allowed_classes[teacher_id, subject_id]
        ]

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


def _parse_block_rule(rule: BlockRule) -> tuple[list[int], Counter]:
    """Tách quy tắc cụm thành (số tiết của từng nhóm GV, bảng đếm {(cỡ cụm, nhóm GV): số lượng})."""
    groups = [indices for indices in rule.groups if indices]
    group_of_block = {block_idx: group_idx for group_idx, indices in enumerate(groups) for block_idx in indices}
    group_periods = [sum(rule.sizes[block_idx] for block_idx in indices) for indices in groups]
    required_counts = Counter((size, group_of_block.get(idx)) for idx, size in enumerate(rule.sizes))
    return group_periods, required_counts


# ---------------------------------------------------------------------------
# Bước 2: dựng mô hình CP-SAT
# ---------------------------------------------------------------------------

class _ModelBuilder:
    """Dựng mô hình CP-SAT cho một tuần mẫu.

    `assumptions`: None khi giải bình thường; truyền vào `{}` khi chẩn đoán vô nghiệm để gắn
    mỗi nhóm yêu cầu với một biến giả định (`AddAssumption`) giúp tìm tập xung đột tối thiểu.
    """

    def __init__(self, data: PreparedData, limits: Limits, block_rules: dict, assumptions=None):
        self.model = cp_model.CpModel()
        self.data = data
        self.limits = limits
        self.block_rules = block_rules
        self.assumptions = assumptions
        self.sessions = _slots_by_session(data.slots)

        self.lessons: list[Lesson] = []
        self.decision_vars: list[cp_model.IntVar] = []     # biến chính dùng gợi ý (AddHint) ở Pha 2
        self.class_slot_vars = defaultdict(list)           # (class_id, slot_id)   -> các biến học của lớp
        self.teacher_slot_vars = defaultdict(list)         # (teacher_id, slot_id) -> các biến dạy của GV
        self.teacher_teaching_at = {}                      # (teacher_id, slot_id) -> biến 0/1: GV đang dạy
        self.teacher_weekly_load_terms = defaultdict(list) # teacher_id -> các hạng tử cộng thành tổng tiết tuần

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

    # ---- tiện ích dựng biến & gắn giả định chẩn đoán ----

    def _attach_assumption(self, constraint, group):
        """Ở chế độ chẩn đoán, chỉ bật `constraint` khi biến giả định của `group` bằng 1."""
        if self.assumptions is None:
            return
        if group not in self.assumptions:
            literal = self.model.NewBoolVar(f"require_{len(self.assumptions)}")
            self.model.AddAssumption(literal)
            self.assumptions[group] = literal
        constraint.OnlyEnforceIf(self.assumptions[group])

    def _require_exact_count(self, variables: list, target: int, group):
        """Ràng buộc `sum(variables) == target` (khi chẩn đoán vẫn luôn giữ `<= target` để không chọn dư)."""
        if self.assumptions is not None:
            self.model.Add(sum(variables) <= target)
        self._attach_assumption(self.model.Add(sum(variables) == target), group)

    def _register_lesson(self, var, class_id: str, subject_id: str, teacher_id: str, slot: dict):
        """Ghi nhận biến `var` biểu diễn lớp `class_id` học `subject_id` với `teacher_id` ở `slot`."""
        self.lessons.append(Lesson(var, class_id, subject_id, teacher_id, slot))
        self.class_slot_vars[class_id, slot["id"]].append(var)
        self.teacher_slot_vars[teacher_id, slot["id"]].append(var)

    # ---- (1a) Cặp lớp–môn học tiết lẻ tự do (không chia cụm) ----

    def _add_single_lessons(self, class_id: str, subject_id: str, periods: int):
        model = self.model
        assign_vars = []

        for teacher_id in self.data.eligible_teachers(class_id, subject_id):
            free_slots = self.data.common_free_slots(class_id, subject_id, teacher_id)
            if len(free_slots) < periods:
                continue  # GV không đủ khung rảnh chung với lớp/môn -> bỏ qua.

            assign = model.NewBoolVar(f"assign_{class_id}_{subject_id}_{teacher_id}")
            assign_vars.append(assign)
            self.decision_vars.append(assign)
            self.teacher_weekly_load_terms[teacher_id].append(periods * assign)

            teach_vars = []
            for slot in free_slots:
                teach = model.NewBoolVar(f"teach_{class_id}_{subject_id}_{teacher_id}_{slot['id']}")
                teach_vars.append(teach)
                self.decision_vars.append(teach)
                self._register_lesson(teach, class_id, subject_id, teacher_id, slot)

            # Nếu giao GV này (assign = 1) thì xếp đúng `periods` tiết; ngược lại xếp 0 tiết.
            model.Add(sum(teach_vars) == periods * assign)

        self._require_exact_count(assign_vars, 1, ("demand", (class_id, subject_id)))

    # ---- (1b) Cặp lớp–môn có chia cụm tiết liền nhau ----

    def _add_block_teacher_vars(self, class_id: str, subject_id: str, group_periods: list[int], teachers: list[str]) -> dict:
        """Mỗi nhóm cụm chọn đúng 1 giáo viên; các nhóm khác nhau dùng giáo viên khác nhau."""
        model = self.model
        group_count = len(group_periods)
        chosen_teacher = {}

        for group in range(group_count):
            group_vars = []
            for teacher_id in teachers:
                var = model.NewBoolVar(f"block_teacher_{class_id}_{subject_id}_{group}_{teacher_id}")
                chosen_teacher[group, teacher_id] = var
                group_vars.append(var)
                self.decision_vars.append(var)
                self.teacher_weekly_load_terms[teacher_id].append(group_periods[group] * var)
            self._require_exact_count(group_vars, 1, ("demand", (class_id, subject_id)))

        if group_count > 1:
            for teacher_id in teachers:
                model.Add(sum(chosen_teacher[group, teacher_id] for group in range(group_count)) <= 1)
        return chosen_teacher

    def _add_block_distribution_constraints(self, distribution: str, blocks_by_bucket: dict, covers_slot: dict, starts_at: dict):
        """Phân bổ các cụm cùng (lớp, môn): khác ngày, khác buổi hoặc cùng buổi nhưng không dính sát nhau."""
        if distribution in ("different_days", "different_sessions"):
            for block_vars in blocks_by_bucket.values():
                self.model.Add(sum(block_vars) <= 1)
            return

        # Cùng buổi nhưng không dính nhau: không thể có cụm phủ tiết trước VÀ cụm khác bắt đầu ngay tiết sau.
        for session in self.sessions:
            for prev_slot, curr_slot in zip(session, session[1:]):
                if curr_slot["period"] != prev_slot["period"] + 1:
                    continue
                prev_covering, next_starting = covers_slot[prev_slot["id"]], starts_at[curr_slot["id"]]
                if prev_covering and next_starting:
                    self.model.Add(sum(prev_covering) + sum(next_starting) <= 1)

    def _add_lesson_blocks(self, class_id: str, subject_id: str, rule: BlockRule):
        model = self.model
        teachers = self.data.eligible_teachers(class_id, subject_id)
        group_periods, required_counts = _parse_block_rule(rule)
        chosen_teacher = self._add_block_teacher_vars(class_id, subject_id, group_periods, teachers)

        free_block_vars = defaultdict(list)     # size -> các cụm tự do (không thuộc nhóm GV nào)
        grouped_block_vars = defaultdict(list)  # (size, group, teacher_id) -> các cụm thuộc nhóm GV
        blocks_by_bucket = defaultdict(list)    # ngày hoặc buổi -> các biến đặt cụm nằm trong đó
        starts_at = defaultdict(list)           # slot_id -> các cụm bắt đầu tại khung này
        covers_slot = defaultdict(list)         # slot_id -> các cụm phủ qua khung này

        for teacher_id in teachers:
            available_ids = {slot["id"] for slot in self.data.common_free_slots(class_id, subject_id, teacher_id)}
            for session in self.sessions:
                bucket = _day_key(session[0]) if rule.distribution == "different_days" else _session_key(session[0])
                for size, teacher_group in required_counts:
                    for window in _consecutive_windows(session, size, available_ids):
                        first_id = window[0]["id"]
                        placed = model.NewBoolVar(
                            f"block_{class_id}_{subject_id}_{teacher_id}_{first_id}_{size}_{teacher_group}"
                        )
                        self.decision_vars.append(placed)
                        blocks_by_bucket[bucket].append(placed)
                        starts_at[first_id].append(placed)

                        if teacher_group is None:
                            free_block_vars[size].append(placed)
                            self.teacher_weekly_load_terms[teacher_id].append(size * placed)
                        else:
                            grouped_block_vars[size, teacher_group, teacher_id].append(placed)

                        for slot in window:
                            covers_slot[slot["id"]].append(placed)
                            self._register_lesson(placed, class_id, subject_id, teacher_id, slot)

        # Xếp đúng số lượng cụm yêu cầu cho từng cỡ cụm và nhóm giáo viên.
        for (size, teacher_group), count in required_counts.items():
            if teacher_group is None:
                self._require_exact_count(free_block_vars[size], count, ("demand", (class_id, subject_id)))
            else:
                for teacher_id in teachers:
                    model.Add(
                        sum(grouped_block_vars[size, teacher_group, teacher_id])
                        == count * chosen_teacher[teacher_group, teacher_id]
                    )

        if len(rule.sizes) > 1:
            self._add_block_distribution_constraints(rule.distribution, blocks_by_bucket, covers_slot, starts_at)

    # ---- (2), (3) Không trùng giờ lớp & không trùng giờ giáo viên ----

    def _add_no_double_booking(self):
        # (2) Mỗi khung giờ, một lớp chỉ học tối đa 1 môn.
        for vars_at_slot in self.class_slot_vars.values():
            self.model.Add(sum(vars_at_slot) <= 1)

        # (3) Không trùng giờ giáo viên: vì `is_teaching` là biến 0/1,
        # đặt `is_teaching == sum(vars_at_slot)` tự động ép `sum(vars_at_slot) <= 1`
        # (giáo viên dạy tối đa 1 lớp ở mỗi khung), đồng thời lưu biến 0/1 để dùng lại.
        for (teacher_id, slot_id), vars_at_slot in self.teacher_slot_vars.items():
            is_teaching = self.model.NewBoolVar(f"teaching_{teacher_id}_{slot_id}")
            self.model.Add(is_teaching == sum(vars_at_slot))
            self.teacher_teaching_at[teacher_id, slot_id] = is_teaching

    # ---- (4), (5) Định mức tuần & định mức ngày của giáo viên ----

    def _add_weekly_limits(self):
        min_week, max_week = self.limits.min_week, self.limits.max_week
        for teacher_id in self.data.all_teachers:
            weekly_load = sum(self.teacher_weekly_load_terms[teacher_id])
            if min_week > 0:
                self._attach_assumption(self.model.Add(weekly_load >= min_week), ("weekly_min", teacher_id))
            if max_week is not None:
                self._attach_assumption(self.model.Add(weekly_load <= max_week), ("weekly_max", teacher_id))

    def _add_daily_limits(self):
        """Mỗi ngày giáo viên nghỉ hẳn (0 tiết), hoặc dạy trong khoảng [min_day, max_day] tiết."""
        min_day, max_day = self.limits.min_day, self.limits.max_day
        day_of_slot = {slot["id"]: _day_key(slot) for slot in self.data.slots}
        day_names = {_day_key(slot): slot["weekday"] for slot in self.data.slots}

        teaching_by_day = defaultdict(list)
        for (teacher_id, slot_id), teaching_var in self.teacher_teaching_at.items():
            teaching_by_day[teacher_id, day_of_slot[slot_id]].append(teaching_var)

        for (teacher_id, day), teaching_vars in teaching_by_day.items():
            upper = len(teaching_vars) if max_day is None else min(len(teaching_vars), max_day)
            daily_load = sum(teaching_vars)
            group = ("daily", teacher_id, day_names[day])

            if upper < min_day or upper == 0:
                self._attach_assumption(self.model.Add(daily_load == 0), group)
            elif min_day > 1:
                # works_today = 0 -> nghỉ cả ngày (0 tiết); works_today = 1 -> dạy trong [min_day, upper].
                works_today = self.model.NewBoolVar(f"work_{teacher_id}_{day}")
                self.decision_vars.append(works_today)
                self._attach_assumption(self.model.Add(daily_load >= min_day * works_today), group)
                self._attach_assumption(self.model.Add(daily_load <= upper * works_today), group)
            elif max_day is not None:
                self._attach_assumption(self.model.Add(daily_load <= upper), group)

    # ---- Pha 2: hàm mục tiêu giảm tiết trống xen kẽ giáo viên ----

    def minimize_teacher_gaps(self) -> list[cp_model.IntVar]:
        """Một tiết rảnh `i` là tiết trống xen kẽ khi: có dạy trước `i`, có dạy sau `i`, và `i` không dạy."""
        model = self.model
        gap_vars = []

        for teacher_id in sorted(self.data.teacher_free_slots):
            free_slot_ids = {slot["id"] for slot in self.data.teacher_free_slots[teacher_id]}

            for session in self.sessions:
                slot_vars = [self.teacher_teaching_at.get((teacher_id, slot["id"])) for slot in session]

                for i in range(1, len(session) - 1):
                    slot_id = session[i]["id"]
                    if slot_id not in free_slot_ids:
                        continue  # Tiết nằm trong GV_Ban không tính là tiết trống xen kẽ.

                    before_vars = [var for var in slot_vars[:i] if var is not None]
                    after_vars = [var for var in slot_vars[i + 1:] if var is not None]
                    if not before_vars or not after_vars:
                        continue

                    # Với biến 0/1, max(...) = 1 khi và chỉ khi có ít nhất 1 tiết dạy trong đoạn đó.
                    has_before = model.NewBoolVar(f"before_{teacher_id}_{slot_id}")
                    has_after = model.NewBoolVar(f"after_{teacher_id}_{slot_id}")
                    model.AddMaxEquality(has_before, before_vars)
                    model.AddMaxEquality(has_after, after_vars)

                    teaching_at_i = slot_vars[i] if slot_vars[i] is not None else 0
                    gap = model.NewBoolVar(f"gap_{teacher_id}_{slot_id}")
                    # Khi has_before=1, has_after=1 và teaching_at_i=0 -> vế phải = 1 -> buộc gap = 1.
                    model.Add(gap >= has_before + has_after - teaching_at_i - 1)
                    gap_vars.append(gap)

        model.Minimize(sum(gap_vars))
        return gap_vars


# ---------------------------------------------------------------------------
# Bước 3: chạy bộ giải, chẩn đoán vô nghiệm, tối ưu Pha 2 & đọc kết quả
# ---------------------------------------------------------------------------

def _create_solver(time_limit: float, workers: int) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = int(workers)
    return solver


def _find_conflict(data: PreparedData, limits: Limits, block_rules: dict, time_limit: float) -> list:
    """Tìm một tập yêu cầu tối thiểu gây vô nghiệm (UNSAT core) để giải thích cho người dùng."""
    deadline = monotonic() + min(5.0, time_limit)
    assumptions = {}
    model, _ = _ModelBuilder(data, limits, block_rules, assumptions).build()
    remaining = deadline - monotonic()
    if remaining <= 0:
        return []

    solver = _create_solver(remaining, workers=1)  # trích xuất UNSAT core chuẩn xác ở đơn luồng
    if solver.Solve(model) != cp_model.INFEASIBLE:
        return []
    core = set(solver.SufficientAssumptionsForInfeasibility())
    return [group for group, literal in assumptions.items() if literal.Index() in core]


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
    """Tìm các khung là tiết trống xen kẽ của từng giáo viên trong lịch đã xếp."""
    taught_periods = defaultdict(set)
    for row in schedule:
        taught_periods[row["teacher_id"], _session_key(row)].add(row["period"])

    free_ids_by_teacher = {
        teacher_id: {slot["id"] for slot in free_slots}
        for teacher_id, free_slots in data.teacher_free_slots.items()
    }
    gaps = defaultdict(list)
    for session in _slots_by_session(data.slots):
        session_key = _session_key(session[0])
        for teacher_id, free_ids in free_ids_by_teacher.items():
            taught = taught_periods.get((teacher_id, session_key))
            if not taught:
                continue
            first_period, last_period = min(taught), max(taught)
            for slot in session:
                if first_period < slot["period"] < last_period and slot["period"] not in taught and slot["id"] in free_ids:
                    gaps[teacher_id].append(slot)
    return gaps


def _count_teacher_loads(schedule: list[dict], data: PreparedData, names: Names, gaps: dict) -> list[dict]:
    """Tổng số tiết, số tiết từng môn và số tiết trống xen kẽ của mọi giáo viên."""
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


def _improve_schedule(builder, phase1_solver, gap_count, deadline, workers):
    """Pha 2: tối ưu giảm tiết trống xen kẽ từ lịch hợp lệ Pha 1 trong thời gian còn lại."""
    model = builder.model
    gap_vars = builder.minimize_teacher_gaps()
    model.Add(sum(gap_vars) <= gap_count)

    # Gợi ý lời giải Pha 1 để bộ giải bắt đầu ngay từ lịch hợp lệ đã có.
    for var in builder.decision_vars:
        model.AddHint(var, phase1_solver.Value(var))

    remaining = deadline - monotonic()
    if remaining <= 0:
        return None, 0
    optimizer = _create_solver(remaining, workers)
    if optimizer.Solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None, 0
    return optimizer, max(0, ceil(optimizer.BestObjectiveBound() - 1e-6))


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
    demands,                       # {(class_id, subject_id): số tiết/tuần}            (NhuCau)
    teacher_subjects,              # {(teacher_id, subject_id)}                         (GV_Mon)
    slots,                         # [{"id", "weekday", "session", "period"}]           (KhungGio: Tiết học)
    teacher_busy=(),               # {(teacher_id, weekday, session, period)}           (GV_Ban)
    class_busy=(),                 # {(class_id, weekday, session, period)}             (Lop_Ban)
    subject_busy=(),               # {(subject_id, weekday, session, period)}           (Mon_Ban)
    teacher_subject_classes=None,  # {(teacher_id, subject_id): {class_id, ...}}        (GV_Mon.lop_ids, rỗng = mọi lớp)
    teacher_names, class_names, subject_names,
    min_periods=0,                 # số tiết tối thiểu mỗi giáo viên / tuần
    max_periods=None,              # số tiết tối đa mỗi giáo viên / tuần
    min_daily_periods=0,           # số tiết tối thiểu mỗi ngày có dạy
    max_daily_periods=None,        # số tiết tối đa mỗi ngày
    block_rules=None,              # {(class_id, subject_id): (sizes, distribution, same_teacher[, teacher_groups])}
    objective_mode=1,              # 0: chỉ tìm lịch hợp lệ, 1: giảm tiết trống xen kẽ giáo viên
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
    solver = _create_solver(remaining, num_workers)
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
    gap_count = sum(len(slot_list) for slot_list in gaps.values())
    lower_bound = 0

    if objective_mode and gap_count > 0 and monotonic() < deadline:
        optimizer, lower_bound = _improve_schedule(builder, solver, gap_count, deadline, num_workers)
        if optimizer is not None:
            schedule = _read_schedule(optimizer, lessons, names)
            gaps = _find_teacher_gaps(schedule, data)
            gap_count = sum(len(slot_list) for slot_list in gaps.values())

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
        "warnings": warnings,
    }
