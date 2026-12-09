"""Hàm nhỏ dùng chung: xử lý tên thứ/buổi tiếng Việt."""
import re
import unicodedata


def fold(text) -> str:
    """Chữ thường, bỏ dấu tiếng Việt: 'Thứ Hai' -> 'thu hai'."""
    value = str(text or "").strip().lower().replace("đ", "d")
    value = unicodedata.normalize("NFD", value)
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", value)


DAY_NAMES = {
    "thu hai": 0, "thu ba": 1, "thu tu": 2, "thu nam": 3,
    "thu sau": 4, "thu bay": 5, "chu nhat": 6, "cn": 6,
}
UNKNOWN_WEEKDAY_ORDER = 7  # Xếp sau Chủ nhật (6) khi không nhận diện được tên thứ


def weekday_index(label):
    """'Thứ Hai' -> 0 ... 'Chủ nhật' -> 6. Không nhận ra thì trả None."""
    text = fold(label)
    if text in DAY_NAMES:
        return DAY_NAMES[text]
    match = re.fullmatch(r"(?:thu|t)\s*([2-7])", text)  # 'Thu 2', 'T2'
    return int(match.group(1)) - 2 if match else None


def session_order(label) -> int:
    """Sáng = 0, Chiều = 1, khác = 2 (dùng để sắp xếp)."""
    text = fold(label)
    if "sang" in text:
        return 0
    if "chieu" in text:
        return 1
    return 2


def slot_sort_key(slot):
    """Sắp theo thứ (Thứ Hai=0..Chủ nhật=6, không rõ xếp cuối), buổi (sáng trước chiều), rồi số tiết."""
    day = weekday_index(slot["weekday"])
    return (UNKNOWN_WEEKDAY_ORDER if day is None else day, session_order(slot["session"]), slot["period"])


def natural_sort_key(value) -> tuple:
    """Sắp xếp tự nhiên theo chữ và số: 'TCH-2' đứng trước 'TCH-10'."""
    parts = re.split(r"(\d+)", str(value or ""))
    return tuple((0, int(part)) if part.isdigit() else (1, fold(part)) for part in parts)


def resolve_teacher_groups(sizes: list, same_teacher: bool, teacher_groups: list[list[int]] | None) -> list[list[int]]:
    """Chuẩn hóa nhóm giáo viên cho quy tắc cụm tiết (tương thích cấu hình cũ `same_teacher`)."""
    if teacher_groups is not None:
        return teacher_groups
    return [list(range(len(sizes)))] if same_teacher else []
