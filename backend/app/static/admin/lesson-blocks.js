import { escapeHtml, readResponse } from "./helpers.js";

const distributions = [
  ["same_session", "Cho phép cùng buổi (mặc định)"],
  ["different_sessions", "Cho phép cùng ngày, khác buổi"],
  ["different_days", "Mỗi cụm một ngày khác nhau"],
];
const endpoint = "/api/lesson-blocks";
const stateKey = "admin.lesson-blocks.v1";

let cachedState;

function editorState() {
  if (cachedState) return cachedState;
  try {
    cachedState = JSON.parse(sessionStorage.getItem(stateKey));
  } catch {
    // The editor can still keep its state in memory.
  }
  return cachedState ??= { view: "class", scope: {}, selections: {}, drafts: {} };
}

async function request(path = "", payload) {
  const options = payload === undefined ? undefined : {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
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
const stale = (row) => row.rule && total(row.rule.sizes) !== row.periods;

export async function renderLessonBlocks(wrap) {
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
      <div><button type="button" data-action="save-split">Lưu cách chia</button></div>
    </div>
    <p class="block-message" role="status"></p>`;

  const scope = panel.querySelector("#blockScope");
  const overview = panel.querySelector(".block-overview");
  const editor = panel.querySelector(".block-editor");
  const cards = panel.querySelector(".block-cards");
  const message = panel.querySelector(".block-message");
  const saveSplit = panel.querySelector('[data-action="save-split"]');
  const state = editorState();
  let view = state.view;
  let rows = [];
  let saving = false;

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
    }
    message.textContent = "";
    drawOverview();
    drawEditor();
    rememberState();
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
          const outdated = stale(row);
          const splitStatus = row.rule
            ? `<strong>${row.rule.sizes.join(" + ")}</strong> <span class="${outdated ? "block-stale" : "muted"}">
                ${outdated ? "Cần cập nhật" : "Đã lưu"}</span>`
            : '<span class="muted">Chưa chia cụm</span>';
          const canDistribute = row.rule?.sizes.length > 1 && !outdated;
          return `<tr data-index="${index}">
            <th scope="row">${byClass ? escapeHtml(row.name)
              : `<label><input type="checkbox" data-pick ${row.selected ? "checked" : ""}> ${escapeHtml(row.name)}</label>`}</th>
            <td>${row.periods}</td>
            <td><div class="row">${splitStatus}
              ${byClass ? `<button type="button" class="secondary" data-edit aria-expanded="${row.selected}"
                aria-label="Sửa cách chia môn ${escapeHtml(row.name)}">Sửa cách chia</button>` : ""}
            </div>${row.rule?.same_teacher ? '<small class="muted">Cùng một giáo viên</small>' : ""}</td>
            <td>${canDistribute ? `<div class="row">
              <select data-distribution aria-label="Phân bố cụm của ${escapeHtml(row.name)}">
                ${distributions.map(([value, label]) => `<option value="${value}"
                  ${value === row.distribution ? "selected" : ""}>${label}</option>`).join("")}
              </select>
              <button type="button" class="secondary" data-save-distribution ${row.distribution === row.rule.distribution ? "disabled" : ""}>
                Lưu phân bố</button>
            </div>` : outdated && row.rule.sizes.length > 1
              ? `<span class="muted">${distributions.find(([value]) => value === row.rule.distribution)?.[1] ?? ""}</span>`
              : "—"}</td>
          </tr>`;
        }).join("")}</tbody>
      </table>`;
  }

  function drawEditor() {
    const selected = rows.filter((row) => row.selected);
    editor.hidden = !selected.length;
    cards.innerHTML = rows.map((row, index) => {
      if (!row.selected) return "";
      const canCopy = selected.some((other) => other !== row && other.periods === row.periods);
      return `<article class="block-card" data-index="${index}">
        <h3>${escapeHtml(row.name)} <small>${row.periods} tiết/tuần</small></h3>
        <div class="block-sizes">
          ${row.sizes.map((size, position) => `<div class="block-size">
            <input type="text" inputmode="numeric" value="${escapeHtml(size)}"
              data-size="${position}" aria-label="Số tiết của cụm ${position + 1}">
            <button type="button" class="secondary" data-action="remove" data-position="${position}"
              aria-label="Bỏ cụm ${position + 1}">×</button>
          </div>`).join("")}
          <button type="button" class="secondary" data-action="add"
            ${row.sizes.length >= row.periods ? "disabled" : ""}>+ Thêm cụm</button>
          ${row.sizes.length ? '<button type="button" class="secondary" data-action="reset">Bỏ chia cụm</button>' : ""}
          ${canCopy ? '<button type="button" class="secondary" data-action="copy">Áp dụng cho lớp cùng số tiết</button>' : ""}
        </div>
        <p class="muted block-total" role="status"></p>
        ${row.sizes.length > 1 ? `<label><input type="checkbox" data-same-teacher ${row.sameTeacher ? "checked" : ""}>
          Cùng một giáo viên dạy tất cả các cụm</label>` : ""}
      </article>`;
    }).join("");
    updateEditor();
  }

  function changed(row) {
    const sizes = row.sizes.map(Number).sort((a, b) => b - a);
    return sizes.join() !== (row.rule?.sizes ?? []).join()
      || (sizes.length > 1 && row.sameTeacher) !== (row.rule?.same_teacher ?? false);
  }

  function updateEditor() {
    for (const card of cards.querySelectorAll(".block-card")) {
      const row = rows[Number(card.dataset.index)];
      const sizesValid = row.sizes.every(validSize);
      const used = total(row.sizes);
      const exceeds = sizesValid && used > row.periods;
      let summary = row.periods ? "Chưa chia cụm." : "Không có nhu cầu tiết học.";
      if (row.sizes.length) {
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
      if (copy) copy.disabled = !row.sizes.length || !validSplit(row);
    }
    const pending = rows.filter((row) => row.selected && changed(row));
    saveSplit.disabled = !pending.length || pending.some((row) => row.sizes.length && !validSplit(row));
  }

  const indexOf = (element) => Number(element.closest("[data-index]").dataset.index);
  const rowOf = (element) => rows[indexOf(element)];

  async function saveChange(action, successMessage, refreshEditor = false) {
    if (saving) return;
    saving = true;
    const controls = [...panel.querySelectorAll("input, select, button")].filter((control) => !control.disabled);
    controls.forEach((control) => { control.disabled = true; });
    message.textContent = "Đang lưu...";
    try {
      await action();
      message.textContent = successMessage;
    } catch (error) {
      message.textContent = error.message;
    } finally {
      saving = false;
      controls.forEach((control) => { control.disabled = false; });
      drawOverview();
      if (refreshEditor) drawEditor();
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
  overview.addEventListener("change", (event) => {
    const input = event.target;
    if (input.matches("[data-pick]")) {
      rowOf(input).selected = input.checked;
      drawEditor();
    } else if (input.matches("[data-distribution]")) {
      const row = rowOf(input);
      row.distribution = input.value;
      input.closest("td").querySelector("[data-save-distribution]").disabled = input.value === row.rule.distribution;
    }
    rememberState();
  });
  overview.addEventListener("click", (event) => {
    const button = event.target.closest("[data-edit], [data-save-distribution]");
    if (!button) return;
    const row = rowOf(button);
    if (button.hasAttribute("data-edit")) {
      for (const other of rows) other.selected = other === row;
      overview.querySelectorAll("[data-edit]").forEach((edit) => {
        edit.setAttribute("aria-expanded", String(edit === button));
      });
      drawEditor();
      rememberState();
      cards.querySelector("input, button:not(:disabled)")?.focus();
      return;
    }
    saveChange(async () => {
      const { rule } = await request("/distribution", {
        class_id: row.classId, subject_id: row.subjectId, distribution: row.distribution,
      });
      storeRule(row, rule);
    }, `Đã lưu phân bố cụm của ${row.name}.`);
  });

  cards.addEventListener("input", (event) => {
    const input = event.target;
    if (!input.matches("[data-size], [data-same-teacher]")) return;
    const row = rowOf(input);
    if (input.hasAttribute("data-size")) row.sizes[Number(input.dataset.size)] = input.value;
    else row.sameTeacher = input.checked;
    message.textContent = "";
    updateEditor();
    rememberState();
  });
  cards.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const index = indexOf(button);
    const row = rows[index];
    const action = button.dataset.action;
    if (action === "add") row.sizes.push("1");
    if (action === "remove") row.sizes.splice(Number(button.dataset.position), 1);
    if (action === "reset") {
      row.sizes = [];
      row.sameTeacher = false;
    }
    if (action === "copy") {
      for (const other of rows) {
        if (other.selected && other.periods === row.periods) other.sizes = [...row.sizes];
      }
    }
    message.textContent = "";
    drawEditor();
    rememberState();
    if (action === "add") cards.querySelector(`[data-index="${index}"] [data-size="${row.sizes.length - 1}"]`).focus();
  });
  saveSplit.addEventListener("click", () => {
    const pending = rows.filter((row) => row.selected && changed(row));
    saveChange(async () => {
      const { rules } = await request("", {
        subject_id: pending[0].subjectId,
        classes: pending.map((row) => ({
          class_id: row.classId, sizes: row.sizes.map(Number), same_teacher: row.sameTeacher,
        })),
      });
      const byClass = new Map(rules.map((rule) => [rule.class_id, rule]));
      for (const row of pending) {
        const rule = byClass.get(row.classId);
        const hasDistributionDraft = row.rule && row.distribution !== row.rule.distribution;
        storeRule(row, rule);
        row.sizes = rule?.sizes.map(String) ?? [];
        row.sameTeacher = rule?.same_teacher ?? false;
        if (!hasDistributionDraft || row.sizes.length < 2) row.distribution = rule?.distribution ?? "same_session";
      }
    }, "Đã lưu cách chia cụm.", true);
  });

  setView(view);
}
