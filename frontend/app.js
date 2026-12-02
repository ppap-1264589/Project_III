const byId = (id) => document.getElementById(id);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));

const countLabels = {
  classes: "Lớp",
  subjects: "Môn học",
  teachers: "Giáo viên",
  teacher_subjects: "Môn giáo viên có thể dạy",
  demands: "Nhu cầu tiết học",
  time_slots: "Khung giờ học",
  teacher_unavailable_slots: "Giờ giáo viên không thể dạy",
  class_unavailable_slots: "Giờ lớp không thể học",
  subject_unavailable_slots: "Giờ môn không thể tổ chức",
  school_holidays: "Ngày nghỉ cố định",
};
const vnDate = (iso) => String(iso ?? "").split("-").reverse().join("/");

async function refreshData() {
  const responses = await Promise.all([fetch("/api/data/summary"), fetch("/api/teachers")]);
  if (responses.some((response) => !response.ok)) return;
  const [summary, teachers] = await Promise.all(responses.map((response) => response.json()));
  const counts = Object.entries(summary.counts);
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

refreshData();
