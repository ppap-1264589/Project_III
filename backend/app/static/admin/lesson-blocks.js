import { errorText, escapeHtml, readResponse } from "./helpers.js?v=refactor";
import { confirmDelete } from "./table-grid.js?v=delete-layout";
import { createBlockMatrix } from "./lesson-block-matrix.js?v=copy-subject-scope";

const distributions = [
  ["same_session", "Cho phép cùng buổi (mặc định)"],
  ["different_sessions", "Cho phép cùng ngày, khác buổi"],
  ["different_days", "Mỗi cụm một ngày khác nhau"],
];
const endpoint = "/api/lesson-blocks";
const stateKey = "admin.lesson-blocks.v1";

let cachedState;

export function discardBlockDrafts() {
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

async function request(payload) {
  const response = await fetch(endpoint, payload === undefined ? { cache: "no-store" } : {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const result = await readResponse(response);
  if (!response.ok) {
    throw new Error(errorText(result, "Không thể tải hoặc lưu ràng buộc tiết liền nhau."));
  }
  return result;
}

const validSize = (size) => /^\d+$/.test(size) && Number.isSafeInteger(Number(size)) && Number(size) > 0;
const total = (sizes) => sizes.reduce((sum, size) => sum + Number(size), 0);
const validSplit = (row) => row.sizes.every(validSize) && total(row.sizes) === row.periods;

// Mỗi dòng có hai bản: bản nháp đã áp dụng (sizes, distribution, sameTeacher) và
// bản đang sửa trong thẻ (cardSizes, cardDistribution, cardTeacher).
function resetCard(row) {
  row.cardSizes = [...row.sizes];
  row.cardDistribution = row.distribution;
  row.cardTeacher = row.sameTeacher;
}

export async function renderLessonBlocks(wrap, saveSplit, clearScope, showSaveSuccess) {
  const panel = document.createElement("div");
  panel.className = "lesson-blocks";
  wrap.replaceChildren(panel);
  panel.textContent = "Đang tải ràng buộc tiết liền nhau...";

  let data;
  try {
    data = await request();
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
      <button type="button" class="danger" data-clear-scope></button>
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
  clearScope.hidden = false;
  const state = editorState();
  let view = state.view;
  let rows = [];
  let saving = false;
  const undoStack = [];

  const scopeKeyOf = () => JSON.stringify([view, scope.value]);
  const pairKey = (row) => JSON.stringify([row.classId, row.subjectId]);
  const ruleVersion = (row) => JSON.stringify(row.rule ?? null);
  const keyOf = (classId, subjectId) => JSON.stringify([classId, subjectId]);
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
      sameTeacher: row.rule?.same_teacher ?? false,
      distribution: row.rule?.distribution ?? "same_session",
    };
    Object.assign(row, values, { sizes: [...values.sizes] });
  }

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
        Object.assign(target, values, { cardSizes: [...values.sizes] });
        target.cardDistribution = target.distribution;
        target.cardTeacher = target.sameTeacher;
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
        sameTeacher: row.sameTeacher, distribution: row.distribution,
      };
    }
    persistState();
  }

  function persistState() {
    try {
      sessionStorage.setItem(stateKey, JSON.stringify(state));
    } catch {
      // In-memory state remains available while switching tables.
    }
  }

  function setView(nextView, selectedId) {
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
    copyScope.hidden = clearCurrent.hidden = inMatrix;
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
      row.cardSizes = [...row.sizes];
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
    clearScope.disabled = !rowsToClear([...pairs.values()]).length;
    clearCurrent.disabled = !rowsToClear(rows).length;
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
              <label><input type="checkbox" data-same-teacher ${row.sameTeacher ? "checked" : ""}>
                Cùng một giáo viên dạy tất cả các cụm</label>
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
      const canCopy = view === "subject" && selected.some((other) => other !== row && other.periods === row.periods);
      return `<article class="block-card" data-index="${index}">
        <div class="block-card-header">
          <h3>${escapeHtml(row.name)} <small>${row.periods} tiết/tuần</small></h3>
          <div class="block-card-actions">
            <button type="button" class="secondary" data-action="cancel" aria-label="Hủy sửa cách chia của ${escapeHtml(row.name)}" title="Hủy sửa">×</button>
            <button type="button" data-action="apply" aria-label="Áp dụng cách chia của ${escapeHtml(row.name)}" title="Áp dụng cách chia">✓</button>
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
          <label><input type="checkbox" data-card-teacher ${row.cardTeacher ? "checked" : ""}>
            Cùng một giáo viên dạy tất cả các cụm</label>
        </div>
        <p class="muted block-total" role="status"></p>
      </article>`;
    }).join("");
    updateEditor();
  }

  function changed(row) {
    const sizes = row.sizes.map(Number).sort((a, b) => b - a);
    return sizes.join() !== (row.rule?.sizes ?? []).join()
      || (sizes.length > 1 && (row.sameTeacher !== (row.rule?.same_teacher ?? false)
        || row.distribution !== (row.rule?.distribution ?? "same_session")));
  }

  function updateEditor() {
    for (const card of cards.querySelectorAll(".block-card")) {
      const row = rows[Number(card.dataset.index)];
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
      if (copy) copy.disabled = !row.cardSizes.length || !canApply;
      card.querySelector('[data-action="apply"]').disabled = row.cardSizes.length > 0 && !canApply;
    }
    undo.hidden = !undoStack.length && editor.hidden;
    undo.disabled = !undoStack.length;
    updateClearScope();
    const pending = [...pairs.values()].filter(changed);
    saveSplit.disabled = pending.some((row) => row.sizes.length && !validSplit(row));
  }

  const indexOf = (element) => Number(element.closest("[data-index]").dataset.index);
  const rowOf = (element) => rows[indexOf(element)];

  async function saveChange(action, successMessage = "") {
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
      row, values: { sizes: [...row.sizes], sameTeacher: row.sameTeacher, distribution: row.distribution },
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
    showMessage("Đã hoàn tác thay đổi gần nhất.");
  }
  undo.addEventListener("click", undoLast);
  clearScope.textContent = "Xóa toàn bộ cách chia";
  function clearRules(button, scopeRows) {
    const affected = rowsToClear(scopeRows);
    if (saving || !affected.length || !confirmDelete(button)) return;
    button.blur();
    rememberUndo(affected);
    for (const row of affected) {
      Object.assign(row, { sizes: [], sameTeacher: false, distribution: "same_session" });
      resetCard(row);
    }
    finishEdit();
    showMessage("Đã xóa cách chia trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.");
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
      row.cardSizes = [...row.sizes];
      drawEditor();
    } else if (input.matches("[data-distribution], [data-same-teacher]")) {
      const row = rowOf(input);
      rememberUndo([row]);
      if (input.matches("[data-distribution]")) row.distribution = input.value;
      else row.sameTeacher = input.checked;
      updateEditor();
    }
    rememberState();
  });
  cards.addEventListener("input", (event) => {
    const input = event.target;
    if (input.matches("[data-card-distribution]")) rowOf(input).cardDistribution = input.value;
    if (input.matches("[data-card-teacher]")) rowOf(input).cardTeacher = input.checked;
    if (!input.matches("[data-size]")) return;
    const row = rowOf(input);
    row.cardSizes[Number(input.dataset.size)] = input.value;
    showMessage("");
    updateEditor();
  });
  cards.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const index = indexOf(button);
    const row = rows[index];
    const action = button.dataset.action;
    if (action === "apply" || action === "cancel") {
      if (action === "apply" && (view === "matrix" || row.cardSizes.join() !== row.sizes.join())) {
        rememberUndo([row]);
        row.sizes = [...row.cardSizes];
        if (view === "matrix") {
          row.distribution = row.cardDistribution;
          row.sameTeacher = row.cardTeacher;
        }
        if (row.sizes.length <= 1) {
          row.sameTeacher = false;
          row.distribution = "same_session";
        }
      }
      row.selected = false;
      drawOverview();
      drawEditor();
      rememberState();
      overview.querySelector(`[data-index="${index}"] [data-pick]`)?.focus();
      if (view === "matrix") matrix.focus();
      return;
    }
    if (action === "add") row.cardSizes.push("1");
    if (action === "remove") row.cardSizes.splice(Number(button.dataset.position), 1);
    if (action === "reset") row.cardSizes = [];
    if (action === "copy") {
      for (const other of rows) {
        if (other.selected && other.periods === row.periods) other.cardSizes = [...row.cardSizes];
      }
    }
    showMessage("");
    drawEditor();
    if (action === "add") cards.querySelector(`[data-index="${index}"] [data-size="${row.cardSizes.length - 1}"]`).focus();
  });
  saveSplit.onclick = () => {
    const pending = [...pairs.values()].filter(changed);
    if (!pending.length) {
      showMessage("");
      showSaveSuccess();
      return;
    }
    saveChange(async () => {
      const { rules } = await request({
        rules: pending.map((row) => ({
          class_id: row.classId, subject_id: row.subjectId,
          sizes: row.sizes.map(Number), same_teacher: row.sameTeacher, distribution: row.distribution,
        })),
      });
      const saved = new Map(rules.map((rule) => [JSON.stringify([rule.class_id, rule.subject_id]), rule]));
      for (const row of pending) {
        const rule = saved.get(pairKey(row));
        row.rule = rule;
        row.sizes = rule?.sizes.map(String) ?? [];
        row.sameTeacher = rule?.same_teacher ?? false;
        row.distribution = rule?.distribution ?? "same_session";
      }
      undoStack.length = 0;
      showSaveSuccess();
    });
  };

  setView(view);
}
