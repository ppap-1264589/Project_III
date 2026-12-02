import { escapeHtml } from "./helpers.js";
import { bindBusyClear, bindBusyCopy } from "./busy-copy.js";
import { applyBusyImpact } from "./busy-impact.js";
import { LESSON, PPM, blockFromRow, busySlotKey, timeRange, timeTop } from "./time-slot-data.js";
import { renderWeeklyTimeline, timelineDays } from "./weekly-timeline.js";

export function renderClassBusy(wrap, tables, preferred, onChange, clearAll) {
  const classes = (tables.Lop || []).filter((row) => row.lop_id).sort((a, b) =>
    (Number(a.khoi) - Number(b.khoi)) || String(a.ten_lop || a.lop_id).localeCompare(String(b.ten_lop || b.lop_id), "vi", { numeric: true }));
  const slots = tables.KhungGio.filter((row) => row.thu);
  const lessons = slots.filter((row) => row.loai_khung === LESSON);
  if (!classes.length || !lessons.length) {
    wrap.innerHTML = '<p class="status">Hãy lưu ít nhất một lớp và tạo tiết trong bảng Khung giờ học.</p>';
    return;
  }

  let classId = classes.some((row) => row.lop_id === preferred) ? preferred : classes[0].lop_id;
  const days = timelineDays(slots.map((row) => row.thu));
  const groups = [];
  function groupButton(label, rows, className = "", style = "", content = escapeHtml(label), busyKey = "") {
    const index = groups.push(rows) - 1;
    const keyAttr = busyKey ? ` data-busy-key="${escapeHtml(busyKey)}"` : "";
    return `<button type="button" class="${className}" style="${style}" data-class-group="${index}"${keyAttr}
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
      <label>Lớp <select data-blocked-class>${classes.map((row) =>
        `<option value="${escapeHtml(row.lop_id)}">${escapeHtml(row.ten_lop || row.lop_id)}</option>`).join("")}</select></label>
      <button type="button" class="secondary" data-copy-busy>Sao chép cấu hình lớp</button>
      <button type="button" class="danger" data-clear-busy-current>Xóa ràng buộc của lớp hiện tại</button>
    </div>
    <p class="muted matrix-note">Bấm vào tiết, buổi hoặc ngày để chặn hoặc bỏ chặn hằng tuần. Dấu X đỏ là tiết lớp không thể học.</p>
    <div class="busy-impact status" data-busy-impact></div>
    <div class="busy-timeline">${renderWeeklyTimeline(days, dayHeading, daySlots)}</div>`;
  const picker = wrap.querySelector("[data-blocked-class]");
  const board = wrap.querySelector(".ts-board");
  const impact = wrap.querySelector("[data-busy-impact]");
  const controls = [...wrap.querySelectorAll("[data-class-group]:enabled")];
  picker.value = classId;
  bindBusyCopy(wrap, {
    tables, table: "Lop_Ban", idField: "lop_id", picker,
    options: classes.map((row) => ({
      id: row.lop_id,
      name: row.ten_lop || row.lop_id,
      grade: String(row.khoi || String(row.ten_lop || row.lop_id).trim().match(/^\d+/)?.[0] || "").trim(),
    })),
    onCopy: () => { onChange(classId); update(); },
  });
  const updateClear = bindBusyClear(wrap, {
    tables, table: "Lop_Ban", idField: "lop_id", picker,
    onClear: () => { update(); onChange(classId); },
    all: clearAll, allLabel: "Xóa ràng buộc của tất cả các lớp",
  });

  function blockedKeys() {
    return new Set(tables.Lop_Ban.filter((row) => row.lop_id === classId).map(busySlotKey));
  }
  const fullyBlocked = (rows, keys) => rows.every((row) => keys.has(busySlotKey(row)));

  function update() {
    updateClear();
    const keys = blockedKeys();
    for (const button of controls) {
      button.setAttribute("aria-pressed", fullyBlocked(groups[button.dataset.classGroup], keys));
    }
    applyBusyImpact(board, impact, "class", classId, tables, lessons);
  }

  function toggle(rows) {
    const keys = blockedKeys();
    if (fullyBlocked(rows, keys)) {
      const affected = new Set(rows.map(busySlotKey));
      tables.Lop_Ban = tables.Lop_Ban.filter((row) => row.lop_id !== classId || !affected.has(busySlotKey(row)));
    } else {
      for (const row of rows) {
        const key = busySlotKey(row);
        if (keys.has(key)) continue;
        tables.Lop_Ban.push({ lop_id: classId, thu: row.thu, buoi: row.buoi, tiet_so: Number(row.tiet_so) });
        keys.add(key);
      }
    }
    update();
    onChange(classId);
  }

  picker.onchange = () => {
    classId = picker.value;
    onChange(classId);
    update();
  };
  for (const button of controls) button.onclick = () => toggle(groups[button.dataset.classGroup]);
  update();
}
