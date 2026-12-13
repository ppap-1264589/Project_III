// Trang /timetable: chạy bộ giải và xem thời khóa biểu từng tuần của học kỳ.
import "./number-wheel.js";
import { byId as $, escapeHtml as esc, formatTeacherLabel, readResponse, vnDate, wait } from "./admin/helpers.js";
import {
  classSubjectMatrixHtml, teacherDailyDistributionHtml, teacherStatsTableHtml,
} from "./teacher-subject-loads.js";

const listHtml = (items) => (items && items.length ? "<ul>" + items.map((i) => `<li>${esc(i)}</li>`).join("") + "</ul>" : "");

function diagnosticsHtml(data) {
  if (!data.diagnostics?.length) return listHtml(data.problems);
  return "<ul>" + data.diagnostics.map(({ cause, action }) =>
    `<li><strong>${esc(cause)}</strong><br>${esc(action)}</li>`).join("") + "</ul>";
}

function semesterEndDate(semester) {
  if (semester.end_date) return semester.end_date;
  const end = new Date(`${semester.start_date}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() + semester.weeks * 7 - 1);
  return end.toISOString().slice(0, 10);
}

const dayNames = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"];
const periodKey = ({ session, period }) => JSON.stringify([session, period]);
const lessonsDetails = document.querySelector(".timetable-lessons");
let schedule;
let currentGrid;
let currentWeek = null;
let currentWeekLessons = [];
let renderedLessonsWeek = null;

function subjectEntries() {
  const fromStats = schedule.stats?.class_subject_matrix?.subjects;
  if (Array.isArray(fromStats) && fromStats.length) {
    return fromStats.map((name) => [name, name]);
  }
  const seen = new Set();
  for (const lesson of schedule.lessons || []) {
    if (lesson.subject) seen.add(lesson.subject);
  }
  return [...seen]
    .sort((a, b) => a.localeCompare(b, "vi", { numeric: true }))
    .map((name) => [name, name]);
}

function populateEntities(renderNow = true) {
  const view = $("viewSelect").value;
  let entries;
  if (view === "class") {
    entries = Object.entries(schedule.classes)
      .sort((a, b) => a[1].localeCompare(b[1], "vi", { numeric: true }));
    $("entityLabel").textContent = "Lớp";
  } else if (view === "subject") {
    entries = subjectEntries();
    $("entityLabel").textContent = "Môn";
  } else {
    entries = schedule.teacher_loads
      .map(({ teacher_id, teacher }) => [teacher_id, teacher])
      .sort((a, b) => a[0].localeCompare(b[0], "vi", { numeric: true }));
    $("entityLabel").textContent = "Giáo viên";
  }
  $("entitySelect").replaceChildren(...entries.map(([id, name]) => new Option(
    view === "teacher" ? formatTeacherLabel(id, name) : (name || id), id,
  )));
  if (renderNow) showGrid();
}

function showGrid(week = currentWeek, lessons = currentWeekLessons) {
  if (!week) return;
  $("exportStatus").hidden = true;
  const view = $("viewSelect").value;
  const entity = $("entitySelect").selectedOptions[0];
  const selected = lessons.filter((lesson) => (
    view === "subject" ? lesson.subject === entity?.value : lesson[`${view}_id`] === entity?.value
  ));
  const slots = schedule.slots.filter((slot) => slot.day !== null);
  const days = [...new Set(slots.map((slot) => slot.day))].sort((a, b) => a - b);
  const periods = [...new Map(slots.map((slot) => [periodKey(slot), slot])).values()]
    .sort((a, b) => a.session_order - b.session_order ||
      a.session.localeCompare(b.session, "vi") || a.period - b.period);
  const slotIds = new Map(slots.map((slot) => [`${slot.day}:${periodKey(slot)}`, slot.id]));
  const assigned = new Map();
  for (const lesson of selected) {
    if (!assigned.has(lesson.slot_id)) assigned.set(lesson.slot_id, []);
    assigned.get(lesson.slot_id).push(lesson);
  }
  for (const list of assigned.values()) {
    if (list.length > 1) {
      list.sort((a, b) => String(a.class ?? "").localeCompare(String(b.class ?? ""), "vi", { numeric: true }));
    }
  }
  const dates = days.map((day) => {
    const date = new Date(`${week.start}T00:00:00Z`);
    date.setUTCDate(date.getUTCDate() + day);
    return date.toISOString().slice(0, 10);
  });
  const endDate = semesterEndDate(schedule.semester);
  const holidays = dates.map((date) => week.holidays.find((holiday) => holiday.startsWith(date)));
  const headings = ["Buổi / Tiết", ...days.map((day, i) =>
    `${dayNames[day]}\n${vnDate(dates[i])}${holidays[i] ? "\nNghỉ " + holidays[i].slice(12, -1) : ""}`)];
  const blockedMap = view === "class"
    ? schedule.class_unavailable
    : view === "subject"
      ? schedule.subject_unavailable
      : schedule.teacher_unavailable;
  const blockedSlots = new Set(entity ? (blockedMap?.[entity.value] || []) : []);
  const blockedLabel = view === "class"
    ? "Lớp không tổ chức học"
    : view === "subject"
      ? "Môn không xếp"
      : "Giáo viên không dạy";
  const blockedTip = `${blockedLabel} tiết này`;
  const rows = periods.map((slot) => [
    `${slot.session} · Tiết ${slot.period}`,
    ...days.map((day, i) => {
      const id = slotIds.get(`${day}:${periodKey(slot)}`);
      if (id === undefined || holidays[i] || dates[i] < schedule.semester.start_date || dates[i] > endDate) return "—";
      const cellLessons = assigned.get(id);
      if (cellLessons && cellLessons.length) {
        if (view === "subject") {
          return cellLessons.map((lesson) => `${lesson.class} · ${lesson.teacher}`).join("\n");
        }
        const lesson = cellLessons[0];
        return `${lesson.subject}\n${view === "class" ? lesson.teacher : lesson.class}`;
      }
      if (blockedSlots.has(id)) return "✕";
      return "";
    }),
  ]);
  const viewTitle = view === "class" ? "lớp" : view === "subject" ? "môn" : "giáo viên";
  $("export").disabled = !entity || !days.length;
  $("weekSummary").textContent = entity ? `${entity.text} · ${selected.length} tiết trong tuần` : "Chưa có đối tượng để xem.";
  const legend = $("gridLegend");
  if (legend) {
    if (entity && days.length) {
      legend.innerHTML =
        '<span><i class="weekly-swatch is-scheduled" aria-hidden="true"></i>Có tiết</span>' +
        `<span><i class="weekly-swatch is-blocked" aria-hidden="true">✕</i>${esc(blockedLabel)}</span>` +
        '<span><i class="weekly-swatch is-unavailable" aria-hidden="true">—</i>Nghỉ lễ / không có tiết</span>';
      legend.hidden = false;
    } else {
      legend.hidden = true;
    }
  }
  currentGrid = {
    title: `Thời khóa biểu ${viewTitle} ${entity?.text ?? ""}`,
    subtitle: `${schedule.semester.name} · Tuần ${week.week} · ${vnDate(week.start)} – ${vnDate(week.end)}`,
    headings,
    rows,
  };
  const renderCell = (cell) => {
    if (cell === "—") {
      return '<td class="unavailable" title="Nghỉ lễ hoặc không có khung giờ">—</td>';
    }
    if (cell === "✕") {
      return `<td class="blocked" title="${esc(blockedTip)}" aria-label="${esc(blockedTip)}"><span class="blocked-mark" aria-hidden="true">✕</span></td>`;
    }
    if (cell) {
      return `<td class="scheduled">${esc(cell)}</td>`;
    }
    return "<td></td>";
  };
  $("weeklyGrid").innerHTML = entity && days.length ? `<table class="weekly-result">
    <thead><tr>${headings.map((label) => `<th scope="col">${esc(label)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(([label, ...cells]) => `<tr><th scope="row">${esc(label)}</th>
      ${cells.map(renderCell).join("")}
      </tr>`).join("")}</tbody></table>` : '<p class="empty-grid">Không có khung giờ để hiển thị.</p>';
}

function renderWeekLessons() {
  if (!currentWeek) return;
  const rows = currentWeekLessons.map((x) =>
    `<tr><td>${vnDate(x.date)}</td><td>${esc(x.weekday)}</td><td>${esc(x.session)}</td><td>${x.period}</td>` +
    `<td>${esc(x.class)}</td><td>${esc(x.subject)}</td><td>${esc(x.teacher)}</td></tr>`).join("");
  $("lessons").innerHTML = '<table><thead><tr><th>Ngày</th><th>Thứ</th><th>Buổi</th><th>Tiết</th>' +
    `<th>Lớp</th><th>Môn</th><th>Giáo viên</th></tr></thead><tbody>${rows}</tbody></table>`;
  renderedLessonsWeek = currentWeek.week;
}

function showWeek() {
  $("exportStatus").hidden = true;
  currentWeek = schedule.weeks.find((item) => item.week === Number($("weekSelect").value)) || null;
  currentWeekLessons = currentWeek
    ? schedule.lessons.filter((lesson) => lesson.week === currentWeek.week)
    : [];
  renderedLessonsWeek = null;
  showGrid(currentWeek, currentWeekLessons);
  if (lessonsDetails?.open) {
    renderWeekLessons();
  } else {
    $("lessons").innerHTML = "";
  }
}

async function exportWeek() {
  const grid = currentGrid;
  const week = $("weekSelect").value;
  const button = $("export");
  const status = $("exportStatus");
  button.disabled = true;
  status.hidden = true;
  try {
    const response = await fetch("/api/timetable/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(grid),
    });
    if (!response.ok) throw new Error("Không tạo được file Excel. Hãy thử lại.");
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = `${grid.title.replace(/[\\/:*?"<>|]/g, "-")} - Tuần ${week}.xlsx`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    status.textContent = error.message;
    status.hidden = false;
  } finally {
    if (currentGrid === grid) button.disabled = false;
  }
}

const savedUrl = "/api/timetable/saved";
let hasSaved = false;
let unsaved = false;

function renderSchedule(data, message) {
  const unprovenObjective = data.status === "feasible" && data.objective_mode !== 0;
  const warnings = [...(data.warnings || [])];
  if (data.is_stale) {
    warnings.unshift("Dữ liệu đầu vào hoặc ràng buộc đã thay đổi sau khi lưu thời khóa biểu này.");
  }
  $("result").className = (unprovenObjective || data.is_stale) ? "status warn" : "status ok";
  $("result").innerHTML = `${esc(message)} Học kỳ “${esc(data.semester.name)}”: ${data.semester.weeks} tuần, ` +
    `tổng ${data.lessons.length} tiết.` + listHtml(warnings);

  const stats = data.stats;
  $("teacherStats").innerHTML = teacherStatsTableHtml(stats.teachers, true);
  $("classSubjectStats").innerHTML = classSubjectMatrixHtml(stats.class_subject_matrix);
  const daily = stats.teacher_daily_distribution;
  $("teacherDailyNote").textContent = daily
    ? `S: Sáng · C: Chiều (rê chuột vào từng ô để xem tiết cụ thể). Toàn trường có ${daily.total_single_sessions} buổi giáo viên chỉ dạy lẻ 1 tiết.`
    : "";
  $("teacherDailyStats").innerHTML = teacherDailyDistributionHtml(daily);

  schedule = data;
  currentWeek = null;
  currentWeekLessons = [];
  renderedLessonsWeek = null;
  $("exportStatus").hidden = true;
  $("weekSelect").innerHTML = data.weeks.map((w) =>
    `<option value="${w.week}">Tuần ${w.week}: ${vnDate(w.start)} – ${vnDate(w.end)} · ${w.lesson_count} tiết` +
    `${w.holidays.length ? " · nghỉ: " + esc(w.holidays.join(", ")) : ""}</option>`).join("");
  populateEntities(false);
  showWeek();
  $("detail").hidden = false;
}

let activeRun = null;

function updateActions(busy = activeRun !== null) {
  $("solve").disabled = busy;
  $("solveTimeLimit").disabled = busy;
  $("loadSaved").disabled = busy || !hasSaved;
  $("saveSchedule").disabled = busy || !unsaved;
}

async function scheduleRequest(url, options, pending, onSuccess) {
  const box = $("result");
  updateActions(true);
  box.className = "status";
  box.textContent = pending;
  try {
    const response = await fetch(url, options);
    const data = await readResponse(response);
    if (!response.ok) {
      if (url === savedUrl && response.status === 404) hasSaved = false;
      throw new Error(typeof data.detail === "string" ? data.detail : "Có lỗi xảy ra.");
    }
    onSuccess(data);
  } catch (error) {
    box.className = "status bad";
    box.textContent = error.message;
  } finally {
    updateActions();
  }
}

async function stopSolve() {
  const runId = activeRun;
  const button = $("stopSolve");
  if (!runId || button.disabled) return;
  button.disabled = true;
  const box = $("result");
  box.textContent = "Đang dừng bộ giải…";
  try {
    const response = await fetch(`/api/solve/${runId}`, { method: "DELETE" });
    if (!response.ok) throw new Error();
  } catch {
    if (activeRun !== runId) return;
    button.disabled = false;
    box.className = "status bad";
    box.textContent = "Chưa dừng được bộ giải. Hãy thử lại.";
  }
}

async function requestSolve(url, method) {
  for (let attempt = 0; attempt < 6; attempt++) {
    let response;
    let data;
    try {
      response = await fetch(url, { method, cache: "no-store" });
      if (response.headers.get("content-type")?.includes("application/json")) {
        data = await response.json();
      }
    } catch {
      // A broken connection or incomplete JSON can be retried with the same run ID.
    }
    if (data && response.ok) return { status: response.status, data };
    if (response && !response.ok && response.status < 502 && response.status !== 408 && response.status !== 429) {
      throw new Error(typeof data?.detail === "string" ? data.detail : `Máy chủ báo lỗi HTTP ${response.status}.`);
    }
    if (attempt < 5) await wait(method === "GET" ? 2_000 : 1_000);
  }
  throw new Error("Mất kết nối khi lấy trạng thái xếp lịch. Máy chủ có thể vẫn đang xử lý.");
}

function waitForSolveEvent(url) {
  if (!window.EventSource) return Promise.resolve();
  return new Promise((resolve) => {
    const stream = new EventSource(`${url}/events`);
    let timer;
    let errors = 0;
    const finish = () => {
      clearTimeout(timer);
      stream.close();
      resolve();
    };
    const expectHeartbeat = () => {
      clearTimeout(timer);
      timer = setTimeout(finish, 25_000);
    };
    expectHeartbeat();
    stream.addEventListener("heartbeat", () => {
      errors = 0;
      expectHeartbeat();
    });
    stream.addEventListener("complete", finish);
    stream.onerror = () => {
      if (++errors >= 3 || stream.readyState === EventSource.CLOSED) finish();
    };
  });
}

function formatSolveMessage(data) {
  return Number.isFinite(data.solve_seconds)
    ? `${data.message} Thời gian chạy bộ giải ${data.solve_seconds.toFixed(2)} giây.`
    : data.message;
}

async function waitForRun(runId, limitSeconds, startedAt, label = "Đang xếp thời khóa biểu…") {
  activeRun = runId;
  const stopButton = $("stopSolve");
  stopButton.disabled = false;
  stopButton.hidden = false;
  const box = $("result");
  updateActions(true);
  box.className = "status";
  let elapsedTimer = null;
  try {
    const url = `/api/solve/${runId}`;
    const renderProgress = () => {
      if (stopButton.disabled) return;
      const elapsed = Math.max(0, Math.floor((Date.now() - startedAt) / 1000));
      box.textContent = elapsed >= limitSeconds
        ? `${label} (${limitSeconds} / ${limitSeconds} giây · đang tổng hợp kết quả…)`
        : `${label} (${elapsed} / ${limitSeconds} giây)`;
    };
    renderProgress();
    elapsedTimer = setInterval(renderProgress, 1000);
    await waitForSolveEvent(url);
    let result = await requestSolve(url, "GET");
    while (result.status === 202) {
      await wait(2_000);
      result = await requestSolve(url, "GET");
    }
    clearInterval(elapsedTimer);
    elapsedTimer = null;
    const { data } = result;
    const message = formatSolveMessage(data);
    if (data.status === "cancelled") {
      box.textContent = message;
      return;
    }
    if (!data.lessons) {
      box.className = "status bad";
      box.innerHTML = esc(message) + diagnosticsHtml(data) + listHtml(data.warnings) +
        (schedule ? "<p>Bảng bên dưới vẫn là thời khóa biểu từ lần trước.</p>" : "");
      return;
    }
    renderSchedule(data, message + " Lời giải chưa lưu.");
    unsaved = true;
  } catch (error) {
    box.className = "status bad";
    box.textContent = error.message;
  } finally {
    if (elapsedTimer) clearInterval(elapsedTimer);
    activeRun = null;
    stopButton.hidden = true;
    updateActions();
  }
}

async function solve() {
  const limit = $("solveTimeLimit");
  if (!limit.reportValidity()) return;
  const runId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
    (byte) => byte.toString(16).padStart(2, "0")).join("");
  activeRun = runId;
  $("stopSolve").disabled = true;
  $("stopSolve").hidden = false;
  updateActions(true);
  $("result").className = "status";
  $("result").textContent = "Đang gửi yêu cầu xếp thời khóa biểu…";
  try {
    const limitSeconds = limit.valueAsNumber;
    const accepted = await requestSolve(`/api/solve?time_limit=${limitSeconds}&run_id=${runId}`, "POST");
    if (accepted.status !== 202) throw new Error("Máy chủ chưa hỗ trợ xếp lịch theo lượt.");
    await waitForRun(runId, limitSeconds, Date.now());
  } catch (error) {
    activeRun = null;
    $("stopSolve").hidden = true;
    $("result").className = "status bad";
    $("result").textContent = error.message;
    updateActions();
  }
}

function loadSaved() {
  return scheduleRequest(savedUrl, {}, "Đang tải lời giải…", (data) => {
    renderSchedule(data, `Đã tải thời khóa biểu đã lưu. ${formatSolveMessage(data)}`);
    unsaved = false;
  });
}

function saveSchedule() {
  const payload = schedule.schedule ? { ...schedule, weeks: undefined, lessons: undefined } : schedule;
  return scheduleRequest(savedUrl, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }, "Đang lưu thời khóa biểu…", () => {
    hasSaved = true;
    unsaved = false;
    $("result").className = "status ok";
    $("result").textContent = "Đã lưu thời khóa biểu. Thống kê trang chủ đã được cập nhật.";
  });
}

window.addEventListener("beforeunload", (event) => {
  if (unsaved || activeRun !== null) {
    event.preventDefault();
    event.returnValue = "";
  }
});

$("weekSelect").onchange = showWeek;
$("viewSelect").onchange = () => populateEntities(true);
$("entitySelect").onchange = () => showGrid();
lessonsDetails?.addEventListener("toggle", () => {
  if (lessonsDetails.open && currentWeek && renderedLessonsWeek !== currentWeek.week) {
    renderWeekLessons();
  }
});
$("export").onclick = exportWeek;
$("solve").onclick = solve;
$("stopSolve").onclick = stopSolve;
$("loadSaved").onclick = loadSaved;
$("saveSchedule").onclick = saveSchedule;

updateActions(true);
Promise.all([
  fetch(savedUrl, { method: "HEAD" })
    .then((r) => { if (!r.ok) throw new Error(); hasSaved = r.status === 200; })
    .catch(() => { $("result").textContent = "Không kiểm tra được thời khóa biểu đã lưu."; }),
  fetch("/api/solve/active", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null),
]).then(([, active]) => {
  if (active?.active && active.run_id) {
    $("solveTimeLimit").value = active.time_limit;
    return waitForRun(
      active.run_id,
      active.time_limit,
      Date.now() - Math.max(0, Number(active.elapsed_seconds || 0)) * 1000,
      "Đã kết nối lại lượt xếp lịch đang chạy…",
    );
  }
  updateActions();
});
