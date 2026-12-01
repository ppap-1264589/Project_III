let previewId = null;
const importUrl = "/api/timetable/input-data/imports";
const constraintLabels = {
  teacher_unavailability: "Giờ giáo viên không thể dạy",
  class_unavailability: "Giờ lớp không thể học",
  lesson_options: "Cho phép / ngăn cấm tiết",
  lesson_blocks: "Cụm tiết liền nhau",
};
const byId = (id) => document.getElementById(id);
async function readResponse(response) {
  const body = await response.text();
  try {
    return JSON.parse(body);
  } catch {
    if (response.status === 502 || response.status === 503 || response.status === 504) {
      throw new Error(
        `Máy chủ hoặc đường truyền tạm thời không phản hồi (HTTP ${response.status}). Hãy thử tải lại sau vài giây.`,
      );
    }
    const detail = body.trim().replace(/\s+/g, " ").slice(0, 180);
    throw new Error("Máy chủ trả phản hồi không phải JSON (HTTP " + response.status + "). " + detail);
  }
}
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));

const issueTitles = {
  INVALID_WORKBOOK: "Không đọc được tệp Excel",
  MISSING_SHEETS: "Thiếu trang tính bắt buộc",
  INVALID_HEADERS: "Tên cột không đúng mẫu",
  REQUIRED_VALUE_MISSING: "Thiếu dữ liệu bắt buộc",
  DUPLICATE_PRIMARY_KEY: "Mã định danh bị trùng",
  UNKNOWN_CLASS: "Không tìm thấy lớp",
  UNKNOWN_SUBJECT: "Không tìm thấy môn học",
  UNKNOWN_TEACHER: "Không tìm thấy giáo viên",
  TEACHER_NOT_QUALIFIED: "Giáo viên chưa được khai báo dạy môn này",
  INVALID_PERIOD_COUNT: "Số tiết không hợp lệ",
  REFERENCE_ASSIGNMENT_MISMATCH: "Phân công tham khảo khác nhu cầu",
  INVALID_SLOT_TYPE_OR_NUMBER: "Loại khung giờ hoặc số tiết không hợp lệ",
  UNKNOWN_TIME_SLOT: "Khung giờ bận không khớp thời khóa biểu",
  REFERENCE_TEACHER_LOAD_BELOW_MIN: "Tải tiết trong phân công tham khảo còn thấp",
  SEMESTER_ROW_COUNT: "Cần một cấu hình học kỳ",
  INVALID_SEMESTER_START_DATE: "Ngày bắt đầu học kỳ chưa hợp lệ",
  INVALID_SEMESTER_WEEKS: "Số tuần học kỳ chưa hợp lệ",
  INVALID_HOLIDAY_DATE: "Ngày nghỉ chưa hợp lệ",
  SLOT_OVERLAP: "Khung giờ bị chồng nhau",
  INVALID_CLASS_GRADE: "Khối lớp không hợp lệ",
  INVALID_SLOT_BREAK: "Số phút nghỉ sau tiết không hợp lệ",
  INVALID_WEEKDAY: "Thứ không hợp lệ",
  INVALID_SLOT_TIME: "Giờ bắt đầu hoặc thời lượng không hợp lệ",
};
const sheetNames = {
  Lop: "Lớp", Mon: "Môn học", GiaoVien: "Giáo viên", GV_Mon: "Môn giáo viên có thể dạy",
  NhuCau: "Nhu cầu tiết học", PhanCong: "Phân công tham khảo", KhungGio: "Khung giờ học",
  GV_Ban: "Giờ giáo viên không thể dạy", Lop_Ban: "Giờ lớp không thể học",
  HocKy: "Cấu hình học kỳ", NgayNghi: "Ngày nghỉ cố định", Workbook: "Toàn bộ tệp",
};

const countLabels = {
  classes: "Lớp",
  subjects: "Môn học",
  teachers: "Giáo viên",
  teacher_subjects: "Môn giáo viên có thể dạy",
  demands: "Nhu cầu tiết học",
  time_slots: "Khung giờ học",
  teacher_unavailable_slots: "Giờ giáo viên không thể dạy",
  class_unavailable_slots: "Giờ lớp không thể học",
  school_holidays: "Ngày nghỉ cố định",
};
const vnDate = (iso) => String(iso ?? "").split("-").reverse().join("/");

async function refreshData() {
  const responses = await Promise.all([fetch("/api/data/summary"), fetch("/api/teachers")]);
  if (responses.some((response) => !response.ok)) return;
  const [summary, teachers] = await Promise.all(responses.map((response) => response.json()));
  const counts = Object.entries(summary.counts).filter(([name]) => name !== "reference_assignments");
  const sem = summary.semester;
  const semesterSummary = byId("semesterSummary");
  if (semesterSummary) {
    semesterSummary.textContent = sem
      ? `Học kỳ hiện tại: ${sem.name} · ${vnDate(sem.start_date)} – ${vnDate(sem.end_date)} (${sem.duration_weeks} tuần)`
      : "Chưa có cấu hình học kỳ đã lưu.";
  }
  byId("counts").innerHTML = counts.map(([name, count]) =>
    '<div class="metric"><b>' + count + "</b><span>" + escapeHtml(countLabels[name] ?? name.replaceAll("_", " ")) + "</span></div>",
  ).join("");
  byId("teachers").innerHTML = teachers.length
    ? "<table><thead><tr><th>Giáo viên</th><th>Số tiết</th></tr></thead><tbody>" +
      teachers.map((teacher) => "<tr><td>" + escapeHtml(formatTeacherLabel(teacher.id, teacher.name)) +
        "</td><td>" + teacher.assigned_periods + "</td></tr>").join("") + "</tbody></table>"
    : '<p class="muted">Chưa có giáo viên trong cơ sở dữ liệu.</p>';
  byId("teacherLoadSource").textContent = summary.has_saved_timetable
    ? "Theo thời khóa biểu đã lưu."
    : "Chưa có thời khóa biểu đã lưu.";
  byId("teacherSubjectSource").textContent = summary.has_saved_timetable
    ? "Số tiết từng môn trong tuần của thời khóa biểu đã lưu."
    : "Phân công sẽ xuất hiện sau khi lưu thời khóa biểu.";
  byId("teacherSubjectLoads").innerHTML = summary.has_saved_timetable
    ? teacherSubjectLoadsHtml(teachers, escapeHtml) : "";
}

window.addEventListener("pageshow", (event) => {
  if (event.persisted) refreshData();
});

function renderIssue(issue) {
  const location = [
    "Sheet: " + (sheetNames[issue.sheet] || issue.sheet || "Không xác định"),
    issue.row ? "Dòng " + issue.row : "",
    issue.column ? "Cột " + issue.column : "",
  ].filter(Boolean).join(" · ");
  const title = issueTitles[issue.code] || "Cần kiểm tra dữ liệu";
  const kind = issue.severity === "error" ? "error" : "warning";
  return '<article class="issue ' + kind + '">' +
    '<div class="issue-title">' + escapeHtml(title) + "</div>" +
    '<p class="issue-detail">' + escapeHtml(issue.message) + "</p>" +
    '<div class="issue-location">' + escapeHtml(location) + "</div></article>";
}

byId("file").addEventListener("change", () => {
  previewId = null;
  byId("save").disabled = true;
  byId("result").textContent = "";
  byId("issues").innerHTML = "";
});

function renderImportImpact(data) {
  const ignored = data.ignored_sheets || [];
  const removed = Object.entries(data.removed_constraints || {}).filter(([, rows]) => rows.length);
  const ignoredText = ignored.length
    ? '<p>Các trang tính ngoài phạm vi nhập: ' + escapeHtml(ignored.join(", ")) + '.</p>' : "";
  if (!removed.length) return ignoredText;
  return ignoredText + '<p>Khi áp dụng, các ràng buộc mất tham chiếu sau sẽ bị xóa:</p>' +
    removed.map(([name, rows]) => '<details><summary>' + escapeHtml(constraintLabels[name]) +
      ' (' + rows.length + ')</summary><ul>' +
      rows.map((row) => '<li>' + escapeHtml(row.join(" · ")) + '</li>').join("") +
      '</ul></details>').join("");
}

byId("check").addEventListener("click", async () => {
  const file = byId("file").files[0];
  if (!file) {
    byId("result").className = "status bad";
    byId("result").textContent = "Hãy chọn workbook .xlsx trước.";
    return;
  }
  byId("check").disabled = byId("file").disabled = true;
  byId("save").disabled = true;
  previewId = null;
  byId("issues").innerHTML = "";
  byId("result").className = "status";
  byId("result").textContent = "Đang kiểm tra dữ liệu...";
  try {
    const form = new FormData();
    form.append("file", file);
    const response = await fetch(importUrl, { method: "POST", body: form });
    const data = await readResponse(response);
    if (!response.ok) throw new Error(data.detail || "Không thể đọc file.");
    previewId = data.preview_id;
    const errors = data.errors || [];
    const warnings = data.warnings || [];
    byId("result").className = "status " + (errors.length ? "bad" : warnings.length ? "warn" : "ok");
    byId("result").textContent = errors.length
      ? "Có " + errors.length + " lỗi cần sửa trước khi lưu."
      : "Kiểm tra cấu trúc đạt. Có " + warnings.length + " cảnh báo. " +
        data.summary.classes + " lớp, " + data.summary.teachers + " giáo viên, " +
        data.summary.weekly_demand_periods + " tiết nhu cầu.";
    byId("issues").innerHTML = errors.concat(warnings).map(renderIssue).join("") + renderImportImpact(data);
    byId("save").disabled = Boolean(errors.length) || !previewId;
  } catch (error) {
    byId("result").className = "status bad";
    byId("result").textContent = error.message;
  } finally {
    byId("check").disabled = byId("file").disabled = false;
  }
});

byId("save").addEventListener("click", async () => {
  if (!previewId) return;
  if (!window.confirm("Thay tám bảng dữ liệu đầu vào bằng dữ liệu Excel và áp dụng các thay đổi đã xem trước?")) return;
  byId("save").disabled = byId("check").disabled = byId("file").disabled = true;
  try {
    const response = await fetch(importUrl + "/" + encodeURIComponent(previewId) + "/apply", {
      method: "POST",
    });
    if (response.status === 409 || response.status === 410) previewId = null;
    const data = await readResponse(response);
    if (!response.ok) throw new Error(data.detail || "Không lưu được dữ liệu.");
    previewId = null;
    byId("result").className = "status ok";
    byId("result").textContent = data.message;
    byId("issues").innerHTML = "";
    await refreshData().catch(() => {});
  } catch (error) {
    byId("result").className = "status bad";
    byId("result").textContent = error.message;
  } finally {
    byId("check").disabled = byId("file").disabled = false;
    byId("save").disabled = !previewId;
  }
});

refreshData();
