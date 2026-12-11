import { escapeHtml } from "./helpers.js";
import { minuteAt, startSlotDrag, drawDragPreview } from "./time-slot-drag.js";
import { renderWeeklyTimeline, timelineDays } from "./weekly-timeline.js";
import {
  DAYS, DAY_START, DAY_END, STEP, PPM, LESSON, ACTIVITY, DEFAULT_DURATION,
  blockFromRow, blockTitle, busySlotKey, numbering, placementError, snap, timeTop, timeRange,
  toHHMM, toMin, toRows, typeClass, typeLabel,
} from "./time-slot-data.js";

const TYPES = [LESSON, ACTIVITY];
const durations = { ...DEFAULT_DURATION };
let tool = LESSON;

function blockOptions(block) {
  return TYPES.map((type) =>
    `<option value="${type}"${block.type === type ? " selected" : ""}>${typeLabel(type)}</option>`
  ).join("");
}

function showPopup(popup, x, y) {
  popup.hidden = false;
  const left = Math.max(4, Math.min(x, document.documentElement.clientWidth - popup.offsetWidth - 4));
  const top = Math.max(4, Math.min(y, document.documentElement.clientHeight - popup.offsetHeight - 4));
  popup.style.left = left + "px";
  popup.style.top = top + "px";
}

export function renderTimeSlots(wrap, tables, onChange) {
  let uid = 0;
  let blocks = (tables.time_slots || []).filter((row) => String(row.weekday || "").trim()).map((row) => ({
    ...blockFromRow(row, ++uid),
    coord: row.slot_type === LESSON && row.session && row.period_number
      ? { weekday: row.weekday, session: row.session, period_number: Number(row.period_number) } : null,
  }));
  const days = timelineDays(blocks.map((block) => block.day));
  let prevKeys = new Set(blocks.filter((b) => b.coord).map((b) => busySlotKey(b.coord)));
  let selected = new Set();
  let message = "";

  const byUid = (element) => element && blocks.find((block) => block.uid === Number(element.dataset.uid));
  const dayOptions = (value) => days.map((day) =>
    `<option${day === value ? " selected" : ""}>${escapeHtml(day)}</option>`
  ).join("");

  function syncBusyTables() {
    const info = numbering(blocks, days);
    const remapped = new Map();
    const alive = new Set();
    const nextKeys = new Set();
    for (const block of blocks) {
      if (block.type !== LESSON) { block.coord = null; continue; }
      const { session, number } = info.get(block.uid);
      const next = { weekday: block.day, session, period_number: number };
      const nextKey = busySlotKey(next);
      nextKeys.add(nextKey);
      if (block.coord) {
        const oldKey = busySlotKey(block.coord);
        alive.add(oldKey);
        if (oldKey !== nextKey) remapped.set(oldKey, next);
      }
      block.coord = next;
    }
    const deleted = new Set([...prevKeys].filter((k) => !alive.has(k)));
    prevKeys = nextKeys;
    if (!remapped.size && !deleted.size) return "";
    let changed = 0;
    for (const [name, idCol] of [
      ["teacher_unavailable_slots", "teacher_id"],
      ["class_unavailable_slots", "class_id"],
      ["subject_unavailable_slots", "subject_id"],
    ]) {
      const seen = new Set();
      tables[name] = (tables[name] || []).flatMap((row) => {
        const key = busySlotKey(row);
        if (deleted.has(key)) { changed++; return []; }
        const target = remapped.get(key);
        const next = target ? { ...row, ...target } : row;
        if (target) changed++;
        const dedup = `${next[idCol]}|${busySlotKey(next)}`;
        if (seen.has(dedup)) return [];
        seen.add(dedup);
        return [next];
      });
    }
    return changed ? `Đã tự động cập nhật ${changed} mục giờ bận theo số tiết mới.` : "";
  }

  function commit(notice = "") {
    const syncNote = syncBusyTables();
    tables.time_slots = toRows(blocks, days);
    onChange();
    message = [notice, syncNote].filter(Boolean).join(" ");
    draw();
  }

  function boardHtml() {
    const info = numbering(blocks, days);
    return renderWeeklyTimeline(days, escapeHtml, (day) =>
      blocks.filter((block) => block.day === day).map((block) => `
        <div class="ts-block ${typeClass(block.type)}${block.dur < 25 ? " compact" : ""}${selected.has(block.uid) ? " selected" : ""}"
             data-uid="${block.uid}" style="top:${timeTop(block.start)}px;height:${block.dur * PPM}px">
          <div class="ts-handle top" data-handle="top"></div>
          <span class="ts-block-title">${escapeHtml(blockTitle(block, info.get(block.uid)))}</span>
          <small>${timeRange(block)}</small>
          <div class="ts-handle bottom" data-handle="bottom"></div>
        </div>`).join(""));
  }

  function draw() {
    const scroll = wrap.querySelector(".ts-scroll")?.scrollLeft ?? 0;
    const buttons = TYPES.map((type) => `<button type="button"
      class="ts-tool-btn ${typeClass(type)}${tool === type ? " active" : ""}"
      aria-pressed="${tool === type}" data-ts-tool="${type}">${typeLabel(type)}</button>`).join("");
    wrap.innerHTML = `
      <div class="ts-tools">${buttons}
        <label>Thời lượng <input id="tsDur" type="number" min="${STEP}" max="${DAY_END - DAY_START}"
          step="${STEP}" value="${durations[tool]}"> phút</label>
      </div>
      <p class="muted matrix-note">Bấm vùng trống để thêm. Ctrl+bấm để chọn từng ô.
        Kéo ô đã chọn để di chuyển. Giữ Ctrl khi bắt đầu kéo để sao chép.
        Bấm chuột phải để chỉnh sửa, sao chép hoặc xóa.</p>
      ${message ? `<div class="status warn" role="status">${escapeHtml(message)}</div>` : ""}
      ${boardHtml()}
      <div class="ts-hover" hidden></div>
      <div class="ts-context" hidden></div>`;
    wrap.querySelector(".ts-scroll").scrollLeft = scroll;
    bind();
  }

  function selectBlock(block, event) {
    if (event.ctrlKey || event.metaKey) {
      if (selected.has(block.uid)) selected.delete(block.uid);
      else selected.add(block.uid);
    } else {
      selected = new Set([block.uid]);
    }
  }

  function bind() {
    const board = wrap.querySelector(".ts-board");
    const hover = wrap.querySelector(".ts-hover");
    const menu = wrap.querySelector(".ts-context");
    const duration = wrap.querySelector("#tsDur");
    let dragging = false;

    duration.onchange = () => {
      durations[tool] = Math.min(DAY_END - DAY_START,
        Math.max(STEP, snap(Number(duration.value) || DEFAULT_DURATION[tool])));
      duration.value = durations[tool];
    };
    wrap.querySelectorAll("[data-ts-tool]").forEach((button) => {
      button.onclick = () => {
        tool = button.dataset.tsTool;
        draw();
      };
    });

    board.onpointermove = (event) => {
      const lane = event.target.closest(".ts-lane");
      if (!lane || dragging || !menu.hidden) {
        hover.hidden = true;
        return;
      }
      hover.textContent = toHHMM(minuteAt(lane, event.clientY));
      showPopup(hover, event.clientX + 12, event.clientY + 14);
    };
    board.onpointerleave = () => { hover.hidden = true; };

    board.onpointerdown = (event) => {
      const lane = event.target.closest(".ts-lane");
      if (!lane || event.button !== 0 || dragging) return;
      event.preventDefault();
      hover.hidden = true;
      if (!menu.hidden) {
        menu.hidden = true;
        return;
      }
      const block = byUid(event.target.closest(".ts-block"));
      const copying = Boolean(block && (event.ctrlKey || event.metaKey));
      if (block && !copying && !selected.has(block.uid)) selectBlock(block, event);
      let group = [];
      if (block) {
        group = selected.has(block.uid) ? blocks.filter((item) => selected.has(item.uid)) : [block];
      }
      const ignoredIds = new Set(copying ? [] : group.map((item) => item.uid));
      board.querySelectorAll(".ts-block").forEach((element) =>
        element.classList.toggle("selected", selected.has(Number(element.dataset.uid))));
      dragging = true;

      function check(candidates) {
        if (!candidates) return "Hãy thả trong bảng khung giờ.";
        if (candidates.some((item) => !item.day)) return "Một số hoạt động vượt ra ngoài các cột ngày.";
        return placementError(candidates, blocks, ignoredIds);
      }

      startSlotDrag(event, board, {
        lane, block, group, days, copying, duration: durations[tool], type: tool,
        onPreview(candidates) {
          drawDragPreview(board, candidates, check(candidates));
        },
        onCancel: draw,
        onDrop(candidates, moved) {
          if (block && !moved) {
            selectBlock(block, event);
            message = "";
            draw();
            return;
          }
          message = check(candidates);
          if (message) {
            draw();
            return;
          }
          if (copying) {
            const copies = candidates.map((item) => ({ ...item, uid: ++uid, coord: null }));
            blocks.push(...copies);
            selected = new Set(copies.map((item) => item.uid));
          } else if (block) {
            const movedBlocks = new Map(candidates.map((item) => [item.uid, item]));
            blocks = blocks.map((item) => movedBlocks.get(item.uid) ?? item);
          } else {
            const added = { ...candidates[0], uid: ++uid, coord: null };
            blocks.push(added);
            selected = new Set([added.uid]);
          }
          commit();
        },
      });
    };

    board.oncontextmenu = (event) => {
      const block = byUid(event.target.closest(".ts-block"));
      if (!block || dragging) return;
      event.preventDefault();
      hover.hidden = true;
      openContext(menu, block, event.clientX, event.clientY);
    };
  }

  function openContext(menu, block, x, y) {
    const deleteIds = selected.has(block.uid) ? new Set(selected) : new Set([block.uid]);
    const deleteCount = deleteIds.size;
    const deleteLabel = deleteCount === 1 ? "Xóa hoạt động" : `Xóa ${deleteCount} hoạt động đã chọn`;

    function show(html) {
      menu.innerHTML = html;
      showPopup(menu, x, y);
      menu.querySelector("button, select, input")?.focus({ preventScroll: true });
    }

    show(`
      <strong>${escapeHtml(block.day)} · ${timeRange(block)}</strong>
      <button type="button" class="secondary" data-action="edit">Chỉnh sửa hoạt động</button>
      <button type="button" class="secondary" data-action="copy">Sao chép hoạt động</button>
      <button type="button" class="danger" data-action="delete">${deleteLabel}</button>`);
    menu.onkeydown = (event) => {
      if (event.key === "Escape") menu.hidden = true;
    };
    menu.onclick = (event) => {
      const button = event.target.closest("[data-action]");
      const action = button?.dataset.action;
      if (action === "close") menu.hidden = true;
      if (action === "delete") {
        button.textContent = deleteCount === 1 ? "Chắc chắn xóa?" : `Chắc chắn xóa ${deleteCount} hoạt động?`;
        button.dataset.action = "confirm-delete";
        showPopup(menu, x, y);
      }
      if (action === "confirm-delete") {
        blocks = blocks.filter((item) => !deleteIds.has(item.uid));
        for (const id of deleteIds) selected.delete(id);
        commit();
      }
      if (action === "copy") {
        show(`
          <strong>Sao chép hoạt động lúc ${toHHMM(block.start)}</strong>
          <label>Từ ngày <select name="from">${dayOptions(block.day)}</select></label>
          <label>Đến ngày <select name="to">${dayOptions(DAYS[4])}</select></label>
          <p class="ts-context-error" role="status"></p>
          <button type="button" data-action="confirm-copy">Sao chép</button>
          <button type="button" class="secondary" data-action="close">Hủy</button>`);
      }
      if (action === "confirm-copy") {
        const from = menu.querySelector('[name="from"]').value;
        const to = menu.querySelector('[name="to"]').value;
        const fromIndex = days.indexOf(from);
        const toIndex = days.indexOf(to);
        const feedback = menu.querySelector(".ts-context-error");
        if (toIndex <= fromIndex) {
          feedback.textContent = "Ngày kết thúc phải đứng sau ngày nguồn.";
          return;
        }
        const source = blocks.find((item) => item.day === from && item.start === block.start);
        if (!source) {
          feedback.textContent = "Ngày nguồn không có hoạt động bắt đầu lúc " + toHHMM(block.start) + ".";
          return;
        }
        const copies = [];
        const skipped = [];
        for (const day of days.slice(fromIndex + 1, toIndex + 1)) {
          const copy = { ...source, day };
          const error = placementError([copy], blocks);
          if (error) {
            skipped.push(day + " (" + error + ")");
          } else {
            copies.push({ ...copy, uid: ++uid, coord: null });
          }
        }
        const notice = skipped.length ? "Bỏ qua " + skipped.join("; ") : "";
        if (!copies.length) {
          feedback.textContent = notice;
          return;
        }
        blocks.push(...copies);
        selected = new Set(copies.map((copy) => copy.uid));
        commit(notice);
      }
      if (action === "edit") {
        show(`
          <label>Loại <select name="type">${blockOptions(block)}</select></label>
          <label>Bắt đầu <input name="start" type="time" value="${toHHMM(block.start)}"></label>
          <label>Thời lượng <input name="duration" type="number" min="1" max="720" value="${block.dur}"> phút</label>
          <p class="ts-context-error" role="status"></p>
          <button type="button" data-action="confirm-edit">Áp dụng</button>
          <button type="button" class="secondary" data-action="close">Hủy</button>`);
      }
      if (action === "confirm-edit") {
        const value = (name) => menu.querySelector(`[name="${name}"]`).value;
        const edited = { ...block, type: value("type"), start: toMin(value("start")),
          dur: Number(value("duration")) };
        const error = Number.isInteger(edited.dur) && edited.dur > 0
          ? placementError([edited], blocks, new Set([block.uid])) : "Thời lượng phải là số nguyên dương.";
        if (error) {
          menu.querySelector(".ts-context-error").textContent = error;
          return;
        }
        Object.assign(block, edited);
        commit();
      }
    };
  }

  draw();
}
