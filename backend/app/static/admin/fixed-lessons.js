import { escapeHtml as esc, readResponse } from "./helpers.js";
import { confirmDelete } from "./table-grid.js?v=delete-layout";

const endpoint = "/api/fixed-lessons";
const selectedClassKey = "admin.fixedLessons.selectedClass";
let selectedClass = sessionStorage.getItem(selectedClassKey) ?? "";
const drafts = new Map();
export function discardPinDrafts() {
  drafts.clear();
}
const pinKey = (classId, slotId) => JSON.stringify([classId, slotId]);

async function request(path = "", method = "GET", payload) {
  const response = await fetch(endpoint + path, {
    method, headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const result = await readResponse(response);
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Không thể xử lý ô ghim.");
  return result;
}

function optionsHtml(values, labels, selected) {
  const ids = new Set(values);
  if (selected) ids.add(selected);
  return '<option value="">Để bộ giải chọn</option>' + [...ids].map((id) =>
    `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(labels[id] ?? id)}${values.includes(id) ? "" : " (cần sửa)"}</option>`
  ).join("");
}

export async function renderFixedLessons(wrap, save, clearAll, showSaveSuccess) {
  const panel = document.createElement("div");
  panel.className = "lesson-blocks fixed-lessons";
  wrap.replaceChildren(panel);
  panel.innerHTML = `
    <div class="row">
      <label for="pinClass">Lớp</label>
      <select id="pinClass" disabled></select>
      <button type="button" class="secondary" data-clear-pins="class" disabled>Bỏ ghim lớp này</button>
      <span class="muted" data-pending></span>
    </div>
    <p class="muted">Chọn ô trong tuần mẫu để ghim môn, giáo viên hoặc cả hai.</p>
    <div class="pin-grid"></div>
    <div class="pin-editor" popover="auto" role="dialog" aria-labelledby="pinTitle">
      <div class="row pin-title">
        <h2 id="pinTitle"></h2>
        <button type="button" class="secondary" data-close aria-label="Đóng">×</button>
      </div>
      <div class="row">
        <label for="pinSubject">Môn</label><select id="pinSubject"></select>
        <label for="pinTeacher">Giáo viên</label><select id="pinTeacher"></select>
        <button type="button" data-stage>Lưu thông tin</button>
        <button type="button" class="secondary" data-remove>Bỏ ghim</button>
      </div>
      <div class="status" role="status" hidden></div>
    </div>
    <div class="status" role="status" hidden></div>`;
  const classes = panel.querySelector("#pinClass");
  const grid = panel.querySelector(".pin-grid");
  const editor = panel.querySelector(".pin-editor");
  const subject = panel.querySelector("#pinSubject");
  const teacher = panel.querySelector("#pinTeacher");
  const clearClass = panel.querySelector("[data-clear-pins]");
  clearAll.textContent = "Bỏ ghim tất cả các lớp";
  clearAll.hidden = false;
  const pending = panel.querySelector("[data-pending]");
  const stage = panel.querySelector("[data-stage]");
  const remove = panel.querySelector("[data-remove]");
  const pageStatus = panel.querySelector(":scope > .status");
  const pinStatus = editor.querySelector(".status");
  let data, current, subjectId, teacherId;
  let anchor;
  let previewTimer;
  let generation = 0;
  let saving = false;
  let loading = false;

  function updateSave() {
    if (!panel.isConnected) return;
    save.disabled = loading || saving || !data;
    clearAll.disabled = loading || saving || !data?.class_id;
    clearClass.disabled = clearAll.disabled || (!Object.keys(data.pins).length &&
      ![...drafts.values()].some((draft) => draft.class_id === data.class_id));
    pending.textContent = drafts.size ? `${drafts.size} ô chưa lưu` : "";
  }

  function show(message, style = "", diagnostics = []) {
    const status = editor.matches(":popover-open") ? pinStatus : pageStatus;
    status.hidden = !message;
    status.className = "status " + style;
    status.innerHTML = esc(message) + (diagnostics.length ? "<ul>" + diagnostics.map((item) =>
      `<li><strong>${esc(item.cause)}</strong><br>${esc(item.action)}</li>`).join("") + "</ul>" : "");
    if (status === pinStatus) positionEditor();
  }

  function positionEditor() {
    const cell = anchor.getBoundingClientRect();
    const left = Math.max(8, Math.min(cell.left, innerWidth - editor.offsetWidth - 8));
    const below = cell.bottom + 6;
    const above = cell.top - editor.offsetHeight - 6;
    const top = below + editor.offsetHeight <= innerHeight - 8 ? below : above >= 8 ? above
      : Math.max(8, innerHeight - editor.offsetHeight - 8);
    editor.style.left = left + "px";
    editor.style.top = top + "px";
  }

  function drawGrid() {
    const slots = data.slots;
    const pins = { ...data.pins };
    for (const draft of drafts.values()) {
      if (draft.class_id !== data.class_id) continue;
      if (draft.subject_id || draft.teacher_id) pins[draft.slot_id] = draft;
      else delete pins[draft.slot_id];
    }
    const days = [...new Set(slots.map((slot) => slot.weekday))];
    const sessions = [...new Set(slots.map((slot) => slot.session))];
    const rows = sessions.flatMap((session) => [...new Set(slots.filter((slot) => slot.session === session)
      .map((slot) => slot.period))].sort((a, b) => a - b).map((period) => ({ session, period })));
    const cell = (slot) => {
      if (!slot) return "—";
      const pin = pins[slot.id];
      const values = pin ? [data.subjects[pin.subject_id] ?? pin.subject_id,
                            data.teachers[pin.teacher_id] ?? pin.teacher_id].filter(Boolean) : [];
      return `<button type="button" class="${pin ? "" : "secondary"}" data-slot="${esc(slot.id)}"
        aria-haspopup="dialog" aria-expanded="false" ${slot.blocked && !pin ? "disabled" : ""}>
        ${values.map(esc).join("<br>") || (slot.blocked ? "Lớp bận" : "Chọn")}
        ${slot.blocked && pin ? "<br>Lớp bận" : ""}</button>`;
    };
    const missing = Object.keys(pins).filter((id) => !slots.some((slot) => slot.id === id));
    grid.innerHTML = (slots.length ? `<table><thead><tr><th scope="col">Buổi / tiết</th>
      ${days.map((day) => `<th scope="col">${esc(day)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map(({ session, period }) => `<tr><th scope="row">${esc(session)} · ${period}</th>
        ${days.map((day) => `<td>${cell(slots.find((slot) =>
          slot.weekday === day && slot.session === session && slot.period === period))}</td>`).join("")}
        </tr>`).join("")}</tbody></table>` : "<p>Chưa có khung giờ loại Tiết học.</p>") +
      (missing.length ? `<p>Các ô ghim có khung giờ đã bị xóa hoặc đổi loại</p><div class="row">
        ${missing.map((id) => `<button type="button" class="secondary" data-slot="${esc(id)}">${esc(id)}</button>`).join("")}</div>` : "");
  }

  async function load(classId) {
    const version = ++generation;
    loading = true;
    data = null;
    updateSave();
    current = null;
    editor.hidePopover();
    clearTimeout(previewTimer);
    grid.replaceChildren();
    show("Đang tải lưới tuần…");
    try {
      const result = await request("?class_id=" + encodeURIComponent(classId));
      if (version !== generation || !panel.isConnected) return;
      data = result;
      selectedClass = data.class_id ?? "";
      sessionStorage.setItem(selectedClassKey, selectedClass);
      classes.innerHTML = Object.entries(data.classes).sort((a, b) => a[1].localeCompare(b[1], "vi"))
        .map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
      classes.value = selectedClass;
      classes.disabled = !selectedClass;
      if (selectedClass) drawGrid();
      updateSave();
      show(selectedClass ? "" : "Hãy thêm lớp trong phần Dữ liệu.");
    } catch (error) {
      if (version === generation) show(error.message, "bad");
    } finally {
      if (version === generation) {
        loading = false;
        updateSave();
      }
    }
  }

  function drawOptions() {
    const choices = Object.entries(current.options);
    subject.innerHTML = optionsHtml(choices.filter(([, ids]) => !teacherId || ids.includes(teacherId))
      .map(([id]) => id), data.subjects, subjectId);
    teacher.innerHTML = optionsHtml([...new Set(choices.filter(([id]) => !subjectId || id === subjectId)
      .flatMap(([, ids]) => ids))], data.teachers, teacherId);
    subject.disabled = teacher.disabled = current.blocked;
    const pin = drafts.get(pinKey(data.class_id, current.id)) ?? data.pins[current.id];
    stage.disabled = subjectId === (pin?.subject_id ?? "") && teacherId === (pin?.teacher_id ?? "");
  }

  const batch = () => ({ pins: [...drafts.values()] });

  function updateDraft() {
    const classId = data.class_id;
    const slotId = current.id;
    const key = pinKey(classId, slotId);
    const saved = data.pins[slotId];
    if (subjectId === (saved?.subject_id ?? "") && teacherId === (saved?.teacher_id ?? "")) {
      drafts.delete(key);
    } else {
      drafts.set(key, { class_id: classId, slot_id: slotId,
        subject_id: subjectId || null, teacher_id: teacherId || null });
    }
    remove.hidden = !subjectId && !teacherId;
    updateSave();
  }

  async function preview() {
    const version = ++generation;
    if (!subjectId && !teacherId) {
      show(data.pins[current.id] ? "Ô sẽ được bỏ ghim khi lưu." : Object.keys(current.options).length ? "Chọn môn hoặc giáo viên để tạo ô ghim."
        : "Ô này chưa có môn và giáo viên phù hợp. Hãy kiểm tra nhu cầu, chuyên môn và giờ bận.");
      return;
    }
    show("Đang kiểm tra các ô ghim và ràng buộc…");
    try {
      const key = pinKey(data.class_id, current.id);
      const candidate = { pins: [
        ...[...drafts.entries()].filter(([id]) => id !== key).map(([, pin]) => pin),
        { class_id: data.class_id, slot_id: current.id,
          subject_id: subjectId || null, teacher_id: teacherId || null },
      ] };
      const result = await request("/check", "POST", candidate);
      if (version !== generation || !editor.matches(":popover-open")) return;
      if (result.status === "feasible") show("Ô ghim phù hợp với các ràng buộc hiện tại.", "ok");
      else if (result.status === "timeout") show(
        "Đã hết thời gian kiểm tra nhanh. Chưa xác nhận được ô ghim có xếp được hay không. Bạn vẫn có thể lưu.", "warn");
      else show(result.message, "bad", result.diagnostics);
    } catch (error) {
      if (version === generation) show(error.message, "bad");
    }
  }

  function queuePreview() {
    ++generation;
    clearTimeout(previewTimer);
    if (!subjectId && !teacherId) {
      preview();
      return;
    }
    show("Đang kiểm tra các ô ghim và ràng buộc…");
    previewTimer = setTimeout(preview, 180);
  }

  classes.addEventListener("change", () => {
    selectedClass = classes.value;
    sessionStorage.setItem(selectedClassKey, selectedClass);
    load(selectedClass);
  });
  grid.addEventListener("click", (event) => {
    const button = event.target.closest("[data-slot]");
    if (!button || saving) return;
    const id = button.dataset.slot;
    current = data.slots.find((slot) => slot.id === id) ?? { id, blocked: true, options: {} };
    const pin = drafts.get(pinKey(data.class_id, id)) ?? data.pins[id];
    subjectId = pin?.subject_id ?? "";
    teacherId = pin?.teacher_id ?? "";
    anchor?.setAttribute("aria-expanded", "false");
    anchor = button;
    pageStatus.hidden = true;
    editor.querySelector("h2").textContent = current.weekday
      ? `${current.weekday} · ${current.session} · Tiết ${current.period}` : `Khung ${id}`;
    remove.hidden = !subjectId && !teacherId;
    editor.showPopover();
    button.setAttribute("aria-expanded", "true");
    drawOptions();
    queuePreview();
  });
  editor.addEventListener("change", () => {
    subjectId = subject.value;
    teacherId = teacher.value;
    drawOptions();
    queuePreview();
  });

  editor.querySelector("[data-close]").addEventListener("click", () => {
    editor.hidePopover();
    anchor?.focus();
  });
  editor.addEventListener("toggle", () => {
    if (!editor.matches(":popover-open")) {
      clearTimeout(previewTimer);
      anchor?.setAttribute("aria-expanded", "false");
    }
  });

  async function persist(clearScope) {
    if (loading || saving || !data) return;
    if (!clearScope && !drafts.size) {
      show("");
      showSaveSuccess();
      return;
    }
    const classId = data.class_id;
    const choices = batch();
    ++generation;
    clearTimeout(previewTimer);
    saving = true;
    panel.setAttribute("aria-busy", "true");
    editor.hidePopover();
    classes.disabled = true;
    updateSave();
    show("Đang kiểm tra và lưu các tiết đã ghim…");
    try {
      if (clearScope) {
        const query = new URLSearchParams({ scope: clearScope, class_id: classId });
        await request("?" + query, "DELETE");
        for (const [key, draft] of drafts) {
          if (clearScope === "all" || draft.class_id === classId) drafts.delete(key);
        }
        data.pins = {};
        if (panel.isConnected) drawGrid();
        show(clearScope === "all" ? "Đã bỏ ghim ở tất cả lớp." : "Đã bỏ ghim ở lớp đang chọn.", "ok");
        return;
      }
      const result = await request("", "PUT", choices);
      if (result.saved) {
        for (const choice of choices.pins) {
          const key = pinKey(choice.class_id, choice.slot_id);
          if (drafts.get(key) === choice) drafts.delete(key);
        }
        if (panel.isConnected) await load(data.class_id);
        if (result.status === "timeout") {
          show("Đã lưu. Cần kiểm tra lại khi xếp lịch.", "warn");
        } else {
          show("");
          showSaveSuccess();
        }
      } else {
        show(result.message, "bad", result.diagnostics);
      }
    } catch (error) {
      show(error.message, "bad");
    } finally {
      saving = false;
      panel.removeAttribute("aria-busy");
      classes.disabled = !data?.class_id;
      updateSave();
      if (current) drawGrid();
    }
  }
  save.onclick = () => persist();
  for (const [button, scope] of [[clearClass, "class"], [clearAll, "all"]]) {
    button.onclick = () => {
      if (!confirmDelete(button)) return;
      button.blur();
      persist(scope);
    };
  }

  function stageCurrent() {
    ++generation;
    clearTimeout(previewTimer);
    updateDraft();
    editor.hidePopover();
    drawGrid();
    const updated = [...grid.querySelectorAll("[data-slot]")].find((button) => button.dataset.slot === current.id);
    (updated && !updated.disabled ? updated : classes).focus();
  }

  stage.addEventListener("click", stageCurrent);
  remove.addEventListener("click", () => {
    subjectId = teacherId = "";
    stageCurrent();
  });
  updateSave();
  await load(selectedClass);
}
