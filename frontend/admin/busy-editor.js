import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { bindBusyClear, bindBusyCopy } from "./busy-copy.js";
import { applyBusyImpact } from "./busy-impact.js";
import { LESSON, PPM, blockFromRow, busySlotKey, timeRange, timeTop } from "./time-slot-data.js";
import { renderWeeklyTimeline, timelineDays } from "./weekly-timeline.js";

const BUSY_NOTE = "Bấm chuột trái vào ô tiết để xem đầy đủ chi tiết và cấm/bỏ cấm; bấm đúp để cấm/bỏ cấm nhanh; bấm buổi hoặc ngày để chặn cả nhóm.";

const BUSY_CONFIG = {
  teacher_unavailable_slots: {
    mode: "teacher",
    idField: "teacher_id",
    label: "Giáo viên",
    copyLabel: "Sao chép cấu hình giáo viên",
    clearCurrentLabel: "Xóa ràng buộc của giáo viên hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả giáo viên",
    emptyMessage: "Hãy lưu ít nhất một giáo viên và tạo tiết trong bảng Khung giờ học.",
    note: BUSY_NOTE,
    entities: (tables) => (tables.teachers || [])
      .filter((row) => row.teacher_id)
      .sort((a, b) => String(a.teacher_id).localeCompare(String(b.teacher_id), "vi", { numeric: true }))
      .map((row) => ({ id: row.teacher_id, name: formatTeacherLabel(row.teacher_id, row.display_name) })),
    makeRow: (id, slot) => ({ teacher_id: id, weekday: slot.weekday, session: slot.session, period_number: Number(slot.period_number) }),
  },
  class_unavailable_slots: {
    mode: "class",
    idField: "class_id",
    label: "Lớp",
    copyLabel: "Sao chép cấu hình lớp",
    clearCurrentLabel: "Xóa ràng buộc của lớp hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả các lớp",
    emptyMessage: "Hãy lưu ít nhất một lớp và tạo tiết trong bảng Khung giờ học.",
    note: BUSY_NOTE,
    entities: (tables) => (tables.classes || [])
      .filter((row) => row.class_id)
      .sort((a, b) => (Number(a.grade) - Number(b.grade))
        || String(a.name || a.class_id).localeCompare(String(b.name || b.class_id), "vi", { numeric: true }))
      .map((row) => ({
        id: row.class_id,
        name: row.name || row.class_id,
        grade: String(row.grade || String(row.name || row.class_id).trim().match(/^\d+/)?.[0] || "").trim(),
      })),
    makeRow: (id, slot) => ({ class_id: id, weekday: slot.weekday, session: slot.session, period_number: Number(slot.period_number) }),
  },
  subject_unavailable_slots: {
    mode: "subject",
    idField: "subject_id",
    label: "Môn học",
    copyLabel: "Sao chép cấu hình môn",
    clearCurrentLabel: "Xóa ràng buộc của môn hiện tại",
    clearAllLabel: "Xóa ràng buộc của tất cả các môn",
    emptyMessage: "Hãy lưu ít nhất một môn học và tạo tiết trong bảng Khung giờ học.",
    note: BUSY_NOTE,
    entities: (tables) => (tables.subjects || [])
      .filter((row) => row.subject_id)
      .map((row) => ({ id: row.subject_id, name: row.name || row.subject_id })),
    makeRow: (id, slot) => ({ subject_id: id, weekday: slot.weekday, session: slot.session, period_number: Number(slot.period_number) }),
  },
};

const AXIS_TABS = [
  { table: "class_unavailable_slots", label: "Theo lớp" },
  { table: "subject_unavailable_slots", label: "Theo môn" },
  { table: "teacher_unavailable_slots", label: "Theo giáo viên" },
];

export function renderBusyEditor(
  wrap, table, tables, preferredId, onChange, clearAll, getMinWeek = () => 0, onSwitchAxis = null,
) {
  const cfg = BUSY_CONFIG[table];
  const entities = cfg.entities(tables);
  const slots = (tables.time_slots || []).filter((row) => row.weekday);
  const lessons = slots.filter((row) => row.slot_type === LESSON);
  const axisBar = onSwitchAxis
    ? `<div class="row busy-axis-bar" role="group" aria-label="Góc nhìn">${AXIS_TABS.map((axis) => {
      const active = axis.table === table;
      return `<button type="button" data-busy-axis="${axis.table}" aria-pressed="${active}"${active ? "" : ' class="secondary"'}>${escapeHtml(axis.label)}</button>`;
    }).join("")}</div>`
    : "";
  const bindAxisTabs = () => {
    if (!onSwitchAxis) return;
    for (const axisButton of wrap.querySelectorAll("[data-busy-axis]")) {
      axisButton.onclick = () => onSwitchAxis(axisButton.dataset.busyAxis);
    }
  };
  if (!entities.length || !lessons.length) {
    wrap.innerHTML = `${axisBar}<p class="status empty-grid">${escapeHtml(cfg.emptyMessage)}</p>`;
    bindAxisTabs();
    return;
  }

  let selectedId = entities.some((item) => item.id === preferredId) ? preferredId : entities[0].id;
  const entityNameById = new Map(entities.map((item) => [item.id, item.name]));
  const days = timelineDays(slots.map((row) => row.weekday));
  const groups = [];
  const slotByKey = new Map();

  function groupButton(label, rows, className = "", style = "", content = escapeHtml(label), busyKey = "") {
    const index = groups.push(rows) - 1;
    const keyAttr = busyKey ? ` data-busy-key="${escapeHtml(busyKey)}"` : "";
    return `<button type="button" class="${className}" style="${style}" data-busy-group="${index}"${keyAttr}
      aria-label="${escapeHtml(label)}" aria-pressed="false"${rows.length ? "" : " disabled"}>${content}</button>`;
  }

  function dayHeading(day) {
    const rows = lessons.filter((row) => row.weekday === day);
    const sessions = ["Sáng", "Chiều"].filter((session) => rows.some((row) => row.session === session));
    const sub = rows.length ? "Cả ngày" : "Không có tiết";
    return groupButton(`${day} · Cả ngày`, rows, "busy-day", "",
      `<span>${escapeHtml(day)}</span><small>${sub}</small>`) +
      '<div class="busy-sessions">' + sessions.map((session) => groupButton(`${day} · ${session}`,
        rows.filter((row) => row.session === session), "secondary", "", escapeHtml(session))).join("") + "</div>";
  }

  function daySlots(day) {
    return slots.filter((row) => row.weekday === day).map((row) => {
      const block = blockFromRow(row, 0);
      const compact = block.dur < 25 ? " compact" : "";
      const style = `top:${timeTop(block.start)}px;height:${block.dur * PPM}px`;
      if (row.slot_type !== LESSON) {
        return `<div class="ts-block busy-activity${compact}" style="${style}">
          <span class="ts-block-title">Truy bài</span>
          <small>${timeRange(block)}</small></div>`;
      }
      const key = busySlotKey(row);
      const label = `${day} · ${row.session} · Tiết ${row.period_number}`;
      slotByKey.set(key, { row, label, range: timeRange(block) });
      return groupButton(label, [row], `ts-block busy-lesson${compact}`, style,
        `<span class="ts-block-title">Tiết ${escapeHtml(row.period_number)}</span>
         <small>${timeRange(block)}</small>
         <span class="busy-mark" aria-hidden="true">X</span>
         <span class="busy-indirect-mark" aria-hidden="true">!</span>`,
        key);
    }).join("");
  }

  wrap.innerHTML = `
    ${axisBar}
    <div class="ts-tools">
      <label>${escapeHtml(cfg.label)} <select data-busy-picker>${entities.map((item) =>
        `<option value="${escapeHtml(item.id)}">${escapeHtml(item.name)}</option>`).join("")}</select></label>
      <button type="button" class="secondary" data-copy-busy>${escapeHtml(cfg.copyLabel)}</button>
      <button type="button" class="danger" data-clear-busy-current>${escapeHtml(cfg.clearCurrentLabel)}</button>
    </div>
    <p class="muted matrix-note">${escapeHtml(cfg.note)}</p>
    <div class="busy-impact status" data-busy-impact></div>
    <div class="busy-timeline">${renderWeeklyTimeline(days, dayHeading, daySlots)}</div>
    <aside class="busy-inspector" data-busy-inspector role="dialog" aria-label="Chi tiết khung giờ" hidden></aside>`;

  bindAxisTabs();

  const picker = wrap.querySelector("[data-busy-picker]");
  const board = wrap.querySelector(".ts-board");
  const impact = wrap.querySelector("[data-busy-impact]");
  const inspector = wrap.querySelector("[data-busy-inspector]");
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
  const fullyBlocked = (rows, keys) => rows.length > 0 && rows.every((row) => keys.has(busySlotKey(row)));
  let currentImpact = { indirect: new Map(), partial: new Map(), details: new Map() };
  let inspectedKey = null;

  function actionableRows(rows, keys, indirect) {
    return rows.filter((row) => {
      const key = busySlotKey(row);
      return keys.has(key) || !indirect.has(key);
    });
  }

  function closeInspector() {
    inspectedKey = null;
    inspector.hidden = true;
    for (const cell of board.querySelectorAll("[data-inspecting]")) {
      delete cell.dataset.inspecting;
    }
  }

  function renderInspector(anchorCell = null) {
    for (const cell of board.querySelectorAll("[data-inspecting]")) {
      delete cell.dataset.inspecting;
    }
    if (!inspectedKey || !slotByKey.has(inspectedKey)) {
      inspector.hidden = true;
      return;
    }
    const cell = anchorCell || board.querySelector(`[data-busy-key="${CSS.escape(inspectedKey)}"]`);
    if (cell) {
      cell.dataset.inspecting = "true";
      const rect = cell.getBoundingClientRect();
      inspector.classList.toggle("is-left", rect.left + rect.width / 2 > window.innerWidth / 2);
    }

    const meta = slotByKey.get(inspectedKey);
    const keys = blockedKeys();
    const isPressed = keys.has(inspectedKey);
    const isIndirect = currentImpact.indirect.has(inspectedKey);
    const isPartial = currentImpact.partial.has(inspectedKey);
    const detail = currentImpact.details.get(inspectedKey) || { headline: "", sections: [] };

    let statusBadge = '<span class="busy-badge is-open">Mở hoàn toàn</span>';
    if (isPressed) statusBadge = '<span class="busy-badge is-blocked">Đã cấm trực tiếp (X)</span>';
    else if (isIndirect) statusBadge = '<span class="busy-badge is-indirect">Khóa gián tiếp (!)</span>';
    else if (isPartial) statusBadge = '<span class="busy-badge is-partial">Hạn chế một phần</span>';

    let actionHtml = "";
    if (isPressed) {
      actionHtml = '<button type="button" class="secondary" data-inspector-toggle>Bỏ cấm tiết này</button>';
    } else if (isIndirect) {
      actionHtml = '<span class="muted busy-inspector-locked-note">Đã khóa gián tiếp 100% — không thể cấm thêm</span>';
    } else {
      actionHtml = '<button type="button" class="danger" data-inspector-toggle>Cấm tiết này</button>';
    }

    const sectionsHtml = (detail.sections || []).map((sec) => `
      <div class="busy-inspector-section">
        <div class="busy-inspector-sec-title">${escapeHtml(sec.title)}</div>
        <div class="busy-inspector-chips">${sec.items.map((item) =>
          `<span class="busy-chip is-${sec.tone}">${escapeHtml(item)}</span>`).join("")}</div>
      </div>`).join("");

    const entityTitle = `${cfg.label}: ${entityNameById.get(selectedId) || selectedId}`;
    inspector.innerHTML = `
      <div class="busy-inspector-head">
        <div>
          <div class="busy-inspector-slot">${escapeHtml(meta.label)} <small>(${escapeHtml(meta.range)})</small></div>
          <div class="busy-inspector-entity">${escapeHtml(entityTitle)}</div>
        </div>
        <button type="button" class="secondary busy-inspector-close" data-inspector-close aria-label="Đóng chi tiết">×</button>
      </div>
      <div class="busy-inspector-bar">
        ${statusBadge}
        ${actionHtml}
      </div>
      <p class="busy-inspector-headline">${escapeHtml(detail.headline)}</p>
      ${sectionsHtml}`;
    inspector.hidden = false;

    const closeBtn = inspector.querySelector("[data-inspector-close]");
    if (closeBtn) closeBtn.onclick = closeInspector;
    const toggleBtn = inspector.querySelector("[data-inspector-toggle]");
    if (toggleBtn) toggleBtn.onclick = () => toggle([meta.row]);
  }

  function update() {
    updateClear();
    const keys = blockedKeys();
    for (const button of controls) {
      if (!button.dataset.busyKey) continue;
      button.setAttribute("aria-pressed", String(keys.has(button.dataset.busyKey)));
    }
    currentImpact = applyBusyImpact(board, impact, cfg.mode, selectedId, tables, lessons, getMinWeek());
    for (const button of controls) {
      if (button.dataset.busyKey) continue;
      const rows = groups[button.dataset.busyGroup];
      const actionable = actionableRows(rows, keys, currentImpact.indirect);
      const lockedGroup = actionable.length === 0;
      const pressed = !lockedGroup && fullyBlocked(actionable, keys);
      button.setAttribute("aria-pressed", String(pressed));
      if (lockedGroup) {
        button.dataset.indirectLocked = "true";
        button.setAttribute("aria-disabled", "true");
        button.title = "Tất cả các tiết trong nhóm này đã bị khóa gián tiếp từ bảng ràng buộc khác.";
      } else {
        delete button.dataset.indirectLocked;
        button.removeAttribute("aria-disabled");
        button.removeAttribute("title");
      }
      if (button.classList.contains("busy-day")) {
        const sub = button.querySelector("small");
        if (sub) sub.textContent = lockedGroup ? "Đã khóa gián tiếp" : pressed ? "Bỏ chặn cả ngày" : "Chặn cả ngày";
      }
    }
    if (inspectedKey) renderInspector();
  }

  function toggle(rows) {
    tables[table] ||= [];
    const keys = blockedKeys();
    const actionable = actionableRows(rows, keys, currentImpact.indirect);
    if (!actionable.length) return;
    if (fullyBlocked(actionable, keys)) {
      const affected = new Set(actionable.map(busySlotKey));
      tables[table] = tables[table].filter((row) => row[cfg.idField] !== selectedId || !affected.has(busySlotKey(row)));
    } else {
      for (const row of actionable) {
        const key = busySlotKey(row);
        if (keys.has(key) || currentImpact.indirect.has(key)) continue;
        tables[table].push(cfg.makeRow(selectedId, row));
        keys.add(key);
      }
    }
    update();
    onChange(selectedId);
  }

  const onKeyDown = (event) => {
    if (!inspector.isConnected) {
      document.removeEventListener("keydown", onKeyDown);
      return;
    }
    if (event.key === "Escape" && !inspector.hidden) closeInspector();
  };
  document.addEventListener("keydown", onKeyDown);

  picker.onchange = () => {
    selectedId = picker.value;
    onChange(selectedId);
    update();
  };
  for (const button of controls) {
    if (button.dataset.busyKey) {
      button.onclick = () => {
        inspectedKey = button.dataset.busyKey;
        renderInspector(button);
      };
      button.ondblclick = (event) => {
        event.preventDefault();
        toggle(groups[button.dataset.busyGroup]);
      };
    } else {
      button.onclick = () => toggle(groups[button.dataset.busyGroup]);
    }
  }
  update();

  return () => {
    document.removeEventListener("keydown", onKeyDown);
  };
}
