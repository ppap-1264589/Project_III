import { errorText, escapeHtml as esc, fetchJsonWithRetry, formatTeacherLabel, readResponse } from "./helpers.js";
import { bindConfigurationCopy } from "./busy-copy.js";
import { confirmDelete } from "./table-grid.js";
import { busySlotKey } from "./time-slot-data.js";

export const lessonOptionTables = {
  lesson_options_class: ["class", "Lớp", "Cho phép / ngăn cấm tiết theo lớp"],
  lesson_options_teacher: ["teacher", "Giáo viên", "Cho phép / ngăn cấm tiết theo giáo viên"],
  lesson_options_subject: ["subject", "Môn", "Cho phép / ngăn cấm tiết theo môn"],
};

const kinds = ["class", "subject", "teacher"];
const modes = { allow: "Cho phép", forbid: "Ngăn cấm" };
const drafts = new Map();
const selections = new Map();
const overviewCache = new Map();
const detailCache = new Map();
let activeOptionSession = null;

export function invalidateOptionCache() {
  overviewCache.clear();
  detailCache.clear();
}
export function discardOptionDrafts() {
  drafts.clear();
  activeOptionSession = null;
}
const keyOf = JSON.stringify;
const oppositeMode = (mode) => mode === "allow" ? "forbid" : "allow";
const sameRows = (a, b) => keyOf(a.map(keyOf).sort()) === keyOf(b.map(keyOf).sort());
const slotLabelOf = (slot) => `${slot.weekday} · ${slot.session} · Tiết ${slot.period}`;
const slotTimeOf = (slot) => busySlotKey({ thu: slot.weekday, buoi: slot.session, tiet_so: slot.period });
const rowsForScope = (rows, scope, owner, id) => {
  const index = kinds.indexOf(scope) + 2;
  return rows.filter((row) => row[index] === owner && (id === undefined || row[1] === id));
};

function confirmedRows(state, kind) {
  const index = kinds.indexOf(kind) + 2;
  return state.rows.filter((row) => !state.pending.has(keyOf([row[index], row[1]])))
    .concat(...state.pending.values());
}

function hasUnconfirmedOptionEdits(state, scope) {
  if (state.edits.size > 0) return true;
  for (const [key, pendingRows] of state.pending) {
    const [owner, id] = JSON.parse(key);
    if (!sameRows(pendingRows, rowsForScope(state.rows, scope, owner, id))) return true;
  }
  return false;
}

export function dirtyOptionScopes() {
  const dirty = [];
  for (const [table, [scope]] of Object.entries(lessonOptionTables)) {
    const state = drafts.get(scope);
    if (!state) continue;
    if (!sameRows(state.rows, state.previous) || hasUnconfirmedOptionEdits(state, scope)) {
      dirty.push(table);
    }
  }
  return dirty;
}

export function validateOptionDrafts() {
  for (const [, [scope, , title]] of Object.entries(lessonOptionTables)) {
    const state = drafts.get(scope);
    if (state && hasUnconfirmedOptionEdits(state, scope)) {
      throw new Error(`Bảng “${title}” còn tiết đang chỉnh sửa chưa xác nhận (✓). Hãy xác nhận hoặc bỏ chọn trước khi lưu.`);
    }
  }
}

function checkAvailabilityConflicts(scope, metadata, tables, rows, baseline) {
  const others = new Set(kinds.filter((kind) => kind !== scope && drafts.has(kind))
    .flatMap((kind) => confirmedRows(drafts.get(kind), kind)).map(keyOf));
  const previous = new Set(baseline.map(keyOf));
  const additions = rows.filter((row) => !previous.has(keyOf(row)));
  const unsavedBusy = {
    class: new Set((tables.Lop_Ban ?? []).map((row) => keyOf([row.lop_id, busySlotKey(row)]))),
    teacher: new Set((tables.GV_Ban ?? []).map((row) => keyOf([row.giao_vien_id, busySlotKey(row)]))),
  };
  const assignmentBlocked = (kind, owner, slot) =>
    unsavedBusy[kind]?.has(keyOf([owner, slotTimeOf(slot)]))
    || metadata.busy_slots_by_kind?.[kind]?.[owner]?.includes(slot.id);
  const conflictsBySlot = new Map();
  const slotsById = new Map(metadata.slots.map((slot) => [slot.id, slot]));
  for (const [mode, id, classId, subjectId, teacherId] of additions) {
    const slot = slotsById.get(id);
    if (!slot) continue;
    const className = metadata.names.class[classId] ?? classId;
    const subjectName = metadata.names.subject[subjectId] ?? subjectId;
    const teacherName = metadata.names.teacher[teacherId] ?? teacherId;
    const reasons = [];
    if (assignmentBlocked("class", classId, slot)) reasons.push(`lớp ${className} không thể học`);
    if (assignmentBlocked("teacher", teacherId, slot)) reasons.push(`giáo viên ${teacherName} (${teacherId}) không thể dạy`);
    if (!reasons.length) continue;
    if (!conflictsBySlot.has(id)) conflictsBySlot.set(id, []);
    conflictsBySlot.get(id).push(
      `• ${modes[mode]} — ${className} · ${subjectName} · ${teacherName} (${teacherId}): ${reasons.join("; ")}.`,
    );
  }
  if (conflictsBySlot.size) {
    const details = metadata.slots.flatMap((slot) => conflictsBySlot.has(slot.id)
      ? [slotLabelOf(slot), ...conflictsBySlot.get(slot.id)] : []);
    throw new Error(["Kiểm tra các phương án trùng giờ dưới đây.", ...details].join("\n"));
  }
  if (additions.some(([mode, ...ids]) => others.has(keyOf([oppositeMode(mode), ...ids])))) {
    throw new Error("Phương án trùng với một phương án đối diện đã xác nhận ở bảng khác.");
  }
}

export async function saveOptionDrafts(tables) {
  validateOptionDrafts();
  const toSave = Object.values(lessonOptionTables)
    .map(([scope]) => ({ scope, state: drafts.get(scope) }))
    .filter(({ state }) => state && !sameRows(state.rows, state.previous));
  if (!toSave.length) return false;
  toSave.sort((a, b) => {
    const prevA = new Set(a.state.previous.map(keyOf));
    const prevB = new Set(b.state.previous.map(keyOf));
    const hasAddA = a.state.rows.some((row) => !prevA.has(keyOf(row))) ? 1 : 0;
    const hasAddB = b.state.rows.some((row) => !prevB.has(keyOf(row))) ? 1 : 0;
    return hasAddA - hasAddB;
  });
  const metadata = await cachedRead(overviewCache, {});
  for (const { scope, state } of toSave) {
    checkAvailabilityConflicts(scope, metadata, tables, state.rows, state.previous);
    await request({ scope, preview: false }, { rows: state.rows, previous: state.previous });
    state.previous = metadata.rows_by_scope[scope] = state.rows;
    detailCache.clear();
  }
  if (activeOptionSession?.isConnected()) {
    await activeOptionSession.refresh(metadata);
  }
  return true;
}

async function request(params, payload) {
  const path = payload ? "/batch" : "";
  const url = "/api/timetable/constraints/lesson-options" + path + "?" + new URLSearchParams(params);
  let response, result;
  if (payload) {
    response = await fetch(url, {
      cache: "no-store",
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    result = await readResponse(response);
  } else {
    ({ response, result } = await fetchJsonWithRetry(url));
  }
  if (!response.ok) throw new Error(errorText(result, "Không thể tải hoặc lưu phương án."));
  return result;
}

function cachedRead(cache, params) {
  const key = keyOf(params);
  if (!cache.has(key)) {
    const pending = request(params).catch((error) => {
      if (cache.get(key) === pending) cache.delete(key);
      throw error;
    });
    cache.set(key, pending);
  }
  return cache.get(key);
}

export async function renderLessonOptions(wrap, table, saveAll, clearAll, tables, showSaveSuccess, onChange) {
  const [scope, title] = lessonOptionTables[table];
  const ownerIndex = kinds.indexOf(scope) + 2;
  const noun = title.toLowerCase();
  const entityKey = `admin.lessonOptions.${scope}.entity`;
  const panel = document.createElement("div");
  panel.className = "lesson-blocks lesson-options";
  wrap.replaceChildren(panel);
  panel.innerHTML = `
    <div class="row">
      <label>${title} <select data-entity disabled></select></label>
      <button type="button" class="secondary" data-copy-busy disabled>Sao chép cấu hình ${noun}</button>
      <button type="button" class="danger" data-clear-owner hidden>Xóa ràng buộc của ${noun} hiện tại</button>
    </div>
    <div class="pin-grid" data-week></div>
    <div data-selection></div>
    <div class="status" role="status" hidden></div>
    <div data-editor></div>`;
  const entity = panel.querySelector("[data-entity]");
  const week = panel.querySelector("[data-week]");
  const editor = panel.querySelector("[data-editor]");
  const selectionBar = panel.querySelector("[data-selection]");
  const clearOwner = panel.querySelector("[data-clear-owner]");
  const status = panel.querySelector(".status");
  let metadata, state, slotId, generation = 0;
  let busy = false;
  const slotKey = (owner, id) => keyOf([owner, id]);
  const rowsFor = (rows, owner, id) => rows.filter((row) =>
    row[ownerIndex] === owner && (id === undefined || row[1] === id));
  const slotLabel = slotLabelOf;
  const checkedSlots = () => state.selected.get(entity.value) ?? new Set();
  const unsavedBusy = {
    class: new Set((tables.Lop_Ban ?? []).map((row) => keyOf([row.lop_id, busySlotKey(row)]))),
    teacher: new Set((tables.GV_Ban ?? []).map((row) => keyOf([row.giao_vien_id, busySlotKey(row)]))),
  };
  const slotTime = slotTimeOf;
  const locallyBlocked = (kind, owner, slot) => unsavedBusy[kind]?.has(keyOf([owner, slotTime(slot)]));
  const blockedSlots = (owner) => metadata.slots.filter((slot) =>
    metadata.busy_slots_by_kind[scope]?.[owner]?.includes(slot.id) || locallyBlocked(scope, owner, slot)
  ).map((slot) => slot.id);
  const replaceSlot = (rows, owner, id, replacement) =>
    rows.filter((row) => row[ownerIndex] !== owner || row[1] !== id).concat(replacement);

  clearAll.textContent = `Xóa ràng buộc của tất cả các ${noun}`;

  function show(message, style = "") {
    status.className = "status " + style;
    status.hidden = !message;
    status.textContent = message;
  }

  function drawWeek() {
    const { slots } = metadata;
    const unavailable = new Set(blockedSlots(entity.value));
    const days = [...new Set(slots.map((slot) => slot.weekday))];
    const rows = [...new Set(slots.map((slot) => keyOf([slot.session, slot.period])))];
    const countBySlot = new Map();
    for (const [mode, id] of rowsFor(state.rows, entity.value)) {
      const key = keyOf([mode, id]);
      countBySlot.set(key, (countBySlot.get(key) ?? 0) + 1);
    }
    week.innerHTML = days.length ? `<table><thead><tr><th scope="col">Buổi / tiết</th>
      ${days.map((day) => `<th scope="col">${esc(day)}</th>`).join("")}
      </tr></thead><tbody>${rows.map((row) => {
        const [session, period] = JSON.parse(row);
        return `<tr><th scope="row">${esc(session)} · ${period}</th>${days.map((day) => {
          const slot = slots.find((item) => item.weekday === day && item.session === session && item.period === period);
          if (!slot) return "<td>–</td>";
          if (unavailable.has(slot.id)) {
            const reason = scope === "class" ? "Lớp không thể học" : "Giáo viên không thể dạy";
            return `<td title="${reason}" style="text-align: center; vertical-align: middle"><span class="muted">${reason}</span></td>`;
          }
          const allow = countBySlot.get(keyOf(["allow", slot.id])) ?? 0;
          const forbid = countBySlot.get(keyOf(["forbid", slot.id])) ?? 0;
          const selected = checkedSlots().has(slot.id);
          return `<td><button type="button" data-slot="${esc(slot.id)}" aria-pressed="${selected}"
            class="secondary" ${slot.id === slotId ? 'data-active-slot' : ""}
            aria-label="${esc(`${day}, ${session}, tiết ${period}, ${allow} cho phép, ${forbid} ngăn cấm`)}">
            ${selected ? "• " : ""}${allow || forbid ? `✓ ${allow} · × ${forbid}` : "Chọn"}</button></td>`;
        }).join("")}</tr>`;
      }).join("")}</tbody></table>` : "<p>Chưa có khung giờ loại Tiết học.</p>";
  }

  function updateActions() {
    if (!panel.isConnected) return;
    saveAll.disabled = busy || state.pending.size > 0;
    clearAll.hidden = !state.rows.length && !state.pending.size;
    clearOwner.hidden = !rowsFor(state.rows, entity.value).length
      && ![...state.pending.keys()].some((key) => JSON.parse(key)[0] === entity.value);
    clearAll.disabled = busy;
    onChange?.();
  }

  function drawSelection() {
    const selected = checkedSlots();
    const canApply = slotId && selected.size > 1 &&
      ![...selected].some((id) => state.edits.has(slotKey(entity.value, id)));
    selectionBar.innerHTML = `
      <div class="lesson-option-selection">
        ${metadata.slots.filter((slot) => selected.has(slot.id)).map((slot) => {
          const id = esc(slot.id);
          const label = esc(slotLabel(slot));
          const pending = state.pending.has(slotKey(entity.value, slot.id));
          const editing = state.edits.has(slotKey(entity.value, slot.id));
          return `<div class="lesson-option-chip">
            <button type="button" class="secondary" data-edit-slot="${id}">${label}</button>
            <button type="button" class="secondary lesson-slot-confirm" data-confirm-slot="${id}"
              title="${editing ? "Hãy xác nhận các phương án bên dưới trước" : "Xác nhận tiết"}"
              aria-label="Xác nhận ${label}" ${pending && !editing ? "" : "disabled"}>✓</button>
            <button type="button" class="secondary lesson-slot-cancel" data-cancel-slot="${id}" aria-label="Bỏ chọn ${label}">×</button>
          </div>`;
        }).join("")}
      </div>
      <div class="lesson-option-selection-actions">
        <button type="button" class="secondary" data-bulk title="Dùng cấu hình của tiết đang mở cho các tiết đã chọn"
          ${canApply ? "" : "disabled"}>Áp dụng chung</button>
      </div>
      <p class="muted">${state.pending.size ? `${state.pending.size} tiết chờ xác nhận (✓).` : ""}
        ${sameRows(state.rows, state.previous) ? "" : "Có thay đổi chưa lưu."}</p>`;
    updateActions();
  }

  function drawEditor(data, params) {
    const slot = metadata.slots.find((item) => item.id === params.slot_id);
    const label = (ids) => ids.flatMap((id, index) => kinds[index] === scope ? [] :
      [metadata.names[kinds[index]][id] ?? id]).join(" · ");
    const compareAssignments = (a, b) => label(a).localeCompare(label(b), "vi");
    const isLocallyBlocked = ([classId, , teacherId]) =>
      locallyBlocked("class", classId, slot) || locallyBlocked("teacher", teacherId, slot);
    const key = slotKey(params.entity_id, params.slot_id);
    const working = state.pending.get(key) ?? rowsFor(state.rows, params.entity_id, params.slot_id);
    const edits = state.edits.get(key) ?? {};
    const effective = kinds.flatMap((kind) => {
      const draft = drafts.get(kind);
      return draft ? confirmedRows(draft, kind) : data.rules.filter(([ruleKind]) => ruleKind === kind)
        .map((row) => row.slice(1));
    }).filter((row) => row[1] === params.slot_id);
    editor.innerHTML = `<h3>${esc(slotLabel(slot))}</h3>
      <p class="muted">Khi có danh sách cho phép, tiết này chỉ có thể xếp các tổ hợp trong danh sách. Tiết vẫn có thể để trống.</p>
      <div class="lesson-option-panes"></div>`;
    for (const [mode, caption] of Object.entries(modes)) {
      const pane = document.createElement("section");
      panel.querySelector(".lesson-option-panes").append(pane);
      const original = working.filter((row) => row[0] === mode);
      const blocked = new Set(effective.filter((row) => row[0] === oppositeMode(mode))
        .map((row) => keyOf(row.slice(2))));
      const candidates = data.candidates[mode].filter((ids) => !isLocallyBlocked(ids));
      const availableKeys = new Set(candidates.map(keyOf));
      const originalKeys = new Set(original.map((row) => keyOf(row.slice(2))));
      const current = (edits[mode] ?? original).filter((row) => {
        const key = keyOf(row.slice(2));
        return originalKeys.has(key) || (availableKeys.has(key) && !blocked.has(key));
      });
      if (sameRows(original, current)) delete edits[mode];
      else edits[mode] = current;
      const rows = new Map(current.map((row) => [keyOf(row.slice(2)), row.slice(2)]));
      const choices = candidates.filter((ids) => !blocked.has(keyOf(ids))).sort(compareAssignments);
      pane.innerHTML = `
        <div class="row"><h4>${caption}</h4>
          <button type="button" class="secondary" data-add aria-label="Thêm phương án ${caption.toLowerCase()}"
            aria-expanded="false">+</button></div>
        <div data-picker hidden>
          <input type="search" data-search aria-label="Tìm phương án ${caption.toLowerCase()}" placeholder="Tìm phương án">
          <button type="button" class="secondary" data-select-all>Chọn tất cả</button>
          <div class="lesson-option-choices"></div>
          <button type="button" class="secondary" data-confirm>Thêm mục đã chọn</button>
        </div>
        <div class="row">
          <input type="search" data-search-rows aria-label="Tìm phương án ${caption.toLowerCase()} đã thêm"
            placeholder="Tìm trong phương án đã thêm">
          <button type="button" class="secondary" data-remove-matches>Bỏ các kết quả tìm được</button>
        </div>
        <ul data-rows></ul>
        <button type="button" class="secondary" data-remove-all
          aria-label="Bỏ tất cả phương án ${caption.toLowerCase()}">Bỏ tất cả</button>
        <button type="button" data-confirm-mode>Xác nhận phương án ${caption.toLowerCase()}</button>`;
      const list = pane.querySelector("[data-rows]");
      const searchRows = pane.querySelector("[data-search-rows]");
      const removeMatches = pane.querySelector("[data-remove-matches]");
      const picker = pane.querySelector("[data-picker]");
      const add = pane.querySelector("[data-add]");
      const search = pane.querySelector("[data-search]");
      const choiceList = pane.querySelector(".lesson-option-choices");
      const confirm = pane.querySelector("[data-confirm]");
      const selectAll = pane.querySelector("[data-select-all]");
      const removeAll = pane.querySelector("[data-remove-all]");
      const confirmMode = pane.querySelector("[data-confirm-mode]");
      const checked = new Set();
      function visibleChoices() {
        const term = search.value.trim().toLocaleLowerCase("vi");
        return choices.map((ids, index) => ({ index, key: keyOf(ids), name: label(ids) }))
          .filter(({ key, name }) => !rows.has(key) && name.toLocaleLowerCase("vi").includes(term));
      }
      function drawChoices(focusIndex) {
        const visible = visibleChoices();
        visible.sort((a, b) => Number(checked.has(b.key)) - Number(checked.has(a.key)));
        choiceList.innerHTML = visible.map(({ index, key, name }) => {
          return `<label><input type="checkbox" value="${index}" ${checked.has(key) ? "checked" : ""}> ${esc(name)}</label>`;
        }).join("") || `<p class="muted">${!candidates.length
          ? "Tiết này không có tổ hợp lớp, môn và giáo viên khả dụng. Kiểm tra nhu cầu tiết, môn giáo viên có thể dạy và giờ bận."
          : choices.some((ids) => !rows.has(keyOf(ids)))
            ? "Không tìm thấy phương án khớp từ khóa."
            : "Các phương án đã được thêm hoặc đang nằm trong danh sách đối diện."}</p>`;
        const allSelected = visible.length > 0 && visible.every(({ key }) => checked.has(key));
        selectAll.disabled = !visible.length;
        selectAll.setAttribute("aria-pressed", String(allSelected));
        selectAll.textContent = allSelected ? "Bỏ chọn tất cả" : "Chọn tất cả";
        confirm.disabled = !checked.size;
        removeAll.hidden = !rows.size && !checked.size;
        confirmMode.disabled = !edits[mode] && !checked.size;
        if (focusIndex !== undefined) choiceList.querySelector(`[value="${focusIndex}"]`)?.focus();
      }
      function matchingRows() {
        const term = searchRows.value.trim().toLocaleLowerCase("vi");
        return [...rows].filter(([, ids]) => {
          const searchable = ids.map((id, index) => metadata.names[kinds[index]][id] ?? id)
            .concat(ids).join(" ").toLocaleLowerCase("vi");
          return searchable.includes(term);
        });
      }
      function drawRows() {
        const matches = matchingRows();
        removeMatches.hidden = !searchRows.value.trim() || !matches.length;
        list.innerHTML = matches.sort(([, a], [, b]) => compareAssignments(a, b))
          .map(([key, ids]) => `<li><span>${esc(label(ids))}
            ${availableKeys.has(key) ? "" : '<small class="muted"> · Không còn khả dụng</small>'}</span>
            <button type="button" class="secondary" data-remove="${esc(key)}"
              aria-label="Bỏ ${esc(label(ids))}">×</button></li>`).join("") || "<li class='muted'>Chưa có phương án.</li>";
        if (!matches.length && rows.size) {
          list.innerHTML = "<li class='muted'>Không tìm thấy phương án khớp từ khóa.</li>";
        }
        drawChoices();
      }
      function stageRows() {
        const staged = [...rows.values()].map((ids) => [mode, params.slot_id, ...ids]);
        if (sameRows(original, staged)) delete edits[mode];
        else edits[mode] = staged;
        if (Object.keys(edits).length) state.edits.set(key, edits);
        else state.edits.delete(key);
        drawRows();
        drawSelection();
      }
      confirmMode.onclick = () => {
        for (const assignment of checked) rows.set(assignment, JSON.parse(assignment));
        const next = working.filter((row) => row[0] !== mode)
          .concat([...rows.values()].map((ids) => [mode, params.slot_id, ...ids]));
        state.pending.set(key, next);
        delete edits[mode];
        drawEditor(data, params);
        show(`Đã xác nhận phương án ${caption.toLowerCase()} trong bản nháp.`, "ok");
      };
      add.onclick = () => {
        picker.hidden = !picker.hidden;
        add.setAttribute("aria-expanded", String(!picker.hidden));
        if (!picker.hidden) search.focus();
        else {
          checked.clear();
          drawChoices();
        }
      };
      search.oninput = () => drawChoices();
      selectAll.onclick = () => {
        const visible = visibleChoices();
        const allSelected = visible.every(({ key }) => checked.has(key));
        for (const { key } of visible) {
          if (allSelected) checked.delete(key);
          else checked.add(key);
        }
        drawChoices();
      };
      choiceList.onchange = ({ target }) => {
        const key = keyOf(choices[Number(target.value)]);
        if (target.checked) checked.add(key);
        else checked.delete(key);
        drawChoices(target.value);
      };
      confirm.onclick = () => {
        for (const key of checked) rows.set(key, JSON.parse(key));
        checked.clear();
        picker.hidden = true;
        add.setAttribute("aria-expanded", "false");
        stageRows();
        add.focus();
      };
      list.onclick = ({ target }) => {
        if (!target.dataset.remove) return;
        rows.delete(target.dataset.remove);
        stageRows();
      };
      removeAll.onclick = () => {
        rows.clear();
        checked.clear();
        stageRows();
      };
      searchRows.oninput = drawRows;
      removeMatches.onclick = () => {
        if (removeMatches.hidden) return;
        for (const [key] of matchingRows()) rows.delete(key);
        stageRows();
      };
      drawRows();
    }
    if (Object.keys(edits).length) state.edits.set(key, edits);
    else state.edits.delete(key);
    drawSelection();
  }

  async function openSlot(id, select = false) {
    slotId = id;
    const token = ++generation;
    if (id) {
      selections.set(scope, { entity: entity.value, slot: id });
      const selected = checkedSlots();
      if (select && !selected.has(id)) {
        selected.add(id);
        state.selected.set(entity.value, selected);
        state.pending.set(slotKey(entity.value, id), rowsFor(state.rows, entity.value, id));
      }
    }
    drawWeek();
    drawSelection();
    editor.replaceChildren();
    show(id ? "Đang tải phương án…" : "");
    if (!id) return;
    const params = { scope, entity_id: entity.value, slot_id: id };
    try {
      const data = await cachedRead(detailCache, params);
      if (token !== generation || !panel.isConnected) return;
      drawEditor(data, params);
      show("");
    } catch (error) {
      if (token === generation && panel.isConnected) show(error.message, "bad");
    }
  }

  week.onclick = ({ target }) => {
    const button = target.closest("[data-slot]");
    if (!button) return;
    const id = button.dataset.slot;
    if (checkedSlots().has(id)) removeSelectedSlot(id, entity.value);
    else openSlot(id, true);
  };
  entity.onchange = () => {
    sessionStorage.setItem(entityKey, entity.value);
    selections.set(scope, { entity: entity.value });
    openSlot(null);
  };

  async function runOperation(action, message) {
    busy = true;
    panel.setAttribute("aria-busy", "true");
    panel.inert = true;
    updateActions();
    show(message);
    try {
      await action();
    } catch (error) {
      show(error.message, "bad");
    } finally {
      busy = false;
      panel.removeAttribute("aria-busy");
      panel.inert = false;
      updateActions();
    }
  }

  function updateRequest(rows, preview = false) {
    checkAvailabilityConflicts(scope, metadata, tables, rows, preview ? state.rows : state.previous);
    return request({ scope, preview }, { rows, previous: state.previous });
  }

  async function removeSelectedSlot(id, owner) {
    const selected = checkedSlots();
    selected.delete(id);
    state.pending.delete(slotKey(owner, id));
    state.edits.delete(slotKey(owner, id));
    if (slotId === id) {
      selections.set(scope, { entity: owner });
      await openSlot([...selected].at(-1) ?? null);
    } else {
      drawWeek();
      drawSelection();
    }
  }

  selectionBar.onclick = async ({ target }) => {
    const button = target.closest("button");
    if (!button) return;
    const { editSlot, confirmSlot, cancelSlot, bulk } = button.dataset;
    const owner = entity.value;
    if (editSlot) {
      await openSlot(editSlot);
    } else if (confirmSlot) {
      const key = slotKey(owner, confirmSlot);
      const pending = state.pending.get(key);
      if (!pending || state.edits.has(key)) return;
      state.rows = replaceSlot(state.rows, owner, confirmSlot, pending);
      await removeSelectedSlot(confirmSlot, owner);
      show("Đã xác nhận tiết trong bản nháp.", "ok");
    } else if (cancelSlot) {
      await removeSelectedSlot(cancelSlot, owner);
    } else if (bulk !== undefined) {
      const source = state.pending.get(slotKey(owner, slotId)) ?? rowsFor(state.rows, owner, slotId);
      const selected = [...checkedSlots()];
      const replacement = new Map(selected.map((id) => [
        id, source.map(([mode, , ...ids]) => [mode, id, ...ids]),
      ]));
      await runOperation(async () => {
        const proposed = state.rows.filter((row) => row[ownerIndex] !== owner || !replacement.has(row[1]));
        await updateRequest(proposed.concat(...replacement.values()), true);
        for (const [id, rows] of replacement) state.pending.set(slotKey(owner, id), rows);
        await openSlot(slotId);
        if (editor.childElementCount) show("Đã áp dụng cấu hình. Hãy xác nhận từng tiết bằng dấu ✓.", "ok");
      }, "Đang kiểm tra cấu hình cho các tiết đã chọn…");
    }
  };

  function clearRules(button, owner) {
    if (busy || !confirmDelete(button)) return;
    const matches = (id) => owner === undefined || id === owner;
    state.rows = state.rows.filter((row) => !matches(row[ownerIndex]));
    for (const key of state.pending.keys()) if (matches(JSON.parse(key)[0])) state.pending.delete(key);
    for (const key of state.edits.keys()) if (matches(JSON.parse(key)[0])) state.edits.delete(key);
    for (const id of state.selected.keys()) if (matches(id)) state.selected.delete(id);
    selections.set(scope, { entity: entity.value });
    openSlot(null);
    show("Đã xóa trong bản nháp. Bấm Kiểm tra và lưu để ghi thay đổi.", "ok");
  }

  saveAll.onclick = () => {
    if (busy || state.pending.size) return;
    if (sameRows(state.rows, state.previous)) {
      showSaveSuccess();
      return;
    }
    runOperation(async () => {
      await updateRequest(state.rows);
      state.previous = metadata.rows_by_scope[scope] = state.rows;
      detailCache.clear();
      await openSlot(slotId);
      showSaveSuccess();
    }, "Đang kiểm tra và lưu cấu hình…");
  };
  clearAll.onclick = () => clearRules(clearAll);
  clearOwner.onclick = () => clearRules(clearOwner, entity.value);

  show("Đang tải tuần mẫu…");
  try {
    metadata = await cachedRead(overviewCache, {});
    if (!panel.isConnected) return;
    const savedRows = metadata.rows_by_scope[scope];
    state = drafts.get(scope);
    if (!state) {
      state = { rows: savedRows, previous: savedRows, pending: new Map(), edits: new Map(), selected: new Map() };
      drafts.set(scope, state);
    } else if (!state.pending.size && !state.edits.size && sameRows(state.rows, state.previous)) {
      state.rows = state.previous = savedRows;
    }
    for (const [owner, selected] of state.selected) {
      for (const id of blockedSlots(owner)) {
        selected.delete(id);
        state.pending.delete(slotKey(owner, id));
        state.edits.delete(slotKey(owner, id));
      }
    }
    const subjects = tables.Mon ?? [];
    const subjectOrder = new Map(subjects.map(({ mon_id }, index) => [mon_id, index]));
    const options = Object.entries(metadata.names[scope])
      .sort(([idA, nameA], [idB, nameB]) => {
        if (scope === "teacher") return idA.localeCompare(idB, "vi", { numeric: true });
        if (scope === "subject") {
          const order = (subjectOrder.get(idA) ?? subjects.length) - (subjectOrder.get(idB) ?? subjects.length);
          if (order) return order;
        }
        return nameA.localeCompare(nameB, "vi", { numeric: true });
      })
      .map(([id, name]) => ({
        id,
        name: scope === "teacher" ? formatTeacherLabel(id, name) : name,
        grade: scope === "class" ? tables.Lop?.find((row) => row.lop_id === id)?.khoi : null,
      }));
    entity.innerHTML = options.map(({ id, name }) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
    if (!entity.options.length) {
      updateActions();
      show("Chưa có dữ liệu " + title.toLowerCase() + ".");
      return;
    }
    entity.disabled = false;
    bindConfigurationCopy(panel, {
      options, picker: entity, isClass: scope === "class", sourceLabel: `${title} nguồn`,
      describe: (source) => `Sao chép ${rowsFor(state.rows, source).length} phương án đã xác nhận.
        Cấu hình tại các đích đã chọn sẽ bị ghi đè trong bản nháp.`,
      onCopy: (source, targets) => {
        const sourceRows = rowsFor(state.rows, source);
        const proposed = state.rows.filter((row) => !targets.has(row[ownerIndex]));
        for (const owner of targets) {
          for (const row of sourceRows) {
            const copy = [...row];
            copy[ownerIndex] = owner;
            proposed.push(copy);
          }
        }
        runOperation(async () => {
          await updateRequest(proposed, true);
          state.rows = proposed;
          for (const key of state.pending.keys()) if (targets.has(JSON.parse(key)[0])) state.pending.delete(key);
          for (const key of state.edits.keys()) if (targets.has(JSON.parse(key)[0])) state.edits.delete(key);
          for (const owner of targets) state.selected.delete(owner);
          drawWeek();
          drawSelection();
          show("Đã sao chép vào bản nháp. Bấm Kiểm tra và lưu để ghi thay đổi.", "ok");
        }, "Đang kiểm tra cấu hình sao chép…");
      },
    });
    const selection = selections.get(scope);
    const remembered = sessionStorage.getItem(entityKey);
    if (remembered !== null && Object.hasOwn(metadata.names[scope], remembered)) entity.value = remembered;
    activeOptionSession = {
      isConnected: () => panel.isConnected,
      refresh: async (nextMetadata) => {
        if (!panel.isConnected) return;
        metadata = nextMetadata;
        await openSlot(slotId && metadata.slots.some((slot) => slot.id === slotId) ? slotId : null);
      },
    };
    openSlot(entity.value === selection?.entity && checkedSlots().has(selection?.slot)
      && metadata.slots.some((slot) => slot.id === selection?.slot)
      ? selection.slot : null);
  } catch (error) {
    if (panel.isConnected) show(error.message, "bad");
  }
}
