import { escapeHtml } from "./helpers.js";
import { createCopyDialog, renderCopyPreviewList } from "./busy-copy.js";

const clipboardType = "application/x-timetable-lesson-blocks";
const defaultDistribution = "different_sessions";
const distributionNames = {
  different_sessions: "Khác buổi",
  different_days: "Khác ngày",
};
const normalizeDistribution = (value) => (
  Object.hasOwn(distributionNames, value) ? value : defaultDistribution
);

export function teacherSummary(config) {
  if (!config?.teacherGroups?.length) return "";
  const groups = config.teacherGroups.map((group) => `(${group.map((index) => config.sizes[index]).join("+")})`);
  return `${groups.length} nhóm giáo viên ${groups.join(" ")}`;
}

function formatConfig(config) {
  if (!config?.sizes?.length) return "Chưa chia cụm";
  const parts = [config.sizes.join(" + ")];
  if (config.sizes.length > 1) {
    parts.push(distributionNames[config.distribution] || config.distribution);
    parts.push(teacherSummary(config) || "Không nhóm giáo viên");
  } else {
    parts.push("Một cụm");
  }
  return parts.join(" · ");
}

function normalizeConfig(row) {
  if (!row?.sizes?.length) return { sizes: [], distribution: defaultDistribution, teacherGroups: [] };
  return {
    sizes: [...row.sizes],
    distribution: row.sizes.length > 1 ? normalizeDistribution(row.distribution) : defaultDistribution,
    teacherGroups: row.sizes.length > 1 ? row.teacherGroups.map((group) => [...group]) : [],
  };
}

function diffFlags(current, next) {
  return {
    sizes: current.sizes.join() !== next.sizes.join(),
    distribution: current.distribution !== next.distribution,
    teacherGroups: JSON.stringify(current.teacherGroups) !== JSON.stringify(next.teacherGroups),
  };
}

function describeOverwriteSummary(next, changed) {
  if (!next.sizes.length) return "Bỏ chia cụm để khớp nguồn";
  const diffs = [];
  if (changed.sizes) diffs.push("cách chia cụm");
  if (changed.distribution) diffs.push("phân bố cụm");
  if (changed.teacherGroups) diffs.push("nhóm giáo viên");
  return diffs.length ? `Thay đổi ${diffs.join(", ")}` : "Cập nhật cấu hình";
}

function renderConfigLines(config, changed) {
  if (!config?.sizes?.length) {
    return `<div class="copy-diff-line${changed.sizes ? " is-changed" : ""}"><span class="muted">Chưa chia cụm</span></div>`;
  }
  const lines = [{ label: "Cách chia", value: config.sizes.join(" + "), diff: changed.sizes }];
  if (config.sizes.length > 1) {
    lines.push({
      label: "Phân bố",
      value: distributionNames[config.distribution] || config.distribution,
      diff: changed.distribution,
    });
    lines.push({
      label: "Nhóm GV",
      value: teacherSummary(config) || "Không nhóm giáo viên",
      diff: changed.teacherGroups,
    });
  } else {
    lines.push({ label: "Phân bố", value: "Một cụm", diff: changed.distribution });
  }
  return lines.map(({ label, value, diff }) =>
    `<div class="copy-diff-line${diff ? " is-changed" : ""}"><span>${label}:</span> <strong>${escapeHtml(value)}</strong></div>`,
  ).join("");
}

function renderSingleConfigBox(config) {
  return `<div class="copy-diff-col is-unchanged">${renderConfigLines(config, {})}</div>`;
}

function renderDiffColumns(current, next, changed) {
  return `<div class="copy-preview-diff">
    <div class="copy-diff-col is-before">
      <div class="copy-diff-heading">Hiện tại</div>
      ${renderConfigLines(current, changed)}
    </div>
    <div class="copy-diff-col is-after">
      <div class="copy-diff-heading">Sau khi áp dụng</div>
      ${renderConfigLines(next, changed)}
    </div>
  </div>`;
}

export function createBlockMatrix(element, options) {
  const { classes, subjects } = options.data;
  element.innerHTML = `
    <div class="row block-matrix-tools">
      <button type="button" class="secondary" data-copy-class>Sao chép cấu hình lớp</button>
      <span class="muted">Bấm để chọn ô, kéo hoặc Shift+bấm để chọn vùng. Bấm đúp hoặc nhấn F2 để sửa một ô.</span>
    </div>
    <div class="block-matrix-scroll" tabindex="0" aria-label="Bảng tiết liền nhau"></div>`;
  const scroll = element.querySelector(".block-matrix-scroll");
  const copyClass = element.querySelector("[data-copy-class]");
  const modal = createCopyDialog(element, "after");
  let selection = options.state.matrixSelection;
  let dragging = false;
  let scrollPosition;

  function cell(row, col) {
    return options.getRow(classes[row].id, subjects[col].id);
  }

  function values(row) {
    if (!row?.periods) return null;
    if (!row.sizes.length) return { sizes: [], distribution: defaultDistribution, teacherGroups: [] };
    if (!options.validSplit(row)) return null;
    return normalizeConfig(row);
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
      if (!target?.periods || (config.sizes.length > 0 && !options.validSplit({ ...target, sizes: config.sizes }))) {
        const sourceTotal = config.sizes.reduce((sum, size) => sum + Number(size), 0);
        const reason = target?.periods
          ? `Đích có ${target.periods} tiết/tuần, không khớp cách chia ${config.sizes.join(" + ")} (${sourceTotal} tiết)`
          : "Đích không có nhu cầu tiết hoặc nằm ngoài bảng";
        skippedCount++;
        firstSkipped ||= `${name} · ${reason}`;
        items.push({ name, kind: "skip", badge: "Bỏ qua", reason });
        continue;
      }
      const targetValues = values(target);
      if (targetValues && JSON.stringify(targetValues) === JSON.stringify(config)) {
        alreadySetCount++;
        items.push({
          name,
          kind: "skip",
          badge: "Bỏ qua",
          reason: "Đã giống cấu hình nguồn",
          detailHtml: renderSingleConfigBox(config),
        });
        continue;
      }
      const overwrite = target.sizes.length > 0;
      const current = normalizeConfig(target);
      const next = normalizeConfig(config);
      const changed = diffFlags(current, next);
      changes.push({ target, values: next });
      items.push({
        name,
        kind: overwrite ? "overwrite" : "add",
        badge: overwrite ? "Ghi đè" : "Thêm",
        reason: overwrite ? describeOverwriteSummary(next, changed) : "Áp dụng cấu hình từ nguồn",
        detailHtml: renderDiffColumns(current, next, changed),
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
    modal.show(`Xem trước khi ${operation}`, `
      <p class="copy-preview-summary"><strong>${changes.length}</strong> ô thay đổi · <strong>${alreadySetCount}</strong> ô đã giống · <strong>${skippedCount}</strong> ô bỏ qua</p>
      ${renderCopyPreviewList(items)}`,
      changes.length ? `Thực hiện ${operation}` : "", () => {
        modal.close();
        apply();
      }, `Hủy ${operation}`);
  }

  function copyClassFrom(source, subject) {
    if (options.busy() || !classes[source]) return;
    const sourceClass = classes[source];
    const subjectName = subjects[subject]?.name;
    const sourceCols = subject === undefined
      ? subjects.map((_, col) => ({ col, sourceCell: cell(source, col) })).filter(({ sourceCell }) => sourceCell?.periods)
      : [{ col: subject, sourceCell: cell(source, subject) }];
    if (subject !== undefined && !values(sourceCols[0].sourceCell)?.sizes.length) return;
    const targets = classes.map((item, index) => ({ ...item, index })).filter(({ index }) => index !== source);
    modal.showTargetPicker({
      title: subjectName === undefined ? "Sao chép cấu hình lớp" : "Sao chép cấu hình môn hiện tại của lớp",
      sourceHtml: `<p>Lớp nguồn: <strong>${escapeHtml(sourceClass.name)}</strong></p>`
        + (subjectName === undefined ? "" : `<p>Môn học: <strong>${escapeHtml(subjectName)}</strong></p>`),
      targets,
      isClass: true,
      sameGrade: ({ grade }) => grade === sourceClass.grade,
      emptyMessage: "Hãy chọn ít nhất một lớp đích.",
      onPick: (selected) => preview(selected.flatMap(({ index }) => sourceCols.flatMap(({ col, sourceCell }) => {
        const config = values(sourceCell);
        const targetCell = cell(index, col);
        if (subject === undefined && config && !config.sizes.length && !targetCell?.sizes?.length) return [];
        return [{ row: index, col, config }];
      })), true),
    });
  }
  copyClass.addEventListener("click", () => copyClassFrom(selection?.start.row));

  function copySubjectFrom(source) {
    if (options.busy() || !subjects[source]) return;
    const sourceRows = classes.map((_, row) => ({ row, sourceCell: cell(row, source) }))
      .filter(({ sourceCell }) => sourceCell?.periods);
    const targets = subjects.map(({ name }, index) => ({ name, index })).filter(({ index }) => index !== source);
    modal.showTargetPicker({
      title: "Sao chép cấu hình môn",
      sourceHtml: `<p>Môn nguồn: <strong>${escapeHtml(subjects[source].name)}</strong></p>`,
      targets,
      emptyMessage: "Hãy chọn ít nhất một môn đích.",
      onPick: (selected) => preview(selected.flatMap(({ index }) => sourceRows.flatMap(({ row, sourceCell }) => {
        const config = values(sourceCell);
        const targetCell = cell(row, index);
        if (config && !config.sizes.length && !targetCell?.sizes?.length) return [];
        return [{ row, col: index, config }];
      })), true),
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
    event.clipboardData.setData("text/plain", cells.map((line) => line.map((config) =>
      config?.sizes?.length ? formatConfig(config) : "").join("\t")).join("\n"));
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
