import { byId, errorText, escapeHtml, fetchJsonWithRetry, vnDate } from "./admin/helpers.js";
import {
  classSubjectMatrixHtml, teacherDailyDistributionHtml, teacherStatsTableHtml,
} from "./teacher-subject-loads.js";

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

async function refreshData() {
  const homeStatus = byId("homeStatus");
  let summary, stats;
  try {
    const [summaryRes, statsRes] = await Promise.all([
      fetchJsonWithRetry("/api/data/summary", { retries: 1 }),
      fetchJsonWithRetry("/api/timetable/stats", { retries: 1 }),
    ]);
    if (!summaryRes.response.ok) throw new Error(errorText(summaryRes.result, "Không tải được tổng quan dữ liệu."));
    if (!statsRes.response.ok) throw new Error(errorText(statsRes.result, "Không tải được thống kê thời khóa biểu."));
    summary = summaryRes.result;
    stats = statsRes.result;
    if (homeStatus) {
      homeStatus.textContent = "";
      homeStatus.hidden = true;
    }
  } catch (error) {
    if (homeStatus) {
      homeStatus.textContent = error.message || "Không kết nối được tới máy chủ. Hãy thử tải lại trang.";
      homeStatus.hidden = false;
    }
    return;
  }
  const counts = Object.entries(summary.counts);
  const sem = summary.semester;
  const semesterSummary = byId("semesterSummary");
  if (semesterSummary) {
    semesterSummary.textContent = sem
      ? `Học kỳ hiện tại: ${sem.name} · ${vnDate(sem.start_date)} – ${vnDate(sem.end_date)} (${sem.duration_weeks} tuần)`
      : "Chưa có cấu hình học kỳ đã lưu.";
  }
  const hasSaved = Boolean(stats.has_saved_timetable);
  const teachers = stats.teachers || [];
  let totalGaps = 0;
  let hasGapData = false;
  for (const teacher of teachers) {
    if (teacher.gaps !== null && teacher.gaps !== undefined) {
      hasGapData = true;
      totalGaps += Number(teacher.gaps);
    }
  }
  const daily = stats.teacher_daily_distribution;
  const totalSingleSessions = hasSaved && daily
    ? (daily.total_single_sessions !== null && daily.total_single_sessions !== undefined
      ? Number(daily.total_single_sessions)
      : (daily.rows || []).reduce((sum, row) => sum + Number(row.single_period_sessions ?? 0), 0))
    : null;

  const metrics = [
    ...counts.map(([name, count]) => ({
      value: count,
      label: countLabels[name] ?? name.replaceAll("_", " "),
    })),
    {
      value: hasSaved && hasGapData ? totalGaps : "—",
      label: "Tiết trống xen kẽ của giáo viên",
    },
    {
      value: totalSingleSessions !== null ? totalSingleSessions : "—",
      label: "Số buổi giáo viên lên lớp chỉ có 1 tiết",
    },
  ];
  byId("counts").innerHTML = metrics.map(({ value, label }) =>
    '<div class="metric"><b>' + escapeHtml(value) + "</b><span>" + escapeHtml(label) + "</span></div>",
  ).join("");

  const staleNotice = byId("staleTimetableNotice");
  if (staleNotice) {
    if (hasSaved && stats.is_stale) {
      staleNotice.textContent = "Lưu ý: Dữ liệu đầu vào hoặc ràng buộc đã thay đổi sau khi lưu thời khóa biểu này. Hãy vào trang Xếp lịch để tạo và lưu lại thời khóa biểu mới.";
      staleNotice.hidden = false;
    } else {
      staleNotice.textContent = "";
      staleNotice.hidden = true;
    }
  }
  byId("teacherStatsSource").textContent = hasSaved
    ? "Tổng hợp theo tuần mẫu của thời khóa biểu đã lưu (rê chuột vào số lớp để xem danh sách lớp, hoặc tiêu đề cột tiết trống xen kẽ để xem định nghĩa)."
    : "Chưa có thời khóa biểu đã lưu. Thống kê phân công, tiết trống xen kẽ và số lớp sẽ xuất hiện sau khi lưu thời khóa biểu.";
  byId("teacherStats").innerHTML = teacherStatsTableHtml(teachers, hasSaved);

  const classSubjectSection = byId("classSubjectSection");
  const teacherDailySection = byId("teacherDailySection");
  classSubjectSection.hidden = !hasSaved;
  teacherDailySection.hidden = !hasSaved;
  if (hasSaved) {
    byId("classSubjectStats").innerHTML = classSubjectMatrixHtml(stats.class_subject_matrix);
    byId("teacherDailyNote").textContent = daily
      ? `S: Sáng · C: Chiều (rê chuột vào từng ô để xem tiết cụ thể). Toàn trường có ${daily.total_single_sessions} buổi giáo viên chỉ dạy lẻ 1 tiết.`
      : "";
    byId("teacherDailyStats").innerHTML = teacherDailyDistributionHtml(daily);
  } else {
    byId("classSubjectStats").innerHTML = "";
    byId("teacherDailyStats").innerHTML = "";
  }
}

window.addEventListener("pageshow", (event) => {
  if (event.persisted) refreshData();
});

refreshData();
