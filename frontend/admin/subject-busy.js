import { escapeHtml } from "./helpers.js";
import { bindBusyClear, bindBusyCopy } from "./busy-copy.js";
import { applyBusyImpact } from "./busy-impact.js";
import { LESSON, PPM, blockFromRow, busySlotKey, timeRange, timeTop } from "./time-slot-data.js";
import { renderWeeklyTimeline, timelineDays } from "./weekly-timeline.js";

export function renderSubjectBusy(wrap, tables, preferred, onChange, clearAll, getMinWeek = () => 0) {
  const subjects = (tables.Mon || []).filter((row) => row.mon_id);
  const slots = (tables.KhungGio || []).filter((row) => row.thu);
  const lessons = slots.filter((row) => row.loai_khung === LESSON);
  if (!subjects.length || !lessons.length) {
    wrap.innerHTML = '<p class="status">Hãy lưu ít nhất một môn học và tạo tiết trong bảng Khung giờ học.</p>';
    return;
  }

  let subjectId = subjects.some((row) => row.mon_id === preferred) ? preferred : subjects[0].mon_id;
  const days = timelineDays(slots.map((row) => row.thu));
  const groups = [];
  function groupButton(label, rows, className = "", style = "", content = escapeHtml(label), busyKey = "") {
    const index = groups.push(rows) - 1;
    const keyAttr = busyKey ? ` data-busy-key="${escapeHtml(busyKey)}"` : "";
    return `<button type="button" class="${className}" style="${style}" data-subject-group="${index}"${keyAttr}
      aria-label="${escapeHtml(label)}" aria-pressed="false"${rows.length ? "" : " disabled"}>${content}</button>`;
  }

  function dayHeading(day) {
    const rows = lessons.filter((row) => row.thu === day);
    const sessions = ["Sáng", "Chiều"].filter((session) => rows.some((row) => row.buoi === session));
    return groupButton(day + " · Cả ngày", rows, "busy-day", "",
      `<span>${escapeHtml(day)}</span> <small>Cả ngày</small>`) +
      '<div class="busy-sessions">' + sessions.map((session) => groupButton(day + " · " + session,
        rows.filter((row) => row.buoi === session), "secondary", "", escapeHtml(session))).join("") + "</div>";
  }

  function daySlots(day) {
    return slots.filter((row) => row.thu === day).map((row) => {
      const block = blockFromRow(row, 0);
      const label = day + " · " + row.buoi + " · Tiết " + row.tiet_so;
      const style = `top:${timeTop(block.start)}px;height:${block.dur * PPM}px`;
      if (row.loai_khung !== LESSON) {
        return `<div class="ts-block busy-activity${block.dur < 25 ? " compact" : ""}" style="${style}">
          <span class="ts-block-title">${escapeHtml(row.ghi_chu || "Truy bài")}</span>
          <small>${timeRange(block)}</small></div>`;
      }
      return groupButton(label, [row], "ts-block busy-lesson" + (block.dur < 25 ? " compact" : ""), style,
        `<span class="ts-block-title">Tiết ${escapeHtml(row.tiet_so)}</span>
         <small>${timeRange(block)}</small><span class="busy-mark" aria-hidden="true">X</span><span class="busy-indirect-mark" aria-hidden="true">!</span>`,
        busySlotKey(row));
    }).join("");
  }

  wrap.innerHTML = `
    <div class="ts-tools">
      <label>Môn học <select data-blocked-subject>${subjects.map((row) =>
        `<option value="${escapeHtml(row.mon_id)}">${escapeHtml(row.ten_mon || row.mon_id)}</option>`).join("")}</select></label>
      <button type="button" class="secondary" data-copy-busy>Sao chép cấu hình môn</button>
      <button type="button" class="danger" data-clear-busy-current>Xóa ràng buộc của môn hiện tại</button>
    </div>
    <p class="muted matrix-note">Bấm vào tiết, buổi hoặc ngày để cấm hoặc bỏ cấm tổ chức môn hằng tuần. Dấu X đỏ là tiết môn không thể tổ chức.</p>
    <div class="busy-impact status" data-busy-impact></div>
    <div class="busy-timeline">${renderWeeklyTimeline(days, dayHeading, daySlots)}</div>`;

  const picker = wrap.querySelector("[data-blocked-subject]");
  const board = wrap.querySelector(".ts-board");
  const impact = wrap.querySelector("[data-busy-impact]");
  const controls = [...wrap.querySelectorAll("[data-subject-group]:enabled")];
  picker.value = subjectId;
  bindBusyCopy(wrap, {
    tables, table: "Mon_Ban", idField: "mon_id", picker,
    options: subjects.map((row) => ({ id: row.mon_id, name: row.ten_mon || row.mon_id })),
    onCopy: () => { onChange(subjectId); update(); },
  });
  const updateClear = bindBusyClear(wrap, {
    tables, table: "Mon_Ban", idField: "mon_id", picker,
    onClear: () => { update(); onChange(subjectId); },
    all: clearAll, allLabel: "Xóa ràng buộc của tất cả các môn",
  });

  function blockedKeys() {
    return new Set((tables.Mon_Ban || []).filter((row) => row.mon_id === subjectId).map(busySlotKey));
  }
  const fullyBlocked = (rows, keys) => rows.every((row) => keys.has(busySlotKey(row)));

  function update() {
    updateClear();
    const keys = blockedKeys();
    for (const button of controls) {
      button.setAttribute("aria-pressed", fullyBlocked(groups[button.dataset.subjectGroup], keys));
    }
    applyBusyImpact(board, impact, "subject", subjectId, tables, lessons, getMinWeek());
  }

  function toggle(rows) {
    tables.Mon_Ban ||= [];
    const keys = blockedKeys();
    if (fullyBlocked(rows, keys)) {
      const affected = new Set(rows.map(busySlotKey));
      tables.Mon_Ban = tables.Mon_Ban.filter((row) => row.mon_id !== subjectId || !affected.has(busySlotKey(row)));
    } else {
      for (const row of rows) {
        const key = busySlotKey(row);
        if (keys.has(key)) continue;
        tables.Mon_Ban.push({ mon_id: subjectId, thu: row.thu, buoi: row.buoi, tiet_so: Number(row.tiet_so) });
        keys.add(key);
      }
    }
    update();
    onChange(subjectId);
  }

  picker.onchange = () => {
    subjectId = picker.value;
    onChange(subjectId);
    update();
  };
  for (const button of controls) button.onclick = () => toggle(groups[button.dataset.subjectGroup]);
  update();
}
