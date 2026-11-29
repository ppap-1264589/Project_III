import { escapeHtml } from "./helpers.js";

export function bindBusyCopy(wrap, { tables, table, idField, options, picker, onCopy }) {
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
    const sourceLabel = table === "Lop_Ban" ? "Lớp nguồn" : "Giáo viên nguồn";
    dialog.innerHTML = '<form method="dialog"></form>';
    const form = dialog.querySelector("form");

    function showStep(content, submit, action) {
      form.innerHTML = `<h3>${escapeHtml(button.textContent)}</h3>${content}
        <div class="row">
          <button type="submit" class="secondary" value="cancel" autofocus>Hủy</button>
          <button type="submit" value="confirm">${submit}</button>
        </div>`;
      form.onsubmit = (event) => {
        event.preventDefault();
        if (event.submitter?.value === "confirm") action();
        else dialog.close();
      };
    }

    const sourceSummary = `<p>${sourceLabel} <strong>${escapeHtml(sourceName)}</strong></p>`;
    showStep(`${sourceSummary}
        ${targets.some(sameGrade) ? '<label><input type="checkbox" data-same-grade> Chọn tất cả lớp cùng khối</label>' : ""}
        <ul>${targets.map(({ name }, index) => `<li><label>
          <input type="checkbox" data-target value="${index}"> ${escapeHtml(name)}
        </label></li>`).join("")}</ul>
        <p class="status" role="status"></p>`, "Xem trước", () => {
      const selected = [...form.querySelectorAll("[data-target]:checked")];
      if (!selected.length) {
        form.querySelector("[role=status]").textContent = "Hãy chọn ít nhất một đích.";
        return;
      }
      const destinationIds = new Set(selected.map(({ value }) => targets[value].id));
      const rows = tables[table] || [];
      const sourceRows = rows.filter((row) => row[idField] === source);
      const names = selected.map(({ value }) => escapeHtml(targets[value].name)).join(", ");
      showStep(`${sourceSummary}<p>Đích <strong>${names}</strong></p>
        <p>Sao chép ${sourceRows.length} tiết bị chặn. Cấu hình giờ bận tại các đích đã chọn sẽ bị ghi đè.</p>`,
      "Xác nhận sao chép", () => {
        tables[table] = rows.filter((row) => !destinationIds.has(row[idField]));
        for (const destination of destinationIds) {
          tables[table].push(...sourceRows.map((row) => ({ ...row, [idField]: destination })));
        }
        dialog.close();
        onCopy();
      });
      form.querySelector('[value="cancel"]').focus();
    });
    const gradePicker = form.querySelector("[data-same-grade]");
    if (gradePicker) {
      const gradeTargets = [...form.querySelectorAll("[data-target]")].filter(({ value }) => sameGrade(targets[value]));
      gradePicker.onchange = () => {
        for (const input of gradeTargets) input.checked = gradePicker.checked;
      };
      form.onchange = (event) => {
        if (!gradeTargets.includes(event.target)) return;
        gradePicker.checked = gradeTargets.every((input) => input.checked);
        gradePicker.indeterminate = !gradePicker.checked && gradeTargets.some((input) => input.checked);
      };
    }
    dialog.showModal();
  };
}
