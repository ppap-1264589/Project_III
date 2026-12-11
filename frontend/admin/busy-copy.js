import { escapeHtml } from "./helpers.js";
import { confirmDelete } from "./table-grid.js";
import { busySlotKey } from "./time-slot-data.js";

export function bindBusyClear(wrap, { tables, table, idField, picker, onClear, all, allLabel }) {
  const current = wrap.querySelector("[data-clear-busy-current]");
  all.textContent = allLabel;
  function update() {
    const rows = tables[table] ?? [];
    current.hidden = !rows.some((row) => row[idField] === picker.value);
    all.hidden = !rows.length;
  }
  for (const button of [current, all]) {
    button.onclick = () => {
      if (!confirmDelete(button)) return;
      button.blur();
      tables[table] = button === all ? [] : tables[table].filter((row) => row[idField] !== picker.value);
      onClear();
    };
  }
  return update;
}

export function renderCopyPreviewList(items) {
  return `<ul class="copy-preview-list">${items.map(({ name, kind, badge, reason, detailHtml }) => `
    <li class="copy-preview-item is-${kind}${detailHtml ? " has-detail" : ""}">
      <div class="copy-preview-head">
        <span class="copy-preview-target">${escapeHtml(name)}</span>
        <span class="copy-preview-badge is-${kind}">${escapeHtml(badge)}</span>
      </div>
      ${reason ? `<div class="copy-preview-note">${escapeHtml(reason)}</div>` : ""}
      ${detailHtml || ""}
    </li>`).join("")}</ul>`;
}

function bindClassTargetSelection(form, targetSelector, sameGrade) {
  const targets = [...form.querySelectorAll(targetSelector)];
  const groups = [
    [form.querySelector("[data-all-classes]"), targets],
    [form.querySelector("[data-same-grade]"), targets.filter(sameGrade)],
  ].filter(([control]) => control);

  function sync() {
    for (const [control, members] of groups) {
      control.checked = members.every((input) => input.checked);
      control.indeterminate = !control.checked && members.some((input) => input.checked);
    }
  }

  for (const [control, members] of groups) {
    control.onchange = () => {
      for (const input of members) input.checked = control.checked;
      sync();
    };
  }
  for (const input of targets) input.onchange = sync;
}

export function createCopyDialog(anchor, placement = "append") {
  const dialog = document.createElement("dialog");
  dialog.className = "block-matrix-dialog";
  dialog.innerHTML = '<form method="dialog"></form>';
  anchor[placement](dialog);
  const form = dialog.querySelector("form");
  let pendingAction = null;

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (event.submitter?.value === "confirm" && pendingAction) pendingAction();
    else dialog.close();
  });

  function show(title, body, submit, action, cancel = "Hủy") {
    pendingAction = action;
    form.innerHTML = `<h3>${escapeHtml(title)}</h3>${body}<div class="row">
      <button type="submit" class="secondary" value="cancel" autofocus>${submit ? escapeHtml(cancel) : "Đóng"}</button>
      ${submit ? `<button type="submit" value="confirm">${escapeHtml(submit)}</button>` : ""}
    </div>`;
    if (!dialog.open) dialog.showModal();
  }

  function showTargetPicker({ title, sourceHtml, targets, isClass = false, sameGrade = () => false, emptyMessage, onPick }) {
    const shortcuts = [
      isClass ? '<label><input type="checkbox" data-all-classes> Chọn tất cả các lớp</label>' : "",
      isClass && targets.some(sameGrade)
        ? '<label><input type="checkbox" data-same-grade> Chọn tất cả lớp cùng khối</label>' : "",
    ].filter(Boolean).join("");
    show(title, `${sourceHtml}
      ${shortcuts ? `<div class="row">${shortcuts}</div>` : ""}
      <ul class="copy-target-list">${targets.map(({ name }, index) => `<li><label>
        <input type="checkbox" data-target value="${index}"> ${escapeHtml(name)}
      </label></li>`).join("")}</ul>
      <p class="status" role="status"></p>`, "Xem trước", () => {
      const selected = [...form.querySelectorAll("[data-target]:checked")];
      if (!selected.length) {
        form.querySelector('[role="status"]').textContent = emptyMessage;
        return;
      }
      onPick(selected.map(({ value }) => targets[Number(value)]));
    });
    if (isClass) bindClassTargetSelection(form, "[data-target]", ({ value }) => sameGrade(targets[Number(value)]));
  }

  return { dialog, form, show, showTargetPicker, close: () => dialog.close() };
}

export function bindBusyCopy(wrap, { tables, table, idField, options, picker, onCopy }) {
  const button = wrap.querySelector("[data-copy-busy]");
  const modal = createCopyDialog(wrap);
  const isClass = table === "class_unavailable_slots";
  const sourceLabel = isClass ? "Lớp nguồn" : table === "subject_unavailable_slots" ? "Môn nguồn" : "Giáo viên nguồn";

  function buildPreview(source, selectedTargets) {
    const rows = tables[table] || [];
    const sourceKeys = new Set(rows.filter((row) => row[idField] === source).map(busySlotKey));
    const items = selectedTargets.map((target) => {
      const targetKeys = new Set(rows.filter((row) => row[idField] === target.id).map(busySlotKey));
      const identical = sourceKeys.size === targetKeys.size && [...sourceKeys].every((key) => targetKeys.has(key));
      if (identical) {
        return {
          id: target.id, name: target.name, kind: "skip", badge: "Bỏ qua",
          reason: sourceKeys.size
            ? `Đã có cùng cấu hình (${sourceKeys.size} tiết bị chặn)`
            : "Cả nguồn và đích đều chưa chặn tiết nào",
        };
      }
      if (sourceKeys.size === 0) {
        return {
          id: target.id, name: target.name, kind: "overwrite", badge: "Cập nhật",
          reason: `Xóa ${targetKeys.size} tiết bị chặn hiện có để khớp nguồn (0 tiết)`,
        };
      }
      if (targetKeys.size === 0) {
        return {
          id: target.id, name: target.name, kind: "add", badge: "Thêm",
          reason: `Thêm ${sourceKeys.size} tiết bị chặn`,
        };
      }
      return {
        id: target.id, name: target.name, kind: "overwrite", badge: "Ghi đè",
        reason: `Thay ${targetKeys.size} tiết hiện có bằng ${sourceKeys.size} tiết từ nguồn`,
      };
    });
    return { sourceCount: sourceKeys.size, items };
  }

  button.disabled = picker.options.length < 2;
  button.onclick = () => {
    const source = picker.value;
    const sourceOption = options.find(({ id }) => id === source);
    const targets = options.filter(({ id }) => id !== source);
    const sameGrade = (target) => Boolean(sourceOption.grade && target.grade === sourceOption.grade);

    modal.showTargetPicker({
      title: button.textContent,
      sourceHtml: `<p>${sourceLabel}: <strong>${escapeHtml(sourceOption.name)}</strong></p>`,
      targets,
      isClass,
      sameGrade,
      emptyMessage: "Hãy chọn ít nhất một đích.",
      onPick: (selectedTargets) => {
        const { sourceCount, items } = buildPreview(source, selectedTargets);
        const applicable = items.filter((item) => item.kind !== "skip");
        const skippedCount = items.length - applicable.length;
        const destinationIds = new Set(applicable.map((item) => item.id));
        modal.show(
          button.textContent,
          `<p>${sourceLabel}: <strong>${escapeHtml(sourceOption.name)}</strong> (${sourceCount} tiết bị chặn)</p>
          <p class="copy-preview-summary"><strong>${applicable.length}</strong> đích sẽ được cập nhật · <strong>${skippedCount}</strong> đích bỏ qua</p>
          ${renderCopyPreviewList(items)}`,
          applicable.length ? "Xác nhận sao chép" : "",
          () => {
            modal.close();
            const rows = tables[table] || [];
            const sourceRows = rows.filter((row) => row[idField] === source);
            tables[table] = rows.filter((row) => !destinationIds.has(row[idField]));
            for (const destination of destinationIds) {
              tables[table].push(...sourceRows.map((row) => ({ ...row, [idField]: destination })));
            }
            onCopy();
          },
        );
        modal.form.querySelector('[value="cancel"]').focus();
      },
    });
  };
}
