import { errorText, escapeHtml, fetchJsonWithRetry, readResponse } from "./helpers.js";
import { confirmDelete } from "./table-grid.js";
import { createBlockMatrix, teacherSummary } from "./lesson-block-matrix.js";

const distributions = [
  ["same_session", "Cho phép cùng buổi (mặc định)"],
  ["different_sessions", "Cho phép cùng ngày, khác buổi"],
  ["different_days", "Mỗi cụm một ngày khác nhau"],
];
const endpoint = "/api/timetable/constraints/lesson-blocks";
const stateKey = "admin.lesson-blocks.v1";

let cachedState;
let editorData;
let activeBlockSession = null;

export function invalidateBlockCache() {
  editorData = undefined;
  activeBlockSession = null;
}

export function discardBlockDrafts() {
  activeBlockSession = null;
  const state = editorState();
  state.drafts = {};
  state.selections = {};
  try {
    sessionStorage.removeItem(stateKey);
  } catch {
    // The in-memory drafts are already cleared.
  }
}

function editorState() {
  if (cachedState) return cachedState;
  try {
    cachedState = JSON.parse(sessionStorage.getItem(stateKey));
  } catch {
    // The editor can still keep its state in memory.
  }
  return cachedState ??= { view: "class", scope: {}, selections: {}, drafts: {} };
}

function persistEditorState(state) {
  try {
    sessionStorage.setItem(stateKey, JSON.stringify(state));
  } catch {
    // In-memory state remains available while switching tables.
  }
}

const keyOf = (classId, subjectId) => JSON.stringify([classId, subjectId]);
const pairKey = (row) => JSON.stringify([row.classId, row.subjectId]);
const ruleVersion = (row) => JSON.stringify(row.rule ?? null);

function changed(row) {
  const sizes = row.sizes.map(Number);
  return sizes.join() !== (row.rule?.sizes ?? []).join()
    || (sizes.length > 1 && (JSON.stringify(row.teacherGroups) !== JSON.stringify(row.rule?.teacher_groups ?? [])
      || row.distribution !== (row.rule?.distribution ?? "same_session")));
}

function draftChanged(draft) {
  let rule = null;
  try {
    rule = JSON.parse(draft.base);
  } catch {
    return false;
  }
  const sizes = (draft.sizes ?? []).map(Number);
  const teacherGroups = draft.teacherGroups ?? (draft.sameTeacher ? [draft.sizes.map((_, index) => index)] : []);
  return sizes.join() !== (rule?.sizes ?? []).join()
    || (sizes.length > 1 && (JSON.stringify(teacherGroups) !== JSON.stringify(rule?.teacher_groups ?? [])
      || draft.distribution !== (rule?.distribution ?? "same_session")));
}

function buildPairs(data, state) {
  const pairs = new Map();
  for (const entry of [...data.rules, ...data.demands]) {
    const key = keyOf(entry.class_id, entry.subject_id);
    if (!pairs.has(key)) pairs.set(key, {
      classId: entry.class_id, subjectId: entry.subject_id,
      periods: 0, selected: false,
    });
    const row = pairs.get(key);
    if ("periods" in entry) row.periods = entry.periods;
    else row.rule = entry;
  }
  for (const [key, row] of pairs) {
    const draft = state.drafts[key];
    const values = draft?.base === ruleVersion(row) ? draft : {
      sizes: row.rule?.sizes.map(String) ?? [],
      teacherGroups: row.rule?.teacher_groups ?? [],
      distribution: row.rule?.distribution ?? "same_session",
    };
    Object.assign(row, values, {
      sizes: [...values.sizes],
      teacherGroups: values.teacherGroups ?? [],
    });
  }
  return pairs;
}

async function commitBlockRules(data, pending) {
  const { rules } = await request({
    rules: pending.map((row) => ({
      class_id: row.classId, subject_id: row.subjectId,
      sizes: row.sizes.map(Number), teacher_groups: row.teacherGroups, distribution: row.distribution,
    })),
  });
  const saved = new Map(rules.map((rule) => [JSON.stringify([rule.class_id, rule.subject_id]), rule]));
  const changedKeys = new Set(pending.map(pairKey));
  data.rules = data.rules.filter((rule) => !changedKeys.has(keyOf(rule.class_id, rule.subject_id))).concat(rules);
  for (const row of pending) {
    const rule = saved.get(pairKey(row));
    row.rule = rule;
    row.sizes = rule?.sizes.map(String) ?? [];
    row.teacherGroups = rule?.teacher_groups ?? [];
    row.distribution = rule?.distribution ?? "same_session";
    resetCard(row);
  }
}

export function hasBlockChanges() {
  if (activeBlockSession?.isVisible()) {
    return activeBlockSession.hasChanges() || activeBlockSession.hasUnconfirmed();
  }
  return Object.values(editorState().drafts).some(draftChanged);
}

export function validateBlockDrafts(demandChanging = false) {
  if (activeBlockSession?.isVisible()) {
    activeBlockSession.validateBeforeSave(demandChanging);
    return;
  }
  const state = editorState();
  for (const draft of Object.values(state.drafts)) {
    if (!draftChanged(draft)) continue;
    const sizes = draft.sizes ?? [];
    if (sizes.length && !sizes.every((size) => validSize(String(size)))) {
      throw new Error("Có cách chia cụm không hợp lệ trong bảng “Cụm tiết liền nhau theo lớp / môn”.");
    }
  }
}

export async function saveBlockDrafts() {
  if (activeBlockSession?.isVisible()) {
    return activeBlockSession.save();
  }
  const state = editorState();
  if (!Object.values(state.drafts).some(draftChanged)) return false;
  const data = await readEditorData();
  const pairs = buildPairs(data, state);
  const pending = [...pairs.values()].filter(changed);
  for (const key of Object.keys(state.drafts)) {
    const row = pairs.get(key);
    if (!row || !changed(row)) delete state.drafts[key];
  }
  persistEditorState(state);
  if (!pending.length) return false;
  if (pending.some((row) => row.sizes.length && !validSplit(row))) {
    throw new Error("Có cách chia cụm chưa khớp số tiết/tuần trong bảng “Cụm tiết liền nhau theo lớp / môn”.");
  }
  await commitBlockRules(data, pending);
  for (const row of pending) delete state.drafts[pairKey(row)];
  persistEditorState(state);
  return true;
}

export async function reconcileBlockDrafts(onChange) {
  const state = editorState();
  if (!Object.keys(state.drafts).length) return;
  try {
    const data = await readEditorData();
    const pairs = buildPairs(data, state);
    let pruned = false;
    for (const key of Object.keys(state.drafts)) {
      const row = pairs.get(key);
      if (!row || !changed(row)) {
        delete state.drafts[key];
        pruned = true;
      }
    }
    if (pruned) {
      persistEditorState(state);
      onChange?.();
    }
  } catch {
    // Keep drafts untouched when the background check fails.
  }
}

async function request(payload) {
  let response, result;
  if (payload === undefined) {
    ({ response, result } = await fetchJsonWithRetry(endpoint));
  } else {
    response = await fetch(endpoint, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    result = await readResponse(response);
  }
  if (!response.ok) {
    throw new Error(errorText(result, "Không thể tải hoặc lưu ràng buộc tiết liền nhau."));
  }
  return result;
}

function readEditorData() {
  if (!editorData) {
    const pending = request().catch((error) => {
      if (editorData === pending) invalidateBlockCache();
      throw error;
    });
    editorData = pending;
  }
  return editorData;
}

const validSize = (size) => /^\d+$/.test(size) && Number.isSafeInteger(Number(size)) && Number(size) > 0;
const total = (sizes) => sizes.reduce((sum, size) => sum + Number(size), 0);
const validSplit = (row) => row.sizes.every(validSize) && total(row.sizes) === row.periods;

// Mỗi dòng có hai bản: bản nháp đã áp dụng (sizes, distribution, teacherGroups) và
// bản đang sửa trong thẻ (cardSizes, cardDistribution, cardGroups).
function resetCard(row) {
  row.groupDraft = null;
  row.groupUndo = [];
  row.cardGroups = row.teacherGroups.map((group) => [...group]);
  row.cardSizes = [...row.sizes];
  row.cardDistribution = row.distribution;
}

export async function renderLessonBlocks(wrap, saveSplit, clearScope, showSaveSuccess, onChange) {
  const panel = document.createElement("div");
  panel.className = "lesson-blocks";
  wrap.replaceChildren(panel);
  if (!editorData) panel.textContent = "Đang tải ràng buộc tiết liền nhau...";

  let data;
  try {
    data = await readEditorData();
  } catch (error) {
    panel.textContent = error.message;
    return;
  }
  if (!panel.isConnected) return;
  if (!data.subjects.length || !data.classes.length) {
    saveSplit.disabled = false;
    saveSplit.onclick = showSaveSuccess;
    panel.textContent = "Hãy lưu ít nhất một môn học và một lớp trong phần Dữ liệu.";
    return;
  }

  panel.innerHTML = `
    <div class="row block-toolbar" data-view-tabs role="group" aria-label="Góc nhìn">
      <button type="button" data-view="class">Theo lớp</button>
      <button type="button" data-view="subject">Theo môn</button>
      <button type="button" data-view="matrix">Theo bảng</button>
    </div>
    <div class="row block-toolbar">
      <label for="blockScope"></label>
      <select id="blockScope"></select>
      <button type="button" class="secondary" data-copy-scope>Sao chép cấu hình lớp</button>
      <button type="button" class="danger" data-clear-scope hidden></button>
    </div>
    <div class="block-workspace">
      <div class="block-overview"></div>
      <div class="block-matrix" hidden></div>
      <div class="block-editor" hidden>
        <h2>Chia cụm tiết</h2>
        <div class="block-cards"></div>
      </div>
    </div>
    <button type="button" class="secondary" data-cancel-split hidden>Hủy thao tác</button>
    <p class="status block-message" role="status"></p>`;

  const scope = panel.querySelector("#blockScope");
  const overview = panel.querySelector(".block-overview");
  const editor = panel.querySelector(".block-editor");
  const cards = panel.querySelector(".block-cards");
  const message = panel.querySelector(".block-message");
  function showMessage(text, style = "") {
    message.classList.toggle("ok", style === "ok");
    message.classList.toggle("bad", style === "bad");
    message.textContent = text;
  }
  const undo = panel.querySelector("[data-cancel-split]");
  const state = editorState();
  let view = state.view;
  let rows = [];
  let saving = false;
  const undoStack = [];

  const scopeKeyOf = () => JSON.stringify([view, scope.value]);
  const pairs = buildPairs(data, state);

  const matrix = createBlockMatrix(panel.querySelector(".block-matrix"), {
    data, state, getRow: (classId, subjectId) => pairs.get(keyOf(classId, subjectId)),
    openScope: setView, showMessage, validSplit,
    rememberSelection: persistState,
    edit(row) {
      rows = [row];
      row.selected = true;
      row.name = `${data.classes.find(({ id }) => id === row.classId).name} · ${data.subjects.find(({ id }) => id === row.subjectId).name}`;
      resetCard(row);
      drawEditor();
    },
    apply(changes) {
      rememberUndo(changes.map(({ target }) => target));
      for (const { target, values } of changes) {
        Object.assign(target, values);
        resetCard(target);
      }
      finishEdit();
    },
    undo: undoLast,
    busy: () => saving,
  });
  const copyScope = panel.querySelector("[data-copy-scope]");
  const clearCurrent = panel.querySelector("[data-clear-scope]");
  copyScope.addEventListener("click", () => {
    if (view === "class") matrix.copyClass(data.classes.findIndex(({ id }) => id === scope.value));
    else matrix.copySubject(data.subjects.findIndex(({ id }) => id === scope.value));
  });

  function rememberState() {
    state.view = view;
    if (view !== "matrix") {
      state.scope[view] = scope.value;
      state.selections[scopeKeyOf()] = rows.filter((row) => row.selected).map(pairKey);
    }
    for (const row of pairs.values()) {
      const key = pairKey(row);
      if (!changed(row) && row.distribution === (row.rule?.distribution ?? "same_session")) {
        delete state.drafts[key];
        continue;
      }
      state.drafts[key] = {
        base: ruleVersion(row), sizes: [...row.sizes],
        teacherGroups: row.teacherGroups, distribution: row.distribution,
      };
    }
    persistState();
    onChange?.();
  }

  function persistState() {
    persistEditorState(state);
  }

  function setView(nextView, selectedId) {
    for (const row of rows) resetCard(row);
    if (view === "matrix" && !matrix.element.hidden) matrix.rememberScroll();
    view = nextView;
    const byClass = view === "class";
    const options = byClass ? data.classes : data.subjects;
    for (const button of panel.querySelectorAll("[data-view]")) {
      const active = button.dataset.view === view;
      button.setAttribute("aria-pressed", String(active));
      button.classList.toggle("secondary", !active);
    }
    const inMatrix = view === "matrix";
    panel.classList.toggle("is-matrix", inMatrix);
    const label = panel.querySelector('label[for="blockScope"]');
    label.hidden = scope.hidden = overview.hidden = inMatrix;
    matrix.element.hidden = !inMatrix;
    copyScope.hidden = inMatrix;
    copyScope.textContent = byClass ? "Sao chép cấu hình lớp" : "Sao chép cấu hình môn";
    clearCurrent.blur();
    clearCurrent.textContent = byClass ? "Xóa cách chia theo lớp hiện tại" : "Xóa cách chia theo môn hiện tại";
    if (inMatrix) {
      rows = [];
      showMessage("");
      finishEdit();
      matrix.focus();
      return;
    }
    label.textContent = byClass ? "Lớp" : "Môn học";
    scope.innerHTML = options.map(({ id, name }) =>
      `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`).join("");
    const previous = selectedId ?? state.scope[view];
    scope.value = options.some(({ id }) => id === previous) ? previous : options[0].id;
    startScope();
  }

  function startScope() {
    const byClass = view === "class";
    const options = byClass ? data.subjects : data.classes;
    rows = options.flatMap(({ id, name }) => {
      const row = pairs.get(byClass ? keyOf(scope.value, id) : keyOf(id, scope.value));
      return row && (row.periods > 0 || row.rule) ? [Object.assign(row, { name })] : [];
    });
    const selected = new Set(state.selections[scopeKeyOf()]);
    for (const row of rows) {
      const key = pairKey(row);
      row.selected = selected.has(key);
      resetCard(row);
    }
    showMessage("");
    drawOverview();
    drawEditor();
    rememberState();
  }

  function rowsToClear(scopeRows) {
    const activeRows = new Set(rows.filter((row) => row.selected));
    return scopeRows.filter((row) => row.sizes.length || (activeRows.has(row) && row.cardSizes?.length));
  }

  function updateClearScope() {
    clearScope.hidden = !rowsToClear([...pairs.values()]).length;
    clearCurrent.hidden = view === "matrix" || !rowsToClear(rows).length;
    copyScope.disabled = (view === "class" ? data.classes : data.subjects).length < 2
      || (view === "subject" && !rows.some((row) => row.sizes.length && validSplit(row)));
  }

  function drawOverview() {
    if (view === "matrix") {
      matrix.draw();
      return;
    }
    const byClass = view === "class";
    if (!rows.length) {
      overview.textContent = "Chưa có nhu cầu tiết học đã lưu.";
      return;
    }
    overview.innerHTML = `
      <table class="block-overview-table">
        <thead><tr><th scope="col">${byClass ? "Môn học" : "Lớp"}</th><th scope="col">Tiết/tuần</th>
          <th scope="col">Chia cụm</th><th scope="col">Phân bố cụm trong tuần</th>
          ${byClass ? "" : '<th scope="col">Thao tác</th>'}</tr></thead>
        <tbody>${rows.map((row, index) => {
          const outdated = row.sizes.length && !validSplit(row);
          const splitStatus = row.sizes.length
            ? `<strong>${row.sizes.join(" + ")}</strong>${outdated
              ? ' <span class="block-stale">Cần cập nhật</span>' : ""}`
            : '<span class="muted">Chưa chia cụm</span>';
          const canDistribute = row.sizes.length > 1;
          return `<tr data-index="${index}">
            <th scope="row"><label><input type="checkbox" data-pick ${row.selected ? "checked" : ""}> ${escapeHtml(row.name)}</label></th>
            <td>${row.periods}</td>
            <td>${splitStatus}</td>
            <td>${canDistribute ? `<div class="block-distribution">
              <select data-distribution aria-label="Phân bố cụm của ${escapeHtml(row.name)}">
                ${distributions.map(([value, label]) => `<option value="${value}"
                  ${value === row.distribution ? "selected" : ""}>${label}</option>`).join("")}
              </select>
              <span class="muted">${escapeHtml(teacherSummary(row))}</span>
            </div>` : "-"}</td>
            ${byClass ? "" : `<td><button type="button" class="secondary" data-copy-subject
              ${row.sizes.length && !outdated && data.classes.length > 1 ? "" : "disabled"}>
              Sao chép cấu hình môn hiện tại của lớp</button></td>`}
          </tr>`;
        }).join("")}</tbody>
      </table>`;
  }

  function drawEditor() {
    const selected = rows.filter((row) => row.selected);
    editor.hidden = !selected.length;
    cards.innerHTML = rows.map((row, index) => {
      if (!row.selected) return "";
      const canCopy = view === "subject" && selected.some((other) => other !== row && !other.groupDraft && other.periods === row.periods);
      if (row.groupDraft) return drawGroups(row, index);
      return `<article class="block-card" data-index="${index}">
        <div class="block-card-header">
          <h3>${escapeHtml(row.name)} <small>${row.periods} tiết/tuần</small></h3>
          <div class="block-card-actions">
            <button type="button" class="secondary" data-action="cancel" aria-label="Hủy sửa cách chia của ${escapeHtml(row.name)}" title="Hủy sửa">×</button>
            <button type="button" data-action="apply">Xác nhận cách chia cụm</button>
            <button type="button" data-action="done" aria-label="Cập nhật bảng và đóng thẻ"
              title="Cập nhật bảng và đóng thẻ">✓</button>
          </div>
        </div>
        <div class="block-sizes">
          ${row.cardSizes.map((size, position) => `<div class="block-size">
            <input type="number" min="1" step="1" value="${escapeHtml(size)}"
              data-size="${position}" aria-label="Số tiết của cụm ${position + 1}">
            <button type="button" class="secondary" data-action="remove" data-position="${position}"
              aria-label="Bỏ cụm ${position + 1}">×</button>
          </div>`).join("")}
          <button type="button" class="secondary" data-action="add"
            ${row.cardSizes.length >= row.periods ? "disabled" : ""}>+ Thêm cụm</button>
          ${row.cardSizes.length ? '<button type="button" class="secondary" data-action="reset">Bỏ chia cụm</button>' : ""}
          ${canCopy ? '<button type="button" class="secondary" data-action="copy">Áp dụng cho lớp cùng số tiết</button>' : ""}
        </div>
        <div class="block-distribution" data-card-options ${view === "matrix" && row.cardSizes.length > 1 ? "" : "hidden"}>
          <label>Phân bố cụm
            <select data-card-distribution>
              ${distributions.map(([value, label]) => `<option value="${value}" ${value === row.cardDistribution ? "selected" : ""}>${label}</option>`).join("")}
            </select>
          </label>
        </div>
        ${row.sizes.length > 1 && validSplit(row) ? `<button type="button" class="secondary" data-action="group-start">
          Nhóm cụm theo giáo viên${row.teacherGroups.length ? ` (${row.teacherGroups.length})` : ""}</button>` : ""}
        <p class="muted block-total" role="status"></p>
      </article>`;
    }).join("");
    updateEditor();
  }

  function drawGroups(row, index) {
    const groups = row.groupDraft;
    const ungrouped = row.sizes.map((_, position) => position)
      .filter((position) => !groups.some((group) => group.includes(position)));
    const zone = (members, group) => `<div class="block-drop-zone" data-drop-group="${group}">
      <div class="block-zone-header"><strong>${group < 0 ? "Chưa vào nhóm" : `Nhóm ${group + 1}`}</strong>
        ${group < 0 ? "" : `<button type="button" class="secondary" data-action="group-add"
          aria-label="Thêm nhóm giáo viên" title="Thêm nhóm giáo viên"
          ${groups.length >= row.sizes.length ? "disabled" : ""}>+</button>`}</div>
      ${members.map((position) => `<div class="block-group-chip" draggable="true" data-group-chip="${position}">
        <span>Cụm ${position + 1} · ${row.sizes[position]} tiết</span>
        <select data-move-chip="${position}" aria-label="Chuyển cụm ${position + 1}">
          <option value="-1" ${group < 0 ? "selected" : ""}>Chưa vào nhóm</option>
          ${groups.map((_, target) => `<option value="${target}" ${group === target ? "selected" : ""}>Nhóm ${target + 1}</option>`).join("")}
        </select>
      </div>`).join("")}
    </div>`;
    return `<article class="block-card" data-index="${index}">
      <div class="block-card-header">
        <h3>${escapeHtml(row.name)} <small>${row.periods} tiết/tuần</small></h3>
        <div class="block-card-actions">
          <button type="button" class="secondary" data-action="group-cancel">Hủy nhóm</button>
          <button type="button" data-action="group-apply">Xác nhận nhóm giáo viên</button>
        </div>
      </div>
      <p class="muted">Cùng nhóm dùng cùng giáo viên. Mỗi nhóm có cụm dùng một giáo viên khác nhau. Cụm ngoài nhóm có thể dùng bất kỳ giáo viên phù hợp nào.</p>
      <div class="block-teacher-groups">${zone(ungrouped, -1)}${groups.map(zone).join("")}</div>
      <div class="block-card-actions">
        <button type="button" class="secondary" data-action="group-undo" ${row.groupUndo.length ? "" : "disabled"}>Hoàn tác</button>
        <button type="button" class="secondary" data-action="group-all">Gom tất cả vào một nhóm</button>
      </div>
    </article>`;
  }

  function changeGroups(row, groups) {
    row.groupUndo.push(row.groupDraft);
    row.groupDraft = groups;
    drawEditor();
  }

  function moveChip(row, position, destination) {
    const current = row.groupDraft.findIndex((group) => group.includes(position));
    if (current === destination) return;
    const groups = row.groupDraft.map((group) => group.filter((member) => member !== position));
    if (destination >= 0) groups[destination].push(position);
    changeGroups(row, groups.map((group) => group.sort((a, b) => a - b)));
  }

  function updateEditor() {
    for (const card of cards.querySelectorAll(".block-card")) {
      const row = rows[Number(card.dataset.index)];
      if (row.groupDraft) continue;
      const sizesValid = row.cardSizes.every(validSize);
      const used = total(row.cardSizes);
      const exceeds = sizesValid && used > row.periods;
      let summary = row.periods ? "Chưa chia cụm." : "Không có nhu cầu tiết học.";
      if (row.cardSizes.length) {
        summary = sizesValid ? `Đã chia ${used}/${row.periods} tiết.`
          : "Mỗi cụm cần một số nguyên từ 1 trở lên.";
      }
      const status = card.querySelector(".block-total");
      status.textContent = exceeds ? `${summary} Vượt ${used - row.periods} tiết so với nhu cầu tuần.` : summary;
      status.classList.toggle("block-stale", exceeds || !sizesValid);
      for (const input of card.querySelectorAll("[data-size]")) {
        input.setAttribute("aria-invalid", String(exceeds || !validSize(input.value)));
      }
      card.querySelector('[data-action="add"]').disabled = !sizesValid || used >= row.periods;
      const copy = card.querySelector('[data-action="copy"]');
      const canApply = sizesValid && used === row.periods;
      const groupStart = card.querySelector('[data-action="group-start"]');
      if (groupStart) groupStart.disabled = row.cardSizes.join() !== row.sizes.join()
        || JSON.stringify(row.cardGroups) !== JSON.stringify(row.teacherGroups)
        || (view === "matrix" && row.cardDistribution !== row.distribution);
      if (copy) copy.disabled = !row.cardSizes.length || !canApply;
      for (const action of ["apply", "done"]) {
        card.querySelector(`[data-action="${action}"]`).disabled = row.cardSizes.length > 0 && !canApply;
      }
    }
    undo.hidden = !undoStack.length && editor.hidden;
    undo.disabled = !undoStack.length;
    updateClearScope();
    const pending = [...pairs.values()].filter(changed);
    saveSplit.disabled = rows.some((row) => row.selected && row.groupDraft) || pending.some((row) => row.sizes.length && !validSplit(row));
    onChange?.();
  }

  const indexOf = (element) => Number(element.closest("[data-index]").dataset.index);
  const rowOf = (element) => rows[indexOf(element)];

  async function saveChange(action, successMessage) {
    if (saving) return;
    saving = true;
    panel.setAttribute("aria-busy", "true");
    const controls = [...panel.querySelectorAll("input, select, button"), saveSplit, clearScope]
      .filter((control) => !control.disabled);
    controls.forEach((control) => { control.disabled = true; });
    showMessage("Đang lưu...");
    try {
      await action();
      showMessage(successMessage, "ok");
    } catch (error) {
      showMessage(error.message, "bad");
    } finally {
      saving = false;
      panel.removeAttribute("aria-busy");
      controls.forEach((control) => { control.disabled = false; });
      drawOverview();
      drawEditor();
      if (panel.isConnected) rememberState();
    }
  }

  panel.querySelector("[data-view-tabs]").addEventListener("click", (event) => {
    const button = event.target.closest("[data-view]");
    if (button && button.dataset.view !== view) setView(button.dataset.view);
  });
  scope.addEventListener("change", startScope);
  function rememberUndo(affected) {
    undoStack.push(affected.map((row) => ({
      row, values: { sizes: [...row.sizes], teacherGroups: row.teacherGroups, distribution: row.distribution },
    })));
  }

  function finishEdit() {
    drawOverview();
    drawEditor();
    rememberState();
  }

  function undoLast() {
    if (saving || !undoStack.length) return;
    for (const { row, values } of undoStack.pop()) Object.assign(row, values);
    for (const row of rows) resetCard(row);
    finishEdit();
    showMessage("Đã hoàn tác thay đổi gần nhất.", "ok");
  }
  undo.addEventListener("click", undoLast);
  clearScope.textContent = "Xóa toàn bộ cách chia";
  function clearRules(button, scopeRows) {
    const affected = rowsToClear(scopeRows);
    if (saving || !affected.length || !confirmDelete(button)) return;
    button.blur();
    rememberUndo(affected);
    for (const row of affected) {
      Object.assign(row, { sizes: [], teacherGroups: [], distribution: "same_session" });
      resetCard(row);
    }
    finishEdit();
    showMessage("Đã xóa cách chia trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.", "ok");
  }
  clearScope.onclick = () => clearRules(clearScope, [...pairs.values()]);
  clearCurrent.onclick = () => clearRules(clearCurrent, rows);
  overview.addEventListener("click", (event) => {
    const button = event.target.closest("[data-copy-subject]");
    if (!button) return;
    const row = rowOf(button);
    matrix.copyClass(
      data.classes.findIndex(({ id }) => id === row.classId),
      data.subjects.findIndex(({ id }) => id === row.subjectId),
    );
  });
  overview.addEventListener("change", (event) => {
    const input = event.target;
    if (input.matches("[data-pick]")) {
      const row = rowOf(input);
      row.selected = input.checked;
      resetCard(row);
      drawEditor();
    } else if (input.matches("[data-distribution]")) {
      const row = rowOf(input);
      rememberUndo([row]);
      row.distribution = input.value;
      updateEditor();
      showMessage(`${row.name}: Đã cập nhật phân bố cụm trong bản nháp.`, "ok");
    }
    rememberState();
  });
  cards.addEventListener("input", (event) => {
    const input = event.target;
    if (input.matches("[data-card-distribution]")) {
      rowOf(input).cardDistribution = input.value;
    } else if (input.matches("[data-size]")) {
      rowOf(input).cardSizes[Number(input.dataset.size)] = input.value;
    } else {
      return;
    }
    showMessage("");
    updateEditor();
  });
  let draggedChip;
  cards.addEventListener("dragstart", (event) => {
    const chip = event.target.closest("[data-group-chip]");
    if (!chip) return;
    draggedChip = { row: rowOf(chip), position: Number(chip.dataset.groupChip) };
    event.dataTransfer.setData("text/plain", chip.textContent.trim());
    event.dataTransfer.effectAllowed = "move";
  });
  cards.addEventListener("dragend", () => { draggedChip = null; });
  cards.addEventListener("dragover", (event) => {
    const zone = event.target.closest("[data-drop-group]");
    if (zone && draggedChip?.row === rowOf(zone)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
    }
  });
  cards.addEventListener("drop", (event) => {
    const zone = event.target.closest("[data-drop-group]");
    if (!zone || draggedChip?.row !== rowOf(zone)) return;
    event.preventDefault();
    const { row, position } = draggedChip;
    draggedChip = null;
    moveChip(row, position, Number(zone.dataset.dropGroup));
  });
  cards.addEventListener("change", (event) => {
    const select = event.target.closest("[data-move-chip]");
    if (!select) return;
    const index = indexOf(select);
    const position = select.dataset.moveChip;
    moveChip(rows[index], Number(position), Number(select.value));
    cards.querySelector(`[data-index="${index}"] [data-move-chip="${position}"]`)?.focus();
  });
  cards.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const index = indexOf(button);
    const row = rows[index];
    const action = button.dataset.action;
    if (action.startsWith("group-")) {
      if (action === "group-start") {
        row.groupDraft = row.teacherGroups.length ? row.teacherGroups : [[]];
        row.groupUndo = [];
      } else if (action === "group-add") {
        changeGroups(row, [...row.groupDraft, []]);
        showMessage(`${row.name}: Đã thêm nhóm ${row.groupDraft.length}.`, "ok");
        return;
      } else if (action === "group-all") {
        changeGroups(row, [row.sizes.map((_, position) => position)]);
        showMessage(`${row.name}: Đã gom tất cả cụm vào một nhóm.`, "ok");
        return;
      } else if (action === "group-undo") {
        row.groupDraft = row.groupUndo.pop();
      } else {
        if (action === "group-apply") {
          const groups = row.groupDraft.filter((group) => group.length);
          if (JSON.stringify(groups) !== JSON.stringify(row.teacherGroups)) {
            rememberUndo([row]);
            row.teacherGroups = groups;
          }
        }
        resetCard(row);
      }
      finishEdit();
      if (action === "group-start") showMessage("");
      if (action === "group-undo") showMessage(`${row.name}: Đã hoàn tác thao tác nhóm gần nhất.`, "ok");
      if (action === "group-cancel") showMessage(`${row.name}: Đã hủy chỉnh sửa nhóm giáo viên.`, "ok");
      if (action === "group-apply") {
        showMessage(`${row.name}: Đã xác nhận nhóm giáo viên trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.`, "ok");
      }
      return;
    }
    if (action === "apply" || action === "done" || action === "cancel") {
      if (action !== "cancel" && (row.cardSizes.join() !== row.sizes.join()
          || JSON.stringify(row.cardGroups) !== JSON.stringify(row.teacherGroups)
          || (view === "matrix" && row.cardDistribution !== row.distribution))) {
        rememberUndo([row]);
        row.sizes = [...row.cardSizes];
        row.teacherGroups = row.cardGroups;
        if (view === "matrix") row.distribution = row.cardDistribution;
        if (row.sizes.length <= 1) {
          row.teacherGroups = [];
          row.distribution = "same_session";
        }
      }
      const scrollTop = window.scrollY;
      resetCard(row);
      row.selected = action === "apply" && row.sizes.length > 1;
      drawOverview();
      drawEditor();
      rememberState();
      if (action === "cancel") showMessage(`${row.name}: Đã hủy chỉnh sửa cách chia cụm.`, "ok");
      else {
        const split = row.sizes.length ? `Đã xác nhận cách chia ${row.sizes.join(" + ")} tiết` : "Đã bỏ chia cụm";
        showMessage(`${row.name}: ${split} trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.`, "ok");
      }
      if (row.selected) cards.querySelector(`[data-index="${index}"] [data-action="group-start"]`)?.focus();
      else if (view === "matrix") matrix.focus();
      else overview.querySelector(`[data-index="${index}"] [data-pick]`)?.focus({ preventScroll: action === "done" });
      if (action === "done") window.scrollTo({ top: scrollTop, behavior: "instant" });
      return;
    }
    if (action === "add") {
      row.cardSizes.push("1");
      showMessage(`${row.name}: Đã thêm cụm ${row.cardSizes.length}.`, "ok");
    }
    if (action === "remove") {
      const position = Number(button.dataset.position);
      row.cardSizes.splice(position, 1);
      showMessage(`${row.name}: Đã bỏ cụm ${position + 1}.`, "ok");
      row.cardGroups = row.cardGroups.map((group) => group.filter((member) => member !== position)
        .map((member) => member > position ? member - 1 : member)).filter((group) => group.length);
    }
    if (action === "reset") {
      row.cardSizes = [];
      row.cardGroups = [];
      showMessage(`${row.name}: Đã bỏ cách chia đang sửa. Bấm Xác nhận cách chia cụm hoặc ✓ để cập nhật bảng.`, "ok");
    }
    if (action === "copy") {
      const targets = rows.filter((other) =>
        other !== row && other.selected && !other.groupDraft && other.periods === row.periods);
      for (const other of targets) {
        other.cardSizes = [...row.cardSizes];
        other.cardGroups = row.cardGroups.map((group) => [...group]);
      }
      showMessage(`Đã sao chép cách chia sang ${targets.length} lớp: ${targets.map((other) => other.name).join(", ")}. Xác nhận trên từng thẻ để cập nhật bảng.`, "ok");
    }
    drawEditor();
    if (action === "add") cards.querySelector(`[data-index="${index}"] [data-size="${row.cardSizes.length - 1}"]`).focus();
  });
  saveSplit.onclick = () => {
    const pending = [...pairs.values()].filter(changed);
    if (!pending.length) {
      showMessage("Đã kiểm tra. Bản nháp hiện đã đồng bộ với dữ liệu đã lưu.", "ok");
      showSaveSuccess();
      return;
    }
    saveChange(async () => {
      await commitBlockRules(data, pending);
      undoStack.length = 0;
      showSaveSuccess();
    }, "Đã lưu cấu hình tiết liền nhau.");
  };

  activeBlockSession = {
    isVisible: () => panel.isConnected && !panel.closest("[hidden]"),
    hasUnconfirmed: () => rows.some((row) => row.selected && (
      (row.groupDraft && JSON.stringify(row.groupDraft.filter((group) => group.length)) !== JSON.stringify(row.teacherGroups))
      || row.cardSizes.join() !== row.sizes.join()
      || JSON.stringify(row.cardGroups) !== JSON.stringify(row.teacherGroups)
      || (view === "matrix" && row.cardDistribution !== row.distribution)
    )),
    hasOpenGroupDraft: () => rows.some((row) => row.selected && row.groupDraft),
    hasChanges: () => [...pairs.values()].some(changed),
    validateBeforeSave: (demandChanging) => {
      if (activeBlockSession.hasOpenGroupDraft() || activeBlockSession.hasUnconfirmed()) {
        throw new Error("Bảng “Cụm tiết liền nhau theo lớp / môn” còn thẻ đang chỉnh sửa chưa xác nhận. Hãy xác nhận hoặc hủy thẻ trước khi lưu.");
      }
      const pending = [...pairs.values()].filter(changed);
      if (!demandChanging && pending.some((row) => row.sizes.length && !validSplit(row))) {
        throw new Error("Có cách chia cụm chưa khớp số tiết/tuần trong bảng “Cụm tiết liền nhau theo lớp / môn”.");
      }
    },
    save: async () => {
      if (activeBlockSession.hasOpenGroupDraft() || activeBlockSession.hasUnconfirmed()) {
        throw new Error("Bảng “Cụm tiết liền nhau theo lớp / môn” còn thẻ đang chỉnh sửa chưa xác nhận. Hãy xác nhận hoặc hủy thẻ trước khi lưu.");
      }
      const pending = [...pairs.values()].filter(changed);
      if (!pending.length) return false;
      if (pending.some((row) => row.sizes.length && !validSplit(row))) {
        throw new Error("Có cách chia cụm chưa khớp số tiết/tuần trong bảng “Cụm tiết liền nhau theo lớp / môn”.");
      }
      await commitBlockRules(data, pending);
      undoStack.length = 0;
      drawOverview();
      drawEditor();
      rememberState();
      showMessage("");
      return true;
    },
  };

  setView(view);
}
