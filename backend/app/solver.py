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
       - Pha 2 (nếu bật tối ưu): giảm tổng số tiết trống xen kẽ và số buổi dạy 1 tiết lẻ
                trong từng buổi của giáo viên.
  4. Đọc kết quả ra danh sách tiết học và bảng thống kê cho từng giáo viên.
"""
import logging
import os
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from threading import Lock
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
    teacher_free_slots: dict    # {teacher_id: [slot, ...]} — khung GV không bận (teacher_unavailable_slots)
    class_blocked_slots: dict   # {class_id: {slot_id, ...}} — khung lớp bận (class_unavailable_slots)
    subject_blocked_slots: dict # {subject_id: {slot_id, ...}} — khung môn cấm (subject_unavailable_slots)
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

    # 3. Lọc khung giờ rảnh của giáo viên và khung giờ bị chặn của lớp, môn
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
    Ở chế độ chẩn đoán, vẫn luôn giữ `sum(variables) <= target` để khi tắt cờ của yêu cầu này,
    bộ giải chỉ được phép xếp thiếu (bỏ qua) chứ không được xếp dư sang tiết khác.
    """
    if state.assumptions is not None:
        state.model.Add(sum(variables) <= target)
    constraint = state.model.Add(sum(variables) == target)
    _attach_diagnosis_flag(state, constraint, tag)


def _record_lesson(state: _ModelState, var, class_id: str, subject_id: str, teacher_id: str, slot: dict):
    """Đăng ký cùng một biến công tắc 0/1 `var` vào cả 3 cấu trúc dùng chung:
      1. `state.lessons`           : danh sách phẳng để đọc lịch sau khi giải.
      2. `state.class_slot_vars`   : góc nhìn theo Lớp (chặn 1 lớp học >= 2 môn cùng tiết).
      3. `state.teacher_slot_vars` : góc nhìn theo Giáo viên (chặn 1 GV dạy >= 2 lớp cùng tiết).
    Vì 2 góc nhìn trỏ chung vào 1 biến duy nhất nên lịch lớp và lịch giáo viên luôn khớp tuyệt đối.
    """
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

    Mọi cụm đều bắt buộc thuộc đúng một nhóm giáo viên (không có cụm tự do).
    Ví dụ: `sizes = [2, 1, 1]`, `groups = [[0], [1, 2]]`
      - Cụm 0 (cỡ 2) thuộc nhóm 0
      - Cụm 1, 2 (cỡ 1) thuộc nhóm 1 (cùng 1 GV, khác GV nhóm 0)
    -> Trả về: `(2 nhóm, {(2, 0): 1, (1, 1): 2})`.
    Gộp các cụm giống hệt nhau về `(cỡ, nhóm)` giúp giảm số biến trùng lặp trong CP-SAT.
    """
    counts = {}
    for group_id, block_indices in enumerate(rule.groups):
        for block_index in block_indices:
            key = (rule.sizes[block_index], group_id)
            counts[key] = counts.get(key, 0) + 1

    return len(rule.groups), counts


def _add_block_distribution(model: cp_model.CpModel, blocks_by_bucket: dict):
    """Ràng buộc rải cụm: mỗi ngày (`different_days`) hoặc mỗi buổi (`different_sessions`) tối đa 1 cụm."""
    for block_list in blocks_by_bucket.values():
        if len(block_list) > 1:
            model.AddAtMostOne(block_list)


def _teacher_can_handle_group(
    teacher_id: str,
    group_items: list[tuple[int, int]],
    teacher_windows: dict,
    distribution: str,
) -> bool:
    """Kiểm tra nhanh GV có đủ ngày/buổi hợp lệ để đảm nhận một nhóm cụm hay không.

    Vì mọi ngày/buổi có cửa sổ dài `s` đều chứa được cửa sổ ngắn hơn (`B_lớn ⊆ B_nhỏ`),
    duyệt từ cỡ lớn xuống nhỏ và kiểm tra `len(buckets) >= tổng số cụm cỡ >= size`
    là điều kiện cần và đủ cho sức chứa ngày/buổi của riêng nhóm này.
    """
    bucket_index = 0 if distribution == "different_days" else 1
    total_blocks = 0

    for size, required_count in sorted(group_items, reverse=True):
        total_blocks += required_count
        buckets = {item[bucket_index] for item in teacher_windows[teacher_id, size]}
        if len(buckets) < total_blocks:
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
    group_assign_var = {}            # (group_id, teacher_id) -> biến 0/1: GV này có phụ trách nhóm này không
    eligible_teachers_by_group = {}  # group_id -> [teacher_id đủ điều kiện dạy nhóm này]
    for group_id in range(group_count):
        group_items = [(size, count) for (size, g), count in block_counts.items() if g == group_id]
        eligible = [
            teacher_id for teacher_id in teachers
            if _teacher_can_handle_group(teacher_id, group_items, teacher_windows, rule.distribution)
        ]
        eligible_teachers_by_group[group_id] = eligible

        assign_vars = []
        for teacher_id in eligible:
            assign = model.NewBoolVar(f"grp_{class_id}_{subject_id}_{group_id}_{teacher_id}")
            group_assign_var[group_id, teacher_id] = assign
            assign_vars.append(assign)
            state.hint_vars.append(assign)
        # Mỗi nhóm phải có đúng 1 giáo viên phụ trách.
        _require_exact_sum(state, assign_vars, 1, demand_tag)

    # Nếu có từ 2 nhóm trở lên, mỗi giáo viên chỉ được phụ trách tối đa 1 nhóm (khác GV nhau).
    if group_count > 1:
        for teacher_id in teachers:
            teacher_group_vars = [
                group_assign_var[g, teacher_id] for g in range(group_count) if (g, teacher_id) in group_assign_var
            ]
            if len(teacher_group_vars) > 1:
                model.AddAtMostOne(teacher_group_vars)

    # Bước B: Tạo biến đặt cụm trên mọi cửa sổ tiết liên tiếp hợp lệ.
    placed_blocks = defaultdict(list)    # (size, group_id, teacher_id) -> [biến đặt cụm]
    blocks_by_bucket = defaultdict(list) # day_key hoặc session_key -> [biến đặt cụm]

    for size, group_id in block_counts:
        for teacher_id in eligible_teachers_by_group[group_id]:
            for day_key, session_key, window in teacher_windows[teacher_id, size]:
                start_slot_id = window[0]["id"]
                use_block = model.NewBoolVar(
                    f"blk_{class_id}_{subject_id}_{teacher_id}_{start_slot_id}_{size}_{group_id}"
                )
                state.hint_vars.append(use_block)
                placed_blocks[size, group_id, teacher_id].append(use_block)

                if len(rule.sizes) > 1:
                    bucket_key = day_key if rule.distribution == "different_days" else session_key
                    blocks_by_bucket[bucket_key].append(use_block)

                # Một biến `use_block == 1` sẽ chiếm toàn bộ các tiết nằm trong cửa sổ `window`.
                for slot in window:
                    _record_lesson(state, use_block, class_id, subject_id, teacher_id, slot)

    # Bước C: Ràng buộc đủ số lượng cụm cho từng loại (cỡ, nhóm) và cộng tải tuần của GV.
    for (size, group_id), required_count in block_counts.items():
        # Giáo viên phụ trách nhóm `group_id` phải dạy đúng `required_count` cụm cỡ `size`.
        for teacher_id in eligible_teachers_by_group[group_id]:
            assign = group_assign_var[group_id, teacher_id]
            teacher_blocks = placed_blocks[size, group_id, teacher_id]
            model.Add(sum(teacher_blocks) == required_count * assign)
            state.weekly_load_of[teacher_id].append(size * required_count * assign)

    # Bước D: Ràng buộc phân bổ cụm (khác ngày / khác buổi).
    if len(rule.sizes) > 1:
        _add_block_distribution(model, blocks_by_bucket)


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
            state.hint_vars.append(busy)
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
        elif limits.max_day is not None and max_possible > limits.max_day:
            # Nếu min_day <= 1 thì tập giá trị {0, 1, ..., max_today} liền mạch (không cần biến `works_today`);
            # chỉ cần đặt chặn trên khi số tiết khả dĩ trong ngày thực sự vượt quá `max_day`.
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
    """Thêm hàm mục tiêu Pha 2: cực tiểu hóa tổng (buổi dạy 1 tiết lẻ + tiết trống xen kẽ).

    Cả hai tiêu chí đều dùng kỹ thuật ép 1 chiều (half-reification): chỉ ép biến phạt == 1
    khi xảy ra vi phạm; khi không vi phạm, `model.Minimize(sum(penalty_vars))` tự kéo về 0.

    (a) Buổi chỉ dạy đúng 1 tiết lẻ (`is_single`, bao trùm cả trường hợp cả ngày dạy 1 tiết):
         - Nếu buổi chỉ có đúng 1 tiết khả dĩ `b`: bản thân `b` chính là biến phạt buổi 1 tiết.
         - Nếu buổi có >= 2 tiết khả dĩ: tạo biến `works` (có dạy ít nhất 1 tiết trong buổi) với
           `AddImplication(var, works)` cho từng tiết, rồi ép `sum(active_busy) + is_single >= 2 * works`:
             * tổng = 0 -> nếu `works == 1` thì `0 + is_single >= 2` vô lý => buộc `works == 0`, `is_single -> 0`.
             * tổng = 1 -> `works == 1` => `1 + is_single >= 2` => buộc `is_single == 1` (bị phạt).
             * tổng >= 2 -> vế trái đã >= 2 => `is_single` tự về 0.
    (b) Tiết trống xen kẽ trong buổi (`gap`, chỉ tính trên tiết giữa buổi mà GV không tự báo bận):
         - Chuỗi tiền tố `has_before[i]`: `busy[i - 1] => has_before[i]` và `has_before[i - 1] => has_before[i]`.
         - Chuỗi hậu tố `has_after[i]`: `busy[i + 1] => has_after[i]` và `has_after[i + 1] => has_after[i]`.
         - Mệnh đề chốt: `AddBoolOr([has_before[i].Not(), has_after[i].Not(), busy[i], gap[i]])`
           (nếu có dạy trước, có dạy sau và tiết `i` trống thì buộc `gap[i] == 1`).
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
                is_single = model.NewBoolVar(f"sess_single_{teacher_id}_{session_idx}")
                for var in active_busy:
                    model.AddImplication(var, works)  # có dạy tiết nào -> works = 1
                model.Add(sum(active_busy) + is_single >= 2 * works)
                penalty_vars.append(is_single)

            # (b) Phạt tiết trống xen kẽ trong buổi (chỉ xét tiết giữa không thuộc giờ bận GV).
            # Để xuất hiện tiết trống xen kẽ, buổi phải có >= 3 khung giờ và GV có >= 2 tiết khả dĩ.
            session_len = len(session)
            if len(active_busy) < 2 or session_len < 3:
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
                    model.AddImplication(prev, curr)
                    model.AddImplication(b, curr)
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
                    model.AddImplication(nxt, curr)
                    model.AddImplication(b, curr)
                has_after[i] = curr
                nxt = curr

            for i in free_middle:
                before_var = has_before[i]
                after_var = has_after[i]
                if before_var is None or after_var is None:
                    continue
                gap = model.NewBoolVar(f"gap_{teacher_id}_{session[i]['id']}")
                clause = [before_var.Not(), after_var.Not(), gap]
                if busy_list[i] is not None:
                    clause.append(busy_list[i])
                model.AddBoolOr(clause)
                penalty_vars.append(gap)

    model.Minimize(sum(penalty_vars))
    return penalty_vars


# ===========================================================================
# PHẦN 3: CHẠY BỘ GIẢI, CHẨN ĐOÁN VÔ NGHIỆM & ĐỌC KẾT QUẢ
# ===========================================================================

def _create_solver(time_limit: float, workers: int, log_callback=None) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = int(workers)
    if log_callback is not None:
        # Ghi trực tiếp tiến độ CP-SAT qua callback (không in ra stdout để tránh lẫn JSON).
        solver.parameters.log_search_progress = True
        solver.parameters.log_to_stdout = False
        solver.log_callback = log_callback
    return solver


def _make_log_callback(log_file):
    """Tạo callback ghi từng dòng log thô của CP-SAT (an toàn đa luồng, flush ngay)."""
    lock = Lock()

    def write_line(message: str) -> None:
        with lock:
            log_file.write(f"{message}\n")
            log_file.flush()

    return write_line


def _find_conflict(
    data: PreparedData,
    limits: Limits,
    block_rules: dict,
    time_limit: float,
    log_callback=None,
) -> list:
    """Chạy lại mô hình với cờ bật/tắt để khoanh vùng các yêu cầu đang mâu thuẫn nhau."""
    deadline = monotonic() + min(15.0, time_limit)
    assumptions = {}
    state = _build_model(data, limits, block_rules, assumptions=assumptions)

    remaining = deadline - monotonic()
    if remaining <= 0:
        return []

    # Chạy 1 luồng để CP-SAT trích xuất tập nguyên nhân vô nghiệm (UNSAT core) chính xác.
    solver = _create_solver(remaining, workers=1, log_callback=log_callback)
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
    log_callback=None,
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

    optimizer = _create_solver(remaining, workers, log_callback=log_callback)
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
    demands,                                # {(class_id, subject_id): số tiết/tuần}
    teacher_subjects,                       # {(teacher_id, subject_id)}
    slots,                                  # [{"id", "weekday", "session", "period"}]
    teacher_busy=(),                        # {(teacher_id, weekday, session, period)}
    class_busy=(),                          # {(class_id, weekday, session, period)}
    subject_busy=(),                        # {(subject_id, weekday, session, period)}
    teacher_subject_excluded_classes=None,  # {(teacher_id, subject_id): {class_id}}
    teacher_names,
    class_names,
    subject_names,
    min_periods=0,                          # số tiết tối thiểu / tuần của mỗi GV
    max_periods=None,                       # số tiết tối đa / tuần của mỗi GV
    min_daily_periods=0,                    # số tiết tối thiểu mỗi ngày có dạy
    max_daily_periods=None,                 # số tiết tối đa mỗi ngày
    block_rules=None,                       # {(class_id, subject_id): (sizes, distribution, teacher_groups)}
    objective_mode=1,                       # 0: chỉ tìm lịch hợp lệ | 1: giảm tiết trống xen kẽ và buổi 1 tiết
    time_limit=30.0,
    workers=None,
    log_path=None,                          # đường dẫn file ghi log thô CP-SAT (None = không ghi file)
) -> dict:
    objective_mode = 1 if objective_mode else 0
    deadline = monotonic() + time_limit

    with ExitStack() as stack:
        log_callback = None
        if log_path is not None:
            path = Path(log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            log_file = stack.enter_context(path.open("w", encoding="utf-8", newline="\n"))
            log_callback = _make_log_callback(log_file)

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
        limits = Limits(min_periods or 0, max_periods, min_daily_periods or 0, max_daily_periods)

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
        phase1_solver = _create_solver(remaining, num_workers, log_callback=log_callback)
        status = phase1_solver.Solve(state.model)

        if status == cp_model.INFEASIBLE:
            remaining = deadline - monotonic()
            conflicts = (
                _find_conflict(data, limits, parsed_rules, remaining, log_callback=log_callback)
                if remaining > 0 else []
            )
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
                log_callback=log_callback,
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
