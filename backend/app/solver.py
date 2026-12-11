"""Bộ giải CP-SAT xếp thời khóa biểu cho MỘT TUẦN MẪU.

File này được viết theo trình tự từ trên xuống dưới, không phụ thuộc database:
  1. Chuẩn bị dữ liệu: lọc giáo viên dạy được và các khung giờ không bị bận.
  2. Dựng mô hình CP-SAT với 5 nhóm ràng buộc cứng (đều dùng biến 0/1):
       (1) Đủ tiết và đúng giáo viên cho từng cặp (Lớp, Môn):
             - Môn thường (không chia cụm): chọn 1 giáo viên, xếp đủ số tiết.
             - Môn có chia cụm tiết liền nhau: xếp các cụm liên tiếp theo quy tắc.
       (2) Không trùng giờ lớp: mỗi lớp, mỗi tiết học tối đa 1 môn.
       (3) Không trùng giờ giáo viên: mỗi giáo viên, mỗi tiết dạy tối đa 1 lớp.
       (4) Định mức tiết/tuần của giáo viên: min_week <= tổng tiết tuần <= max_week.
       (5) Định mức tiết/ngày của giáo viên: nghỉ hẳn (0 tiết) hoặc trong [min_day, max_day].
  3. Chạy giải 2 pha:
       - Pha 1: tìm một lịch hợp lệ thỏa đủ 5 nhóm ràng buộc cứng.
                Nếu vô nghiệm -> chạy chẩn đoán để chỉ ra các yêu cầu bị mâu thuẫn.
       - Pha 2 (nếu bật tối ưu): giảm tổng số tiết trống xen kẽ trong từng buổi của giáo viên.
  4. Đọc kết quả ra danh sách tiết học và bảng thống kê cho từng giáo viên.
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


# ===========================================================================
# PHẦN 1: CẤU TRÚC DỮ LIỆU & TIỆN ÍCH KHUNG GIỜ
# ===========================================================================

@dataclass
class PreparedData:
    """Dữ liệu đầu vào đã lọc sẵn để tra cứu nhanh khi dựng mô hình và chẩn đoán."""
    demands: dict               # {(class_id, subject_id): số tiết/tuần}, chỉ giữ > 0
    slots: list                 # [{"id", "weekday", "session", "period"}]
    subject_teachers: dict      # {subject_id: [teacher_id, ...]}
    pair_teachers: dict         # {(class_id, subject_id): [teacher_id, ...]}
    teacher_free_slots: dict    # {teacher_id: [slot, ...]} — khung GV không bận (GV_Ban)
    class_blocked_slots: dict   # {class_id: {slot_id, ...}} — khung lớp bận (Lop_Ban)
    subject_blocked_slots: dict # {subject_id: {slot_id, ...}} — khung môn cấm (Mon_Ban)
    all_teachers: list          # danh sách toàn bộ giáo viên (kể cả chưa khai báo môn)

    def eligible_teachers(self, class_id: str, subject_id: str) -> list[str]:
        """Danh sách giáo viên vừa dạy được môn này vừa không bị tắt ở lớp này."""
        return self.pair_teachers.get((class_id, subject_id), [])

    def pair_blocked_slots(self, class_id: str, subject_id: str) -> set[str]:
        """Các khung giờ không thể xếp cho (lớp, môn) vì lớp bận hoặc môn bị cấm."""
        class_blocked = self.class_blocked_slots.get(class_id, set())
        subject_blocked = self.subject_blocked_slots.get(subject_id, set())
        return class_blocked | subject_blocked

    def common_free_slots(self, class_id: str, subject_id: str, teacher_id: str) -> list[dict]:
        """Các khung giờ mà cả giáo viên, lớp và môn đều mở cùng lúc."""
        blocked = self.pair_blocked_slots(class_id, subject_id)
        return [slot for slot in self.teacher_free_slots.get(teacher_id, []) if slot["id"] not in blocked]


@dataclass
class LessonVar:
    """Ghi nhớ 1 biến 0/1 tương ứng với tiết học cụ thể nào để đọc lại sau khi giải xong."""
    var: cp_model.IntVar
    class_id: str
    subject_id: str
    teacher_id: str
    slot: dict


class _ModelState:
    """Gom mô hình CP-SAT và các danh sách biến dùng chung giữa các bước."""

    def __init__(self, slots: list[dict], assumptions=None):
        self.model = cp_model.CpModel()
        self.sessions = _group_slots_by_session(slots)  # các khung giờ chia theo từng buổi
        self.assumptions = assumptions                  # None khi giải thường; dict khi chẩn đoán vô nghiệm
        self.lessons: list[LessonVar] = []              # dùng để đọc lịch sau khi giải
        self.hint_vars: list[cp_model.IntVar] = []      # biến chính dùng gợi ý sang Pha 2
        self.class_slot_vars = defaultdict(list)        # (lớp, tiết) -> [biến]
        self.teacher_slot_vars = defaultdict(list)      # (GV, tiết)  -> [biến]
        self.teacher_busy_at = {}                       # (GV, tiết)  -> biến 0/1 đang dạy
        self.weekly_load_of = defaultdict(list)         # GV -> [hạng tử tổng tiết tuần]


def _slot_coord(owner_id: str, slot: dict) -> tuple:
    """Tạo khóa (mã đối tượng, thứ, buổi, tiết) để kiểm tra trong các bảng giờ bận."""
    return (owner_id, slot["weekday"], slot["session"], slot["period"])


def _day_key(slot: dict):
    """Chuẩn hóa tên thứ để 'Thứ Hai' và 'Thứ 2' được xem là cùng một ngày."""
    index = weekday_index(slot["weekday"])
    if index is not None:
        return index
    return fold(slot["weekday"])


def _session_key(slot: dict) -> tuple:
    """Khóa định danh một buổi học: (ngày, buổi sáng/chiều)."""
    return (_day_key(slot), fold(slot["session"]))


def _group_slots_by_session(slots: list[dict]) -> list[list[dict]]:
    """Chia danh sách khung giờ thành từng buổi, trong mỗi buổi sắp tăng dần theo số tiết."""
    groups = defaultdict(list)
    for slot in slots:
        groups[_session_key(slot)].append(slot)

    result = []
    for session_slots in groups.values():
        sorted_slots = sorted(session_slots, key=lambda s: s["period"])
        result.append(sorted_slots)
    return result


def _find_consecutive_windows(session: list[dict], size: int, free_slot_ids: set[str]) -> list[list[dict]]:
    """Tìm mọi đoạn gồm `size` tiết liên tiếp trong cùng một buổi mà tất cả đều rảnh.

    Ví dụ: buổi có tiết 1, 2, 3, 4; cần cụm dài 2; tiết 3 bị bận -> chỉ trả về [[tiết 1, tiết 2]].
    """
    windows = []
    for start in range(len(session) - size + 1):
        window = session[start : start + size]

        # Kiểm tra số tiết thực sự nối liền nhau (ví dụ 1-2-3 chứ không bị khuyết tiết ở giữa).
        first_period = window[0]["period"]
        last_period = window[-1]["period"]
        if last_period - first_period != size - 1:
            continue

        # Mọi tiết trong cụm đều phải nằm trong tập khung giờ rảnh.
        if all(slot["id"] in free_slot_ids for slot in window):
            windows.append(window)
    return windows


def _blocked_slots_by_owner(owner_ids: set, slots: list[dict], busy_set: set) -> dict:
    """Với mỗi đối tượng (lớp hoặc môn), trả về tập slot_id bị chặn trong bảng giờ bận."""
    return {
        owner_id: {slot["id"] for slot in slots if _slot_coord(owner_id, slot) in busy_set}
        for owner_id in owner_ids
    }


def _prepare_data(
    demands,
    teacher_subjects,
    slots,
    teacher_busy,
    class_busy,
    teacher_names,
    teacher_subject_excluded_classes=None,
    subject_busy=(),
) -> PreparedData:
    """Tiền xử lý: tính sẵn giáo viên hợp lệ và khung giờ rảnh/bận cho từng đối tượng."""
    # 1. Gom giáo viên theo từng môn
    subject_teachers = defaultdict(list)
    for teacher_id, subject_id in sorted(teacher_subjects):
        subject_teachers[subject_id].append(teacher_id)

    # 2. Với từng cặp (lớp, môn), loại bớt giáo viên bị tắt không dạy lớp đó
    excluded_map = {}
    for key, class_ids in (teacher_subject_excluded_classes or {}).items():
        if class_ids:
            excluded_map[key] = set(class_ids)

    pair_teachers = {}
    for class_id, subject_id in demands:
        pair_teachers[class_id, subject_id] = [
            teacher_id
            for teacher_id in subject_teachers[subject_id]
            if class_id not in excluded_map.get((teacher_id, subject_id), ())
        ]

    # 3. Lọc khung giờ rảnh của giáo viên (GV_Ban) và khung giờ bị chặn của lớp (Lop_Ban), môn (Mon_Ban)
    teacher_busy_set = set(teacher_busy)
    qualified_teachers = {teacher_id for teacher_id, _ in teacher_subjects}
    teacher_free_slots = {
        teacher_id: [slot for slot in slots if _slot_coord(teacher_id, slot) not in teacher_busy_set]
        for teacher_id in qualified_teachers
    }

    all_classes = {class_id for class_id, _ in demands}
    all_subjects = {subject_id for _, subject_id in demands}
    class_blocked_slots = _blocked_slots_by_owner(all_classes, slots, set(class_busy))
    subject_blocked_slots = _blocked_slots_by_owner(all_subjects, slots, set(subject_busy))

    all_teachers = sorted(set(teacher_names.keys()) | qualified_teachers, key=natural_sort_key)

    return PreparedData(
        demands=demands,
        slots=slots,
        subject_teachers=subject_teachers,
        pair_teachers=pair_teachers,
        teacher_free_slots=teacher_free_slots,
        class_blocked_slots=class_blocked_slots,
        subject_blocked_slots=subject_blocked_slots,
        all_teachers=all_teachers,
    )


# ===========================================================================
# PHẦN 2: DỰNG MÔ HÌNH CP-SAT (5 NHÓM RÀNG BUỘC CỨNG + HÀM MỤC TIÊU)
# ===========================================================================

def _attach_diagnosis_flag(state: _ModelState, constraint, tag):
    """Gắn cờ bật/tắt vào ràng buộc (CHỈ dùng khi cần tìm nguyên nhân vô nghiệm).

    Khi giải bình thường (assumptions is None), hàm này không làm gì cả.
    Khi chẩn đoán vô nghiệm, mỗi nhóm yêu cầu có 1 biến cờ 0/1:
    CP-SAT sẽ thử giữ càng nhiều cờ = 1 càng tốt để chỉ ra đúng nhóm yêu cầu mâu thuẫn.
    """
    if state.assumptions is None:
        return
    if tag not in state.assumptions:
        flag = state.model.NewBoolVar(f"flag_{len(state.assumptions)}")
        state.model.AddAssumption(flag)
        state.assumptions[tag] = flag
    constraint.OnlyEnforceIf(state.assumptions[tag])


def _require_exact_sum(state: _ModelState, variables: list, target: int, tag):
    """Thêm ràng buộc `sum(variables) == target`.

    Khi giải bình thường với `target == 1`, dùng `AddExactlyOne` để CP-SAT xử lý trực tiếp trên SAT engine.
    Ở chế độ chẩn đoán, vẫn luôn giữ `sum(variables) <= target` để khi tắt cờ của yêu cầu này,
    bộ giải chỉ được phép xếp thiếu (bỏ qua) chứ không được xếp dư sang tiết khác.
    """
    if state.assumptions is None and target == 1:
        state.model.AddExactlyOne(variables)
        return
    if state.assumptions is not None:
        if target == 1:
            if len(variables) > 1:
                state.model.AddAtMostOne(variables)
        else:
            state.model.Add(sum(variables) <= target)
    constraint = state.model.Add(sum(variables) == target)
    _attach_diagnosis_flag(state, constraint, tag)


def _record_lesson(state: _ModelState, var, class_id: str, subject_id: str, teacher_id: str, slot: dict):
    """Ghi nhận: nếu biến `var == 1` thì lớp `class_id` học `subject_id` với `teacher_id` ở `slot`."""
    state.lessons.append(LessonVar(var, class_id, subject_id, teacher_id, slot))
    state.class_slot_vars[class_id, slot["id"]].append(var)
    state.teacher_slot_vars[teacher_id, slot["id"]].append(var)


# ---- (1a) Môn học thường (không chia cụm tiết liền nhau) ----

def _add_normal_subject(state: _ModelState, data: PreparedData, class_id: str, subject_id: str, periods: int):
    """Mô hình cơ bản cho 1 cặp (lớp, môn) học `periods` tiết/tuần do 1 giáo viên dạy:
      - `assign[g]`: 1 nếu giáo viên g được phân công dạy cặp (lớp, môn) này.
      - `teach[g, k]`: 1 nếu giáo viên g dạy cặp (lớp, môn) này ở khung giờ k.
      - Đúng 1 giáo viên được chọn: sum(assign) == 1.
      - Nếu chọn giáo viên g thì phải xếp đủ `periods` tiết, không chọn thì 0 tiết:
            sum_k teach[g, k] == periods * assign[g].
    """
    model = state.model
    teachers = data.eligible_teachers(class_id, subject_id)
    demand_tag = ("demand", (class_id, subject_id))

    assign_vars = []
    for teacher_id in teachers:
        free_slots = data.common_free_slots(class_id, subject_id, teacher_id)
        if len(free_slots) < periods:
            continue  # GV không đủ khung giờ rảnh chung với lớp/môn -> bỏ qua sớm.

        assign = model.NewBoolVar(f"assign_{class_id}_{subject_id}_{teacher_id}")
        assign_vars.append(assign)
        state.hint_vars.append(assign)

        # Tạo biến xếp tiết trên các khung giờ mà cả GV, lớp và môn đều rảnh.
        teach_vars = []
        for slot in free_slots:
            teach = model.NewBoolVar(f"teach_{class_id}_{subject_id}_{teacher_id}_{slot['id']}")
            teach_vars.append(teach)
            state.hint_vars.append(teach)
            _record_lesson(state, teach, class_id, subject_id, teacher_id, slot)

        # Nếu assign == 1 -> dạy đúng `periods` tiết; nếu assign == 0 -> dạy 0 tiết.
        model.Add(sum(teach_vars) == periods * assign)

        # Cộng trực tiếp `periods * assign` vào tải tuần của GV (nhanh hơn nhiều so với cộng từng tiết).
        state.weekly_load_of[teacher_id].append(periods * assign)

    # Cặp (lớp, môn) phải có đúng 1 giáo viên phụ trách.
    _require_exact_sum(state, assign_vars, 1, demand_tag)


# ---- (1b) Môn học có quy tắc chia cụm tiết liền nhau ----

def _count_block_types(rule: BlockRule) -> tuple[int, dict]:
    """Đếm số cụm cần xếp theo từng loại `(cỡ cụm, nhóm GV)`.

    Ví dụ: `sizes = [2, 1, 1, 1]`, `groups = [[0], [1, 2]]`
      - Cụm 0 (cỡ 2) thuộc nhóm 0
      - Cụm 1, 2 (cỡ 1) thuộc nhóm 1 (cùng 1 GV, khác GV nhóm 0)
      - Cụm 3 (cỡ 1) là cụm tự do (`None`, GV nào dạy cũng được)
    -> Trả về: `(2 nhóm, {(2, 0): 1, (1, 1): 2, (1, None): 1})`.
    Gộp các cụm giống hệt nhau về `(cỡ, nhóm)` giúp giảm số biến trùng lặp trong CP-SAT.
    """
    groups = [indices for indices in rule.groups if indices]

    group_of_block = {}
    for group_id, block_indices in enumerate(groups):
        for block_index in block_indices:
            group_of_block[block_index] = group_id

    counts = {}
    for block_index, size in enumerate(rule.sizes):
        group_id = group_of_block.get(block_index)  # None nếu cụm tự do
        key = (size, group_id)
        counts[key] = counts.get(key, 0) + 1

    return len(groups), counts


def _add_block_distribution(
    model: cp_model.CpModel,
    sessions: list[list[dict]],
    distribution: str,
    blocks_by_day: dict,
    blocks_by_session: dict,
    blocks_covering_slot: dict,
    blocks_starting_at_slot: dict,
):
    """Ràng buộc cách rải các cụm của cùng một cặp (lớp, môn) trong tuần."""
    if distribution == "different_days":
        # Mỗi ngày chỉ được xếp tối đa 1 cụm.
        for block_list in blocks_by_day.values():
            if len(block_list) > 1:
                model.AddAtMostOne(block_list)

    elif distribution == "different_sessions":
        # Mỗi buổi (sáng / chiều) chỉ được xếp tối đa 1 cụm.
        for block_list in blocks_by_session.values():
            if len(block_list) > 1:
                model.AddAtMostOne(block_list)

    elif distribution == "same_session":
        # Được học cùng buổi nhưng 2 cụm không được đứng dính sát nhau:
        # nếu có cụm phủ tiết `prev_slot` thì không thể có cụm khác bắt đầu ngay ở `next_slot`.
        # (Hai danh sách này luôn rời nhau vì cụm phủ `prev_slot` không thể bắt đầu ở `next_slot`.)
        for session in sessions:
            for i in range(len(session) - 1):
                prev_slot = session[i]
                next_slot = session[i + 1]
                if next_slot["period"] != prev_slot["period"] + 1:
                    continue
                covering_prev = blocks_covering_slot[prev_slot["id"]]
                starting_next = blocks_starting_at_slot[next_slot["id"]]
                if covering_prev and starting_next:
                    model.AddAtMostOne(covering_prev + starting_next)


def _teacher_can_handle_group(
    teacher_id: str,
    group_items: list[tuple[int, int]],
    teacher_windows: dict,
    distribution: str,
) -> bool:
    """Kiểm tra nhanh GV có đủ cửa sổ/ngày/buổi hợp lệ để đảm nhận một nhóm cụm hay không."""
    bucket_index = 0 if distribution == "different_days" else 1 if distribution == "different_sessions" else None
    all_buckets = set()
    total_blocks = 0

    for size, required_count in group_items:
        windows = teacher_windows[teacher_id, size]
        if len(windows) < required_count:
            return False
        total_blocks += required_count
        if bucket_index is not None:
            buckets = {item[bucket_index] for item in windows}
            if len(buckets) < required_count:
                return False
            all_buckets |= buckets

    if bucket_index is not None and len(all_buckets) < total_blocks:
        return False
    return True


def _add_block_subject(state: _ModelState, data: PreparedData, class_id: str, subject_id: str, rule: BlockRule):
    """Mô hình cho 1 cặp (lớp, môn) có chia cụm tiết liền nhau (BlockRule)."""
    model = state.model
    teachers = data.eligible_teachers(class_id, subject_id)
    demand_tag = ("demand", (class_id, subject_id))
    group_count, block_counts = _count_block_types(rule)

    # Tìm trước mọi cửa sổ tiết liên tiếp hợp lệ cho từng (GV, cỡ cụm) để lọc sớm GV không đủ sức chứa.
    unique_sizes = sorted({size for size, _ in block_counts})
    teacher_windows = {}  # (teacher_id, size) -> [(day_key, session_key, window), ...]
    for teacher_id in teachers:
        free_slot_ids = {slot["id"] for slot in data.common_free_slots(class_id, subject_id, teacher_id)}
        for size in unique_sizes:
            found = []
            for session in state.sessions:
                day_key = _day_key(session[0])
                session_key = _session_key(session[0])
                for window in _find_consecutive_windows(session, size, free_slot_ids):
                    found.append((day_key, session_key, window))
            teacher_windows[teacher_id, size] = found

    # Bước A: Chọn giáo viên phụ trách cho từng nhóm cụm (chỉ tạo biến cho GV đủ điều kiện).
    group_teacher = {}  # (group_id, teacher_id) -> biến 0/1
    group_teachers = {}  # group_id -> [teacher_id hợp lệ]
    for group_id in range(group_count):
        group_items = [(size, count) for (size, g), count in block_counts.items() if g == group_id]
        eligible_for_group = [
            teacher_id for teacher_id in teachers
            if _teacher_can_handle_group(teacher_id, group_items, teacher_windows, rule.distribution)
        ]
        group_teachers[group_id] = eligible_for_group

        vars_in_group = []
        for teacher_id in eligible_for_group:
            var = model.NewBoolVar(f"grp_{class_id}_{subject_id}_{group_id}_{teacher_id}")
            group_teacher[group_id, teacher_id] = var
            vars_in_group.append(var)
            state.hint_vars.append(var)
        # Mỗi nhóm phải có đúng 1 giáo viên phụ trách.
        _require_exact_sum(state, vars_in_group, 1, demand_tag)

    # Nếu có từ 2 nhóm trở lên, mỗi giáo viên chỉ được phụ trách tối đa 1 nhóm (khác GV nhau).
    if group_count > 1:
        for teacher_id in teachers:
            groups_of_teacher = [
                group_teacher[g, teacher_id] for g in range(group_count) if (g, teacher_id) in group_teacher
            ]
            if len(groups_of_teacher) > 1:
                model.AddAtMostOne(groups_of_teacher)

    # Bước B: Tạo biến đặt cụm trên mọi cửa sổ tiết liên tiếp hợp lệ.
    placed_blocks = defaultdict(list)         # (size, group_id, teacher_id) -> [biến đặt cụm]
    blocks_by_day = defaultdict(list)         # day_key -> [biến đặt cụm]
    blocks_by_session = defaultdict(list)     # session_key -> [biến đặt cụm]
    blocks_covering_slot = defaultdict(list)  # slot_id -> [biến phủ qua slot này]
    blocks_starting_at_slot = defaultdict(list)

    for size, group_id in block_counts:
        candidate_teachers = teachers if group_id is None else group_teachers[group_id]
        for teacher_id in candidate_teachers:
            for day_key, session_key, window in teacher_windows[teacher_id, size]:
                start_slot_id = window[0]["id"]
                use_block = model.NewBoolVar(
                    f"blk_{class_id}_{subject_id}_{teacher_id}_{start_slot_id}_{size}_{group_id}"
                )
                state.hint_vars.append(use_block)
                placed_blocks[size, group_id, teacher_id].append(use_block)

                if rule.distribution:
                    blocks_by_day[day_key].append(use_block)
                    blocks_by_session[session_key].append(use_block)
                    blocks_starting_at_slot[start_slot_id].append(use_block)
                    for slot in window:
                        blocks_covering_slot[slot["id"]].append(use_block)

                # Một biến `use_block == 1` sẽ chiếm toàn bộ các tiết nằm trong cửa sổ `window`.
                for slot in window:
                    _record_lesson(state, use_block, class_id, subject_id, teacher_id, slot)

    # Bước C: Ràng buộc đủ số lượng cụm cho từng loại (cỡ, nhóm) và cộng tải tuần của GV.
    for (size, group_id), required_count in block_counts.items():
        if group_id is not None:
            # Cụm thuộc nhóm: giáo viên phụ trách nhóm đó phải dạy đủ `required_count` cụm.
            for teacher_id in group_teachers[group_id]:
                assign = group_teacher[group_id, teacher_id]
                teacher_blocks = placed_blocks[size, group_id, teacher_id]
                model.Add(sum(teacher_blocks) == required_count * assign)
                state.weekly_load_of[teacher_id].append(size * required_count * assign)
        else:
            # Cụm tự do: tổng số cụm do mọi giáo viên dạy cộng lại phải bằng `required_count`.
            all_free_blocks = []
            for teacher_id in teachers:
                teacher_blocks = placed_blocks[size, None, teacher_id]
                if teacher_blocks:
                    all_free_blocks.extend(teacher_blocks)
                    state.weekly_load_of[teacher_id].append(size * sum(teacher_blocks))
            _require_exact_sum(state, all_free_blocks, required_count, demand_tag)

    # Bước D: Ràng buộc phân bổ cụm (khác ngày / khác buổi / không dính nhau).
    if rule.distribution and len(rule.sizes) > 1:
        _add_block_distribution(
            model,
            state.sessions,
            rule.distribution,
            blocks_by_day,
            blocks_by_session,
            blocks_covering_slot,
            blocks_starting_at_slot,
        )


# ---- (2) & (3) Không trùng giờ lớp và không trùng giờ giáo viên ----

def _add_no_overlap_constraints(state: _ModelState):
    """Đảm bảo không lớp nào học 2 môn cùng lúc và không giáo viên nào dạy 2 lớp cùng lúc."""
    model = state.model

    # (2) Tại mỗi khung giờ, một lớp chỉ học tối đa 1 môn.
    for lesson_vars in state.class_slot_vars.values():
        if len(lesson_vars) > 1:
            model.AddAtMostOne(lesson_vars)

    # (3) Tại mỗi khung giờ, một giáo viên chỉ dạy tối đa 1 lớp.
    #     - Nếu chỉ có đúng 1 biến khả dĩ -> dùng trực tiếp làm `busy`, không cần tạo biến bọc ngoài.
    #     - Nếu có >= 2 biến -> `AddExactlyOne([busy.Not(), *lesson_vars])` tương đương `busy == sum(lesson_vars)`
    #       (vừa cấm trùng giờ <= 1, vừa đồng bộ biến 0/1 `busy` trực tiếp trên SAT engine).
    for (teacher_id, slot_id), lesson_vars in state.teacher_slot_vars.items():
        if len(lesson_vars) == 1:
            state.teacher_busy_at[teacher_id, slot_id] = lesson_vars[0]
        else:
            busy = model.NewBoolVar(f"busy_{teacher_id}_{slot_id}")
            model.AddExactlyOne([busy.Not(), *lesson_vars])
            state.teacher_busy_at[teacher_id, slot_id] = busy


# ---- (4) Định mức tiết/tuần của giáo viên ----

def _add_weekly_limit_constraints(state: _ModelState, data: PreparedData, limits: Limits):
    """Ràng buộc tổng số tiết dạy trong tuần của mỗi giáo viên nằm trong [min_week, max_week]."""
    if limits.min_week <= 0 and limits.max_week is None:
        return

    for teacher_id in data.all_teachers:
        weekly_load = sum(state.weekly_load_of[teacher_id])
        if limits.min_week > 0:
            c_min = state.model.Add(weekly_load >= limits.min_week)
            _attach_diagnosis_flag(state, c_min, ("weekly_min", teacher_id))
        if limits.max_week is not None:
            c_max = state.model.Add(weekly_load <= limits.max_week)
            _attach_diagnosis_flag(state, c_max, ("weekly_max", teacher_id))


# ---- (5) Định mức tiết/ngày của giáo viên ----

def _add_daily_limit_constraints(state: _ModelState, data: PreparedData, limits: Limits):
    """Mỗi ngày, một giáo viên hoặc nghỉ hẳn (0 tiết), hoặc dạy trong [min_day, max_day] tiết."""
    if limits.min_day <= 1 and limits.max_day is None:
        return

    day_of_slot = {}
    day_name_of = {}
    for slot in data.slots:
        key = _day_key(slot)
        day_of_slot[slot["id"]] = key
        day_name_of[key] = slot["weekday"]

    # Gom các biến `busy` của từng giáo viên theo từng ngày.
    busy_by_teacher_day = defaultdict(list)
    for (teacher_id, slot_id), busy_var in state.teacher_busy_at.items():
        day_key = day_of_slot[slot_id]
        busy_by_teacher_day[teacher_id, day_key].append(busy_var)

    for (teacher_id, day_key), busy_vars in busy_by_teacher_day.items():
        max_possible = len(busy_vars)
        if limits.max_day is not None:
            max_today = min(max_possible, limits.max_day)
        else:
            max_today = max_possible

        daily_load = sum(busy_vars)
        tag = ("daily", teacher_id, day_name_of[day_key])

        if max_today == 0 or max_today < limits.min_day:
            # Không đủ khung giờ để đạt mức tối thiểu (hoặc tối đa = 0) -> buộc nghỉ ngày này.
            _attach_diagnosis_flag(state, state.model.Add(daily_load == 0), tag)
        elif limits.min_day > 1:
            # Nếu min_day > 1, dùng biến 0/1 `works_today`:
            #   works_today = 0 -> 0 <= daily_load <= 0 (nghỉ hẳn cả ngày)
            #   works_today = 1 -> min_day <= daily_load <= max_today (có đi dạy)
            works_today = state.model.NewBoolVar(f"work_{teacher_id}_{day_key}")
            state.hint_vars.append(works_today)
            _attach_diagnosis_flag(state, state.model.Add(daily_load >= limits.min_day * works_today), tag)
            _attach_diagnosis_flag(state, state.model.Add(daily_load <= max_today * works_today), tag)
        elif limits.max_day is not None:
            # Nếu min_day <= 1 thì cứ dạy là đã >= 1 tiết rồi, chỉ cần chặn cận trên.
            _attach_diagnosis_flag(state, state.model.Add(daily_load <= max_today), tag)


def _build_model(data: PreparedData, limits: Limits, block_rules: dict, assumptions=None) -> _ModelState:
    """Dựng toàn bộ mô hình CP-SAT gồm 5 nhóm ràng buộc cứng."""
    state = _ModelState(data.slots, assumptions=assumptions)

    # Nhóm 1: Đủ tiết & đúng giáo viên cho từng cặp (Lớp, Môn)
    for (class_id, subject_id), periods in sorted(data.demands.items()):
        rule = block_rules.get((class_id, subject_id))
        if rule is None:
            _add_normal_subject(state, data, class_id, subject_id, periods)
        else:
            _add_block_subject(state, data, class_id, subject_id, rule)

    # Nhóm 2 & 3: Không trùng giờ lớp và không trùng giờ giáo viên
    _add_no_overlap_constraints(state)

    # Nhóm 4: Định mức tiết/tuần của giáo viên
    _add_weekly_limit_constraints(state, data, limits)

    # Nhóm 5: Định mức tiết/ngày của giáo viên
    _add_daily_limit_constraints(state, data, limits)

    return state


# ---- Pha 2: Hàm mục tiêu giảm tiết trống xen kẽ và buổi 1 tiết ----

def _add_gap_objective(state: _ModelState, data: PreparedData) -> list[cp_model.LinearExpr]:
    """Thêm hàm mục tiêu giảm tổng (tiết trống xen kẽ + buổi 1 tiết) của giáo viên.

    1. Tiết trống xen kẽ trong từng buổi — chuỗi prefix/suffix tuyến tính 1 chiều (`>=`):
         - `has_before[i] >= busy[i - 1]` và `has_before[i] >= has_before[i - 1]`
         - `has_after[i]  >= busy[i + 1]` và `has_after[i]  >= has_after[i + 1]`
         - `gap[i] >= has_before[i] + has_after[i] - busy[i] - 1`
    2. Buổi chỉ dạy đúng 1 tiết (cũng bao trùm trường hợp cả ngày chỉ dạy 1 tiết lẻ):
         - Nếu buổi có >= 2 tiết khả dĩ: `works >= busy[k]` và `is_single >= 2 * works - sum(busy)`.
           Khi tổng tiết = 0 -> 0; tổng tiết = 1 -> buộc is_single = 1; tổng tiết >= 2 -> 0.
         - Nếu buổi chỉ có đúng 1 tiết khả dĩ `b`: bản thân `b` chính là biến chỉ thị buổi 1 tiết.
    """
    model = state.model
    penalty_vars = []

    for teacher_id in sorted(data.teacher_free_slots):
        free_slot_ids = {slot["id"] for slot in data.teacher_free_slots[teacher_id]}

        for session_idx, session in enumerate(state.sessions):
            busy_list = [state.teacher_busy_at.get((teacher_id, slot["id"])) for slot in session]
            active_busy = [var for var in busy_list if var is not None]
            if not active_busy:
                continue

            # (a) Phạt buổi chỉ dạy đúng 1 tiết lẻ.
            if len(active_busy) == 1:
                penalty_vars.append(active_busy[0])
            else:
                works = model.NewBoolVar(f"sess_work_{teacher_id}_{session_idx}")
                for var in active_busy:
                    model.Add(works >= var)
                is_single = model.NewBoolVar(f"sess_single_{teacher_id}_{session_idx}")
                model.Add(is_single >= 2 * works - sum(active_busy))
                penalty_vars.append(is_single)

            # (b) Phạt tiết trống xen kẽ trong buổi (chỉ xét tiết giữa không thuộc GV_Ban).
            session_len = len(session)
            if session_len < 3:
                continue

            free_middle = [i for i in range(1, session_len - 1) if session[i]["id"] in free_slot_ids]
            if not free_middle:
                continue

            # Chuỗi tiền tố: has_before[i] == 1 nếu có ít nhất 1 tiết dạy trong 0..i-1.
            has_before = {}
            prev = None
            for i in range(1, free_middle[-1] + 1):
                b = busy_list[i - 1]
                if prev is None:
                    curr = b
                elif b is None:
                    curr = prev
                else:
                    curr = model.NewBoolVar(f"before_{teacher_id}_{session[i]['id']}")
                    model.Add(curr >= prev)
                    model.Add(curr >= b)
                has_before[i] = curr
                prev = curr

            # Chuỗi hậu tố: has_after[i] == 1 nếu có ít nhất 1 tiết dạy trong i+1..session_len-1.
            has_after = {}
            nxt = None
            for i in range(session_len - 2, free_middle[0] - 1, -1):
                b = busy_list[i + 1]
                if nxt is None:
                    curr = b
                elif b is None:
                    curr = nxt
                else:
                    curr = model.NewBoolVar(f"after_{teacher_id}_{session[i]['id']}")
                    model.Add(curr >= nxt)
                    model.Add(curr >= b)
                has_after[i] = curr
                nxt = curr

            for i in free_middle:
                before_var = has_before[i]
                after_var = has_after[i]
                if before_var is None or after_var is None:
                    continue
                busy_at_i = busy_list[i] if busy_list[i] is not None else 0
                gap = model.NewBoolVar(f"gap_{teacher_id}_{session[i]['id']}")
                model.Add(gap >= before_var + after_var - busy_at_i - 1)
                penalty_vars.append(gap)

    model.Minimize(sum(penalty_vars))
    return penalty_vars


# ===========================================================================
# PHẦN 3: CHẠY BỘ GIẢI, CHẨN ĐOÁN VÔ NGHIỆM & ĐỌC KẾT QUẢ
# ===========================================================================

def _create_solver(time_limit: float, workers: int) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = int(workers)
    return solver


def _find_conflict(data: PreparedData, limits: Limits, block_rules: dict, time_limit: float) -> list:
    """Chạy lại mô hình với cờ bật/tắt để khoanh vùng các yêu cầu đang mâu thuẫn nhau."""
    deadline = monotonic() + min(15.0, time_limit)
    assumptions = {}
    state = _build_model(data, limits, block_rules, assumptions=assumptions)

    remaining = deadline - monotonic()
    if remaining <= 0:
        return []

    # Chạy 1 luồng để CP-SAT trích xuất tập nguyên nhân vô nghiệm (UNSAT core) chính xác.
    solver = _create_solver(remaining, workers=1)
    if solver.Solve(state.model) != cp_model.INFEASIBLE:
        return []

    conflict_var_ids = set(solver.SufficientAssumptionsForInfeasibility())
    conflicts = []
    for tag, flag_var in assumptions.items():
        if flag_var.Index() in conflict_var_ids:
            conflicts.append(tag)
    return conflicts


def _run_phase2_optimize(
    state: _ModelState,
    data: PreparedData,
    phase1_solver: cp_model.CpSolver,
    phase1_penalty: int,
    deadline: float,
    workers: int,
):
    """Pha 2: tối ưu giảm tiết trống xen kẽ và buổi 1 tiết, lấy lịch Pha 1 làm gợi ý ban đầu."""
    penalty_vars = _add_gap_objective(state, data)
    # Chỉ chấp nhận lời giải có tổng điểm phạt <= lịch Pha 1 đã tìm được.
    state.model.Add(sum(penalty_vars) <= phase1_penalty)

    # Gợi ý lời giải Pha 1 để bộ giải bắt đầu ngay từ lịch hợp lệ sẵn có.
    for var in state.hint_vars:
        state.model.AddHint(var, phase1_solver.Value(var))

    remaining = deadline - monotonic()
    if remaining <= 0:
        return None, 0

    optimizer = _create_solver(remaining, workers)
    status = optimizer.Solve(state.model)
    if status not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return None, 0

    # Cận dưới tốt nhất bộ giải chứng minh được (làm tròn lên thành số nguyên >= 0).
    lower_bound = max(0, ceil(optimizer.BestObjectiveBound() - 1e-6))
    return optimizer, lower_bound


def _extract_schedule(solver: cp_model.CpSolver, lessons: list[LessonVar], names: Names) -> list[dict]:
    """Đọc các biến bằng 1 thành danh sách tiết học, sắp theo thứ - buổi - tiết - lớp."""
    chosen = []
    for lesson in lessons:
        if solver.Value(lesson.var) == 1:
            chosen.append(lesson)
    chosen.sort(key=lambda item: (slot_sort_key(item.slot), item.class_id))

    schedule = []
    for lesson in chosen:
        schedule.append({
            "class": names.class_(lesson.class_id),
            "subject": names.subject(lesson.subject_id),
            "teacher": names.teacher(lesson.teacher_id),
            "weekday": lesson.slot["weekday"],
            "session": lesson.slot["session"],
            "period": lesson.slot["period"],
            "class_id": lesson.class_id,
            "teacher_id": lesson.teacher_id,
            "slot_id": lesson.slot["id"],
        })
    return schedule


def _find_teacher_gaps(schedule: list[dict], data: PreparedData) -> dict:
    """Tìm danh sách các khung giờ là tiết trống xen kẽ của từng giáo viên trong lịch đã xếp."""
    taught_periods = defaultdict(set)
    for row in schedule:
        taught_periods[row["teacher_id"], _session_key(row)].add(row["period"])

    free_ids_by_teacher = {}
    for teacher_id, free_slots in data.teacher_free_slots.items():
        free_ids_by_teacher[teacher_id] = {slot["id"] for slot in free_slots}

    gaps = defaultdict(list)
    for session in _group_slots_by_session(data.slots):
        session_key = _session_key(session[0])
        for teacher_id, free_ids in free_ids_by_teacher.items():
            taught = taught_periods.get((teacher_id, session_key))
            if not taught:
                continue
            first_period = min(taught)
            last_period = max(taught)
            for slot in session:
                is_between = first_period < slot["period"] < last_period
                is_not_taught = slot["period"] not in taught
                is_teacher_free = slot["id"] in free_ids
                if is_between and is_not_taught and is_teacher_free:
                    gaps[teacher_id].append(slot)
    return gaps


def _find_single_period_sessions(schedule: list[dict]) -> dict:
    """Tìm các buổi mà giáo viên chỉ dạy đúng 1 tiết lẻ."""
    rows_by_session = defaultdict(list)
    for row in schedule:
        rows_by_session[row["teacher_id"], _session_key(row)].append(row)

    singles = defaultdict(list)
    for (teacher_id, _), rows in rows_by_session.items():
        if len(rows) == 1:
            singles[teacher_id].append(rows[0])
    return singles


def _summarize_teacher_loads(schedule: list[dict], data: PreparedData, names: Names, gaps: dict) -> list[dict]:
    """Thống kê tổng số tiết, số tiết từng môn và số tiết trống xen kẽ của từng giáo viên."""
    total_periods = Counter()
    subject_periods = defaultdict(Counter)
    for row in schedule:
        teacher_id = row["teacher_id"]
        total_periods[teacher_id] += 1
        subject_periods[teacher_id][row["subject"]] += 1

    summary = []
    for teacher_id in data.all_teachers:
        summary.append({
            "teacher_id": teacher_id,
            "teacher": names.teacher(teacher_id),
            "periods": total_periods[teacher_id],
            "gaps": len(gaps[teacher_id]),
            "subject_periods": dict(subject_periods[teacher_id]),
        })
    return summary


def _resolve_workers(workers: int | None) -> int:
    cpu_count = os.cpu_count()
    resolved = (cpu_count or 1) if workers is None else int(workers)
    logging.getLogger("uvicorn.error").info(
        "CP-SAT | CPU logic=%s | workers=%s",
        cpu_count if cpu_count is not None else "không xác định",
        "tự động" if resolved == 0 else resolved,
    )
    return resolved


# ===========================================================================
# PHẦN 4: HÀM CHÍNH
# ===========================================================================

def solve_timetable(
    *,
    demands,                                # {(class_id, subject_id): số tiết/tuần}  (NhuCau)
    teacher_subjects,                       # {(teacher_id, subject_id)}               (GV_Mon)
    slots,                                  # [{"id", "weekday", "session", "period"}] (KhungGio)
    teacher_busy=(),                        # {(teacher_id, weekday, session, period)} (GV_Ban)
    class_busy=(),                          # {(class_id, weekday, session, period)}   (Lop_Ban)
    subject_busy=(),                        # {(subject_id, weekday, session, period)} (Mon_Ban)
    teacher_subject_excluded_classes=None,  # {(teacher_id, subject_id): {class_id}}   (GV_Mon)
    teacher_names,
    class_names,
    subject_names,
    min_periods=0,                          # số tiết tối thiểu / tuần của mỗi GV
    max_periods=None,                       # số tiết tối đa / tuần của mỗi GV
    min_daily_periods=0,                    # số tiết tối thiểu mỗi ngày có dạy
    max_daily_periods=None,                 # số tiết tối đa mỗi ngày
    block_rules=None,                       # {(class_id, subject_id): (sizes, distribution[, groups])}
    objective_mode=1,                       # 0: chỉ tìm lịch hợp lệ | 1: giảm tiết trống xen kẽ
    time_limit=30.0,
    workers=None,
) -> dict:
    objective_mode = 1 if objective_mode else 0
    deadline = monotonic() + time_limit

    # Bước 1: Chuẩn hóa dữ liệu đầu vào
    parsed_rules = {}
    for pair, rule in (block_rules or {}).items():
        parsed_rules[pair] = BlockRule(*rule)

    positive_demands = {key: periods for key, periods in demands.items() if periods > 0}
    data = _prepare_data(
        positive_demands, teacher_subjects, slots, teacher_busy, class_busy,
        teacher_names, teacher_subject_excluded_classes, subject_busy,
    )
    names = Names(teacher_names, class_names, subject_names)
    limits = Limits(min_periods, max_periods, min_daily_periods, max_daily_periods)

    # Bước 2: Kiểm tra nhanh các lỗi hiển nhiên trước khi dựng mô hình
    input_error = diagnostics.check_input(data, parsed_rules, limits, names)
    if input_error:
        return input_error

    # Bước 3: Dựng mô hình và giải Pha 1 (tìm lịch hợp lệ thỏa mọi ràng buộc cứng)
    state = _build_model(data, limits, parsed_rules)
    remaining = deadline - monotonic()
    if remaining <= 0:
        return diagnostics.timeout_result(time_limit)

    num_workers = _resolve_workers(workers)
    phase1_solver = _create_solver(remaining, num_workers)
    status = phase1_solver.Solve(state.model)

    if status == cp_model.INFEASIBLE:
        remaining = deadline - monotonic()
        conflicts = _find_conflict(data, limits, parsed_rules, remaining) if remaining > 0 else []
        return diagnostics.infeasible_result(conflicts, data, parsed_rules, limits, names)
    if status == cp_model.MODEL_INVALID:
        return diagnostics.model_error()
    if status == cp_model.UNKNOWN:
        return diagnostics.timeout_result(time_limit)

    # Bước 4: Đọc lịch từ Pha 1
    schedule = _extract_schedule(phase1_solver, state.lessons, names)
    gaps = _find_teacher_gaps(schedule, data)
    single_sessions = _find_single_period_sessions(schedule)
    gap_count = sum(len(slot_list) for slot_list in gaps.values())
    single_session_count = sum(len(rows) for rows in single_sessions.values())
    penalty_count = gap_count + single_session_count
    lower_bound = 0

    # Bước 5: Giải Pha 2 nếu người dùng bật tối ưu giảm tiết trống xen kẽ và buổi 1 tiết
    if objective_mode == 1 and penalty_count > 0 and monotonic() < deadline:
        optimizer, lower_bound = _run_phase2_optimize(
            state, data, phase1_solver, penalty_count, deadline, num_workers,
        )
        if optimizer is not None:
            schedule = _extract_schedule(optimizer, state.lessons, names)
            gaps = _find_teacher_gaps(schedule, data)
            single_sessions = _find_single_period_sessions(schedule)
            gap_count = sum(len(slot_list) for slot_list in gaps.values())
            single_session_count = sum(len(rows) for rows in single_sessions.values())
            penalty_count = gap_count + single_session_count

    # Bước 6: Tổng hợp thống kê và thông báo kết quả
    teacher_loads = _summarize_teacher_loads(schedule, data, names, gaps)
    is_optimal = (objective_mode == 1) and (penalty_count == lower_bound)
    unproven_bound = lower_bound if (objective_mode == 1 and not is_optimal) else None

    message, warnings = diagnostics.describe_schedule(
        len(schedule), teacher_loads, gaps, unproven_bound, single_sessions=single_sessions,
    )
    if objective_mode == 0:
        message += " Lịch đáp ứng các ràng buộc bắt buộc."
    elif not is_optimal:
        message += " Đây là lịch tốt nhất bộ giải tìm được trong thời gian đã cấp."

    return {
        "status": "optimal" if is_optimal else "feasible",
        "objective_mode": objective_mode,
        "message": message,
        "schedule": schedule,
        "teacher_loads": teacher_loads,
        "warnings": warnings,
    }
