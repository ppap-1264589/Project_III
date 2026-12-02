import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { confirmDelete } from "./table-grid.js";

let selectedPair = null;
let pickerAbort = null;

// Bỏ các dòng GV_Mon trỏ tới giáo viên/môn không còn trong bảng cha.
export function renderTeacherSubjects(wrap, tables, onChange) {
  pickerAbort?.abort();
  pickerAbort = null;
  const scrollTop = wrap.scrollTop;
  const scrollLeft = wrap.scrollLeft;
  const hasId = (value) => String(value || "").trim() !== "";
  const teachers = (tables.GiaoVien || []).filter((t) => hasId(t.giao_vien_id))
    .sort((a, b) => String(a.giao_vien_id).localeCompare(String(b.giao_vien_id), "vi", { numeric: true }));
  const subjects = (tables.Mon || []).filter((s) => hasId(s.mon_id));
  const classes = (tables.Lop || []).filter((c) => hasId(c.lop_id))
    .sort((a, b) => (Number(a.khoi) - Number(b.khoi))
      || String(a.ten_lop || a.lop_id).localeCompare(String(b.ten_lop || b.lop_id), "vi", { numeric: true }));
  const teacherById = new Map(teachers.map((t) => [t.giao_vien_id, t]));
  const nameOf = new Map(subjects.map((s) => [s.mon_id, s.ten_mon || s.mon_id]));
  const classIds = new Set(classes.map((c) => c.lop_id));
  const sortIds = (ids) => [...ids].sort((a, b) => String(nameOf.get(a)).localeCompare(String(nameOf.get(b)), "vi"));

  const findRow = (teacherId, subjectId) =>
    (tables.GV_Mon || []).find((r) => r.giao_vien_id === teacherId && r.mon_id === subjectId);
  const validClassIds = (row) =>
    (Array.isArray(row?.lop_ids) ? row.lop_ids : []).filter((id) => classIds.has(id));
  const badgeText = (row) => {
    const count = validClassIds(row).length;
    return count ? `${count} lớp` : "";
  };

  if (selectedPair && (!teacherById.has(selectedPair.teacherId) || !nameOf.has(selectedPair.subjectId)
      || !findRow(selectedPair.teacherId, selectedPair.subjectId))) {
    selectedPair = null;
  }

  const unsaved = (tables.GiaoVien || []).length - teachers.length
    + (tables.Mon || []).length - subjects.length
    + (tables.Lop || []).length - classes.length;
  let html = unsaved
    ? '<p class="muted empty-grid">Có ' + unsaved + ' giáo viên/môn/lớp mới chưa có mã nên chưa hiện ở đây. Hãy bấm “Kiểm tra và lưu” trước.</p>'
    : "";

  html += '<div class="teacher-subjects-layout"><div class="teacher-subjects-main">';
  html += '<table class="edit-grid teacher-subjects-grid"><thead><tr><th>Giáo viên</th><th>Môn có thể dạy</th><th>Thao tác</th></tr></thead><tbody>';
  for (const t of teachers) {
    const mine = tables.GV_Mon.filter((r) => r.giao_vien_id === t.giao_vien_id && nameOf.has(r.mon_id)).map((r) => r.mon_id);
    const rest = sortIds(subjects.map((s) => s.mon_id).filter((id) => !mine.includes(id)));
    const teacherName = t.ten_hien_thi && t.ten_hien_thi !== t.giao_vien_id
      ? '<div class="teacher-cell-name">' + escapeHtml(t.ten_hien_thi) + '</div><div class="teacher-cell-id muted">' + escapeHtml(t.giao_vien_id) + "</div>"
      : '<div class="teacher-cell-name">' + escapeHtml(t.giao_vien_id) + "</div>";
    html += "<tr><td>" + teacherName + "</td><td>";
    html += mine.length ? "" : '<span class="muted">Chưa có môn nào</span>';
    for (const id of sortIds(mine)) {
      const row = findRow(t.giao_vien_id, id);
      const isSelected = selectedPair?.teacherId === t.giao_vien_id && selectedPair?.subjectId === id;
      const badge = badgeText(row);
      html += '<div class="subject-line">' +
        '<button type="button" class="secondary subject-pick-btn" data-select-teacher="' + escapeHtml(t.giao_vien_id) +
        '" data-select-subject="' + escapeHtml(id) + '" aria-pressed="' + String(isSelected) + '">' +
        '<span>' + escapeHtml(nameOf.get(id)) + '</span>' +
        '<span class="subject-class-badge"' + (badge ? "" : " hidden") + ">" + escapeHtml(badge) + "</span>" +
        "</button>" +
        '<button type="button" class="delete-row" data-remove-subject="' + escapeHtml(t.giao_vien_id) +
        '" data-subject="' + escapeHtml(id) + '" aria-label="Bỏ môn">×</button></div>';
    }
    html += "</td><td>";
    if (rest.length) {
      html += '<button type="button" class="secondary add-subject-btn" data-add-for="' + escapeHtml(t.giao_vien_id) + '">+</button>' +
        '<select class="subject-picker" data-teacher="' + escapeHtml(t.giao_vien_id) + '" hidden>' +
        '<option value="">Chọn môn...</option>' +
        rest.map((id) => '<option value="' + escapeHtml(id) + '">' + escapeHtml(nameOf.get(id)) + "</option>").join("") +
        "</select>";
    }
    html += "</td></tr>";
  }
  html += "</tbody></table>";
  if (!teachers.length) html += '<p class="muted empty-grid">Chưa có giáo viên nào. Hãy thêm và lưu ở bảng Giáo viên trước.</p>';
  html += '</div><aside class="teacher-subject-classes" data-class-panel></aside></div>';

  wrap.innerHTML = html;
  wrap.scrollTop = scrollTop;
  wrap.scrollLeft = scrollLeft;

  const panel = wrap.querySelector("[data-class-panel]");

  function groupedClasses() {
    const groups = new Map();
    for (const c of classes) {
      const grade = String(c.khoi ?? "").trim() || "Khác";
      if (!groups.has(grade)) groups.set(grade, []);
      groups.get(grade).push(c);
    }
    return [...groups.entries()];
  }

  function syncPanelState(row) {
    const selected = new Set(validClassIds(row));
    const summary = panel.querySelector("[data-class-summary]");
    if (summary) {
      summary.textContent = selected.size
        ? `Đang giới hạn: chỉ phụ trách ${selected.size}/${classes.length} lớp đã chọn.`
        : "Mặc định: có thể phụ trách tất cả các lớp. Tick chọn cụ thể bên dưới nếu muốn giới hạn.";
    }
    const clearBtn = panel.querySelector("[data-clear-classes]");
    if (clearBtn) clearBtn.disabled = selected.size === 0;
    for (const btn of panel.querySelectorAll("[data-toggle-grade]")) {
      const group = btn.closest(".class-grade-group");
      const inputs = [...group.querySelectorAll("input[data-class-id]")];
      const allChecked = inputs.length > 0 && inputs.every((input) => input.checked);
      btn.textContent = allChecked ? "Bỏ khối" : "Chọn khối";
    }
    const pick = wrap.querySelector(
      `[data-select-teacher="${CSS.escape(row.giao_vien_id)}"][data-select-subject="${CSS.escape(row.mon_id)}"]`,
    );
    const badge = pick?.querySelector(".subject-class-badge");
    if (badge) {
      const text = badgeText(row);
      badge.textContent = text;
      badge.hidden = !text;
    }
  }

  function renderClassPanel() {
    if (!selectedPair) {
      panel.innerHTML = '<p class="muted">Bấm vào một môn ở bảng bên trái để chọn các lớp giáo viên có thể phụ trách.</p>';
      return;
    }
    const teacher = teacherById.get(selectedPair.teacherId);
    const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
    if (!teacher || !row) {
      selectedPair = null;
      renderClassPanel();
      return;
    }
    const title = `${formatTeacherLabel(teacher.giao_vien_id, teacher.ten_hien_thi)} - ${nameOf.get(selectedPair.subjectId)}`;
    const selected = new Set(validClassIds(row));
    let panelHtml = `<h3>${escapeHtml(title)}</h3>`;
    if (!classes.length) {
      panelHtml += '<p class="muted">Chưa có lớp nào trong bảng Lớp. Hãy thêm và lưu ở bảng Lớp trước.</p>';
      panel.innerHTML = panelHtml;
      return;
    }
    panelHtml += '<p class="muted" data-class-summary></p>' +
      '<div class="row class-panel-actions">' +
      '<button type="button" class="secondary" data-clear-classes>Bỏ giới hạn (tất cả lớp)</button>' +
      "</div>";
    for (const [grade, members] of groupedClasses()) {
      const heading = grade === "Khác" ? "Các lớp" : `Khối ${grade}`;
      panelHtml += `<div class="class-grade-group"><div class="class-grade-head"><strong>${escapeHtml(heading)}</strong>` +
        `<button type="button" class="secondary class-grade-toggle" data-toggle-grade="${escapeHtml(grade)}"></button></div>` +
        '<div class="class-choice-grid">' +
        members.map((c) =>
          `<label class="class-choice"><input type="checkbox" data-class-id="${escapeHtml(c.lop_id)}"${selected.has(c.lop_id) ? " checked" : ""}> ` +
          `<span>${escapeHtml(c.ten_lop || c.lop_id)}</span></label>`,
        ).join("") +
        "</div></div>";
    }
    panel.innerHTML = panelHtml;
    syncPanelState(row);
  }

  function updateRowClasses(row, nextSet) {
    row.lop_ids = [...nextSet].filter((id) => classIds.has(id)).sort();
    syncPanelState(row);
    onChange();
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

  renderClassPanel();
  onChange();

  wrap.onclick = (event) => {
    const remove = event.target.closest("[data-remove-subject]");
    if (remove) {
      if (!confirmDelete(remove)) return;
      const teacherId = remove.dataset.removeSubject;
      const subjectId = remove.dataset.subject;
      tables.GV_Mon = tables.GV_Mon.filter((r) => !(r.giao_vien_id === teacherId && r.mon_id === subjectId));
      if (selectedPair?.teacherId === teacherId && selectedPair?.subjectId === subjectId) {
        selectedPair = null;
      }
      renderTeacherSubjects(wrap, tables, onChange);
      return;
    }
    const pick = event.target.closest("[data-select-teacher]");
    if (pick) {
      selectedPair = { teacherId: pick.dataset.selectTeacher, subjectId: pick.dataset.selectSubject };
      for (const btn of wrap.querySelectorAll("[data-select-teacher]")) {
        const active = btn.dataset.selectTeacher === selectedPair.teacherId
          && btn.dataset.selectSubject === selectedPair.subjectId;
        btn.setAttribute("aria-pressed", String(active));
      }
      renderClassPanel();
      return;
    }
    const clearBtn = event.target.closest("[data-clear-classes]");
    if (clearBtn && selectedPair) {
      const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
      if (!row) return;
      for (const input of panel.querySelectorAll("input[data-class-id]")) input.checked = false;
      updateRowClasses(row, new Set());
      return;
    }
    const gradeBtn = event.target.closest("[data-toggle-grade]");
    if (gradeBtn && selectedPair) {
      const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
      if (!row) return;
      const group = gradeBtn.closest(".class-grade-group");
      const inputs = [...group.querySelectorAll("input[data-class-id]")];
      const nextChecked = !inputs.every((input) => input.checked);
      const nextSet = new Set(validClassIds(row));
      for (const input of inputs) {
        input.checked = nextChecked;
        if (nextChecked) nextSet.add(input.dataset.classId);
        else nextSet.delete(input.dataset.classId);
      }
      updateRowClasses(row, nextSet);
      return;
    }
    const add = event.target.closest("[data-add-for]");
    if (add) {
      closeOpenPickers();
      const picker = add.nextElementSibling;
      add.hidden = true;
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
          add.focus({ preventScroll: true });
        }
      }, { signal });
      document.addEventListener("pointerdown", (pointerEvent) => {
        if (!picker.isConnected) {
          closeOpenPickers();
          return;
        }
        if (pointerEvent.target !== picker && !picker.contains(pointerEvent.target)) {
          closeOpenPickers();
        }
      }, { capture: true, signal });
      try { picker.showPicker(); } catch { /* trình duyệt không hỗ trợ: người dùng bấm thêm một lần */ }
    }
  };

  wrap.onchange = (event) => {
    const classInput = event.target.closest("input[data-class-id]");
    if (classInput && selectedPair) {
      const row = findRow(selectedPair.teacherId, selectedPair.subjectId);
      if (!row) return;
      const nextSet = new Set(validClassIds(row));
      if (classInput.checked) nextSet.add(classInput.dataset.classId);
      else nextSet.delete(classInput.dataset.classId);
      updateRowClasses(row, nextSet);
      return;
    }
    const picker = event.target.closest("select[data-teacher]");
    if (!picker || !picker.value) return;
    pickerAbort?.abort();
    pickerAbort = null;
    tables.GV_Mon.push({ giao_vien_id: picker.dataset.teacher, mon_id: picker.value, lop_ids: [] });
    selectedPair = { teacherId: picker.dataset.teacher, subjectId: picker.value };
    renderTeacherSubjects(wrap, tables, onChange);
  };
}
