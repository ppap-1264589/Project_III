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
  return `<ul class="copy-preview-list">${items.map(({ name, kind, badge, reason }) => `
    <li class="copy-preview-item is-${kind}">
      <span class="copy-preview-target">${escapeHtml(name)}</span>
      <span class="copy-preview-outcome">
        <span class="copy-preview-badge is-${kind}">${escapeHtml(badge)}</span>
        <span>${escapeHtml(reason)}</span>
      </span>
    </li>`).join("")}</ul>`;
}

export function bindBusyCopy(wrap, { tables, table, idField, options, picker, onCopy }) {
  bindConfigurationCopy(wrap, {
    options, picker, isClass: table === "Lop_Ban",
    sourceLabel: table === "Lop_Ban" ? "Lớp nguồn" : table === "Mon_Ban" ? "Môn nguồn" : "Giáo viên nguồn",
    preview: (source, selectedTargets) => {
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
    },
    onCopy: (source, destinationIds) => {
      const rows = tables[table] || [];
      const sourceRows = rows.filter((row) => row[idField] === source);
      tables[table] = rows.filter((row) => !destinationIds.has(row[idField]));
      for (const destination of destinationIds) {
        tables[table].push(...sourceRows.map((row) => ({ ...row, [idField]: destination })));
      }
      onCopy();
    },
  });
}

export function bindClassTargetSelection(form, targetSelector, sameGrade) {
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

export function bindConfigurationCopy(wrap, { options, picker, isClass, sourceLabel, preview, onCopy }) {
  const button = wrap.querySelector("[data-copy-busy]");
  const dialog = document.createElement("dialog");
  dialog.className = "block-matrix-dialog";
  wrap.append(dialog);
  button.disabled = picker.options.length < 2;
  button.onclick = () => {
    const source = picker.value;
    const sourceOption = options.find(({ id }) => id === source);
    const sourceName = sourceOption.name;
    const targets = options.filter(({ id }) => id !== source);
    const sameGrade = (target) => sourceOption.grade && target.grade === sourceOption.grade;
    dialog.innerHTML = '<form method="dialog"></form>';
    const form = dialog.querySelector("form");

    function showStep(content, submit, action) {
      form.innerHTML = `<h3>${escapeHtml(button.textContent)}</h3>${content}
        <div class="row">
          <button type="submit" class="secondary" value="cancel" autofocus>${submit ? "Hủy" : "Đóng"}</button>
          ${submit ? `<button type="submit" value="confirm">${submit}</button>` : ""}
        </div>`;
      form.onsubmit = (event) => {
        event.preventDefault();
        if (event.submitter?.value === "confirm" && action) action();
        else dialog.close();
      };
    }

    const sourceSummary = `<p>${sourceLabel}: <strong>${escapeHtml(sourceName)}</strong></p>`;
    const shortcuts = [
      isClass ? '<label><input type="checkbox" data-all-classes> Chọn tất cả các lớp</label>' : "",
      targets.some(sameGrade) ? '<label><input type="checkbox" data-same-grade> Chọn tất cả lớp cùng khối</label>' : "",
    ].filter(Boolean).join("");
    showStep(`${sourceSummary}
        ${shortcuts ? `<div class="row">${shortcuts}</div>` : ""}
        <ul class="copy-target-list">${targets.map(({ name }, index) => `<li><label>
          <input type="checkbox" data-target value="${index}"> ${escapeHtml(name)}
        </label></li>`).join("")}</ul>
        <p class="status" role="status"></p>`, "Xem trước", () => {
      const selected = [...form.querySelectorAll("[data-target]:checked")];
      if (!selected.length) {
        form.querySelector("[role=status]").textContent = "Hãy chọn ít nhất một đích.";
        return;
      }
      const selectedTargets = selected.map(({ value }) => targets[value]);
      const { sourceCount, items } = preview(source, selectedTargets);
      const applicable = items.filter((item) => item.kind !== "skip");
      const skippedCount = items.length - applicable.length;
      const destinationIds = new Set(applicable.map((item) => item.id));
      showStep(
        `<p>${sourceLabel}: <strong>${escapeHtml(sourceName)}</strong> (${sourceCount} tiết bị chặn)</p>
        <p class="copy-preview-summary"><strong>${applicable.length}</strong> đích sẽ được cập nhật · <strong>${skippedCount}</strong> đích bỏ qua</p>
        ${renderCopyPreviewList(items)}`,
        applicable.length ? "Xác nhận sao chép" : "",
        () => {
          dialog.close();
          onCopy(source, destinationIds);
        },
      );
      form.querySelector('[value="cancel"]').focus();
    });
    if (isClass) bindClassTargetSelection(form, "[data-target]", ({ value }) => sameGrade(targets[value]));
    dialog.showModal();
  };
}
