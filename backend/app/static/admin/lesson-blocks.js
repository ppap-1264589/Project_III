import { escapeHtml, readResponse } from "./helpers.js";
import { confirmDelete } from "./table-grid.js?v=delete-layout";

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

async function request(path = "", payload, method = payload === undefined ? "GET" : "PUT") {
  const options = {
    method, headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  };
  const response = await fetch(endpoint + path, options);
  const result = await readResponse(response);
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : "Không thể tải hoặc lưu ràng buộc tiết liền nhau.");
  }
  return result;
}

const validSize = (size) => /^\d+$/.test(size) && Number.isSafeInteger(Number(size)) && Number(size) > 0;
const total = (sizes) => sizes.reduce((sum, size) => sum + Number(size), 0);
const validSplit = (row) => row.sizes.every(validSize) && total(row.sizes) === row.periods;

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
    panel.textContent = "Hãy lưu ít nhất một môn học và một lớp trong phần Dữ liệu.";
    return;
  }

  panel.innerHTML = `
    <div class="row block-toolbar">
      <div class="row" role="group" aria-label="Góc nhìn">
        <button type="button" data-view="class">Theo lớp</button>
        <button type="button" data-view="subject">Theo môn</button>
      </div>
      <label for="blockScope"></label>
      <select id="blockScope"></select>
    </div>
    <div class="block-overview"></div>
    <div class="block-editor" hidden>
      <h2>Chia cụm tiết</h2>
      <div class="block-cards"></div>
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

  function rememberState() {
    state.view = view;
    state.scope[view] = scope.value;
    state.selections[scopeKeyOf()] = rows.filter((row) => row.selected).map(pairKey);
    for (const row of rows) {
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
    try {
      sessionStorage.setItem(stateKey, JSON.stringify(state));
    } catch {
      // In-memory state remains available while switching tables.
    }
  }

  function setView(nextView) {
    view = nextView;
    const byClass = view === "class";
    const options = byClass ? data.classes : data.subjects;
    for (const button of panel.querySelectorAll("[data-view]")) {
      const active = button.dataset.view === view;
      button.setAttribute("aria-pressed", String(active));
      button.classList.toggle("secondary", !active);
    }
    panel.querySelector('label[for="blockScope"]').textContent = byClass ? "Lớp" : "Môn học";
    scope.innerHTML = options.map(({ id, name }) =>
      `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`).join("");
    const previous = state.scope[view];
    scope.value = options.some(({ id }) => id === previous) ? previous : options[0].id;
    startScope();
  }

  function startScope() {
    undoStack.length = 0;
    const byClass = view === "class";
    const scopeKey = byClass ? "class_id" : "subject_id";
    const rowKey = byClass ? "subject_id" : "class_id";
    const demands = new Map(data.demands.filter((row) => row[scopeKey] === scope.value)
      .map((row) => [row[rowKey], row.periods]));
    const rules = new Map(data.rules.filter((row) => row[scopeKey] === scope.value)
      .map((row) => [row[rowKey], row]));
    const options = byClass ? data.subjects : data.classes;
    rows = options.map(({ id, name }) => {
      const rule = rules.get(id);
      return {
        name, classId: byClass ? scope.value : id, subjectId: byClass ? id : scope.value,
        periods: demands.get(id) ?? 0, selected: false, rule,
        sizes: rule?.sizes.map(String) ?? [], sameTeacher: rule?.same_teacher ?? false,
        distribution: rule?.distribution ?? "same_session",
      };
    }).filter((row) => row.periods > 0 || row.rule);
    const selected = new Set(state.selections[scopeKeyOf()]);
    for (const row of rows) {
      const key = pairKey(row);
      const draft = state.drafts[key];
      row.selected = selected.has(key);
      if (draft?.base === ruleVersion(row)) {
        row.sizes = [...draft.sizes];
        row.sameTeacher = draft.sameTeacher;
        row.distribution = draft.distribution;
      }
      row.cardSizes = [...row.sizes];
    }
    showMessage("");
    drawOverview();
    drawEditor();
    updateClearScope();
    rememberState();
  }

  function updateClearScope() {
    clearScope.textContent = view === "class" ? "Xóa toàn bộ cách chia theo lớp" : "Xóa toàn bộ cách chia theo môn";
    clearScope.disabled = !rows.some((row) => row.rule);
  }

  function drawOverview() {
    const byClass = view === "class";
    if (!rows.length) {
      overview.textContent = "Chưa có nhu cầu tiết học đã lưu.";
      return;
    }
    overview.innerHTML = `
      <table class="block-overview-table">
        <thead><tr><th scope="col">${byClass ? "Môn học" : "Lớp"}</th><th scope="col">Tiết/tuần</th>
          <th scope="col">Chia cụm</th><th scope="col">Phân bố cụm trong tuần</th></tr></thead>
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
            <input type="text" inputmode="numeric" value="${escapeHtml(size)}"
              data-size="${position}" aria-label="Số tiết của cụm ${position + 1}">
            <button type="button" class="secondary" data-action="remove" data-position="${position}"
              aria-label="Bỏ cụm ${position + 1}">×</button>
          </div>`).join("")}
          <button type="button" class="secondary" data-action="add"
            ${row.cardSizes.length >= row.periods ? "disabled" : ""}>+ Thêm cụm</button>
          ${row.cardSizes.length ? '<button type="button" class="secondary" data-action="reset">Bỏ chia cụm</button>' : ""}
          ${canCopy ? '<button type="button" class="secondary" data-action="copy">Áp dụng cho lớp cùng số tiết</button>' : ""}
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
    const pending = rows.filter(changed);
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
      updateClearScope();
      if (panel.isConnected) rememberState();
    }
  }

  function storeRule(row, rule) {
    data.rules = data.rules.filter((saved) => saved.class_id !== row.classId || saved.subject_id !== row.subjectId);
    if (rule) data.rules.push(rule);
    row.rule = rule;
  }

  panel.querySelector(".block-toolbar").addEventListener("click", (event) => {
    const button = event.target.closest("[data-view]");
    if (button && button.dataset.view !== view) setView(button.dataset.view);
  });
  scope.addEventListener("change", startScope);
  function rememberUndo(affected) {
    undoStack.push(affected.map((row) => ({
      row, values: { sizes: [...row.sizes], sameTeacher: row.sameTeacher, distribution: row.distribution },
    })));
  }

  undo.addEventListener("click", () => {
    for (const { row, values } of undoStack.pop()) Object.assign(row, values);
    drawOverview();
    drawEditor();
    rememberState();
    showMessage("Đã hoàn tác thay đổi gần nhất.");
  });
  clearScope.onclick = () => {
    if (!confirmDelete(clearScope)) return;
    clearScope.blur();
    const query = new URLSearchParams({ scope: view, scope_id: scope.value });
    saveChange(async () => {
      await request("?" + query, undefined, "DELETE");
      const key = view === "class" ? "class_id" : "subject_id";
      data.rules = data.rules.filter((rule) => rule[key] !== scope.value);
      for (const row of rows) delete state.drafts[pairKey(row)];
      delete state.selections[scopeKeyOf()];
      startScope();
    }, "Đã xóa cách chia của " + (view === "class" ? "lớp" : "môn") + " đang chọn.");
  };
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
      if (action === "apply" && row.cardSizes.join() !== row.sizes.join()) {
        rememberUndo([row]);
        row.sizes = [...row.cardSizes];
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
    const pending = rows.filter(changed);
    if (!pending.length) {
      showMessage("");
      showSaveSuccess();
      return;
    }
    saveChange(async () => {
      const { rules } = await request("", {
        rules: pending.map((row) => ({
          class_id: row.classId, subject_id: row.subjectId,
          sizes: row.sizes.map(Number), same_teacher: row.sameTeacher, distribution: row.distribution,
        })),
      });
      const saved = new Map(rules.map((rule) => [JSON.stringify([rule.class_id, rule.subject_id]), rule]));
      for (const row of pending) {
        const rule = saved.get(pairKey(row));
        storeRule(row, rule);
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
