export const labels = {
  classes: "Lớp",
  subjects: "Môn học",
  teachers: "Giáo viên",
  teacher_subjects: "Môn giáo viên có thể dạy",
  class_subject_demands: "Nhu cầu tiết học",
  time_slots: "Khung giờ học",
  teacher_unavailable_slots: "Giờ giáo viên không thể dạy",
  class_unavailable_slots: "Giờ lớp không thể học",
  subject_unavailable_slots: "Giờ môn không thể tổ chức",
  semester_config: "Cấu hình học kỳ",
  school_holidays: "Ngày nghỉ cố định",
  lesson_block_rules: "Cụm tiết liền nhau",
};

const columns = {
  class_id: "Mã lớp",
  subject_id: "Mã môn",
  teacher_id: "Mã giáo viên",
  time_slot_id: "Mã khung giờ",
  semester_id: "Mã học kỳ",
  holiday_id: "Mã ngày nghỉ",
  name: "Tên",
  grade: "Khối",
  display_name: "Tên hiển thị",
  excluded_class_ids: "Lớp không phụ trách",
  periods_per_week: "Số tiết/tuần",
  weekday: "Thứ",
  session: "Buổi",
  period_number: "Tiết",
  start_time: "Giờ bắt đầu",
  duration_minutes: "Thời lượng (phút)",
  break_after_minutes: "Nghỉ sau tiết (phút)",
  slot_type: "Loại khung",
  start_date: "Ngày bắt đầu",
  duration_weeks: "Số tuần",
  date: "Ngày nghỉ",
};

const tableColumnLabels = {
  classes: { name: "Tên lớp" },
  subjects: { name: "Tên môn" },
  semester_config: { name: "Tên học kỳ" },
  school_holidays: { name: "Tên ngày nghỉ" },
};

export function columnLabel(table, column) {
  return tableColumnLabels[table]?.[column] || columns[column] || column;
}

export const issueTitles = {
  UNKNOWN_CLASS: "Không tìm thấy lớp",
  UNKNOWN_SUBJECT: "Không tìm thấy môn học",
  UNKNOWN_TEACHER: "Không tìm thấy giáo viên",
  INVALID_PERIOD_COUNT: "Số tiết không hợp lệ",
  REQUIRED_VALUE_MISSING: "Thiếu dữ liệu bắt buộc",
  SEMESTER_ROW_COUNT: "Cần một cấu hình học kỳ",
  INVALID_SEMESTER_START_DATE: "Ngày bắt đầu học kỳ chưa hợp lệ",
  INVALID_SEMESTER_WEEKS: "Số tuần học kỳ chưa hợp lệ",
  INVALID_HOLIDAY_DATE: "Ngày nghỉ chưa hợp lệ",
  INVALID_CLASS_GRADE: "Khối lớp không hợp lệ",
  INVALID_CLASS_LIST: "Danh sách lớp không phụ trách không hợp lệ",
  DUPLICATE_PRIMARY_KEY: "Dữ liệu bị trùng khóa chính",
  INVALID_TIME_SLOT: "Khung giờ học không hợp lệ",
  DUPLICATE_TIME_SLOT: "Khung giờ học bị trùng",
  OVERLAPPING_TIME_SLOT: "Khung giờ bị chồng lấn thời gian",
  UNKNOWN_TIME_SLOT: "Không tìm thấy khung tiết học",
};
