import { escapeHtml } from "./helpers.js";
import { bindClassTargetSelection, renderCopyPreviewList } from "./busy-copy.js";

const clipboardType = "application/x-timetable-lesson-blocks";
const distributionNames = {
  same_session: "Có thể cùng buổi",
  different_sessions: "Khác buổi",
  different_days: "Khác ngày",
};

export function teacherSummary(config) {
  if (!config.teacherGroups.length) return "";
  const groups = config.teacherGroups.map((group) => `(${group.map((index) => config.sizes[index]).join("+")})`);
  return `${groups.length} nhóm giáo viên ${groups.join(" ")}`;
}

export function createBlockMatrix(element, options) {
  const { classes, subjects } = options.data;
  element.innerHTML = `
    <div class="row block-matrix-tools">
      <button type="button" class="secondary" data-copy-class>Sao chép cấu hình lớp</button>
      <span class="muted">Bấm để chọn ô, kéo hoặc Shift+bấm để chọn vùng. Bấm đúp hoặc nhấn F2 để sửa một ô.</span>
    </div>
    <div class="block-matrix-scroll" tabindex="0" aria-label="Bảng tiết liền nhau"></div>
    <dialog class="block-matrix-dialog"><form method="dialog"></form></dialog>`;
  const scroll = element.querySelector(".block-matrix-scroll");
  const copyClass = element.querySelector("[data-copy-class]");
  const dialog = element.querySelector("dialog");
  element.after(dialog);
  const form = dialog.querySelector("form");
  let selection = options.state.matrixSelection;
  let dragging = false;
  let pendingAction;
  let scrollPosition;

  function cell(row, col) {
    return options.getRow(classes[row].id, subjects[col].id);
  }

  function values(row) {
    if (!row?.periods || !row.sizes.length || !options.validSplit(row)) return null;
    return { sizes: [...row.sizes], distribution: row.distribution, teacherGroups: row.teacherGroups };
  }

  function describe(row) {
    if (!row?.periods) return "—";
    if (!row.sizes.length) return `${row.periods} tiết · Chưa chia`;
    const sizes = escapeHtml(row.sizes.join(" + "));
    const details = row.sizes.length > 1
      ? `${[distributionNames[row.distribution], teacherSummary(row)].filter(Boolean).join(" · ")}`
      : "Một cụm";
    return `<strong>${sizes}</strong><small>${escapeHtml(details)}</small>${options.validSplit(row)
      ? "" : '<small class="block-stale">Cần cập nhật</small>'}`;
  }

  function bounds() {
    if (!selection) return;
    const { kind, start, end } = selection;
    return {
      top: kind === "col" ? 0 : Math.min(start.row, end.row),
      bottom: kind === "col" ? classes.length - 1 : Math.max(start.row, end.row),
      left: kind === "row" ? 0 : Math.min(start.col, end.col),
      right: kind === "row" ? subjects.length - 1 : Math.max(start.col, end.col),
    };
  }

  function paint() {
    const area = bounds();
    for (const button of scroll.querySelectorAll("[data-cell]")) {
      const { row, col } = button.dataset;
      const selected = area && row >= area.top && row <= area.bottom && col >= area.left && col <= area.right;
      button.setAttribute("aria-pressed", String(Boolean(selected)));
    }
    copyClass.disabled = !selection || selection.kind === "col";
  }

  function select(kind, start, end = start) {
    selection = { kind, start, end };
    options.state.matrixSelection = selection;
    options.rememberSelection();
    paint();
  }

  function focus() {
    scroll.focus({ preventScroll: true });
  }

  function draw() {
    if (selection && [selection.start, selection.end].some(({ row, col }) => !classes[row] || !subjects[col])) {
      selection = undefined;
    }
    if (!scroll.firstElementChild) {
      scroll.innerHTML = `<table class="block-matrix-table" style="--subject-count:${subjects.length}">
      <thead><tr><th scope="col">Lớp / Môn</th>
        ${subjects.map(({ name }, col) => `<th scope="col">
          <div class="block-matrix-subject-heading">
            <button type="button" class="secondary" data-open-subject="${col}">${escapeHtml(name)}</button>
            <button type="button" class="secondary" data-select-col="${col}" aria-label="Chọn cột ${escapeHtml(name)}">↓</button>
          </div>
        </th>`).join("")}</tr></thead>
      <tbody>${classes.map(({ name }, row) => `<tr><th scope="row">
        <button type="button" class="secondary" data-open-class="${row}">${escapeHtml(name)}</button>
        <button type="button" class="secondary" data-select-row="${row}" aria-label="Chọn hàng ${escapeHtml(name)}">→</button>
      </th>${subjects.map(({ name: subject }, col) => `<td>
        <button type="button" class="secondary block-matrix-cell" data-cell data-row="${row}" data-col="${col}">
          <span class="block-matrix-cell-label">${escapeHtml(name)} · ${escapeHtml(subject)} · </span><span data-cell-content>${describe(cell(row, col))}</span>
        </button>
      </td>`).join("")}</tr>`).join("")}</tbody></table>`;
    } else {
      for (const button of scroll.querySelectorAll("[data-cell]")) {
        const { row, col } = position(button);
        const content = button.querySelector("[data-cell-content]");
        const markup = describe(cell(row, col));
        if (content.innerHTML !== markup) content.innerHTML = markup;
      }
    }
    paint();
    if (scrollPosition) {
      scroll.scrollTo(scrollPosition);
      scrollPosition = undefined;
    }
  }

  function position(button) {
    return { row: Number(button.dataset.row), col: Number(button.dataset.col) };
  }

  scroll.addEventListener("pointerdown", (event) => {
    const button = event.target.closest("[data-cell]");
    if (!button || options.busy() || event.button !== 0 || event.pointerType === "touch") return;
    event.preventDefault();
    button.focus({ preventScroll: true });
    const point = position(button);
    dragging = true;
    select("cells", event.shiftKey && selection?.kind === "cells" ? selection.start : point, point);
  });
  scroll.addEventListener("pointerover", (event) => {
    const button = event.target.closest("[data-cell]");
    if (!dragging || !event.buttons || !button || selection?.kind !== "cells") return;
    select("cells", selection.start, position(button));
  });
  scroll.addEventListener("pointerup", () => { dragging = false; });
  scroll.addEventListener("pointercancel", () => { dragging = false; });

  scroll.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button || options.busy()) return;
    const { openClass, openSubject, selectRow, selectCol } = button.dataset;
    if (openClass !== undefined) options.openScope("class", classes[openClass].id);
    if (openSubject !== undefined) options.openScope("subject", subjects[openSubject].id);
    if (selectRow !== undefined) select("row", { row: Number(selectRow), col: 0 });
    if (selectCol !== undefined) select("col", { row: 0, col: Number(selectCol) });
    if (!button.matches("[data-cell]")) return;
    const { row, col } = position(button);
    const area = bounds();
    if (event.shiftKey || (event.detail && selection?.kind === "cells" && area
        && (area.top !== area.bottom || area.left !== area.right))) return;
    select("cells", { row, col });
  });

  function editCell(button) {
    if (!button || options.busy()) return;
    const { row, col } = position(button);
    select("cells", { row, col });
    const target = cell(row, col);
    if (target?.periods) options.edit(target);
    else options.showMessage("Cặp lớp và môn này chưa có nhu cầu tiết học.");
  }

  scroll.addEventListener("dblclick", (event) => {
    if (!event.shiftKey) editCell(event.target.closest("[data-cell]"));
  });

  function preview(entries, forcePreview) {
    const changes = [];
    const items = [];
    let alreadySetCount = 0;
    let skippedCount = 0;
    let firstSkipped = "";
    for (const { row, col, config } of entries) {
      const target = classes[row] && subjects[col] ? cell(row, col) : undefined;
      const name = classes[row] && subjects[col]
        ? `${classes[row].name} · ${subjects[col].name}` : "Ngoài phạm vi bảng";
      if (!config) {
        const reason = "Nguồn chưa có cách chia hợp lệ";
        skippedCount++;
        firstSkipped ||= `${name} · ${reason}`;
        items.push({ name, kind: "skip", badge: "Bỏ qua", reason });
        continue;
      }
      if (!target?.periods || !options.validSplit({ ...target, sizes: config.sizes })) {
        const reason = target?.periods
          ? `Đích có ${target.periods} tiết/tuần, không khớp cách chia`
          : "Đích không có nhu cầu tiết hoặc nằm ngoài bảng";
        skippedCount++;
        firstSkipped ||= `${name} · ${reason}`;
        items.push({ name, kind: "skip", badge: "Bỏ qua", reason });
        continue;
      }
      if (JSON.stringify(values(target)) === JSON.stringify(config)) {
        alreadySetCount++;
        items.push({ name, kind: "skip", badge: "Bỏ qua", reason: "Đã có cùng cấu hình" });
        continue;
      }
      const overwrite = target.sizes.length > 0;
      changes.push({ target, values: config });
      items.push({
        name,
        kind: overwrite ? "overwrite" : "add",
        badge: overwrite ? "Ghi đè" : "Thêm",
        reason: overwrite
          ? `Ghi đè cách chia ${target.sizes.join(" + ")} bằng ${config.sizes.join(" + ")}`
          : `Thêm cách chia ${config.sizes.join(" + ")}`,
      });
    }
    const apply = () => {
      options.apply(changes);
      const result = forcePreview ? "sao chép cấu hình cho" : "dán";
      options.showMessage(`Đã ${result} ${changes.length} ô vào bản nháp. Hãy bấm Kiểm tra và lưu để lưu dữ liệu.`, "ok");
    };
    if (entries.length === 1 && !forcePreview) {
      if (changes.length) apply();
      else options.showMessage(firstSkipped || "Ô đích đã có cùng cấu hình.", skippedCount ? "bad" : "");
      return;
    }
    const operation = forcePreview ? "sao chép" : "dán";
    showDialog(`Xem trước khi ${operation}`, `
      <p class="copy-preview-summary"><strong>${changes.length}</strong> ô thay đổi · <strong>${alreadySetCount}</strong> ô đã giống · <strong>${skippedCount}</strong> ô bỏ qua</p>
      ${renderCopyPreviewList(items)}`,
      changes.length ? `Thực hiện ${operation}` : "", () => {
        dialog.close();
        apply();
      }, `Hủy ${operation}`);
  }

  function showDialog(title, body, submit, action, cancel = "Hủy") {
    pendingAction = action;
    form.innerHTML = `<h3>${title}</h3>${body}<div class="row">
      <button type="submit" class="secondary" value="cancel" autofocus>${submit ? cancel : "Đóng"}</button>
      ${submit ? `<button type="submit" value="confirm">${submit}</button>` : ""}
    </div>`;
    if (!dialog.open) dialog.showModal();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (event.submitter?.value === "confirm") pendingAction();
    else dialog.close();
  });

  function copyClassFrom(source, subject) {
    if (options.busy() || !classes[source]) return;
    const sourceClass = classes[source];
    const subjectName = subjects[subject]?.name;
    const configs = subject === undefined
      ? subjects.map((_, col) => ({ col, config: values(cell(source, col)) })).filter(({ config }) => config)
      : [{ col: subject, config: values(cell(source, subject)) }];
    if (subject !== undefined && !configs[0].config) return;
    const targets = classes.map((item, index) => ({ ...item, index })).filter(({ index }) => index !== source);
    const sameGrade = ({ grade }) => grade === sourceClass.grade;
    showDialog(subjectName === undefined ? "Sao chép cấu hình lớp" : "Sao chép cấu hình môn hiện tại của lớp", `
      <p>Lớp nguồn: <strong>${escapeHtml(sourceClass.name)}</strong></p>
      ${subjectName === undefined ? "" : `<p>Môn học: <strong>${escapeHtml(subjectName)}</strong></p>`}
      <div class="row">
        <label><input type="checkbox" data-all-classes> Chọn tất cả các lớp</label>
        ${targets.some(sameGrade) ? '<label><input type="checkbox" data-same-grade> Chọn tất cả lớp cùng khối</label>' : ""}
      </div>
      <ul class="copy-target-list">${targets.map(({ name, index }) => `<li><label>
        <input type="checkbox" data-target-class value="${index}"> ${escapeHtml(name)}
      </label></li>`).join("")}</ul>
      <p class="status" role="status"></p>`, "Xem trước", () => {
      const selected = [...form.querySelectorAll("[data-target-class]:checked")];
      if (!selected.length) {
        form.querySelector(".status").textContent = "Hãy chọn ít nhất một lớp đích.";
        return;
      }
      preview(selected.flatMap(({ value }) => configs.map(({ col, config }) =>
        ({ row: Number(value), col, config }))), true);
    });
    bindClassTargetSelection(form, "[data-target-class]", ({ value }) => sameGrade(classes[value]));
  }
  copyClass.addEventListener("click", () => copyClassFrom(selection?.start.row));

  function copySubjectFrom(source) {
    if (options.busy() || !subjects[source]) return;
    const configs = classes.map((_, row) => ({ row, config: values(cell(row, source)) }))
      .filter(({ config }) => config);
    const targets = subjects.map(({ name }, index) => ({ name, index })).filter(({ index }) => index !== source);
    showDialog("Sao chép cấu hình môn", `
      <p>Môn nguồn: <strong>${escapeHtml(subjects[source].name)}</strong></p>
      <ul class="copy-target-list">${targets.map(({ name, index }) => `<li><label>
        <input type="checkbox" data-target-subject value="${index}"> ${escapeHtml(name)}
      </label></li>`).join("")}</ul>
      <p class="status" role="status"></p>`, "Xem trước", () => {
      const selected = [...form.querySelectorAll("[data-target-subject]:checked")];
      if (!selected.length) {
        form.querySelector(".status").textContent = "Hãy chọn ít nhất một môn đích.";
        return;
      }
      preview(selected.flatMap(({ value }) => configs.map(({ row, config }) =>
        ({ row, col: Number(value), config }))), true);
    });
  }

  scroll.addEventListener("copy", (event) => {
    const area = bounds();
    if (!area || options.busy()) return;
    const { top, bottom, left, right } = area;
    const cells = classes.slice(top, bottom + 1).map((_, row) =>
      subjects.slice(left, right + 1).map((_, col) => values(cell(top + row, left + col))));
    event.preventDefault();
    event.clipboardData.setData(clipboardType, JSON.stringify(cells));
    event.clipboardData.setData("text/plain", cells.map((line) => line.map((config) => config
      ? `${[config.sizes.join(" + "), distributionNames[config.distribution], teacherSummary(config)].filter(Boolean).join(" · ")}`
      : "").join("\t")).join("\n"));
    options.showMessage(`Đã sao chép ${cells.length * cells[0].length} ô.`, "ok");
  });

  scroll.addEventListener("paste", (event) => {
    const area = bounds();
    if (!area || options.busy()) return;
    event.preventDefault();
    try {
      const cells = JSON.parse(event.clipboardData.getData(clipboardType));
      if (!Array.isArray(cells) || !cells.length || cells.some((line) => !Array.isArray(line)
          || line.some((config) => config !== null && (!Array.isArray(config?.sizes)
            || !config.sizes.every((size) => typeof size === "string")
            || !Object.hasOwn(distributionNames, config.distribution)
            || !Array.isArray(config.teacherGroups)
            || config.teacherGroups.some((group) => !Array.isArray(group) || !group.length
              || group.some((index) => !Number.isInteger(index) || index < 0 || index >= config.sizes.length))
            || new Set(config.teacherGroups.flat()).size !== config.teacherGroups.flat().length)))) throw new Error();
      preview(cells.flatMap((line, row) => line.map((config, col) =>
        ({ row: area.top + row, col: area.left + col, config }))), false);
    } catch {
      options.showMessage("Hãy sao chép cấu hình từ bảng Tiết liền nhau trước khi dán.", "bad");
    }
  });

  scroll.addEventListener("keydown", (event) => {
    if (event.key === "F2" && event.target.matches("[data-cell]")) {
      event.preventDefault();
      editCell(event.target);
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      options.undo();
      focus();
    }
  });
  return {
    element, draw, focus, copyClass: copyClassFrom, copySubject: copySubjectFrom,
    rememberScroll() {
      scrollPosition = { left: scroll.scrollLeft, top: scroll.scrollTop };
    },
  };
}
