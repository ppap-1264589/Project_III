function formatTeacherLabel(id, name) {
  return name && name !== id ? name + " (" + id + ")" : String(id ?? "");
}

function teacherSubjectLoadsHtml(teachers, escapeHtml) {
  return teacherStatsTableHtml(teachers, true, escapeHtml);
}

function teacherStatsTableHtml(teachers, hasTimetable, escapeHtml) {
  if (!teachers || !teachers.length) {
    return '<p class="muted empty-grid">Chưa có giáo viên trong cơ sở dữ liệu.</p>';
  }
  const rows = teachers.map((teacher) => {
    const subjects = Object.entries(teacher.subject_periods ?? {}).sort(([first], [second]) =>
      first.localeCompare(second, "vi"),
    );
    const total = subjects.reduce((sum, [, count]) => sum + count, 0);
    let subjectCell = '<span class="muted">Chưa phân công</span>';
    if (subjects.length) {
      const chips = subjects.map(([subject, count]) =>
        '<span class="subject-chip" title="' + escapeHtml(subject + " · " + count + " tiết") + '"><b>' +
        escapeHtml(subject) + '</b><span>' + count + ' tiết</span></span>',
      );
      if (hasTimetable && total < teacher.assigned_periods) {
        chips.push('<span class="subject-chip is-note">Thiếu một số tiết từ lịch lưu cũ</span>');
      }
      subjectCell = '<div class="subject-chips">' + chips.join("") + "</div>";
    }
    const gaps = teacher.gaps;
    const gapHtml = gaps === null || gaps === undefined
      ? '<span class="muted">—</span>'
      : gaps > 0
        ? '<span class="stat-pill is-warn">' + gaps + "</span>"
        : String(gaps);
    const classCount = teacher.class_count ?? 0;
    const classList = Array.isArray(teacher.classes) && teacher.classes.length
      ? teacher.classes.join(", ")
      : "";
    const classTitle = classList ? ' title="Các lớp phụ trách: ' + escapeHtml(classList) + '"' : "";
    const classAttr = classList ? ' class="num has-tip"' : ' class="num"';

    return "<tr>" +
      '<td class="teacher-name-col">' + escapeHtml(formatTeacherLabel(teacher.id, teacher.name)) + "</td>" +
      '<td class="num total-col">' + (teacher.assigned_periods ?? 0) + "</td>" +
      '<td class="subject-col">' + subjectCell + "</td>" +
      '<td class="num">' + gapHtml + "</td>" +
      "<td" + classAttr + classTitle + ">" + (hasTimetable ? classCount : '<span class="muted">—</span>') + "</td>" +
      "</tr>";
  }).join("");

  let totalPeriods = 0;
  let totalGaps = 0;
  let hasGapData = false;
  for (const teacher of teachers) {
    totalPeriods += Number(teacher.assigned_periods ?? 0);
    if (teacher.gaps !== null && teacher.gaps !== undefined) {
      hasGapData = true;
      totalGaps += Number(teacher.gaps);
    }
  }

  let foot = "";
  if (hasTimetable) {
    const totalGapHtml = !hasGapData
      ? '<span class="muted">—</span>'
      : totalGaps > 0
        ? '<span class="stat-pill is-warn">' + totalGaps + "</span>"
        : "0";
    foot = "<tfoot><tr>" +
      '<th scope="row" class="teacher-name-col">Tổng cộng</th>' +
      '<td class="num total-col">' + totalPeriods + "</td>" +
      '<td class="subject-col"><span class="muted">—</span></td>' +
      '<td class="num total-col" title="Tổng số tiết trống xen kẽ của toàn bộ giáo viên">' + totalGapHtml + "</td>" +
      '<td class="num is-not-summed" title="Chỉ thống kê theo từng giáo viên">—</td>' +
      "</tr></tfoot>";
  }

  const gapHeaderTip = "Số tiết rảnh bị kẹp giữa hai tiết dạy trong cùng một buổi (không tính giờ giáo viên đã đánh dấu bận)";
  return '<table class="stats-table teacher-stats-table"><thead><tr>' +
    "<th>Giáo viên</th>" +
    '<th class="num">Tổng tiết/tuần</th>' +
    "<th>Phân công môn dạy</th>" +
    '<th class="num has-tip" title="' + escapeHtml(gapHeaderTip) + '">Tiết trống xen kẽ</th>' +
    '<th class="num">Số lớp phụ trách</th>' +
    "</tr></thead><tbody>" + rows + "</tbody>" + foot + "</table>";
}

function classSubjectMatrixHtml(matrix, escapeHtml) {
  if (!matrix || !matrix.rows?.length || !matrix.subjects?.length) {
    return '<p class="muted empty-grid">Chưa có dữ liệu phân công lớp – môn.</p>';
  }
  const head = '<tr><th scope="col">Lớp</th>' +
    matrix.subjects.map((subject) => '<th scope="col">' + escapeHtml(subject) + "</th>").join("") +
    '<th scope="col" class="matrix-total-col">Tổng GV</th></tr>';
  const body = matrix.rows.map((row) => {
    const cells = row.cells.map((cell) => {
      if (!cell || !cell.count) return '<td class="matrix-zero">—</td>';
      const tip = cell.teachers?.length ? ' title="' + escapeHtml(cell.teachers.join(", ")) + '"' : "";
      if (cell.count > 1) {
        return '<td class="matrix-multi has-tip"' + tip + '><span class="stat-pill is-warn">' + cell.count + "</span></td>";
      }
      return '<td class="matrix-one has-tip"' + tip + ">" + cell.count + "</td>";
    }).join("");
    const totalTip = row.teachers?.length
      ? ' title="' + escapeHtml(row.teachers.join(", ")) + '"'
      : "";
    return '<tr><th scope="row">' + escapeHtml(row.class_name) + "</th>" + cells +
      '<td class="matrix-total-col' + (totalTip ? " has-tip" : "") + '"' + totalTip + ">" +
      row.total_teachers + "</td></tr>";
  }).join("");
  return '<table class="stats-matrix class-subject-matrix"><thead>' + head + "</thead><tbody>" + body + "</tbody></table>";
}

function shortSessionLabel(name) {
  const lower = String(name ?? "").trim().toLowerCase();
  if (lower.includes("sáng") || lower.includes("sang")) return "S";
  if (lower.includes("chiều") || lower.includes("chieu")) return "C";
  return String(name ?? "");
}

function teacherDailyDistributionHtml(dist, escapeHtml) {
  if (!dist || !dist.days?.length || !dist.rows?.length) {
    return '<p class="muted empty-grid">Chưa có dữ liệu phân bố buổi và tiết theo ngày.</p>';
  }
  const head = '<tr><th scope="col">Giáo viên</th>' +
    dist.days.map((day) => '<th scope="col">' + escapeHtml(day.label) + "</th>").join("") +
    '<th scope="col" class="summary-col">Ngày dạy</th>' +
    '<th scope="col" class="summary-col">Buổi dạy</th>' +
    '<th scope="col" class="summary-col">Tiết/ngày</th>' +
    '<th scope="col" class="summary-col">Buổi 1 tiết</th></tr>';

  const body = dist.rows.map((row) => {
    const cells = row.cells.map((cell, index) => {
      if (!cell || !cell.total) return '<td class="matrix-zero">—</td>';
      const dayLabel = dist.days[index]?.label ?? "";
      const parts = (cell.sessions || []).map((item) => {
        const label = shortSessionLabel(item.session) + ":" + item.count;
        return item.count === 1
          ? '<span class="daily-single">' + escapeHtml(label) + "</span>"
          : escapeHtml(label);
      });
      const tipParts = (cell.sessions || []).map((item) => {
        const periods = Array.isArray(item.periods) && item.periods.length
          ? " (T" + item.periods.join(", T") + ")"
          : "";
        return item.session + ": " + item.count + " tiết" + periods;
      });
      const tip = dayLabel + " — " + tipParts.join(" · ");
      const hasSingle = (cell.sessions || []).some((item) => item.count === 1);
      return '<td class="daily-cell has-tip' + (hasSingle ? " has-single" : "") + '" title="' + escapeHtml(tip) + '">' +
        '<span class="daily-total">' + cell.total + "</span>" +
        '<span class="daily-sessions">' + parts.join(" · ") + "</span>" +
        "</td>";
    }).join("");

    const range = row.min_per_day === null || row.min_per_day === undefined
      ? '<span class="muted">—</span>'
      : row.min_per_day === row.max_per_day
        ? String(row.min_per_day)
        : row.min_per_day + "–" + row.max_per_day;
    const singleHtml = row.single_period_sessions > 0
      ? '<span class="stat-pill is-warn">' + row.single_period_sessions + "</span>"
      : String(row.single_period_sessions ?? 0);

    return '<tr><th scope="row" class="teacher-name-col">' + escapeHtml(formatTeacherLabel(row.id, row.name)) + "</th>" +
      cells +
      '<td class="summary-col">' + (row.days_taught ?? 0) + "</td>" +
      '<td class="summary-col">' + (row.sessions_taught ?? 0) + "</td>" +
      '<td class="summary-col">' + range + "</td>" +
      '<td class="summary-col">' + singleHtml + "</td></tr>";
  }).join("");

  const dayTotals = Array.isArray(dist.day_totals) && dist.day_totals.length === dist.days.length
    ? dist.day_totals
    : dist.days.map((_, dayIndex) => {
      let total = 0;
      const bySession = new Map();
      for (const row of dist.rows) {
        const cell = row.cells?.[dayIndex];
        if (!cell) continue;
        total += Number(cell.total ?? 0);
        for (const item of cell.sessions || []) {
          const name = String(item.session ?? "");
          bySession.set(name, (bySession.get(name) || 0) + Number(item.count ?? 0));
        }
      }
      const sessions = [...bySession.entries()]
        .filter(([, count]) => count > 0)
        .map(([session, count]) => ({ session, count }));
      return { total, sessions };
    });

  const footerDayCells = dayTotals.map((daySummary, index) => {
    const total = Number(daySummary?.total ?? 0);
    if (!total) return '<td class="matrix-zero">—</td>';
    const dayLabel = dist.days[index]?.label ?? "";
    const sessions = daySummary.sessions || [];
    const parts = sessions.map((item) => escapeHtml(shortSessionLabel(item.session) + ":" + item.count));
    const tipParts = sessions.map((item) => item.session + ": " + item.count + " tiết");
    const tip = dayLabel + " — Tổng " + total + " tiết" + (tipParts.length ? " (" + tipParts.join(" · ") + ")" : "");
    return '<td class="daily-cell has-tip" title="' + escapeHtml(tip) + '">' +
      '<span class="daily-total">' + total + "</span>" +
      (parts.length ? '<span class="daily-sessions">' + parts.join(" · ") + "</span>" : "") +
      "</td>";
  }).join("");

  const totalSingleSessions = dist.total_single_sessions !== null && dist.total_single_sessions !== undefined
    ? Number(dist.total_single_sessions)
    : dist.rows.reduce((sum, row) => sum + Number(row.single_period_sessions ?? 0), 0);
  const totalSingleHtml = totalSingleSessions > 0
    ? '<span class="stat-pill is-warn">' + totalSingleSessions + "</span>"
    : "0";

  const foot = '<tfoot><tr><th scope="row" class="teacher-name-col">Tổng cộng</th>' +
    footerDayCells +
    '<td class="summary-col is-not-summed" title="Chỉ thống kê theo từng giáo viên">—</td>' +
    '<td class="summary-col is-not-summed" title="Chỉ thống kê theo từng giáo viên">—</td>' +
    '<td class="summary-col is-not-summed" title="Chỉ thống kê theo từng giáo viên">—</td>' +
    '<td class="summary-col total-single-col" title="Tổng số buổi chỉ dạy 1 tiết toàn trường">' + totalSingleHtml + "</td>" +
    "</tr></tfoot>";

  return '<table class="stats-matrix teacher-daily-matrix"><thead>' + head + "</thead><tbody>" + body + "</tbody>" + foot + "</table>";
}
