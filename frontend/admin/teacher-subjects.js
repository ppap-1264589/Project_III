import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { confirmDelete } from "./table-grid.js";

let selectedPair = null;
let draftExcludedIds = null;
let lastAnchorTeacherId = null;
let panelFeedback = null;
let pickerAbort = null;
let layoutAbort = null;
let activeSession = null;

function cleanupListeners() {
  pickerAbort?.abort();
  pickerAbort = null;
  layoutAbort?.abort();
  layoutAbort = null;
}

export function resetTeacherSubjectsState() {
  cleanupListeners();
  selectedPair = null;
  draftExcludedIds = null;
  lastAnchorTeacherId = null;
  panelFeedback = null;
  activeSession = null;
}

export function hasUnconfirmedTeacherSubjectDraft() {
  return Boolean(activeSession?.isVisible() && activeSession.hasUnconfirmed());
}

export function unconfirmedTeacherSubjectLabel() {
  return activeSession?.isVisible() ? activeSession.unconfirmedLabel() : "";
}

const hasId = (value) => String(value || "").trim() !== "";
const sameClassList = (a, b) => a.length === b.length && a.every((id, index) => id === b[index]);

function prepareTeacherSubjectData(tables) {
  const teachers = (tables.teachers || []).filter((t) => hasId(t.teacher_id))
    .sort((a, b) => String(a.teacher_id).localeCompare(String(b.teacher_id), "vi", { numeric: true }));
  const subjects = (tables.subjects || []).filter((s) => hasId(s.subject_id));
  const classes = (tables.classes || []).filter((c) => hasId(c.class_id))
    .sort((a, b) => (Number(a.grade) - Number(b.grade))
      || String(a.name || a.class_id).localeCompare(String(b.name || b.class_id), "vi", { numeric: true }));
  const teacherById = new Map(teachers.map((t) => [t.teacher_id, t]));
  const nameOf = new Map(subjects.map((s) => [s.subject_id, s.name || s.subject_id]));
  const classIds = new Set(classes.map((c) => c.class_id));
  const unsaved = (tables.teachers || []).length - teachers.length
    + (tables.subjects || []).length - subjects.length
    + (tables.classes || []).length - classes.length;

  const sortIds = (ids) => [...ids].sort((a, b) => String(nameOf.get(a)).localeCompare(String(nameOf.get(b)), "vi"));
  const findRow = (teacherId, subjectId) =>
    (tables.teacher_subjects || []).find((r) => r.teacher_id === teacherId && r.subject_id === subjectId);
  const validExcludedIds = (row) =>
    (Array.isArray(row?.excluded_class_ids) ? row.excluded_class_ids : []).filter((id) => classIds.has(id)).sort();
  const normalizedIds = (set) => [...set].filter((id) => classIds.has(id)).sort();
  const badgeText = (row) => {
    if (!classes.length) return "";
    return `${classes.length - validExcludedIds(row).length} lớp`;
  };
  const pairTitle = (teacherId, subjectId) => {
    const teacher = teacherById.get(teacherId);
    if (!teacher) return "";
    return `${formatTeacherLabel(teacher.teacher_id, teacher.display_name)} - ${nameOf.get(subjectId) || subjectId}`;
  };

  return {
    teachers, subjects, classes, teacherById, nameOf, unsaved,
    sortIds, findRow, validExcludedIds, normalizedIds, badgeText, pairTitle,
  };
}

function groupClassesByGrade(classes) {
  const groups = new Map();
  for (const c of classes) {
    const grade = String(c.grade ?? "").trim() || "Khác";
    if (!groups.has(grade)) groups.set(grade, []);
    groups.get(grade).push(c);
  }
  return [...groups.entries()];
}

function renderTeacherTableHtml(ctx, tables) {
  const { teachers, subjects, nameOf, unsaved, sortIds, findRow, badgeText } = ctx;
  let html = unsaved
    ? `<p class="muted empty-grid">Có ${unsaved} giáo viên/môn/lớp mới chưa có mã nên chưa hiện ở đây. Hãy bấm “Kiểm tra và lưu” trước.</p>`
    : "";

  html += '<div class="teacher-subjects-layout"><div class="teacher-subjects-main">';
  html += '<table class="edit-grid teacher-subjects-grid"><thead><tr><th>Giáo viên</th><th>Môn có thể dạy</th><th>Thao tác</th></tr></thead><tbody>';
  for (const t of teachers) {
    const mine = tables.teacher_subjects.filter((r) => r.teacher_id === t.teacher_id && nameOf.has(r.subject_id)).map((r) => r.subject_id);
    const rest = sortIds(subjects.map((s) => s.subject_id).filter((id) => !mine.includes(id)));
    const teacherName = t.display_name && t.display_name !== t.teacher_id
      ? `<div class="teacher-cell-name">${escapeHtml(t.display_name)}</div><div class="teacher-cell-id muted">${escapeHtml(t.teacher_id)}</div>`
      : `<div class="teacher-cell-name">${escapeHtml(t.teacher_id)}</div>`;
    html += `<tr data-teacher-row="${escapeHtml(t.teacher_id)}"><td>${teacherName}</td><td>`;
    html += mine.length ? "" : '<span class="muted">Chưa có môn nào</span>';
    for (const id of sortIds(mine)) {
      const row = findRow(t.teacher_id, id);
      const isSelected = selectedPair?.teacherId === t.teacher_id && selectedPair?.subjectId === id;
      const badge = badgeText(row);
      html += `<div class="subject-line">`
        + `<button type="button" class="secondary subject-pick-btn" data-select-teacher="${escapeHtml(t.teacher_id)}"`
        + ` data-select-subject="${escapeHtml(id)}" aria-pressed="${String(isSelected)}"`
        + (isSelected ? ' title="Bấm lần nữa để hủy chỉnh sửa phân công lớp"' : "") + ">"
        + `<span>${escapeHtml(nameOf.get(id))}</span>`
        + `<span class="subject-class-badge"${badge ? "" : " hidden"}>${escapeHtml(badge)}</span>`
        + "</button>"
        + `<button type="button" class="delete-row" data-remove-subject="${escapeHtml(t.teacher_id)}"`
        + ` data-subject="${escapeHtml(id)}" aria-label="Bỏ môn">×</button></div>`;
    }
    html += "</td><td>";
    if (rest.length) {
      html += `<button type="button" class="secondary add-subject-btn" data-add-for="${escapeHtml(t.teacher_id)}">+</button>`
        + `<select class="subject-picker" data-teacher="${escapeHtml(t.teacher_id)}" hidden>`
        + '<option value="">Chọn môn...</option>'
        + rest.map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(nameOf.get(id))}</option>`).join("")
        + "</select>";
    }
    html += "</td></tr>";
  }
  html += "</tbody></table>";
  if (!teachers.length) {
    html += '<p class="muted empty-grid">Chưa có giáo viên nào. Hãy thêm và lưu ở bảng Giáo viên trước.</p>';
  }
  html += '</div><div class="teacher-subject-rail" data-class-rail><aside class="teacher-subject-classes" data-class-panel></aside></div></div>';
  return html;
}

function renderClassPanelHtml(title, classes, excludedSet) {
  let html = `<h3>${escapeHtml(title)}</h3>`;
  if (!classes.length) {
    return html
      + '<p class="muted">Chưa có lớp nào trong bảng Lớp. Hãy thêm và lưu ở bảng Lớp trước.</p>'
      + '<div class="row class-panel-footer">'
      + '<button type="button" class="secondary" data-cancel-classes>Đóng</button>'
      + "</div>";
  }
  html += '<p class="muted class-panel-summary" data-class-summary></p>'
    + '<div class="row class-panel-actions">'
    + '<button type="button" class="secondary" data-enable-all-classes>Bật tất cả lớp</button>'
    + '<button type="button" class="secondary" data-disable-all-classes>Tắt tất cả lớp</button>'
    + "</div>";
  for (const [grade, members] of groupClassesByGrade(classes)) {
    const heading = grade === "Khác" ? "Các lớp" : `Khối ${grade}`;
    html += `<div class="class-grade-group"><div class="class-grade-head"><strong>${escapeHtml(heading)}</strong>`
      + `<button type="button" class="secondary class-grade-toggle" data-toggle-grade="${escapeHtml(grade)}"></button></div>`
      + '<div class="class-choice-grid">'
      + members.map((c) =>
        `<label class="class-choice"><input type="checkbox" data-class-id="${escapeHtml(c.class_id)}"${excludedSet.has(c.class_id) ? "" : " checked"}> `
        + `<span>${escapeHtml(c.name || c.class_id)}</span></label>`,
      ).join("")
      + "</div></div>";
  }
  return html
    + '<div class="class-panel-footer">'
    + '<p class="muted class-panel-hint" data-draft-note></p>'
    + '<div class="row class-panel-footer-actions">'
    + '<button type="button" data-confirm-classes>Xác nhận phân công</button>'
    + '<button type="button" class="secondary" data-cancel-classes>Hủy</button>'
    + "</div></div>";
}

// Bỏ các dòng teacher_subjects trỏ tới giáo viên/môn không còn trong bảng cha.
export function renderTeacherSubjects(wrap, tables, onChange) {
  cleanupListeners();

  const pageScrollY = window.scrollY;
  const scrollTop = wrap.scrollTop;
  const scrollLeft = wrap.scrollLeft;

  const ctx = prepareTeacherSubjectData(tables);
  const { classes, teacherById, nameOf, findRow, validExcludedIds, normalizedIds, badgeText, pairTitle } = ctx;

  if (selectedPair && (!teacherById.has(selectedPair.teacherId) || !nameOf.has(selectedPair.subjectId)
      || !findRow(selectedPair.teacherId, selectedPair.subjectId))) {
    selectedPair = null;
    draftExcludedIds = null;
  }
  if (selectedPair) {
    draftExcludedIds = new Set(validExcludedIds(findRow(selectedPair.teacherId, selectedPair.subjectId)));
    lastAnchorTeacherId = selectedPair.teacherId;
  } else {
    draftExcludedIds = null;
    if (lastAnchorTeacherId && !teacherById.has(lastAnchorTeacherId)) lastAnchorTeacherId = null;
  }

  wrap.innerHTML = renderTeacherTableHtml(ctx, tables);
  wrap.scrollTop = scrollTop;
  wrap.scrollLeft = scrollLeft;
  if (window.scrollY !== pageScrollY) window.scrollTo({ top: pageScrollY, behavior: "instant" });

  const rail = wrap.querySelector("[data-class-rail]");
  const main = wrap.querySelector(".teacher-subjects-main");
  const table = wrap.querySelector(".teacher-subjects-grid");
  const panel = wrap.querySelector("[data-class-panel]");

  const findPickButton = (teacherId, subjectId) => wrap.querySelector(
    `[data-select-teacher="${CSS.escape(teacherId)}"][data-select-subject="${CSS.escape(subjectId)}"]`,
  );
  const findTeacherRow = (teacherId) => (teacherId
    ? wrap.querySelector(`tr[data-teacher-row="${CSS.escape(teacherId)}"]`)
    : null);

  function hasUnconfirmedDraft() {
    if (!selectedPair || !draftExcludedIds) return false;
    const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
    return Boolean(row && !sameClassList(validExcludedIds(row), normalizedIds(draftExcludedIds)));
  }

  function syncSelectionButtons() {
    for (const btn of wrap.querySelectorAll("[data-select-teacher]")) {
      const active = Boolean(selectedPair)
        && btn.dataset.selectTeacher === selectedPair.teacherId
        && btn.dataset.selectSubject === selectedPair.subjectId;
      btn.setAttribute("aria-pressed", String(active));
      if (active) btn.title = "Bấm lần nữa để hủy chỉnh sửa phân công lớp";
      else btn.removeAttribute("title");
    }
  }

  function updateRowBadge(row) {
    const badge = findPickButton(row.teacher_id, row.subject_id)?.querySelector(".subject-class-badge");
    if (!badge) return;
    const text = badgeText(row);
    badge.textContent = text;
    badge.hidden = !text;
  }

  function positionClassPanel() {
    if (!rail || !main || !panel) return;
    const railRect = rail.getBoundingClientRect();
    const mainRect = main.getBoundingClientRect();
    // Giao diện xếp dọc (màn hình hẹp): không dịch chuyển theo trục dọc.
    if (railRect.top >= mainRect.bottom - 1) {
      panel.style.setProperty("--panel-offset", "0px");
      return;
    }
    const anchorRow = findTeacherRow(selectedPair?.teacherId || lastAnchorTeacherId);
    if (!anchorRow) {
      panel.style.setProperty("--panel-offset", "0px");
      return;
    }
    const desiredOffset = Math.max(0, Math.round(anchorRow.getBoundingClientRect().top - railRect.top));
    const tableHeight = table ? table.offsetHeight : main.offsetHeight;
    const maxOffset = Math.max(0, Math.floor(tableHeight - panel.offsetHeight));
    panel.style.setProperty("--panel-offset", `${Math.min(desiredOffset, maxOffset)}px`);
  }

  function syncPanelState() {
    if (!selectedPair || !draftExcludedIds) return;
    const enabledCount = classes.length - draftExcludedIds.size;
    const summary = panel.querySelector("[data-class-summary]");
    if (summary) {
      if (draftExcludedIds.size === 0) {
        summary.textContent = `Mặc định: đang bật tất cả ${classes.length} lớp. Tắt lớp nào nếu giáo viên không dạy môn này cho lớp đó.`;
      } else if (enabledCount === 0) {
        summary.textContent = `Đang tắt tất cả ${classes.length} lớp: giáo viên không dạy môn này cho lớp nào.`;
      } else {
        summary.textContent = `Đang bật ${enabledCount}/${classes.length} lớp (đã tắt ${draftExcludedIds.size} lớp không dạy).`;
      }
    }
    const enableAllBtn = panel.querySelector("[data-enable-all-classes]");
    if (enableAllBtn) enableAllBtn.disabled = draftExcludedIds.size === 0;
    const disableAllBtn = panel.querySelector("[data-disable-all-classes]");
    if (disableAllBtn) disableAllBtn.disabled = classes.length === 0 || draftExcludedIds.size === classes.length;
    for (const btn of panel.querySelectorAll("[data-toggle-grade]")) {
      const inputs = [...btn.closest(".class-grade-group").querySelectorAll("input[data-class-id]")];
      const allChecked = inputs.length > 0 && inputs.every((input) => input.checked);
      btn.textContent = allChecked ? "Tắt khối" : "Bật khối";
    }
    const draftNote = panel.querySelector("[data-draft-note]");
    if (draftNote) {
      draftNote.textContent = hasUnconfirmedDraft()
        ? "Chưa áp dụng thay đổi. Bấm “Xác nhận phân công” để cập nhật trên giao diện hoặc bấm lại môn để hủy."
        : "Bấm “Xác nhận phân công” để hoàn tất, hoặc bấm lại môn bên trái để hủy.";
    }
  }

  function renderClassPanel() {
    if (!selectedPair) {
      const feedbackHtml = panelFeedback
        ? `<p class="status ok class-panel-feedback" role="status">${escapeHtml(panelFeedback)}</p>`
        : "";
      panelFeedback = null;
      panel.innerHTML = feedbackHtml
        + '<p class="muted class-panel-idle">Bấm vào một môn ở bảng bên trái để bật hoặc tắt các lớp giáo viên phụ trách.</p>';
      positionClassPanel();
      return;
    }
    const teacher = teacherById.get(selectedPair.teacherId);
    const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
    if (!teacher || !row) {
      selectedPair = null;
      draftExcludedIds = null;
      syncSelectionButtons();
      renderClassPanel();
      return;
    }
    if (!draftExcludedIds) draftExcludedIds = new Set(validExcludedIds(row));
    panel.innerHTML = renderClassPanelHtml(pairTitle(selectedPair.teacherId, selectedPair.subjectId), classes, draftExcludedIds);
    syncPanelState();
    positionClassPanel();
  }

  function updateDraft(nextExcluded) {
    draftExcludedIds = new Set(normalizedIds(nextExcluded));
    syncPanelState();
    onChange();
  }

  function cancelSelection(restoreFocus = false) {
    if (!selectedPair) return;
    const { teacherId, subjectId } = selectedPair;
    const hadChanges = hasUnconfirmedDraft();
    const title = pairTitle(teacherId, subjectId);
    lastAnchorTeacherId = teacherId;
    selectedPair = null;
    draftExcludedIds = null;
    panelFeedback = hadChanges ? `Đã hủy thay đổi phân công lớp cho ${title}.` : null;
    syncSelectionButtons();
    renderClassPanel();
    onChange();
    if (restoreFocus) findPickButton(teacherId, subjectId)?.focus({ preventScroll: true });
  }

  function confirmSelection() {
    if (!selectedPair || !draftExcludedIds) return;
    const { teacherId, subjectId } = selectedPair;
    const row = findRow(teacherId, subjectId);
    if (!row) {
      cancelSelection(false);
      return;
    }
    const nextExcluded = normalizedIds(draftExcludedIds);
    const changed = !sameClassList(validExcludedIds(row), nextExcluded);
    row.excluded_class_ids = nextExcluded;
    updateRowBadge(row);
    const title = pairTitle(teacherId, subjectId);
    const enabledCount = classes.length - nextExcluded.length;
    const scopeText = nextExcluded.length === 0 ? `tất cả ${classes.length} lớp` : `${enabledCount}/${classes.length} lớp`;
    lastAnchorTeacherId = teacherId;
    selectedPair = null;
    draftExcludedIds = null;
    panelFeedback = changed
      ? `Đã cập nhật phân công lớp cho ${title} (${scopeText}) trên giao diện. Bấm “Kiểm tra và lưu” để lưu vào cơ sở dữ liệu.`
      : `Đã xác nhận phân công lớp cho ${title} (${scopeText}).`;
    syncSelectionButtons();
    renderClassPanel();
    onChange();
    findPickButton(teacherId, subjectId)?.focus({ preventScroll: true });
  }

  function closeOpenPickers() {
    pickerAbort?.abort();
    pickerAbort = null;
    for (const openPicker of wrap.querySelectorAll("select.subject-picker:not([hidden])")) {
      if (openPicker.value) continue;
      openPicker.hidden = true;
      const addBtn = openPicker.previousElementSibling;
      if (addBtn?.matches("[data-add-for]")) addBtn.hidden = false;
    }
  }

  function openSubjectPicker(addButton) {
    closeOpenPickers();
    const picker = addButton.nextElementSibling;
    addButton.hidden = true;
    picker.value = "";
    picker.hidden = false;
    picker.focus({ preventScroll: true });
    pickerAbort = new AbortController();
    const { signal } = pickerAbort;
    picker.addEventListener("blur", () => {
      if (!picker.value) closeOpenPickers();
    }, { signal });
    picker.addEventListener("keydown", (keyEvent) => {
      if (keyEvent.key === "Escape") {
        keyEvent.preventDefault();
        closeOpenPickers();
        addButton.focus({ preventScroll: true });
      }
    }, { signal });
    document.addEventListener("pointerdown", (pointerEvent) => {
      if (!picker.isConnected || (pointerEvent.target !== picker && !picker.contains(pointerEvent.target))) {
        closeOpenPickers();
      }
    }, { capture: true, signal });
    try { picker.showPicker(); } catch { /* trình duyệt không hỗ trợ: người dùng bấm thêm một lần */ }
  }

  activeSession = {
    isVisible: () => Boolean(panel?.isConnected && !panel.closest("[hidden]")),
    hasUnconfirmed: hasUnconfirmedDraft,
    unconfirmedLabel: () => (selectedPair ? pairTitle(selectedPair.teacherId, selectedPair.subjectId) : ""),
  };

  layoutAbort = new AbortController();
  window.addEventListener("resize", positionClassPanel, { signal: layoutAbort.signal });

  renderClassPanel();
  onChange();

  wrap.onkeydown = (event) => {
    if (event.key === "Escape" && selectedPair && panel.contains(event.target)) {
      event.preventDefault();
      cancelSelection(true);
    }
  };

  wrap.onclick = (event) => {
    const remove = event.target.closest("[data-remove-subject]");
    if (remove) {
      if (!confirmDelete(remove)) return;
      const teacherId = remove.dataset.removeSubject;
      const subjectId = remove.dataset.subject;
      tables.teacher_subjects = tables.teacher_subjects.filter((r) => !(r.teacher_id === teacherId && r.subject_id === subjectId));
      if (selectedPair?.teacherId === teacherId && selectedPair?.subjectId === subjectId) {
        selectedPair = null;
        draftExcludedIds = null;
      }
      panelFeedback = null;
      renderTeacherSubjects(wrap, tables, onChange);
      return;
    }
    const pick = event.target.closest("[data-select-teacher]");
    if (pick) {
      const teacherId = pick.dataset.selectTeacher;
      const subjectId = pick.dataset.selectSubject;
      if (selectedPair?.teacherId === teacherId && selectedPair?.subjectId === subjectId) {
        cancelSelection(false);
        return;
      }
      const row = findRow(teacherId, subjectId);
      if (!row) return;
      selectedPair = { teacherId, subjectId };
      draftExcludedIds = new Set(validExcludedIds(row));
      lastAnchorTeacherId = teacherId;
      panelFeedback = null;
      syncSelectionButtons();
      renderClassPanel();
      onChange();
      return;
    }
    if (event.target.closest("[data-confirm-classes]") && selectedPair) {
      confirmSelection();
      return;
    }
    if (event.target.closest("[data-cancel-classes]") && selectedPair) {
      cancelSelection(true);
      return;
    }
    if (event.target.closest("[data-enable-all-classes]") && selectedPair && draftExcludedIds) {
      for (const input of panel.querySelectorAll("input[data-class-id]")) input.checked = true;
      updateDraft(new Set());
      return;
    }
    if (event.target.closest("[data-disable-all-classes]") && selectedPair && draftExcludedIds) {
      for (const input of panel.querySelectorAll("input[data-class-id]")) input.checked = false;
      updateDraft(new Set(classes.map((c) => c.class_id)));
      return;
    }
    const gradeBtn = event.target.closest("[data-toggle-grade]");
    if (gradeBtn && selectedPair && draftExcludedIds) {
      const inputs = [...gradeBtn.closest(".class-grade-group").querySelectorAll("input[data-class-id]")];
      const nextChecked = !inputs.every((input) => input.checked);
      const nextExcluded = new Set(draftExcludedIds);
      for (const input of inputs) {
        input.checked = nextChecked;
        if (nextChecked) nextExcluded.delete(input.dataset.classId);
        else nextExcluded.add(input.dataset.classId);
      }
      updateDraft(nextExcluded);
      return;
    }
    const add = event.target.closest("[data-add-for]");
    if (add) openSubjectPicker(add);
  };

  wrap.onchange = (event) => {
    const classInput = event.target.closest("input[data-class-id]");
    if (classInput && selectedPair && draftExcludedIds) {
      const nextExcluded = new Set(draftExcludedIds);
      if (classInput.checked) nextExcluded.delete(classInput.dataset.classId);
      else nextExcluded.add(classInput.dataset.classId);
      updateDraft(nextExcluded);
      return;
    }
    const picker = event.target.closest("select[data-teacher]");
    if (!picker || !picker.value) return;
    pickerAbort?.abort();
    pickerAbort = null;
    tables.teacher_subjects.push({ teacher_id: picker.dataset.teacher, subject_id: picker.value, excluded_class_ids: [] });
    selectedPair = { teacherId: picker.dataset.teacher, subjectId: picker.value };
    lastAnchorTeacherId = picker.dataset.teacher;
    panelFeedback = null;
    renderTeacherSubjects(wrap, tables, onChange);
  };

  return cleanupListeners;
}
