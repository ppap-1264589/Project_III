export const DAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy"];
export const DAY_START = 360, DAY_END = 1080, NOON = 720, STEP = 5, PPM = 1.2;
export const LESSON = "Tiết học", ACTIVITY = "Hoạt động";
export const DEFAULT_DURATION = { [LESSON]: 45, [ACTIVITY]: 15 };
export const typeLabel = (type) => type === LESSON ? LESSON : "Truy bài";
export const typeClass = (type) => type === LESSON ? "lesson" : "activity";
export const snap = (minute) => Math.round(minute / STEP) * STEP;
export const timeTop = (minute) => (minute - DAY_START) * PPM;

export function toMin(value) {
  const [hour, minute] = String(value || "").split(":").map(Number);
  return (hour || 0) * 60 + (minute || 0);
}

export function toHHMM(minute) {
  const hour = String(Math.floor(minute / 60)).padStart(2, "0");
  return hour + ":" + String(minute % 60).padStart(2, "0");
}

export const timeRange = (block) => toHHMM(block.start) + "–" + toHHMM(block.start + block.dur);

export function blockFromRow(row, uid) {
  const type = row.slot_type === ACTIVITY ? ACTIVITY : LESSON;
  return {
    uid, type, day: row.weekday, start: toMin(row.start_time),
    dur: Number(row.duration_minutes) || DEFAULT_DURATION[type],
  };
}

export function numbering(blocks, days) {
  const info = new Map();
  for (const day of days) {
    const dayBlocks = blocks.filter((block) => block.day === day).sort((a, b) => a.start - b.start);
    const sessions = [
      ["Sáng", dayBlocks.filter((block) => block.start < NOON)],
      ["Chiều", dayBlocks.filter((block) => block.start >= NOON)],
    ];
    for (const [session, list] of sessions) {
      // Truy bài có mã riêng và không chiếm số tiết học.
      const numbers = { [LESSON]: 0, [ACTIVITY]: 0 };
      list.forEach((block, index) => {
        info.set(block.uid, { session, number: ++numbers[block.type], next: list[index + 1] });
      });
    }
  }
  return info;
}

export function blockTitle(block, info) {
  return block.type === LESSON ? "Tiết " + info.number : "Truy bài";
}

export function toRows(blocks, days) {
  const info = numbering(blocks, days);
  const rows = [];
  days.forEach((day, dayIndex) => {
    for (const block of blocks.filter((item) => item.day === day).sort((a, b) => a.start - b.start)) {
      const { session, number, next } = info.get(block.uid);
      const sessionCode = session === "Sáng" ? "S" : "C";
      const typeCode = block.type === LESSON ? "T" : "HD";
      rows.push({
        time_slot_id: `T${dayIndex + 2}-${sessionCode}-${typeCode}${number}`,
        weekday: day, session, period_number: number,
        start_time: toHHMM(block.start), duration_minutes: block.dur,
        break_after_minutes: next ? Math.max(0, next.start - block.start - block.dur) : 0,
        slot_type: block.type,
      });
    }
  });
  return rows;
}

export function placementError(candidates, existing, movingIds = new Set()) {
  if (candidates.some((block) => block.start < DAY_START || block.start + block.dur > DAY_END)) {
    return "Thời gian phải nằm trong khoảng 06:00–18:00.";
  }
  const occupied = existing.filter((block) => !movingIds.has(block.uid));
  for (const candidate of candidates) {
    if (occupied.some((block) => block.day === candidate.day &&
        candidate.start < block.start + block.dur && block.start < candidate.start + candidate.dur)) {
      return "Vị trí này chồng lên hoạt động khác.";
    }
    occupied.push(candidate);
  }
  return "";
}

export const busySlotKey = (row) => [row.weekday, row.session, Number(row.period_number)].join("|");
