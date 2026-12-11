import { escapeHtml } from "./helpers.js";

function parsePeriods(value) {
  const text = value.trim();
  const periods = text === "" ? 0 : Number(text);
  return Number.isInteger(periods) && periods >= 0 && periods <= 40 ? periods : null;
}

function bindDemandSelection(wrap, classes) {
  const matrix = wrap.querySelector(".demand-matrix");
  const feedback = wrap.querySelector(".demand-feedback");
  const cells = Array.from(matrix.tBodies[0].rows, (row) => [...row.querySelectorAll(".demand-cell")]);
  const positions = new Map();
  cells.forEach((row, r) => row.forEach((cell, c) => positions.set(cell, [r, c])));
  let anchor;
  let extent;
  let dragging = false;

  function selectedRows() {
    if (!anchor || !extent) return [];
    const [top, bottom] = [anchor[0], extent[0]].sort((a, b) => a - b);
    const [left, right] = [anchor[1], extent[1]].sort((a, b) => a - b);
    return cells.slice(top, bottom + 1).map((row) => row.slice(left, right + 1));
  }

  function select(from, to = from) {
    anchor = from;
    extent = to;
    const selected = new Set(selectedRows().flat());
    for (const cell of positions.keys()) {
      cell.classList.toggle("demand-selected", selected.has(cell));
    }
  }

  function writeCell(cell, value) {
    cell.value = value || "";
    cell.dispatchEvent(new Event("input", { bubbles: true }));
  }

  matrix.addEventListener("focusin", (event) => {
    if (positions.has(event.target) && !dragging) select(positions.get(event.target));
  });
  matrix.addEventListener("pointerdown", (event) => {
    const point = positions.get(event.target);
    if (event.button !== 0 || !point) return;
    dragging = true;
    if (event.shiftKey && anchor) {
      event.preventDefault();
      select(anchor, point);
    } else {
      select(point);
    }
  });
  matrix.addEventListener("pointerover", (event) => {
    const point = positions.get(event.target);
    if (dragging && (event.buttons & 1) && point) select(anchor, point);
  });
  matrix.addEventListener("pointerup", () => { dragging = false; });
  matrix.addEventListener("pointerleave", () => { dragging = false; });

  matrix.addEventListener("keydown", (event) => {
    const point = positions.get(event.target);
    const direction = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[event.key];
    if (!point || !event.shiftKey || !direction || event.isComposing) return;
    event.preventDefault();
    const [row, col] = extent || point;
    const next = [row + direction[0], col + direction[1]];
    if (cells[next[0]]?.[next[1]]) select(anchor || point, next);
  });
  matrix.addEventListener("click", (event) => {
    const heading = event.target.closest(".demand-class");
    if (!heading || !cells[0]?.length) return;
    const row = heading.closest("tr").sectionRowIndex;
    select([row, 0], [row, cells[row].length - 1]);
  });
  matrix.addEventListener("copy", (event) => {
    const rows = selectedRows();
    if (!rows.length || !event.clipboardData) return;
    event.preventDefault();
    event.clipboardData.setData("text/plain", rows.map((row) => row.map((cell) => cell.value).join("\t")).join("\n"));
    feedback.textContent = "Đã sao chép vùng ô.";
  });
  matrix.addEventListener("paste", (event) => {
    const point = positions.get(event.target);
    if (!point || !event.clipboardData?.types.includes("text/plain")) return;
    event.preventDefault();
    const [startRow, startCol] = point;
    const lines = event.clipboardData.getData("text/plain").replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
    const values = lines.map((line) => line.split("\t").map(parsePeriods));
    if (values.some((row, r) => row.some((value, c) => value === null || !cells[startRow + r]?.[startCol + c]))) {
      feedback.textContent = "Không thể dán. Vùng dán phải nằm trong bảng và mỗi ô phải trống hoặc là số nguyên từ 0 đến 40.";
      return;
    }
    values.forEach((row, r) => row.forEach((value, c) => writeCell(cells[startRow + r][startCol + c], value)));
    select(point, [startRow + values.length - 1, startCol + Math.max(...values.map((row) => row.length)) - 1]);
    feedback.textContent = "Đã dán vùng ô. Bấm “Kiểm tra và lưu” để ghi thay đổi.";
  });

  const popup = document.createElement("div");
  popup.className = "demand-copy-menu";
  popup.setAttribute("popover", "auto");
  const action = document.createElement("button");
  action.type = "button";
  popup.append(action);
  wrap.append(popup);

  matrix.addEventListener("contextmenu", (event) => {
    const heading = event.target.closest(".demand-class");
    if (!heading) return;
    event.preventDefault();
    const row = heading.closest("tr").sectionRowIndex;
    const source = classes[row];
    const grade = String(source.grade ?? "").trim();
    const targets = classes.map((candidate, index) =>
      index !== row && grade && String(candidate.grade ?? "").trim() === grade ? index : -1,
    ).filter((index) => index >= 0);
    popup.hidePopover();
    action.textContent = "Sao chép phân môn cùng khối";
    action.disabled = !targets.length || !cells[row].length;
    let confirmed = false;
    action.onclick = () => {
      if (!confirmed) {
        confirmed = true;
        action.textContent = "Chắc chắn sao chép phân môn cùng khối?";
        return;
      }
      const values = cells[row].map((cell) => cell.validity.badInput ? null : parsePeriods(cell.value));
      popup.hidePopover();
      if (values.includes(null)) {
        feedback.textContent = "Hãy sửa số tiết không hợp lệ ở lớp " + source.name + " trước khi sao chép.";
        return;
      }
      targets.forEach((target) => values.forEach((value, col) => writeCell(cells[target][col], value)));
      feedback.textContent = "Đã sao chép phân môn của lớp " + source.name +
        " sang " + targets.length + " lớp cùng khối. Bấm “Kiểm tra và lưu” để ghi thay đổi.";
    };
    const bounds = heading.getBoundingClientRect();
    popup.style.left = Math.max(0, Math.min(event.clientX || bounds.left, innerWidth - 320)) + "px";
    popup.style.top = Math.max(0, Math.min(event.clientY || bounds.bottom, innerHeight - 56)) + "px";
    popup.showPopover();
    if (!action.disabled) action.focus();
  });
}

// Bỏ các dòng class_subject_demands trỏ tới lớp/môn không còn trong bảng cha.
export function renderDemandMatrix(wrap, tables, onChange) {
  const hasId = (value) => String(value || "").trim() !== "";
  const classes = (tables.classes || []).filter((c) => hasId(c.class_id)).sort((a, b) =>
    (Number(a.grade) - Number(b.grade)) || String(a.name).localeCompare(String(b.name), "vi", { numeric: true }));
  const subjects = (tables.subjects || []).filter((s) => hasId(s.subject_id));
  const unsaved = (tables.classes || []).length - classes.length + (tables.subjects || []).length - subjects.length;

  const demands = tables.class_subject_demands;
  const periods = new Map(demands.map((r) => [r.class_id + "|" + r.subject_id, String(r.periods_per_week)]));
  const visibleClasses = new Set(classes.map((c) => c.class_id));
  const visibleSubjects = new Set(subjects.map((subject) => subject.subject_id));
  const classTotal = (classId) => demands.filter((r) => r.class_id === classId && visibleSubjects.has(r.subject_id))
    .reduce((sum, r) => sum + (parsePeriods(String(r.periods_per_week)) || 0), 0);
  const subjectTotal = (subjectId) => demands.filter((r) => r.subject_id === subjectId && visibleClasses.has(r.class_id))
    .reduce((sum, r) => sum + (parsePeriods(String(r.periods_per_week)) || 0), 0);
  const grandTotal = () => demands.filter((r) => visibleClasses.has(r.class_id) && visibleSubjects.has(r.subject_id))
    .reduce((sum, r) => sum + (parsePeriods(String(r.periods_per_week)) || 0), 0);

  let html = unsaved
    ? '<p class="muted empty-grid">Có ' + unsaved + ' lớp/môn mới chưa có mã nên chưa hiện ở đây. Hãy bấm “Kiểm tra và lưu” trước.</p>'
    : "";
  html += '<p class="muted matrix-note">Mỗi ô là số tiết/tuần. Kéo chuột để chọn vùng ô hoặc bấm tên lớp để chọn cả hàng, rồi dùng Ctrl+C và Ctrl+V. Bấm chuột phải vào tên lớp để sao chép cùng khối.</p>';
  html += '<table class="edit-grid demand-matrix"><thead><tr><th>Lớp</th>' +
    subjects.map((s) => "<th>" + escapeHtml(s.name) + "</th>").join("") + "<th>Tổng/tuần</th></tr></thead><tbody>";
  for (const c of classes) {
    html += '<tr><th scope="row"><button type="button" class="demand-class" title="Bấm để chọn hàng, bấm chuột phải để sao chép cùng khối">' +
      escapeHtml(c.name) + "</button></th>";
    for (const s of subjects) {
      const value = periods.get(c.class_id + "|" + s.subject_id) || "";
      html += '<td><input class="demand-cell' + (parsePeriods(value) === null ? " invalid" : "") +
        '" type="number" min="0" max="40" step="1" placeholder="0" value="' + escapeHtml(value) + '"' +
        ' data-class-id="' + escapeHtml(c.class_id) + '" data-subject-id="' + escapeHtml(s.subject_id) +
        '" aria-label="' + escapeHtml(c.name + " - " + s.name) + '"></td>';
    }
    html += '<td class="total" data-total-for="' + escapeHtml(c.class_id) + '">' + classTotal(c.class_id) + "</td></tr>";
  }
  html += "</tbody>";
  if (classes.length && subjects.length) {
    html += '<tfoot><tr><th scope="row">Tổng/môn</th>' +
      subjects.map((s) => '<td class="total" data-subject-total-for="' + escapeHtml(s.subject_id) + '">' +
        subjectTotal(s.subject_id) + "</td>").join("") +
      '<td class="total grand-total" data-grand-total>' + grandTotal() + "</td></tr></tfoot>";
  }
  html += "</table>";
  if (!classes.length || !subjects.length) {
    html += '<p class="muted empty-grid">Cần có ít nhất một lớp và một môn (đã lưu) để nhập nhu cầu.</p>';
  }

  html += '<p class="muted demand-feedback" role="status"></p>';
  wrap.innerHTML = html;
  bindDemandSelection(wrap, classes);

  wrap.oninput = (event) => {
    const input = event.target.closest(".demand-cell");
    if (!input) return;
    const n = input.validity.badInput ? null : parsePeriods(input.value);
    const valid = n !== null;
    input.classList.toggle("invalid", !valid);
    const { classId, subjectId } = input.dataset;
    const rows = tables.class_subject_demands;
    const index = rows.findIndex((r) => r.class_id === classId && r.subject_id === subjectId);
    const value = valid ? n : input.value || "invalid";
    if (n === 0) {
      if (input.value.trim() !== "") input.value = "";
      if (index >= 0) rows.splice(index, 1);
    }
    else if (index >= 0) rows[index].periods_per_week = value;
    else rows.push({ class_id: classId, subject_id: subjectId, periods_per_week: value });
    const total = wrap.querySelector('[data-total-for="' + CSS.escape(classId) + '"]');
    if (total) total.textContent = classTotal(classId);
    const subTotal = wrap.querySelector('[data-subject-total-for="' + CSS.escape(subjectId) + '"]');
    if (subTotal) subTotal.textContent = subjectTotal(subjectId);
    const grand = wrap.querySelector("[data-grand-total]");
    if (grand) grand.textContent = grandTotal();
    onChange();
  };

  wrap.onkeydown = (event) => {                  // Enter: xuống ô cùng cột ở lớp kế tiếp
    if (event.key !== "Enter" || event.isComposing) return;
    const input = event.target.closest(".demand-cell");
    if (!input) return;
    event.preventDefault();
    const next = input.closest("tr").nextElementSibling
      ?.querySelector('input[data-subject-id="' + CSS.escape(input.dataset.subjectId) + '"]');
    if (next) { next.focus(); next.select(); }
  };
}
