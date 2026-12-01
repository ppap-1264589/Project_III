function formatTeacherLabel(id, name) {
  return name && name !== id ? name + " (" + id + ")" : String(id ?? "");
}

function teacherSubjectLoadsHtml(teachers, escapeHtml) {
  return teachers.length
    ? "<table><thead><tr><th>Giáo viên</th><th>Môn và số tiết</th></tr></thead><tbody>" +
      teachers.map((teacher) => {
        const subjects = Object.entries(teacher.subject_periods ?? {}).sort(([first], [second]) =>
          first.localeCompare(second, "vi"),
        );
        const total = subjects.reduce((sum, [, count]) => sum + count, 0);
        const breakdown = subjects.map(([subject, count]) => escapeHtml(subject) + " · " + count + " tiết");
        if (total < teacher.assigned_periods) breakdown.push("Lịch lưu cũ thiếu dữ liệu một số tiết.");
        return "<tr><td>" + escapeHtml(formatTeacherLabel(teacher.id, teacher.name)) +
          "</td><td>" + (breakdown.join("<br>") || "Chưa được phân công") + "</td></tr>";
      }).join("") + "</tbody></table>"
    : "";
}
