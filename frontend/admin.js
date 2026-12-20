import "./number-wheel.js";
import {
  byId, errorText, escapeHtml, fetchJsonWithRetry, readResponse, saveSuccessMessage, sendJson, showStatus,
} from "./admin/helpers.js";
import { columnLabel, issueTitles, labels } from "./admin/labels.js";
import { captureVisibleInputs, confirmDelete, editableColumns, focusCell, renderTableGrid } from "./admin/table-grid.js";
import {
  hasUnconfirmedTeacherSubjectDraft, renderTeacherSubjects, resetTeacherSubjectsState,
  unconfirmedTeacherSubjectLabel,
} from "./admin/teacher-subjects.js";
import { renderDemandMatrix } from "./admin/demand-matrix.js";
import { renderTimeSlots } from "./admin/time-slots.js";
import { renderBusyEditor } from "./admin/busy-editor.js";
import {
  applySavedBlockRules, discardBlockDrafts, hasBlockChanges, invalidateBlockCache,
  prepareBlockSavePayload, reconcileBlockDrafts, renderLessonBlocks, validateBlockDrafts,
} from "./admin/lesson-blocks.js";

const gridWrap = byId("gridWrap");
const tableSelect = byId("tableSelect");
const saveButton = byId("saveData");
const saveAllButton = byId("saveAllData");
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
const saveObjectives = byId("saveObjectives");
const reloadObjectives = byId("reloadObjectives");
const objectiveStatus = byId("objectiveStatus");
let objectivesLoaded = false;
let savedObjectiveMode;
let savedTeachingLimits = {};
const adminDataUrl = "/api/timetable/admin-data";
const adminSaveAllUrl = "/api/timetable/admin-save-all";
const teachingLoadUrl = "/api/timetable/constraints/teaching-load";
const adminDraftsKey = "admin.drafts.v3";
const busyOption = "busy_slots";
const busyTables = ["class_unavailable_slots", "subject_unavailable_slots", "teacher_unavailable_slots"];
const blockOption = "lesson_blocks";
const settingLabels = {
  [busyOption]: "Hạn chế tiết theo lớp / môn / giáo viên",
  [minimumOption]: "Số tiết dạy mỗi tuần của mỗi giáo viên",
  [dailyOption]: "Số tiết dạy mỗi ngày của mỗi giáo viên",
  [blockOption]: "Cụm tiết liền nhau theo lớp / môn",
};
const constraintTables = [busyOption, minimumOption, dailyOption, blockOption];
const lastTableBySection = { data: null, constraints: null };

let dataSet = {};
let savedTables = {};
let savingTables = false;
let loadingTables = false;
let tableColumns = {};
let activeTable = null;
let activeGridCleanup = null;

function cleanupActiveGrid() {
  activeGridCleanup?.();
  activeGridCleanup = null;
}
const busySelection = { teacher_unavailable_slots: "", class_unavailable_slots: "", subject_unavailable_slots: "" };
let activeBusyAxis = sessionStorage.getItem("admin.activeBusyAxis");
if (!busyTables.includes(activeBusyAxis)) activeBusyAxis = "class_unavailable_slots";
let loadSettingsRequested = false;
let loadSettingsLoaded = false;

const reloadMessage = "Đã tải lại dữ liệu từ cơ sở dữ liệu.";
const objectiveSavedMessage = "Đã lưu hàm mục tiêu hiện tại.";
const saveAllStatus = byId("saveAllStatus");

const setStatus = (text, style) => showStatus(byId("status"), text, style);
const showSaveSuccess = () => setStatus(saveSuccessMessage, "ok");

function dismissActionConfirmation() {
  const status = byId("status");
  if (status.classList.contains("ok") || status.textContent.startsWith("Đã xóa dữ liệu trên lưới")) {
    setStatus("");
  }
  if (saveAllStatus.classList.contains("ok")) saveAllStatus.hidden = true;
  if (objectiveStatus.classList.contains("ok")) showStatus(objectiveStatus, "");
  for (const message of gridWrap.querySelectorAll('.status.ok[role="status"]')) {
    message.textContent = "";
    message.classList.remove("ok");
  }
}

document.addEventListener("click", (event) => {
  if (event.target.closest("button:not(:disabled), a[href], summary")) dismissActionConfirmation();
}, { capture: true });
document.addEventListener("change", (event) => {
  if (event.target.matches('select, input[type="checkbox"], input[type="radio"]')) {
    dismissActionConfirmation();
  }
}, { capture: true });

function updateDestructiveActions(hasData) {
  const actions = byId("destructiveActions");
  actions.hidden = !hasData;
  if (actions.hidden) actions.open = false;
}

function readAdminDrafts() {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(adminDraftsKey) || "null");
    if (parsed && typeof parsed === "object") {
      return {
        tables: parsed.tables && typeof parsed.tables === "object" ? parsed.tables : {},
        teachingLoad: parsed.teachingLoad ?? null,
        objective: parsed.objective ?? null,
      };
    }
  } catch {
    // Bỏ qua nếu sessionStorage không đọc được hoặc dữ liệu hỏng.
  }
  return { tables: {}, teachingLoad: null, objective: null };
}

function writeAdminDrafts(drafts) {
  const hasTables = Object.keys(drafts.tables || {}).length > 0;
  const empty = !hasTables && !drafts.teachingLoad && !drafts.objective;
  try {
    if (empty) sessionStorage.removeItem(adminDraftsKey);
    else sessionStorage.setItem(adminDraftsKey, JSON.stringify(drafts));
  } catch {
    // Bản nháp trong bộ nhớ vẫn hoạt động bình thường.
  }
}

function persistAdminDrafts() {
  if (!Object.keys(savedTables).length) return;
  const previous = readAdminDrafts();
  const tables = {};
  for (const name of Object.keys(savedTables)) {
    if (dirtyTable(name)) {
      tables[name] = { base: tableSnapshot(name, savedTables[name]), rows: dataSet[name] };
    }
  }
  let teachingLoad = previous.teachingLoad;
  if (loadSettingsLoaded) {
    if (dirtyTeachingLoad("tuần") || dirtyTeachingLoad("ngày")) {
      teachingLoad = {
        base: JSON.stringify(savedTeachingLimits),
        values: Object.fromEntries([...loadControls].map((input) => [input.id, input.value])),
      };
    } else {
      teachingLoad = null;
    }
  }
  let objective = previous.objective;
  if (objectivesLoaded) {
    objective = dirtyObjective()
      ? { base: savedObjectiveMode, value: Number(optimizeGaps.checked) }
      : null;
  }
  writeAdminDrafts({ tables, teachingLoad, objective });
}

function restoreTableDrafts() {
  const drafts = readAdminDrafts();
  let changed = false;
  for (const [name, entry] of Object.entries(drafts.tables)) {
    if (
      Object.hasOwn(savedTables, name)
      && Array.isArray(entry?.rows)
      && entry.base === tableSnapshot(name, savedTables[name])
    ) {
      dataSet[name] = structuredClone(entry.rows);
    } else {
      delete drafts.tables[name];
      changed = true;
    }
  }
  if (changed) writeAdminDrafts(drafts);
  return drafts;
}

async function loadData(successMessage = reloadMessage, discardDrafts = false) {
  loadingTables = saveAllButton.disabled = true;
  setStatus("Đang tải các bảng...");
  try {
    const { response, result: data } = await fetchJsonWithRetry(adminDataUrl, {
      onRetry: (attempt, total) => setStatus(
        `Kết nối máy chủ đang chậm hoặc gián đoạn, đang thử tải lại (lần ${attempt}/${total})...`, "warn",
      ),
    });
    if (!response.ok) throw new Error(data.detail || "Không tải được dữ liệu.");
    dataSet = data.tables;
    savedTables = structuredClone(dataSet);
    invalidateBlockCache();
    updateDestructiveActions(data.has_clearable_data);
    tableColumns = data.columns;
    let restoredDrafts = null;
    if (discardDrafts) {
      writeAdminDrafts({ tables: {}, teachingLoad: null, objective: null });
      discardBlockDrafts();
      resetTeacherSubjectsState();
      loadSettingsRequested = false;
      loadSettingsLoaded = false;
      savedTeachingLimits = {};
      loadControls.forEach((input) => { input.value = ""; });
      objectivesLoaded = false;
      savedObjectiveMode = undefined;
    } else {
      restoredDrafts = restoreTableDrafts();
    }
    updateSaveAllBadge();
    if (!discardDrafts) {
      reconcileBlockDrafts(updateSaveAllBadge);
      if (restoredDrafts?.teachingLoad && !loadSettingsRequested) loadTeachingLimits();
      if (restoredDrafts?.objective && !objectivesLoaded) updateObjectives();
    }
    let previous = activeTable ?? sessionStorage.getItem("admin.activeTable");
    if (busyTables.includes(previous)) {
      activeBusyAxis = previous;
      sessionStorage.setItem("admin.activeBusyAxis", activeBusyAxis);
      previous = busyOption;
    }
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
    byId("saveAllIssues").innerHTML = "";
    saveAllStatus.hidden = true;
  } catch (error) {
    setStatus(error.message, "bad");
  } finally {
    loadingTables = false;
    saveAllButton.disabled = !Object.keys(tableColumns).length;
  }
}

function sectionForTable(table) {
  return constraintTables.includes(table) || busyTables.includes(table) ? "constraints" : "data";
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
    cleanupActiveGrid();
    if (!objectivesLoaded) updateObjectives();
    updateSaveAllBadge();
    return;
  }
  const available = new Set([...Object.keys(tableColumns), ...Object.keys(settingLabels)]);
  const tables = section === "constraints"
    ? constraintTables.filter((name) => available.has(name))
    : [...Object.keys(tableColumns), ...Object.keys(settingLabels)].filter(
      (name) => sectionForTable(name) === section,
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
    const { response, result: settings } = await fetchJsonWithRetry(teachingLoadUrl, {
      onRetry: (attempt, total) => {
        settingMessage.textContent = `Kết nối máy chủ đang chậm, đang thử tải lại mức tiết dạy (lần ${attempt}/${total})...`;
      },
    });
    if (!response.ok) throw new Error("Không tải được mức tiết dạy.");
    savedTeachingLimits = settings;
    loadSettingsLoaded = true;
    const drafts = readAdminDrafts();
    const restoredLoad = drafts.teachingLoad?.base === JSON.stringify(settings) ? drafts.teachingLoad.values : null;
    for (const input of loadControls) {
      input.value = restoredLoad && Object.hasOwn(restoredLoad, input.id)
        ? restoredLoad[input.id]
        : (settings[input.id] ?? "");
    }
    if (drafts.teachingLoad && !restoredLoad) {
      drafts.teachingLoad = null;
      writeAdminDrafts(drafts);
    }
    loadControls.forEach((control) => { control.disabled = false; });
    if (!loadSettings.hidden) saveButton.disabled = false;
    settingMessage.textContent = "";
    updateSaveAllBadge();
    if (activeTable === busyOption && !gridWrap.querySelector(".busy-inspector:not([hidden])")) {
      const scrollY = window.scrollY;
      renderGrid();
      window.scrollTo({ top: scrollY, behavior: "instant" });
    }
  } catch (error) {
    loadSettingsRequested = false;
    settingMessage.classList.add("bad");
    settingMessage.textContent = error.message;
  }
}

async function persistTeachingLimits(changes, inputsToSync) {
  const settings = await sendJson(teachingLoadUrl, "PATCH", changes, "Không lưu được mức tiết dạy.");
  savedTeachingLimits = settings;
  for (const input of inputsToSync) input.value = settings[input.id] ?? "";
  settingMessage.textContent = "";
  return settings;
}

async function persistObjectiveMode(objectiveMode) {
  const settings = await sendJson(
    "/api/timetable/objective", "PUT", { objective_mode: objectiveMode }, "Không cập nhật được hàm mục tiêu.",
  );
  savedObjectiveMode = settings.objective_mode;
  optimizeGaps.checked = Boolean(settings.objective_mode);
  objectivesLoaded = true;
  return settings;
}

async function saveTeachingLimits() {
  const group = loadSettings.querySelector("[data-load-unit]:not([hidden])");
  const inputs = [...group.querySelectorAll("input")];
  if (!inputs.every((input) => input.reportValidity())) return;
  const changes = Object.fromEntries(inputs.map((input) => [
    input.id, input.value === "" ? null : input.valueAsNumber,
  ]));
  const [minInput, maxInput] = inputs;
  if (minInput && maxInput && changes[minInput.id] !== null && changes[maxInput.id] !== null
    && changes[minInput.id] > changes[maxInput.id]) {
    settingMessage.classList.add("bad");
    settingMessage.textContent = "Số tiết tối thiểu không được lớn hơn số tiết tối đa.";
    return;
  }
  if (Object.entries(changes).every(([key, value]) => savedTeachingLimits[key] === value)) {
    showSaveSuccess();
    return;
  }
  loadSettings.setAttribute("aria-busy", "true");
  settingMessage.classList.remove("bad");
  settingMessage.textContent = "Đang lưu mức tiết dạy...";
  saveButton.disabled = true;
  loadControls.forEach((control) => { control.disabled = true; });
  try {
    await persistTeachingLimits(changes, inputs);
    updateSaveAllBadge();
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

function teachingLoadInputs(unit) {
  return [...loadSettings.querySelectorAll(`[data-load-unit="${unit}"] input`)];
}

function dirtyTeachingLoad(unit) {
  if (!loadSettingsLoaded) return false;
  return teachingLoadInputs(unit).some((input) => {
    if (input.validity.badInput) return true;
    const current = input.value === "" ? null : input.valueAsNumber;
    return savedTeachingLimits[input.id] !== current;
  });
}

function dirtyObjective() {
  return objectivesLoaded && Number(optimizeGaps.checked) !== savedObjectiveMode;
}

function countDirtyItems() {
  const dirtyGridCount = Object.keys(savedTables).filter(dirtyTable).length
    + Number(!dirtyTable("teacher_subjects") && hasUnconfirmedTeacherSubjectDraft());
  return dirtyGridCount
    + Number(dirtyTeachingLoad("tuần"))
    + Number(dirtyTeachingLoad("ngày"))
    + Number(hasBlockChanges())
    + Number(dirtyObjective());
}

function updateSaveAllBadge() {
  persistAdminDrafts();
  const dirtyCount = countDirtyItems();
  saveAllButton.textContent = dirtyCount > 0 ? `Lưu tất cả thay đổi (${dirtyCount})` : "Lưu tất cả thay đổi";
  saveAllButton.classList.toggle("has-unsaved", dirtyCount > 0);
  saveAllButton.classList.toggle("secondary", dirtyCount === 0);
}

loadSettings.addEventListener("input", updateSaveAllBadge);
loadSettings.addEventListener("change", updateSaveAllBadge);

function updateClearTable() {
  const hasData = dataSet[activeTable]?.some((row) =>
    Object.values(row).some((value) => (Array.isArray(value) ? value.length > 0 : String(value ?? "").trim() !== "")))
    || [...gridWrap.querySelectorAll("[data-semester-date]")].some((input) => input.value.trim());
  if (!hasData) clearTable.blur();
  clearTable.hidden = !hasData;
  updateSaveAllBadge();
}

function currentWeeklyMinimum() {
  if (!loadSettingsLoaded) return 0;
  const input = byId(minimumOption);
  if (!input || input.value === "" || input.validity.badInput) return 0;
  return Math.max(0, input.valueAsNumber || 0);
}

function renderGrid() {
  cleanupActiveGrid();
  if (byId("status").textContent === reloadMessage) setStatus("");
  activeTable = tableSelect.value;
  lastTableBySection[sectionForTable(activeTable)] = activeTable;
  gridWrap.onclick = gridWrap.onchange = gridWrap.oninput = gridWrap.onkeydown = gridWrap.onpointerdown = null;
  const isLoadSetting = activeTable === minimumOption || activeTable === dailyOption;
  const isCustomSetting = activeTable === blockOption;
  loadSettings.hidden = !isLoadSetting;
  clearConstraint.blur();
  clearConstraint.hidden = true;
  clearConstraint.textContent = "";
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
    updateSaveAllBadge();
    return;
  }
  byId("addRow").hidden = isCustomSetting || activeTable === busyOption
    || ["teacher_subjects", "class_subject_demands", "time_slots"].includes(activeTable);
  if (activeTable === blockOption) {
    renderLessonBlocks(gridWrap, saveButton, clearConstraint, showSaveSuccess, updateSaveAllBadge);
  } else if (activeTable === "teacher_subjects") {
    activeGridCleanup = renderTeacherSubjects(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === "class_subject_demands") {
    renderDemandMatrix(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === "time_slots") {
    renderTimeSlots(gridWrap, dataSet, updateClearTable);
  } else if (activeTable === busyOption) {
    if (!loadSettingsRequested) loadTeachingLimits();
    const busyTable = activeBusyAxis;
    activeGridCleanup = renderBusyEditor(gridWrap, busyTable, dataSet, busySelection[busyTable], (selectedId) => {
      busySelection[busyTable] = selectedId;
      updateSaveAllBadge();
    }, clearConstraint, currentWeeklyMinimum, (nextTable) => {
      if (nextTable === activeBusyAxis || !busyTables.includes(nextTable)) return;
      const scrollY = window.scrollY;
      activeBusyAxis = nextTable;
      sessionStorage.setItem("admin.activeBusyAxis", activeBusyAxis);
      renderGrid();
      window.scrollTo({ top: scrollY, behavior: "instant" });
    });
  } else {
    renderTableGrid(gridWrap, activeTable, tableColumns, dataSet[activeTable] || [], updateClearTable);
  }
  if (!isCustomSetting && activeTable !== busyOption) updateClearTable();
  else updateSaveAllBadge();
}

function adminWritePending() {
  return Boolean(savingTables || loadingTables || objectiveForm.getAttribute("aria-busy") === "true"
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

objectiveChoices.addEventListener("change", () => {
  showStatus(objectiveStatus, "Đã cập nhật lựa chọn. Bấm “Kiểm tra và lưu” để áp dụng.", "");
  updateSaveAllBadge();
});

async function updateObjectives(save = false, explicitReload = false) {
  const focused = objectiveForm.contains(document.activeElement) ? document.activeElement : null;
  const objective_mode = Number(optimizeGaps.checked);
  if (save && objective_mode === savedObjectiveMode) {
    showStatus(objectiveStatus, objectiveSavedMessage, "ok");
    return;
  }
  objectiveForm.setAttribute("aria-busy", "true");
  objectiveChoices.disabled = saveObjectives.disabled = reloadObjectives.disabled = true;
  showStatus(objectiveStatus, save ? "Đang lưu hàm mục tiêu..." : "Đang tải hàm mục tiêu...", "");
  try {
    if (save) {
      await persistObjectiveMode(objective_mode);
    } else {
      const { response, result: settings } = await fetchJsonWithRetry("/api/timetable/objective", {
        onRetry: (attempt, total) => showStatus(
          objectiveStatus,
          `Kết nối máy chủ đang chậm, đang thử tải lại hàm mục tiêu (lần ${attempt}/${total})...`,
          "warn",
        ),
      });
      if (!response.ok) throw new Error(errorText(settings, "Không cập nhật được hàm mục tiêu."));
      savedObjectiveMode = settings.objective_mode;
      objectivesLoaded = true;
      const drafts = readAdminDrafts();
      if (!explicitReload && drafts.objective && drafts.objective.base === settings.objective_mode) {
        optimizeGaps.checked = Boolean(drafts.objective.value);
      } else {
        optimizeGaps.checked = Boolean(settings.objective_mode);
        if (drafts.objective) {
          drafts.objective = null;
          writeAdminDrafts(drafts);
        }
      }
    }
    updateSaveAllBadge();
    const message = save ? objectiveSavedMessage : explicitReload ? reloadMessage : "";
    showStatus(objectiveStatus, message, message ? "ok" : "");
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
reloadObjectives.addEventListener("click", () => {
  if (adminWritePending()) return;
  if (objectivesLoaded && !window.confirm("Tải lại từ cơ sở dữ liệu và bỏ mọi thay đổi chưa lưu?")) return;
  updateObjectives(false, true);
});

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
  if (Object.keys(tableColumns).length && !window.confirm("Tải lại từ cơ sở dữ liệu và bỏ mọi thay đổi chưa lưu?")) return;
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

function normalizeSnapshotCell(value) {
  if (Array.isArray(value)) return [...value].map((item) => String(item ?? "").trim()).filter(Boolean).sort();
  return String(value ?? "").trim();
}

function tableSnapshot(name, rows) {
  return rows.map((row) => tableColumns[name].map((column) => normalizeSnapshotCell(row[column])))
    .filter((row) => row.some((cell) => (Array.isArray(cell) ? cell.length > 0 : Boolean(cell))))
    .map((row) => JSON.stringify(row)).sort().join("\n");
}

function dirtyTable(name) {
  if (!Object.hasOwn(tableColumns, name)) return false;
  return tableSnapshot(name, dataSet[name]) !== tableSnapshot(name, savedTables[name]);
}

function collectTeachingLoadChanges(units) {
  const changes = {};
  for (const unit of units) {
    const inputs = teachingLoadInputs(unit);
    const label = unit === "tuần"
      ? "Số tiết dạy mỗi tuần của mỗi giáo viên"
      : "Số tiết dạy mỗi ngày của mỗi giáo viên";
    for (const input of inputs) {
      if (input.validity.badInput || !input.checkValidity()) {
        throw new Error(`Giá trị trong mục “${label}” chưa hợp lệ.`);
      }
      changes[input.id] = input.value === "" ? null : input.valueAsNumber;
    }
    const [minInput, maxInput] = inputs;
    const minimum = changes[minInput.id];
    const maximum = changes[maxInput.id];
    if (minimum !== null && maximum !== null && minimum > maximum) {
      throw new Error(`Mức tối thiểu theo ${unit} không được lớn hơn mức tối đa.`);
    }
  }
  return changes;
}

function renderValidationIssues(issues, errors) {
  issues.innerHTML = errors.map((issue) => {
    const where = (labels[issue.table] || issue.table || "Dữ liệu") +
      (issue.row ? " · Dòng " + issue.row : "") +
      (issue.column ? " · Cột " + columnLabel(issue.table, issue.column) : "");
    return '<article class="issue error">' +
      '<div class="issue-title">' + escapeHtml(issueTitles[issue.code] || "Cần kiểm tra dữ liệu") + "</div>" +
      '<p class="issue-detail">' + escapeHtml(issue.message +
        (issue.code === "INVALID_HOLIDAY_DATE" ? " Bấm “Mở lịch” hoặc nhập ngày theo dd/mm/yy, ví dụ 08/09/26." : "")) + "</p>" +
      '<div class="issue-location">Bảng: ' + escapeHtml(where) + "</div></article>";
  }).join("");
}

function applyGridSaveResult(names, result, { deferBlockInvalidate = false } = {}) {
  const changedTables = Object.keys(result.tables).filter((name) =>
    Object.hasOwn(tableColumns, name) && tableSnapshot(name, result.tables[name]) !== tableSnapshot(name, savedTables[name]));
  const blockDataChanged = changedTables.some((name) => ["classes", "subjects", "class_subject_demands"].includes(name));
  for (const [name, rows] of Object.entries(result.tables)) {
    if (!Object.hasOwn(tableColumns, name)) continue;
    if (names.includes(name) || !dirtyTable(name)) dataSet[name] = rows;
    savedTables[name] = structuredClone(rows);
  }
  for (const [name, filters] of Object.entries(result.removed_references)) {
    if (names.includes(name) || !dirtyTable(name)) continue;
    for (const { columns: keys, keys: removedKeys, list_column: listColumn } of filters) {
      if (listColumn) {
        const removed = new Set(removedKeys.map((key) => String(key)));
        const column = keys[0];
        dataSet[name] = dataSet[name].map((row) =>
          Array.isArray(row[column])
            ? { ...row, [column]: row[column].filter((id) => !removed.has(String(id).trim())) }
            : row);
      } else {
        const removed = new Set(removedKeys.map((key) => JSON.stringify(key)));
        dataSet[name] = dataSet[name].filter((row) =>
          !removed.has(JSON.stringify(keys.map((key) => String(row[key] ?? "").trim()))));
      }
    }
  }
  updateDestructiveActions(result.has_clearable_data);
  const outdatedBlockRules = Number(result.outdated_block_rules || 0);
  const shouldInvalidateBlocks = Boolean(blockDataChanged || result.removed?.lesson_block_rules || outdatedBlockRules > 0);
  if (shouldInvalidateBlocks && !deferBlockInvalidate) invalidateBlockCache();
  const removed = Object.entries(result.removed).map(([name, count]) =>
    count + " dòng trong “" + (labels[name] || name) + "”");
  return { blockDataChanged, removed, outdatedBlockRules, shouldInvalidateBlocks };
}

const invalidDemandMessage = "Hãy sửa các ô viền đỏ trong bảng Nhu cầu tiết học. Số tiết phải là số nguyên từ 0 đến 40.";

async function sendAdminSave(url, method, payload, issues, report) {
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const result = await readResponse(response);
  if (!response.ok) {
    const detail = result.detail || {};
    if (detail.errors) {
      report(detail.message || "Có lỗi dữ liệu. Chưa lưu thay đổi.", "bad");
      renderValidationIssues(issues, detail.errors);
      return null;
    }
    throw new Error(typeof detail === "string" ? detail : "Không thể lưu dữ liệu.");
  }
  return result;
}

async function saveGridBatch(names, issues, report) {
  const tables = Object.fromEntries(names.map((name) => [name, dataSet[name]]));
  const result = await sendAdminSave(adminDataUrl, "PATCH", { tables }, issues, report);
  return result ? applyGridSaveResult(names, result) : null;
}

function reportGridSaveSuccess(report, summary) {
  const removed = summary?.removed ?? [];
  const outdated = Number(summary?.outdatedBlockRules || 0);
  const notes = [];
  if (removed.length) notes.push("Đã bỏ dữ liệu liên quan: " + removed.join(", ") + ".");
  if (outdated > 0) notes.push(`Có ${outdated} quy tắc trong “Cụm tiết liền nhau” chưa khớp nhu cầu mới, cần cập nhật lại.`);
  report(saveSuccessMessage + (notes.length ? " " + notes.join(" ") : ""), notes.length ? "warn" : "ok");
}

function unconfirmedTeacherSubjectError(includeTablePrefix = false) {
  const label = unconfirmedTeacherSubjectLabel();
  const prefix = includeTablePrefix
    ? "Bảng “Môn giáo viên có thể dạy” còn phân công lớp đang chỉnh sửa chưa xác nhận"
    : "Còn phân công lớp đang chỉnh sửa chưa xác nhận";
  return `${prefix}${label ? ` (${label})` : ""}. Hãy bấm “Xác nhận phân công” hoặc bấm lại nút môn để hủy trước khi lưu.`;
}

function hasInvalidDemandValues(names) {
  return names.includes("class_subject_demands") && dataSet.class_subject_demands.some(({ periods_per_week }) => {
    const count = Number(periods_per_week);
    return !Number.isInteger(count) || count < 1 || count > 40;
  });
}

function shouldRerenderAfterGridSave(outcome) {
  return !byId("adminTables").hidden && (
    Object.hasOwn(savedTables, activeTable)
    || activeTable === busyOption
    || (outcome.blockDataChanged && activeTable === blockOption)
  );
}

async function runWithAdminSaveLock(task) {
  savingTables = saveAllButton.disabled = true;
  byId("adminTables").inert = objectiveForm.inert = byId("destructiveActions").inert = true;
  let shouldRerender = false;
  try {
    shouldRerender = Boolean(await task());
  } finally {
    savingTables = saveAllButton.disabled = false;
    byId("adminTables").inert = objectiveForm.inert = byId("destructiveActions").inert = false;
    if (shouldRerender) renderGrid();
    updateSaveAllBadge();
  }
}

async function saveGridData() {
  if (adminWritePending()) return;
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  const status = byId("status");
  const issues = byId("issues");
  const report = (message, style) => showStatus(status, message, style);
  status.hidden = false;
  issues.innerHTML = "";
  if (activeTable === "teacher_subjects" && hasUnconfirmedTeacherSubjectDraft()) {
    report(unconfirmedTeacherSubjectError(false), "bad");
    return;
  }
  const candidateNames = activeTable === busyOption
    ? busyTables
    : activeTable === "time_slots"
      ? ["time_slots", ...busyTables]
      : [activeTable];
  const names = candidateNames.filter(dirtyTable);
  if (!names.length) {
    report(saveSuccessMessage, "ok");
    return;
  }
  if (hasInvalidDemandValues(names)) {
    report(invalidDemandMessage, "bad");
    return;
  }
  report("Đang kiểm tra và lưu bảng hiện tại...");
  await runWithAdminSaveLock(async () => {
    try {
      const outcome = await saveGridBatch(names, issues, report);
      if (!outcome) return false;
      reportGridSaveSuccess(report, outcome);
      return shouldRerenderAfterGridSave(outcome);
    } catch (error) {
      report(error.message, "bad");
      return false;
    }
  });
}

saveAllButton.addEventListener("click", saveAllChanges);

async function saveAllChanges() {
  if (adminWritePending()) return;
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  const status = saveAllStatus;
  const issues = byId("saveAllIssues");
  const report = (message, style) => showStatus(status, message, style);
  status.hidden = false;
  issues.innerHTML = "";
  if (hasUnconfirmedTeacherSubjectDraft()) {
    report(unconfirmedTeacherSubjectError(true), "bad");
    return;
  }

  const gridNames = Object.keys(savedTables).filter(dirtyTable);
  const dirtyLoadUnits = ["tuần", "ngày"].filter(dirtyTeachingLoad);
  const blocksDirty = hasBlockChanges();
  const objectiveDirty = dirtyObjective();

  if (!gridNames.length && !dirtyLoadUnits.length && !blocksDirty && !objectiveDirty) {
    report(saveSuccessMessage, "ok");
    return;
  }
  if (hasInvalidDemandValues(gridNames)) {
    report(invalidDemandMessage, "bad");
    return;
  }
  let teachingLoadChanges = null;
  try {
    if (dirtyLoadUnits.length) teachingLoadChanges = collectTeachingLoadChanges(dirtyLoadUnits);
    if (blocksDirty) validateBlockDrafts(gridNames.includes("class_subject_demands"));
  } catch (error) {
    report(error.message, "bad");
    return;
  }

  report("Đang kiểm tra và lưu tất cả thay đổi...");
  await runWithAdminSaveLock(async () => {
    let gridSummary = null;
    let shouldRerender = false;
    try {
      const payload = {};
      if (gridNames.length) {
        payload.tables = Object.fromEntries(gridNames.map((name) => [name, dataSet[name]]));
      }
      if (teachingLoadChanges) {
        payload.teaching_load = teachingLoadChanges;
      }
      let preparedBlocks = null;
      if (blocksDirty) {
        preparedBlocks = await prepareBlockSavePayload(gridNames.includes("class_subject_demands"));
        if (preparedBlocks?.rulesPayload?.length) {
          payload.lesson_blocks = preparedBlocks.rulesPayload;
        }
      }
      if (objectiveDirty) {
        payload.objective_mode = Number(optimizeGaps.checked);
      }
      if (!Object.keys(payload).length) {
        report(saveSuccessMessage, "ok");
        return false;
      }

      const result = await sendAdminSave(adminSaveAllUrl, "POST", payload, issues, report);
      if (!result) return false;

      if (result.grid) {
        gridSummary = applyGridSaveResult(gridNames, result.grid, { deferBlockInvalidate: true });
        shouldRerender = shouldRerenderAfterGridSave(gridSummary);
      }
      if (result.teaching_load) {
        savedTeachingLimits = result.teaching_load;
        for (const input of dirtyLoadUnits.flatMap(teachingLoadInputs)) {
          input.value = savedTeachingLimits[input.id] ?? "";
        }
        settingMessage.textContent = "";
      }
      if (preparedBlocks && Array.isArray(result.lesson_blocks)) {
        applySavedBlockRules(preparedBlocks, result.lesson_blocks);
      }
      if (result.objective_mode !== undefined) {
        savedObjectiveMode = result.objective_mode;
        optimizeGaps.checked = Boolean(result.objective_mode);
        objectivesLoaded = true;
        showStatus(objectiveStatus, "");
      }
      if (gridSummary?.shouldInvalidateBlocks) {
        invalidateBlockCache();
      }
      reportGridSaveSuccess(report, gridSummary);
    } catch (error) {
      report(error.message, "bad");
    }
    return shouldRerender;
  });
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
  if (adminWritePending()) return;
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
    const response = await fetch(adminDataUrl, { method: "DELETE" });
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

window.addEventListener("beforeunload", (event) => {
  captureVisibleInputs(gridWrap, dataSet[activeTable]);
  persistAdminDrafts();
  if (countDirtyItems() > 0 || savingTables) {
    event.preventDefault();
    event.returnValue = "";
  }
});

loadData();
