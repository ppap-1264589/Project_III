import { escapeHtml } from "./helpers.js";

export function renderGroupCardHtml(row, index) {
  const groups = row.groupDraft;
  const ungrouped = row.sizes.map((_, position) => position)
    .filter((position) => !groups.some((group) => group.includes(position)));
  const zone = (members, group) => `<div class="block-drop-zone" data-drop-group="${group}">
    <div class="block-zone-header"><strong>${group < 0 ? "Chưa vào nhóm" : `Nhóm ${group + 1}`}</strong>
      ${group < 0 ? "" : `<button type="button" class="secondary" data-action="group-add"
        aria-label="Thêm nhóm giáo viên" title="Thêm nhóm giáo viên"
        ${groups.length >= row.sizes.length ? "disabled" : ""}>+</button>`}</div>
    ${members.map((position) => `<div class="block-group-chip" draggable="true" data-group-chip="${position}">
      <span>Cụm ${position + 1} · ${row.sizes[position]} tiết</span>
      <select data-move-chip="${position}" aria-label="Chuyển cụm ${position + 1}">
        <option value="-1" ${group < 0 ? "selected" : ""}>Chưa vào nhóm</option>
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
    <p class="muted block-group-help">Cùng nhóm dùng cùng giáo viên. Mỗi nhóm có cụm dùng một giáo viên khác nhau. Cụm ngoài nhóm có thể dùng bất kỳ giáo viên phù hợp nào.</p>
    <div class="block-teacher-groups">${zone(ungrouped, -1)}${groups.map(zone).join("")}</div>
    <div class="block-card-tools">
      <button type="button" class="secondary" data-action="group-undo" ${row.groupUndo.length ? "" : "disabled"}>Hoàn tác</button>
      <button type="button" class="secondary" data-action="group-all">Gom tất cả vào một nhóm</button>
    </div>
    <div class="block-card-footer">
      <div class="block-card-actions">
        <button type="button" data-action="group-apply">Xác nhận nhóm giáo viên</button>
        <button type="button" class="secondary" data-action="group-cancel">Hủy nhóm</button>
      </div>
    </div>
  </article>`;
}

export function bindGroupInteractions(cards, { indexOf, rowOf, drawEditor, finishEdit, rememberUndo, resetCard, showMessage }) {
  function changeGroups(row, groups) {
    row.groupUndo.push(row.groupDraft);
    row.groupDraft = groups;
    drawEditor();
  }

  function moveChip(row, position, destination) {
    const current = row.groupDraft.findIndex((group) => group.includes(position));
    if (current === destination) return;
    const groups = row.groupDraft.map((group) => group.filter((member) => member !== position));
    if (destination >= 0) groups[destination].push(position);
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

  function handleGroupAction(action, row) {
    if (action === "group-start") {
      row.groupDraft = row.teacherGroups.length ? row.teacherGroups : [[]];
      row.groupUndo = [];
    } else if (action === "group-add") {
      changeGroups(row, [...row.groupDraft, []]);
      showMessage(`${row.name}: Đã thêm nhóm ${row.groupDraft.length}.`, "ok");
      return;
    } else if (action === "group-all") {
      changeGroups(row, [row.sizes.map((_, position) => position)]);
      showMessage(`${row.name}: Đã gom tất cả cụm vào một nhóm.`, "ok");
      return;
    } else if (action === "group-undo") {
      row.groupDraft = row.groupUndo.pop();
    } else {
      if (action === "group-apply") {
        const groups = row.groupDraft.filter((group) => group.length);
        if (JSON.stringify(groups) !== JSON.stringify(row.teacherGroups)) {
          rememberUndo([row]);
          row.teacherGroups = groups;
        }
      }
      resetCard(row);
    }
    finishEdit();
    if (action === "group-start") showMessage("");
    if (action === "group-undo") showMessage(`${row.name}: Đã hoàn tác thao tác nhóm gần nhất.`, "ok");
    if (action === "group-cancel") showMessage(`${row.name}: Đã hủy chỉnh sửa nhóm giáo viên.`, "ok");
    if (action === "group-apply") {
      showMessage(`${row.name}: Đã xác nhận nhóm giáo viên trong bản nháp. Bấm Kiểm tra và lưu để lưu thay đổi.`, "ok");
    }
  }

  return { handleGroupAction };
}
