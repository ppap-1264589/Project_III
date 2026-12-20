import { columnLabel } from "./labels.js";
import { escapeHtml } from "./helpers.js";

// Cột khóa chính tự sinh: ẩn hoàn toàn hoặc chỉ đọc tùy bảng.
const hiddenColumns = {
  classes: ["class_id"],
  subjects: ["subject_id"],
  semester_config: ["semester_id"],
  school_holidays: ["holiday_id"],
};
const readonlyColumns = { teachers: ["teacher_id"] };
const isReadonly = (table, col) => (readonlyColumns[table] || []).includes(col);

const visibleColumns = (table, tableColumns) =>
  (tableColumns[table] || []).filter((col) => !(hiddenColumns[table] || []).includes(col));

export function editableColumns(table, tableColumns) {
  return visibleColumns(table, tableColumns).filter((col) => !isReadonly(table, col));
}

function displaySemesterDate(value) {
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return iso ? iso[3] + "/" + iso[2] + "/" + iso[1].slice(-2) : value;
}

function readGridValue(input, previousValue) {
  if (!input.hasAttribute("data-semester-date")) return input.value;
  const value = input.value.trim();
  const date = /^(\d{2})\/(\d{2})\/(\d{2})$/.exec(value);
  if (!date) return value;

  const [, day, month, shortYear] = date;
  const previousYear = /^(\d{4})-/.exec(previousValue)?.[1];
  const year = previousYear?.endsWith(shortYear) ? previousYear : "20" + shortYear;
  return year + "-" + month + "-" + day;
}

export function renderTableGrid(wrap, table, tableColumns, rows, onChange) {
  const cols = visibleColumns(table, tableColumns);
  let html = '<table class="edit-grid"><thead><tr>';
  for (const col of cols) html += "<th>" + escapeHtml(columnLabel(table, col)) + "</th>";
  html += "<th>Thao tác</th></tr></thead><tbody>";
  rows.forEach((row, rowIndex) => {
    html += "<tr>";
    for (const col of cols) {
      const label = columnLabel(table, col);
      const semesterDate = col === "start_date" || col === "date";
      const inputType = col === "grade" || col === "duration_weeks" ? "number" : "text";
      const value = semesterDate ? displaySemesterDate(row[col] ?? "") : row[col];
      const locked = isReadonly(table, col);
      html += '<td><input type="' + inputType + '" aria-label="' + escapeHtml(label) + '" data-row="' + rowIndex +
        '" data-column="' + escapeHtml(col) + '"' +
        (col === "grade" ? ' min="1"' : "") +
        (col === "duration_weeks" ? ' min="1" max="52"' : "") +
        (locked ? ' readonly tabindex="-1" placeholder="Tự sinh khi lưu"' : "") +
        (semesterDate ? ' data-semester-date data-base-date="' + escapeHtml(row[col] ?? "") + '" placeholder="dd/mm/yy"' : "") +
        ' value="' + escapeHtml(value ?? "") + '">';
      if (semesterDate) {
        html += '<span class="semester-calendar">' +
          '<button type="button" class="secondary" data-open-calendar>Mở lịch</button>' +
          '<input type="date" data-calendar tabindex="-1" aria-label="Chọn ' +
          escapeHtml(label.toLowerCase()) + '">' +
          '</span>';
      }
      html += "</td>";
    }
    html += '<td><button type="button" class="delete-row" data-delete-row="' + rowIndex + '">Xóa</button></td></tr>';
  });
  html += "</tbody></table>";
  if (!rows.length) html += '<p class="muted empty-grid">Bảng chưa có dòng dữ liệu. Bấm “Thêm dòng” để nhập.</p>';
  wrap.innerHTML = html;

  wrap.oninput = (event) => {
    const input = event.target.closest("input[data-row]");
    if (!input) return;
    const row = Number(input.dataset.row);
    const column = input.dataset.column;
    rows[row][column] = readGridValue(input, input.dataset.baseDate ?? rows[row][column]);
    onChange();
  };

  wrap.onchange = (event) => {
    const calendar = event.target.closest("input[data-calendar]");
    if (!calendar) return;
    const cell = calendar.closest("td");
    const input = cell?.querySelector("[data-semester-date]");
    if (!input) return;
    const row = rows[Number(input.dataset.row)];
    const column = input.dataset.column;
    row[column] = calendar.value;
    input.dataset.baseDate = calendar.value;
    input.value = displaySemesterDate(calendar.value);
    onChange();
  };

  wrap.onclick = (event) => {
    const calendarBtn = event.target.closest("[data-open-calendar]");
    if (calendarBtn) {
      const cell = calendarBtn.closest("td");
      const input = cell?.querySelector("[data-semester-date]");
      const calendar = cell?.querySelector("[data-calendar]");
      if (!input || !calendar) return;
      const row = rows[Number(input.dataset.row)];
      calendar.value = readGridValue(input, input.dataset.baseDate ?? row[input.dataset.column]);
      try {
        calendar.showPicker?.();
      } catch {
        calendar.focus();
      }
      return;
    }
    const deleteBtn = event.target.closest("[data-delete-row]");
    if (!deleteBtn || !confirmDelete(deleteBtn)) return;
    captureVisibleInputs(wrap, rows);
    rows.splice(Number(deleteBtn.dataset.deleteRow), 1);
    renderTableGrid(wrap, table, tableColumns, rows, onChange);
    onChange();
  };
}

export function confirmDelete(button) {
  const confirmLabel = "Chắc chắn xóa?";
  if (button.textContent === confirmLabel) return true;

  const originalLabel = button.textContent;
  const accessibleLabel = button.getAttribute("aria-label");
  button.focus();
  button.textContent = confirmLabel;
  button.classList.add("is-confirming-delete");
  if (accessibleLabel !== null) button.setAttribute("aria-label", confirmLabel);
  button.addEventListener("blur", () => {
    button.textContent = originalLabel;
    button.classList.remove("is-confirming-delete");
    if (accessibleLabel !== null) button.setAttribute("aria-label", accessibleLabel);
  }, { once: true });
  return false;
}

export function captureVisibleInputs(wrap, rows) {
  if (!rows) return;
  wrap.querySelectorAll("input[data-row]").forEach((input) => {
    const row = rows[Number(input.dataset.row)];
    const column = input.dataset.column;
    row[column] = readGridValue(input, input.dataset.baseDate ?? row[column]);
  });
}
export function focusCell(wrap, row, column) {
  const input = wrap.querySelector(
    'input[data-row="' + row + '"][data-column="' + column + '"]');
  if (input) { input.focus(); input.select?.(); }
}
