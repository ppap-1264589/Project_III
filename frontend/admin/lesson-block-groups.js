import { escapeHtml } from "./helpers.js";

export function normalizeTeacherGroups(sizeCount, rawGroups) {
  if (sizeCount <= 0) return [];
  if (sizeCount === 1) return [[0]];
  const seen = new Set();
  const groups = [];
  for (const group of rawGroups ?? []) {
    if (!Array.isArray(group)) continue;
    const members = [];
    for (const index of group) {
      if (Number.isInteger(index) && index >= 0 && index < sizeCount && !seen.has(index)) {
        seen.add(index);
        members.push(index);
      }
    }
    if (members.length) groups.push(members.sort((a, b) => a - b));
  }
  const missing = [];
  for (let index = 0; index < sizeCount; index++) {
    if (!seen.has(index)) missing.push(index);
  }
  if (missing.length) {
    if (groups.length) groups[0] = [...groups[0], ...missing].sort((a, b) => a - b);
    else groups.push(missing);
  }
  return groups.sort((a, b) => a[0] - b[0]);
}

export function renderGroupCardHtml(row, index) {
  const groups = row.groupDraft;
  const zone = (members, group) => `<div class="block-drop-zone" data-drop-group="${group}">
    <div class="block-zone-header"><strong>Nhóm ${group + 1}</strong>
      <button type="button" class="secondary" data-action="group-add"
        aria-label="Thêm nhóm giáo viên" title="Thêm nhóm giáo viên"
        ${groups.length >= row.sizes.length ? "disabled" : ""}>+</button></div>
    ${members.map((position) => `<div class="block-group-chip" draggable="true" data-group-chip="${position}">
      <span>Cụm ${position + 1} · ${row.sizes[position]} tiết</span>
      <select data-move-chip="${position}" aria-label="Chuyển cụm ${position + 1}">
        ${groups.map((_, target) => `<option value="${target}" ${group === target ? "selected" : ""}>Nhóm ${target + 1}</option>`).join("")}
      </select>
    </div>`).join("")}
  </div>`;
  return `<article class="block-card" data-index="${index}">
    <div class="block-card-header">
      <h3>${escapeHtml(row.name)} <small>${row.periods} tiết/tuần</small></h3>
      <button type="button" class="secondary block-card-close" data-action="group-cancel"
        aria-label="Hủy sửa nhóm giáo viên của ${escapeHtml(row.name)}" title="Hủy sửa nhóm">×</button>
    </div>
    <p class="muted block-group-help">Mọi cụm đều phải thuộc một nhóm giáo viên. Cùng nhóm do một giáo viên đảm nhiệm; các nhóm khác nhau do các giáo viên khác nhau đảm nhiệm.</p>
    <div class="block-teacher-groups">${groups.map(zone).join("")}</div>
    <div class="block-card-tools">
      <button type="button" class="secondary" data-action="group-all" ${groups.length <= 1 ? "disabled" : ""}>Gom tất cả vào một nhóm</button>
    </div>
    <div class="block-card-footer">
      <div class="block-card-actions">
        <button type="button" data-action="group-apply">Xác nhận nhóm giáo viên</button>
        <button type="button" class="secondary" data-action="group-done"
          aria-label="Xác nhận nhóm giáo viên và đóng" title="Xác nhận nhóm giáo viên và đóng">✓ Xác nhận &amp; đóng</button>
      </div>
    </div>
  </article>`;
}

export function bindGroupInteractions(cards, { indexOf, rowOf, drawEditor, finishEdit, resetCard, showMessage }) {
  function changeGroups(row, groups) {
    row.groupDraft = groups;
    drawEditor();
  }

  function moveChip(row, position, destination) {
    if (destination < 0 || destination >= row.groupDraft.length) return;
    const current = row.groupDraft.findIndex((group) => group.includes(position));
    if (current === destination) return;
    const groups = row.groupDraft.map((group) => group.filter((member) => member !== position));
    groups[destination].push(position);
    changeGroups(row, groups.map((group) => group.sort((a, b) => a - b)));
  }

  let draggedChip;
  cards.addEventListener("dragstart", (event) => {
    const chip = event.target.closest("[data-group-chip]");
    if (!chip) return;
    draggedChip = { row: rowOf(chip), position: Number(chip.dataset.groupChip) };
    event.dataTransfer.setData("text/plain", chip.textContent.trim());
    event.dataTransfer.effectAllowed = "move";
  });
  cards.addEventListener("dragend", () => { draggedChip = null; });
  cards.addEventListener("dragover", (event) => {
    const zone = event.target.closest("[data-drop-group]");
    if (zone && draggedChip?.row === rowOf(zone)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
    }
  });
  cards.addEventListener("drop", (event) => {
    const zone = event.target.closest("[data-drop-group]");
    if (!zone || draggedChip?.row !== rowOf(zone)) return;
    event.preventDefault();
    const { row, position } = draggedChip;
    draggedChip = null;
    moveChip(row, position, Number(zone.dataset.dropGroup));
  });
  cards.addEventListener("change", (event) => {
    const select = event.target.closest("[data-move-chip]");
    if (!select) return;
    const index = indexOf(select);
    const position = select.dataset.moveChip;
    moveChip(rowOf(select), Number(position), Number(select.value));
    cards.querySelector(`[data-index="${index}"] [data-move-chip="${position}"]`)?.focus();
  });

  function handleGroupAction(action, row, index) {
    if (action === "group-start") {
      row.groupDraft = normalizeTeacherGroups(row.sizes.length, row.teacherGroups).map((group) => [...group]);
      finishEdit();
      showMessage("");
      return;
    }
    if (action === "group-add") {
      changeGroups(row, [...row.groupDraft, []]);
      showMessage(`${row.name}: Đã thêm nhóm ${row.groupDraft.length}.`, "ok");
      return;
    }
    if (action === "group-all") {
      changeGroups(row, [row.sizes.map((_, position) => position)]);
      showMessage(`${row.name}: Đã gom tất cả cụm vào một nhóm.`, "ok");
      return;
    }
    if (action === "group-apply") {
      const groups = normalizeTeacherGroups(row.sizes.length, row.groupDraft);
      row.teacherGroups = groups;
      row.cardGroups = groups.map((group) => [...group]);
      row.groupDraft = groups.map((group) => [...group]);
      finishEdit();
      showMessage(`${row.name}: Đã xác nhận nhóm giáo viên trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.`, "ok");
      cards.querySelector(`[data-index="${index}"] [data-action="group-apply"]`)?.focus({ preventScroll: true });
      return;
    }
    const scrollTop = window.scrollY;
    if (action === "group-done") {
      row.teacherGroups = normalizeTeacherGroups(row.sizes.length, row.groupDraft);
    }
    resetCard(row);
    finishEdit();
    if (action === "group-cancel") {
      showMessage(`${row.name}: Đã hủy chỉnh sửa nhóm giáo viên.`, "ok");
    } else if (action === "group-done") {
      showMessage(`${row.name}: Đã xác nhận nhóm giáo viên trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.`, "ok");
    }
    cards.querySelector(`[data-index="${index}"] [data-action="group-start"]`)?.focus({ preventScroll: true });
    if (action === "group-done") window.scrollTo({ top: scrollTop, behavior: "instant" });
  }

  return { handleGroupAction };
}
