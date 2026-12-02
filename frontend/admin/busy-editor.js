import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { bindBusyClear, bindBusyCopy } from "./busy-copy.js";
import { applyBusyImpact } from "./busy-impact.js";
import { LESSON, PPM, blockFromRow, busySlotKey, timeRange, timeTop } from "./time-slot-data.js";
import { renderWeeklyTimeline, timelineDays } from "./weekly-timeline.js";

const BUSY_CONFIG = {
  GV_Ban: {
    mode: "teacher",
    idField: "giao_vien_id",
    label: "Giáo viên",
    copyLabel: "Sao chép cấu hình giáo viên",
    clearCurrentLabel: "Xóa ràng buộc của giáo viên hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả giáo viên",
    emptyMessage: "Hãy lưu ít nhất một giáo viên và tạo tiết trong bảng Khung giờ học.",
    note: "Bấm tiết, buổi hoặc ngày để đổi giữa có thể dạy (xanh) và không thể dạy (đỏ, dấu X). Áp dụng cho mọi tuần.",
    entities: (tables) => (tables.GiaoVien || [])
      .filter((row) => row.giao_vien_id)
      .sort((a, b) => String(a.giao_vien_id).localeCompare(String(b.giao_vien_id), "vi", { numeric: true }))
      .map((row) => ({ id: row.giao_vien_id, name: formatTeacherLabel(row.giao_vien_id, row.ten_hien_thi) })),
    makeRow: (id, slot) => ({
      giao_vien_id: id, thu: slot.thu, buoi: slot.buoi,
      tiet_so: Number(slot.tiet_so), ghi_chu: "Đánh dấu trên giao diện",
    }),
  },
  Lop_Ban: {
    mode: "class",
    idField: "lop_id",
    label: "Lớp",
    copyLabel: "Sao chép cấu hình lớp",
    clearCurrentLabel: "Xóa ràng buộc của lớp hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả các lớp",
    emptyMessage: "Hãy lưu ít nhất một lớp và tạo tiết trong bảng Khung giờ học.",
    note: "Bấm tiết, buổi hoặc ngày để chặn hoặc bỏ chặn hằng tuần. Dấu X đỏ là tiết lớp không thể học.",
    entities: (tables) => (tables.Lop || [])
      .filter((row) => row.lop_id)
      .sort((a, b) => (Number(a.khoi) - Number(b.khoi))
        || String(a.ten_lop || a.lop_id).localeCompare(String(b.ten_lop || b.lop_id), "vi", { numeric: true }))
      .map((row) => ({
        id: row.lop_id,
        name: row.ten_lop || row.lop_id,
        grade: String(row.khoi || String(row.ten_lop || row.lop_id).trim().match(/^\d+/)?.[0] || "").trim(),
      })),
    makeRow: (id, slot) => ({ lop_id: id, thu: slot.thu, buoi: slot.buoi, tiet_so: Number(slot.tiet_so) }),
  },
  Mon_Ban: {
    mode: "subject",
    idField: "mon_id",
    label: "Môn học",
    copyLabel: "Sao chép cấu hình môn",
    clearCurrentLabel: "Xóa ràng buộc của môn hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả các môn",
    emptyMessage: "Hãy lưu ít nhất một môn học và tạo tiết trong bảng Khung giờ học.",
    note: "Bấm tiết, buổi hoặc ngày để cấm hoặc bỏ cấm tổ chức môn hằng tuần. Dấu X đỏ là tiết môn không thể tổ chức.",
    entities: (tables) => (tables.Mon || [])
      .filter((row) => row.mon_id)
      .map((row) => ({ id: row.mon_id, name: row.ten_mon || row.mon_id })),
    makeRow: (id, slot) => ({ mon_id: id, thu: slot.thu, buoi: slot.buoi, tiet_so: Number(slot.tiet_so) }),
  },
};

export function renderBusyEditor(wrap, table, tables, preferredId, onChange, clearAll, getMinWeek = () => 0) {
  const cfg = BUSY_CONFIG[table];
  const entities = cfg.entities(tables);
  const slots = (tables.KhungGio || []).filter((row) => row.thu);
  const lessons = slots.filter((row) => row.loai_khung === LESSON);
  if (!entities.length || !lessons.length) {
    wrap.innerHTML = `<p class="status empty-grid">${escapeHtml(cfg.emptyMessage)}</p>`;
    return;
  }

  let selectedId = entities.some((item) => item.id === preferredId) ? preferredId : entities[0].id;
  const days = timelineDays(slots.map((row) => row.thu));
  const groups = [];

  function groupButton(label, rows, className = "", style = "", content = escapeHtml(label), busyKey = "") {
    const index = groups.push(rows) - 1;
    const keyAttr = busyKey ? ` data-busy-key="${escapeHtml(busyKey)}"` : "";
    return `<button type="button" class="${className}" style="${style}" data-busy-group="${index}"${keyAttr}
      aria-label="${escapeHtml(label)}" aria-pressed="false"${rows.length ? "" : " disabled"}>${content}</button>`;
  }

  function dayHeading(day) {
    const rows = lessons.filter((row) => row.thu === day);
    const sessions = ["Sáng", "Chiều"].filter((session) => rows.some((row) => row.buoi === session));
    const sub = rows.length ? "Cả ngày" : "Không có tiết";
    return groupButton(`${day} · Cả ngày`, rows, "busy-day", "",
      `<span>${escapeHtml(day)}</span><small>${sub}</small>`) +
      '<div class="busy-sessions">' + sessions.map((session) => groupButton(`${day} · ${session}`,
        rows.filter((row) => row.buoi === session), "secondary", "", escapeHtml(session))).join("") + "</div>";
  }

  function daySlots(day) {
    return slots.filter((row) => row.thu === day).map((row) => {
      const block = blockFromRow(row, 0);
      const compact = block.dur < 25 ? " compact" : "";
      const style = `top:${timeTop(block.start)}px;height:${block.dur * PPM}px`;
      if (row.loai_khung !== LESSON) {
        return `<div class="ts-block busy-activity${compact}" style="${style}">
          <span class="ts-block-title">${escapeHtml(row.ghi_chu || "Truy bài")}</span>
          <small>${timeRange(block)}</small></div>`;
      }
      const label = `${day} · ${row.buoi} · Tiết ${row.tiet_so}`;
      return groupButton(label, [row], `ts-block busy-lesson${compact}`, style,
        `<span class="ts-block-title">Tiết ${escapeHtml(row.tiet_so)}</span>
         <small>${timeRange(block)}</small>
         <span class="busy-mark" aria-hidden="true">X</span>
         <span class="busy-indirect-mark" aria-hidden="true">!</span>`,
        busySlotKey(row));
    }).join("");
  }

  wrap.innerHTML = `
    <div class="ts-tools">
      <label>${escapeHtml(cfg.label)} <select data-busy-picker>${entities.map((item) =>
        `<option value="${escapeHtml(item.id)}">${escapeHtml(item.name)}</option>`).join("")}</select></label>
      <button type="button" class="secondary" data-copy-busy>${escapeHtml(cfg.copyLabel)}</button>
      <button type="button" class="danger" data-clear-busy-current>${escapeHtml(cfg.clearCurrentLabel)}</button>
    </div>
    <p class="muted matrix-note">${escapeHtml(cfg.note)}</p>
    <div class="busy-impact status" data-busy-impact></div>
    <div class="busy-timeline">${renderWeeklyTimeline(days, dayHeading, daySlots)}</div>`;

  const picker = wrap.querySelector("[data-busy-picker]");
  const board = wrap.querySelector(".ts-board");
  const impact = wrap.querySelector("[data-busy-impact]");
  const controls = [...wrap.querySelectorAll("[data-busy-group]:enabled")];
  picker.value = selectedId;

  bindBusyCopy(wrap, {
    tables, table, idField: cfg.idField, picker, options: entities,
    onCopy: () => { onChange(selectedId); update(); },
  });
  const updateClear = bindBusyClear(wrap, {
    tables, table, idField: cfg.idField, picker,
    onClear: () => { update(); onChange(selectedId); },
    all: clearAll, allLabel: cfg.clearAllLabel,
  });

  const blockedKeys = () => new Set(
    (tables[table] || []).filter((row) => row[cfg.idField] === selectedId).map(busySlotKey),
  );
  const fullyBlocked = (rows, keys) => rows.every((row) => keys.has(busySlotKey(row)));

  function update() {
    updateClear();
    const keys = blockedKeys();
    for (const button of controls) {
      const pressed = fullyBlocked(groups[button.dataset.busyGroup], keys);
      button.setAttribute("aria-pressed", String(pressed));
      if (button.classList.contains("busy-day")) {
        const sub = button.querySelector("small");
        if (sub) sub.textContent = pressed ? "Bỏ chặn cả ngày" : "Chặn cả ngày";
      }
    }
    applyBusyImpact(board, impact, cfg.mode, selectedId, tables, lessons, getMinWeek());
  }

  function toggle(rows) {
    tables[table] ||= [];
    const keys = blockedKeys();
    if (fullyBlocked(rows, keys)) {
      const affected = new Set(rows.map(busySlotKey));
      tables[table] = tables[table].filter((row) => row[cfg.idField] !== selectedId || !affected.has(busySlotKey(row)));
    } else {
      for (const row of rows) {
        const key = busySlotKey(row);
        if (keys.has(key)) continue;
        tables[table].push(cfg.makeRow(selectedId, row));
        keys.add(key);
      }
    }
    update();
    onChange(selectedId);
  }

  picker.onchange = () => {
    selectedId = picker.value;
    onChange(selectedId);
    update();
  };
  for (const button of controls) button.onclick = () => toggle(groups[button.dataset.busyGroup]);
  update();
}
