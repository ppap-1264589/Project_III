import { byId, errorText, escapeHtml, readResponse, saveSuccessMessage, showStatus } from "./admin/helpers.js?v=refactor";
import { columns, issueTitles, labels, sheetLabels } from "./admin/labels.js?v=refactor";
import { captureVisibleInputs, confirmDelete, editableColumns, focusCell, renderTableGrid } from "./admin/table-grid.js?v=delete-layout";
import { pruneTeacherSubjects, renderTeacherSubjects } from "./admin/teacher-subjects.js?v=delete-layout";
import { pruneDemand, renderDemandMatrix } from "./admin/demand-matrix.js?v=copy-demand";
import { pruneBusy, renderTimeSlots } from "./admin/time-slots.js";
import { renderTeacherBusy } from "./admin/teacher-busy.js?v=clear-toolbar";
import { pruneClassBusy, renderClassBusy } from "./admin/class-busy.js?v=all-class-targets";
import { discardBlockDrafts, renderLessonBlocks } from "./admin/lesson-blocks.js?v=all-class-targets";
import { discardOptionDrafts, invalidateOptionCache, lessonOptionTables, renderLessonOptions } from "./admin/lesson-options.js?v=all-class-targets";

const gridWrap = byId("gridWrap");
const tableSelect = byId("tableSelect");
const saveButton = byId("saveData");
const clearConstraint = byId("clearConstraint");
const clearTable = byId("clearTable");
const minimumOption = "minimum_periods_per_teacher";
const dailyOption = "minimum_periods_per_teacher_per_day";
const loadSettings = byId("loadSettings");
const loadControls = loadSettings.querySelectorAll("input");
const settingMessage = byId("settingMessage");
const objectiveForm = byId("objectiveSettings");
const objectiveChoices = byId("objectiveChoices");
const optimizeGaps = byId("optimizeGaps");
const balanceSubjects = byId("balanceSubjects");
const saveObjectives = byId("saveObjectives");
const reloadObjectives = byId("reloadObjectives");
const objectiveStatus = byId("objectiveStatus");
let objectivesLoaded = false;
const blockOption = "lesson_blocks";
const settingLabels = {
  ...Object.fromEntries(Object.entries(lessonOptionTables).map(([key, [, , title]]) => [key, title])),
  [minimumOption]: "Số tiết dạy mỗi tuần của mỗi giáo viên",
  [dailyOption]: "Số tiết dạy mỗi ngày của mỗi giáo viên",
  [blockOption]: "Cụm tiết liền nhau theo lớp / môn",
};
const constraintTables = ["GV_Ban", "Lop_Ban", minimumOption, dailyOption, blockOption,
  ...Object.keys(lessonOptionTables)];
const lastTableBySection = { data: null, constraints: null };

let dataSet = {};
let tableColumns = {};
let activeTable = null;
let busyTeacher = "";
let busyClass = "";
let loadSettingsRequested = false;

const reloadMessage = "Đã tải lại dữ liệu từ database";

const setStatus = (text, style) => showStatus(byId("status"), text, style);
const showSaveSuccess = () => setStatus(saveSuccessMessage, "ok");

saveButton.addEventListener("click", () => {
  if (byId("status").textContent === saveSuccessMessage) setStatus("");
}, { capture: true });

async function loadData(successMessage = reloadMessage, discardDrafts = false) {
  setStatus("Đang tải các bảng...");
  try {
    const response = await fetch("/api/admin/data", { cache: "no-store" });
    const result = await readResponse(response);
    if (!response.ok) throw new Error(result.detail || "Không tải được dữ liệu.");
    dataSet = result.tables;
    invalidateOptionCache();
    const destructiveActions = byId("destructiveActions");
    destructiveActions.hidden = !result.has_clearable_data;
    if (destructiveActions.hidden) destructiveActions.open = false;
    tableColumns = result.columns;
    if (discardDrafts) {
      discardBlockDrafts();
      discardOptionDrafts();
      loadSettingsRequested = false;
    }
    const previous = activeTable ?? sessionStorage.getItem("admin.activeTable");
    const previousSection = sectionForTable(previous);
    lastTableBySection[previousSection] = previous;
    const section = sessionStorage.getItem("admin.activeSection") === "objectives"
      ? "objectives" : previousSection;
    showSection(section);
    byId("dataSection").disabled = false;
    byId("constraintsSection").disabled = false;
    byId("objectivesSection").disabled = false;
    setStatus(successMessage, "ok");
    byId("issues").innerHTML = "";
  } catch (error) {
    setStatus(error.message, "bad");
  }
}

function sectionForTable(table) {
  return constraintTables.includes(table) ? "constraints" : "data";
}

function showSection(section, preferredTable = lastTableBySection[section]) {
  sessionStorage.setItem("admin.activeSection", section);
  byId("adminTables").hidden = section === "objectives";
  objectiveForm.hidden = section !== "objectives";
  for (const name of ["data", "constraints", "objectives"]) {
    const button = byId(name + "Section");
    button.setAttribute("aria-pressed", String(name === section));
    button.classList.toggle("secondary", name !== section);
  }
  if (section === "objectives") {
    if (!objectivesLoaded) updateObjectives();
    return;
  }
  const tables = [...Object.keys(tableColumns), ...Object.keys(settingLabels)].filter(
    (name) => name !== "PhanCong" && sectionForTable(name) === section,
  );
  tableSelect.innerHTML = tables.map((name) =>
    '<option value="' + escapeHtml(name) + '">' + escapeHtml(settingLabels[name] || labels[name] || name) + "</option>",
  ).join("");
  tableSelect.value = tables.includes(preferredTable) ? preferredTable : tables[0];
  byId("tableSelectLabel").textContent = section === "constraints" ? "Loại ràng buộc" : "Bảng";
  renderGrid();
}

async function loadTeachingLimits() {
  loadSettingsRequested = true;
  loadControls.forEach((control) => { control.disabled = true; });
  if (!loadSettings.hidden) saveButton.disabled = true;
  settingMessage.classList.remove("bad");
  settingMessage.textContent = "Đang tải mức tiết dạy...";
  try {
    const response = await fetch("/api/settings");
    const settings = await readResponse(response);
    if (!response.ok) throw new Error("Không tải được mức tiết dạy.");
    for (const input of loadSettings.querySelectorAll("input")) input.value = settings[input.id] ?? "";
    loadControls.forEach((control) => { control.disabled = false; });
    if (!loadSettings.hidden) saveButton.disabled = false;
    settingMessage.textContent = "";
  } catch (error) {
    loadSettingsRequested = false;
    settingMessage.classList.add("bad");
    settingMessage.textContent = error.message;
  }
}

async function saveTeachingLimits() {
  const group = loadSettings.querySelector("[data-load-unit]:not([hidden])");
  const inputs = [...group.querySelectorAll("input")];
  if (!inputs.every((input) => input.reportValidity())) return;
  const changes = Object.fromEntries(inputs.map((input) => [
    input.id, input.value === "" ? null : input.valueAsNumber,
  ]));
  loadSettings.setAttribute("aria-busy", "true");
  settingMessage.classList.remove("bad");
  settingMessage.textContent = "Đang lưu mức tiết dạy...";
  saveButton.disabled = true;
  loadControls.forEach((control) => { control.disabled = true; });
  try {
    const response = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    });
    const settings = await readResponse(response);
    if (!response.ok) {
      throw new Error(errorText(settings, "Không lưu được mức tiết dạy."));
    }
    for (const input of inputs) input.value = settings[input.id] ?? "";
    settingMessage.textContent = "";
    showSaveSuccess();
  } catch (error) {
    settingMessage.classList.add("bad");
    settingMessage.textContent = error.message;
  } finally {
    loadSettings.removeAttribute("aria-busy");
    loadControls.forEach((control) => { control.disabled = false; });
    if (!loadSettings.hidden) saveButton.disabled = false;
  }
}

function updateClearTable() {
  const hasData = dataSet[activeTable]?.some((row) =>
    Object.values(row).some((value) => String(value ?? "").trim() !== ""))
    || [...gridWrap.querySelectorAll("[data-semester-date]")].some((input) => input.value.trim());
  if (!hasData) clearTable.blur();
  clearTable.hidden = !hasData;
}

function renderGrid() {
  const statusText = byId("status").textContent;
  if (statusText === reloadMessage
      || (activeTable !== tableSelect.value && statusText === saveSuccessMessage)) {
    setStatus("");
  }
  activeTable = tableSelect.value;
  lastTableBySection[sectionForTable(activeTable)] = activeTable;
  gridWrap.onclick = gridWrap.onchange = gridWrap.oninput = gridWrap.onkeydown = gridWrap.onpointerdown = null;
  const isLoadSetting = activeTable === minimumOption || activeTable === dailyOption;
  const isLessonOption = Object.hasOwn(lessonOptionTables, activeTable);
  const isCustomSetting = activeTable === blockOption || isLessonOption;
  loadSettings.hidden = !isLoadSetting;
  clearConstraint.blur();
  clearConstraint.hidden = true;
  clearConstraint.disabled = false;
  clearConstraint.onclick = null;
  saveButton.onclick = isLoadSetting ? saveTeachingLimits : isCustomSetting ? null : saveGridData;
  saveButton.disabled = isCustomSetting || (isLoadSetting && loadControls[0].disabled);
  clearTable.blur();
  clearTable.hidden = true;
  byId("gridWrap").hidden = isLoadSetting;
  byId("issues").hidden = isLoadSetting || isCustomSetting;
  if (isLoadSetting) {
    const unit = activeTable === dailyOption ? "ngày" : "tuần";
    for (const group of loadSettings.querySelectorAll("[data-load-unit]")) {
      group.hidden = group.dataset.loadUnit !== unit;
    }
    if (loadSettingsRequested && !loadSettings.querySelector("input:disabled")) settingMessage.textContent = "";
    byId("addRow").hidden = true;
    gridWrap.innerHTML = "";
    if (!loadSettingsRequested) loadTeachingLimits();
    return;
  }
  byId("addRow").hidden = isCustomSetting || ["GV_Mon", "NhuCau", "KhungGio", "GV_Ban", "Lop_Ban"].includes(activeTable);
  if (isLessonOption) {
    renderLessonOptions(gridWrap, activeTable, saveButton, clearConstraint, dataSet, showSaveSuccess);
  } else if (activeTable === blockOption) {
    renderLessonBlocks(gridWrap, saveButton, clearConstraint, showSaveSuccess);
  } else if (activeTable === "GV_Mon") {
    renderTeacherSubjects(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === "NhuCau") {
    renderDemandMatrix(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === "KhungGio") {
    renderTimeSlots(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === "GV_Ban") {
    renderTeacherBusy(gridWrap, dataSet, busyTeacher, (teacherId) => { busyTeacher = teacherId; }, clearConstraint);
  } else if (activeTable === "Lop_Ban") {
    renderClassBusy(gridWrap, dataSet, busyClass, (classId) => { busyClass = classId; }, clearConstraint);
  } else {
    renderTableGrid(gridWrap, activeTable, tableColumns, dataSet[activeTable] || [], updateClearTable);
  }
  if (!isCustomSetting && !["GV_Ban", "Lop_Ban"].includes(activeTable)) updateClearTable();
}

function adminWritePending() {
  return Boolean(objectiveForm.getAttribute("aria-busy") === "true"
    || gridWrap.querySelector('[aria-busy="true"]')
    || loadSettings.getAttribute("aria-busy") === "true"
    || (saveButton.onclick === saveGridData && saveButton.disabled)
    || byId("clearData").disabled);
}

tableSelect.addEventListener("change", () => {
  if (adminWritePending()) {
    tableSelect.value = activeTable;
    return;
  }
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  renderGrid();
  sessionStorage.setItem("admin.activeTable", activeTable);
});

for (const section of ["data", "constraints", "objectives"]) {
  byId(section + "Section").addEventListener("click", () => {
    if (adminWritePending()) return;
    if (byId(section + "Section").getAttribute("aria-pressed") === "true") return;
    captureVisibleInputs(gridWrap, dataSet[activeTable]);
    showSection(section);
    if (section !== "objectives") sessionStorage.setItem("admin.activeTable", activeTable);
  });
}

objectiveChoices.addEventListener("change", (event) => {
  if (event.target === balanceSubjects && balanceSubjects.checked) optimizeGaps.checked = true;
  if (event.target === optimizeGaps && !optimizeGaps.checked) balanceSubjects.checked = false;
  showStatus(objectiveStatus, "Đã cập nhật lựa chọn. Bấm “Kiểm tra và lưu” để áp dụng.", "");
});

async function updateObjectives(save = false) {
  const focused = objectiveForm.contains(document.activeElement) ? document.activeElement : null;
  const objective_mode = balanceSubjects.checked ? 2 : Number(optimizeGaps.checked);
  objectiveForm.setAttribute("aria-busy", "true");
  objectiveChoices.disabled = saveObjectives.disabled = reloadObjectives.disabled = true;
  showStatus(objectiveStatus, save ? "Đang lưu hàm mục tiêu..." : "Đang tải hàm mục tiêu...", "");
  try {
    const response = await fetch("/api/settings", save ? {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ objective_mode }),
    } : { cache: "no-store" });
    const settings = await readResponse(response);
    if (!response.ok) throw new Error(errorText(settings, "Không cập nhật được hàm mục tiêu."));
    optimizeGaps.checked = settings.objective_mode >= 1;
    balanceSubjects.checked = settings.objective_mode === 2;
    objectivesLoaded = true;
    showStatus(objectiveStatus, save ? "Đã lưu hàm mục tiêu." : "Đã tải hàm mục tiêu.", "ok");
  } catch (error) {
    showStatus(objectiveStatus, error.message, "bad");
  } finally {
    objectiveForm.removeAttribute("aria-busy");
    objectiveChoices.disabled = saveObjectives.disabled = !objectivesLoaded;
    reloadObjectives.disabled = false;
    if (document.activeElement === document.body) focused?.focus({ preventScroll: true });
  }
}

objectiveForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!saveObjectives.disabled) updateObjectives(true);
});
reloadObjectives.addEventListener("click", () => updateObjectives());

gridWrap.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing) return;   // isComposing: không chặn Enter khi đang gõ Telex/VNI
  const input = event.target.closest("input[data-row]");
  if (!input) return;
  event.preventDefault();

  const rows = dataSet[activeTable];
  const row = Number(input.dataset.row);

  if (row < rows.length - 1) {                 // còn dòng dưới: xuống cùng cột
    focusCell(gridWrap, row + 1, input.dataset.column);
    return;
  }
  captureVisibleInputs(gridWrap, dataSet[activeTable]);                      // đang ở dòng cuối

  const cols = editableColumns(activeTable, tableColumns);
  const lastIsBlank = cols.every((c) => String(rows[row][c] ?? "").trim() === "");
  if (lastIsBlank) return;
  addBlankRow();
  focusCell(gridWrap, rows.length - 1, cols[0]);
});

function addBlankRow() {
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  const blank = {};
  for (const column of tableColumns[activeTable]) blank[column] = "";
  dataSet[activeTable].push(blank);
  renderGrid();
}

byId("addRow").addEventListener("click", () => {
  addBlankRow();
  focusCell(gridWrap, dataSet[activeTable].length - 1, editableColumns(activeTable, tableColumns)[0]);
});

byId("reloadData").addEventListener("click", async (event) => {
  if (adminWritePending()
      || (loadSettingsRequested && loadSettings.querySelector("input:disabled"))) return;
  if (!window.confirm("Tải lại từ database và bỏ mọi thay đổi chưa lưu?")) return;
  const button = event.currentTarget;
  const toolbar = button.closest(".admin-controls");
  button.disabled = toolbar.inert = gridWrap.inert = loadSettings.inert = true;
  try {
    await loadData(undefined, true);
  } finally {
    button.disabled = toolbar.inert = gridWrap.inert = loadSettings.inert = false;
  }
});

clearTable.addEventListener("click", (event) => {
  if (clearTable.hidden || !confirmDelete(event.currentTarget)) return;
  event.currentTarget.blur();
  dataSet[activeTable] = [];
  renderGrid();
  byId("issues").innerHTML = "";
  setStatus("Đã xóa dữ liệu trên lưới của bảng “" + (labels[activeTable] || activeTable) +
    "”. Bấm “Kiểm tra và lưu” để ghi thay đổi vào cơ sở dữ liệu.", "warn");
});

function withGeneratedIds(rows, column, prefix) {
  return rows.map((row) => {
    if (row[column] || !Object.values(row).some((value) => String(value ?? "").trim())) return row;
    return { ...row, [column]: prefix + "-" + crypto.randomUUID() };
  });
}

async function saveGridData() {
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  pruneTeacherSubjects(dataSet);
  pruneDemand(dataSet);
  const removedBusy = pruneBusy(dataSet);
  pruneClassBusy(dataSet);
  if (document.querySelector(".demand-cell.invalid")) {
    setStatus("Có ô nhu cầu không hợp lệ (cần số nguyên từ 0 đến 40). Hãy sửa các ô viền đỏ.", "bad");
    return;
  }
  byId("saveData").disabled = true;
  setStatus("Đang kiểm tra và lưu toàn bộ bảng...");
  byId("issues").innerHTML = "";
  try {
    const response = await fetch("/api/admin/data", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tables: {
        ...dataSet,
        HocKy: withGeneratedIds(dataSet.HocKy, "hoc_ky_id", "HK"),
        NgayNghi: withGeneratedIds(dataSet.NgayNghi, "ngay_nghi_id", "NN"),
      } }),
    });
    const result = await readResponse(response);
    if (!response.ok) {
      const detail = result.detail || {};
      if (detail.errors) {
        setStatus(detail.message || "Có lỗi dữ liệu. Chưa lưu thay đổi.", "bad");
        byId("issues").innerHTML = detail.errors.concat(detail.warnings || []).map((issue) => {
          const where = (sheetLabels[issue.sheet] || issue.sheet || "Dữ liệu") +
            (issue.row > 4 ? " · Dòng " + (issue.row - 4) : "") +
            (issue.column ? " · Cột " + (columns[issue.column] || issue.column) : "");
          return '<article class="issue ' + (issue.severity === "error" ? "error" : "") + '">' +
            '<div class="issue-title">' + escapeHtml(issueTitles[issue.code] || "Cần kiểm tra dữ liệu") + "</div>" +
            '<p class="issue-detail">' + escapeHtml(issue.message +
              (issue.code === "INVALID_HOLIDAY_DATE" ? " Bấm “Mở lịch” hoặc nhập ngày theo dd/mm/yy, ví dụ 08/09/26." : "")) + "</p>" +
            '<div class="issue-location">Bảng: ' + escapeHtml(where) + "</div></article>";
        }).join("");
      } else {
        throw new Error(typeof detail === "string" ? detail : "Không thể lưu dữ liệu.");
      }
      return;
    }
    const warningCount = result.warnings?.length;
    setStatus(result.message + (warningCount ? " Có " + warningCount + " cảnh báo về tải tiết." : ""), warningCount ? "warn" : "ok");
    await loadData(saveSuccessMessage);
    if (removedBusy) {
      setStatus(result.message + " Đã bỏ " + removedBusy + " giờ bận không còn khớp khung giờ mới.", "warn");
    }
  } catch (error) {
    setStatus(error.message, "bad");
  } finally {
    byId("saveData").disabled = false;
  }
}


let clearTimer = null;
function disarmClear() {
  clearTimeout(clearTimer);
  clearTimer = null;
  byId("clearData").textContent = "Xóa toàn bộ dữ liệu";
}

byId("destructiveActions").addEventListener("toggle", (event) => {
  if (!event.currentTarget.open && clearTimer) {
    disarmClear();
    setStatus("Đã hủy xóa toàn bộ dữ liệu.");
  }
});

byId("clearData").addEventListener("click", async () => {
  const button = byId("clearData");
  if (!clearTimer) {   // lần bấm 1: chỉ cảnh báo
    button.textContent = "Bấm lần nữa để XÓA TOÀN BỘ";
    setStatus("Sắp xóa toàn bộ dữ liệu (lớp, môn, giáo viên, nhu cầu, khung giờ, giờ bận, học kỳ, ngày nghỉ). Không thể khôi phục. Bấm lại nút đỏ trong 5 giây để xác nhận.", "warn");
    clearTimer = setTimeout(() => {
      disarmClear();
      setStatus("Đã hủy xóa dữ liệu.");
    }, 5000);
    return;
  }
  disarmClear();       // lần bấm 2: xóa thật
  button.disabled = true;
  byId("issues").innerHTML = "";
  try {
    const response = await fetch("/api/admin/data", { method: "DELETE" });
    const result = await readResponse(response);
    if (!response.ok) throw new Error(errorText(result, "Không thể xóa dữ liệu."));
    await loadData(undefined, true);
    setStatus(result.message + " Các bảng hiện đang trống.", "ok");
  } catch (error) {
    setStatus(error.message, "bad");
  } finally {
    button.disabled = false;
  }
});

loadData();
