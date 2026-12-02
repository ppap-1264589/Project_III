import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { busySlotKey } from "./time-slot-data.js";

function keysByOwner(rows, idField) {
  const map = new Map();
  for (const row of rows || []) {
    const id = row[idField];
    if (!id) continue;
    if (!map.has(id)) map.set(id, new Set());
    map.get(id).add(busySlotKey(row));
  }
  return map;
}

const emptySet = new Set();
const setOf = (map, id) => map.get(id) || emptySet;

function computeImpact(mode, entityId, tables, lessons, minWeek) {
  const allKeys = lessons.map(busySlotKey);
  const total = allKeys.length;
  const teacherBusy = keysByOwner(tables.GV_Ban, "giao_vien_id");
  const classBusy = keysByOwner(tables.Lop_Ban, "lop_id");
  const subjectBusy = keysByOwner(tables.Mon_Ban, "mon_id");
  const subjectName = new Map((tables.Mon || []).map((r) => [r.mon_id, r.ten_mon || r.mon_id]));
  const className = new Map((tables.Lop || []).map((r) => [r.lop_id, r.ten_lop || r.lop_id]));
  const teacherLabel = new Map((tables.GiaoVien || []).map((r) => [
    r.giao_vien_id, formatTeacherLabel(r.giao_vien_id, r.ten_hien_thi),
  ]));
  const demands = (tables.NhuCau || []).filter((r) => Number(r.so_tiet_tuan) > 0);
  const gvMon = tables.GV_Mon || [];
  const indirect = new Map();
  const warnings = [];
  let summary = "";

  if (mode === "teacher") {
    const direct = setOf(teacherBusy, entityId);
    const mySubjects = gvMon.filter((r) => r.giao_vien_id === entityId && subjectName.has(r.mon_id)).map((r) => r.mon_id);
    if (mySubjects.length) {
      const names = mySubjects.map((id) => subjectName.get(id));
      for (const key of allKeys) {
        if (mySubjects.every((sid) => setOf(subjectBusy, sid).has(key))) {
          indirect.set(key, mySubjects.length === 1
            ? `Môn ${names[0]} không tổ chức tiết này (từ Giờ môn không thể tổ chức).`
            : `Mọi môn giáo viên dạy (${names.join(", ")}) đều không tổ chức tiết này (từ Giờ môn không thể tổ chức).`);
        }
      }
    }
    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    const indirectOnly = allKeys.filter((k) => !direct.has(k) && indirect.has(k)).length;
    const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng Môn)` : "";
    summary = minWeek > 0
      ? `Tối thiểu ${minWeek} tiết/tuần · còn ${open}/${total} tiết có thể dạy${suffix}.`
      : `Còn ${open}/${total} tiết có thể dạy${suffix}.`;
    if (minWeek > 0 && open < minWeek) {
      warnings.push(`Không đủ khung giờ để đạt mức tối thiểu ${minWeek} tiết/tuần (chỉ còn ${open} tiết mở).`);
    }
  } else if (mode === "class") {
    const direct = setOf(classBusy, entityId);
    const myDemands = demands.filter((r) => r.lop_id === entityId && subjectName.has(r.mon_id));
    const totalNeeded = myDemands.reduce((sum, r) => sum + Number(r.so_tiet_tuan), 0);
    if (myDemands.length) {
      for (const key of allKeys) {
        if (myDemands.every((d) => setOf(subjectBusy, d.mon_id).has(key))) {
          indirect.set(key, "Mọi môn lớp cần học đều bị cấm ở tiết này (từ Giờ môn không thể tổ chức).");
        }
      }
    }
    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    if (totalNeeded > 0) {
      const diff = open - totalNeeded;
      summary = `Cần ${totalNeeded} tiết/tuần · còn ${open}/${total} tiết mở (${diff >= 0 ? `dư ${diff}` : `thiếu ${-diff}`} tiết).`;
      if (diff < 0) {
        warnings.push(`Lớp thiếu ${-diff} khung giờ so với tổng nhu cầu ${totalNeeded} tiết/tuần — sẽ không thể xếp lịch.`);
      }
    } else {
      summary = `Còn ${open}/${total} tiết mở (chưa có nhu cầu tiết học cho lớp này).`;
    }
    for (const d of myDemands) {
      const subBlocked = setOf(subjectBusy, d.mon_id);
      if (!subBlocked.size) continue;
      const need = Number(d.so_tiet_tuan);
      const openForSub = allKeys.filter((k) => !direct.has(k) && !subBlocked.has(k)).length;
      if (openForSub < need) {
        warnings.push(`Môn ${subjectName.get(d.mon_id)} cần ${need} tiết/tuần nhưng sau khi gộp giờ bận của lớp và môn chỉ còn ${openForSub} tiết mở.`);
      }
    }
  } else if (mode === "subject") {
    const direct = setOf(subjectBusy, entityId);
    const subDemands = demands.filter((r) => r.mon_id === entityId && className.has(r.lop_id));
    const subTeachers = gvMon.filter((r) => r.mon_id === entityId && teacherLabel.has(r.giao_vien_id));
    for (const key of allKeys) {
      const reasons = [];
      if (subTeachers.length && subTeachers.every((t) => setOf(teacherBusy, t.giao_vien_id).has(key))) {
        reasons.push("Toàn bộ giáo viên dạy môn này đang bận (từ Giờ giáo viên không thể dạy).");
      }
      if (subDemands.length && subDemands.every((d) => setOf(classBusy, d.lop_id).has(key))) {
        reasons.push("Mọi lớp học môn này đều bận (từ Giờ lớp không thể học).");
      }
      if (reasons.length) indirect.set(key, reasons.join(" "));
    }
    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    const indirectOnly = allKeys.filter((k) => !direct.has(k) && indirect.has(k)).length;
    const maxNeed = subDemands.reduce((m, d) => Math.max(m, Number(d.so_tiet_tuan)), 0);
    const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng lớp/giáo viên)` : "";
    summary = `${subDemands.length} lớp học${maxNeed ? ` (nhiều nhất ${maxNeed} tiết/tuần/lớp)` : ""} · ${subTeachers.length} giáo viên dạy · còn ${open}/${total} tiết mở${suffix}.`;

    for (const d of subDemands) {
      const need = Number(d.so_tiet_tuan);
      const cBlocked = setOf(classBusy, d.lop_id);
      const openForClass = allKeys.filter((k) => !direct.has(k) && !cBlocked.has(k)).length;
      if (openForClass < need) {
        warnings.push(`Lớp ${className.get(d.lop_id)} cần ${need} tiết/tuần nhưng sau khi gộp giờ bận của lớp và môn chỉ còn ${openForClass} tiết mở.`);
      }
    }
    if (minWeek > 0) {
      for (const t of subTeachers) {
        const tid = t.giao_vien_id;
        const tDirect = setOf(teacherBusy, tid);
        const tSubjects = gvMon.filter((r) => r.giao_vien_id === tid && subjectName.has(r.mon_id)).map((r) => r.mon_id);
        const tOpen = allKeys.filter((k) =>
          !tDirect.has(k) && tSubjects.some((sid) => !setOf(subjectBusy, sid).has(k))).length;
        if (tOpen < minWeek) {
          warnings.push(`${teacherLabel.get(tid)} chỉ còn ${tOpen} tiết có thể dạy (thấp hơn mức tối thiểu ${minWeek} tiết/tuần).`);
        }
      }
    }
  }

  return { summary, warnings, indirect };
}

export function applyBusyImpact(board, panel, mode, entityId, tables, lessons, minWeek = 0) {
  if (!panel) return;
  const { summary, warnings, indirect } = computeImpact(mode, entityId, tables, lessons, minWeek);
  const shown = warnings.slice(0, 6);
  const extra = warnings.length - shown.length;
  let html = `<div class="busy-impact-summary">${escapeHtml(summary)}</div>`;
  if (shown.length) {
    html += '<ul class="busy-impact-warnings">' +
      shown.map((msg) => `<li>${escapeHtml(msg)}</li>`).join("") +
      (extra > 0 ? `<li>…và ${extra} cảnh báo khác.</li>` : "") +
      "</ul>";
  }
  const indirectOnlyCount = board
    ? [...board.querySelectorAll("[data-busy-key]")].filter((cell) =>
      cell.getAttribute("aria-pressed") !== "true" && indirect.has(cell.dataset.busyKey)).length
    : 0;
  if (indirectOnlyCount > 0) {
    html += '<div class="busy-impact-legend muted">Ô viền vàng (!) bị khóa gián tiếp từ bảng ràng buộc khác — rê chuột vào ô để xem lý do.</div>';
  }
  panel.className = warnings.length ? "busy-impact status bad" : "busy-impact status";
  panel.innerHTML = html;

  if (!board) return;
  for (const cell of board.querySelectorAll("[data-busy-key]")) {
    const reason = indirect.get(cell.dataset.busyKey);
    if (reason) {
      cell.dataset.indirectBusy = "true";
      cell.title = reason;
    } else {
      delete cell.dataset.indirectBusy;
      cell.removeAttribute("title");
    }
  }
}
