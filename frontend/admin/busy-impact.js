import { escapeHtml, formatTeacherLabel } from "./helpers.js";
import { busySlotKey } from "./time-slot-data.js";

function keysByOwner(rows, idField) {
  const map = new Map();
  for (const row of rows || []) {
    const id = row[idField];
    if (!id) continue;
    if (!map.has(id)) map.set(id, new Set());
    map.get(id).add(busySlotKey(row));
  }
  return map;
}

const emptySet = new Set();
const setOf = (map, id) => map.get(id) || emptySet;

function allowsClass(gvRow, classId) {
  const allowed = Array.isArray(gvRow.lop_ids) ? gvRow.lop_ids : [];
  return allowed.length === 0 || allowed.includes(classId);
}

function pushSection(sections, title, tone, items) {
  if (items.length) sections.push({ title, tone, items });
}

function partitionByBusy(ids, busyMap, key, nameMap) {
  const open = [];
  const blocked = [];
  for (const id of ids) {
    (setOf(busyMap, id).has(key) ? blocked : open).push(nameMap.get(id));
  }
  return { open, blocked };
}

function indirectHeadline(allA, allB, messages) {
  if (allA && allB) return messages.both;
  if (allA) return messages.onlyA;
  if (allB) return messages.onlyB;
  return messages.mixed;
}

function fillUniformDetails(allKeys, details, headline) {
  for (const key of allKeys) details.set(key, { headline, sections: [] });
}

function countAvailability(allKeys, direct, indirect, sourceLabel) {
  let open = 0;
  let indirectOnly = 0;
  for (const key of allKeys) {
    if (direct.has(key)) continue;
    if (indirect.has(key)) indirectOnly++;
    else open++;
  }
  const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng ${sourceLabel})` : "";
  return { open, indirectOnly, suffix };
}

function openSlotsForDemand(allKeys, classBlocked, subjectBlocked, teacherIds, teacherBusy) {
  return allKeys.filter((k) =>
    !classBlocked.has(k)
    && !subjectBlocked.has(k)
    && (!teacherIds.length || teacherIds.some((tid) => !setOf(teacherBusy, tid).has(k))),
  ).length;
}

function teacherPairs(teacherId, demands, gvMon, className, subjectName) {
  const myRules = gvMon.filter((r) => r.giao_vien_id === teacherId && subjectName.has(r.mon_id));
  if (!myRules.length) return { myRules, pairs: [] };
  const pairs = [];
  for (const d of demands) {
    if (!className.has(d.lop_id) || !subjectName.has(d.mon_id)) continue;
    if (myRules.some((r) => r.mon_id === d.mon_id && allowsClass(r, d.lop_id))) {
      pairs.push(d);
    }
  }
  return { myRules, pairs };
}

function teacherOpenSlotCount(
  teacherId, allKeys, teacherBusy, classBusy, subjectBusy, demands, gvMon, className, subjectName,
) {
  const tDirect = setOf(teacherBusy, teacherId);
  const { myRules, pairs } = teacherPairs(teacherId, demands, gvMon, className, subjectName);
  if (pairs.length) {
    return allKeys.filter((k) => !tDirect.has(k) && pairs.some(
      (p) => !setOf(classBusy, p.lop_id).has(k) && !setOf(subjectBusy, p.mon_id).has(k),
    )).length;
  }
  if (myRules.length) {
    const subjectIds = [...new Set(myRules.map((r) => r.mon_id))];
    return allKeys.filter((k) => !tDirect.has(k) && subjectIds.some((sid) => !setOf(subjectBusy, sid).has(k))).length;
  }
  return allKeys.filter((k) => !tDirect.has(k)).length;
}

function computeTeacherImpact(ctx, entityId, minWeek) {
  const { allKeys, teacherBusy, classBusy, subjectBusy, subjectName, className, demands, gvMon } = ctx;
  const direct = setOf(teacherBusy, entityId);
  const { myRules, pairs } = teacherPairs(entityId, demands, gvMon, className, subjectName);
  const mySubjects = [...new Set(myRules.map((r) => r.mon_id))];
  const indirect = new Map();
  const partial = new Map();
  const details = new Map();
  const warnings = [];

  if (pairs.length) {
    const pairSubjectIds = [...new Set(pairs.map((p) => p.mon_id))];
    const pairClassIds = [...new Set(pairs.map((p) => p.lop_id))];
    for (const key of allKeys) {
      const openPairs = pairs.filter(
        (p) => !setOf(classBusy, p.lop_id).has(key) && !setOf(subjectBusy, p.mon_id).has(key),
      );
      const openSubNames = [...new Set(openPairs.map((p) => subjectName.get(p.mon_id)))];
      const subjects = partitionByBusy(pairSubjectIds, subjectBusy, key, subjectName);
      const classes = partitionByBusy(pairClassIds, classBusy, key, className);

      const sections = [];
      pushSection(sections, `Môn có thể dạy (${openSubNames.length}/${pairSubjectIds.length})`, "ok", openSubNames);
      pushSection(sections, `Môn bị cấm ở bảng Môn (${subjects.blocked.length}/${pairSubjectIds.length})`, "warn", subjects.blocked);
      pushSection(sections, `Lớp phụ trách đang mở (${classes.open.length}/${pairClassIds.length})`, "ok", classes.open);
      pushSection(sections, `Lớp phụ trách đang nghỉ ở bảng Lớp (${classes.blocked.length}/${pairClassIds.length})`, "warn", classes.blocked);

      let headline = `Mở hoàn toàn (${openPairs.length}/${pairs.length} cặp lớp–môn sẵn sàng).`;
      if (!openPairs.length) {
        headline = indirectHeadline(
          pairs.every((p) => setOf(classBusy, p.lop_id).has(key)),
          pairs.every((p) => setOf(subjectBusy, p.mon_id).has(key)),
          {
            both: "Mọi lớp và môn giáo viên phụ trách đều bị khóa ở tiết này (từ bảng Lớp và Môn).",
            onlyA: "Mọi lớp giáo viên phụ trách đều không học tiết này (từ Giờ lớp không thể học).",
            onlyB: pairSubjectIds.length === 1
              ? `Môn ${subjectName.get(pairSubjectIds[0])} không tổ chức tiết này (từ Giờ môn không thể tổ chức).`
              : "Mọi môn giáo viên dạy đều không tổ chức tiết này (từ Giờ môn không thể tổ chức).",
            mixed: "Không còn cặp lớp–môn nào giáo viên phụ trách mở ở tiết này (kết hợp từ bảng Lớp và Môn).",
          },
        );
        indirect.set(key, headline);
      } else if (openPairs.length < pairs.length) {
        headline = `Hạn chế một phần: còn ${openPairs.length}/${pairs.length} cặp lớp–môn có thể dạy.`;
        partial.set(key, headline);
      }
      details.set(key, { headline, sections });
    }
  } else if (mySubjects.length) {
    for (const key of allKeys) {
      const subjects = partitionByBusy(mySubjects, subjectBusy, key, subjectName);
      const sections = [];
      pushSection(sections, `Môn có thể dạy (${subjects.open.length}/${mySubjects.length})`, "ok", subjects.open);
      pushSection(sections, `Môn bị cấm ở bảng Môn (${subjects.blocked.length}/${mySubjects.length})`, "warn", subjects.blocked);

      let headline = "Mở hoàn toàn (chưa có nhu cầu lớp–môn cụ thể cho giáo viên này).";
      if (!subjects.open.length) {
        headline = mySubjects.length === 1
          ? `Môn ${subjectName.get(mySubjects[0])} không tổ chức tiết này (từ Giờ môn không thể tổ chức).`
          : "Mọi môn giáo viên dạy đều không tổ chức tiết này (từ Giờ môn không thể tổ chức).";
        indirect.set(key, headline);
      } else if (subjects.blocked.length) {
        headline = `Hạn chế một phần: còn ${subjects.open.length}/${mySubjects.length} môn có thể dạy.`;
        partial.set(key, headline);
      }
      details.set(key, { headline, sections });
    }
  } else {
    fillUniformDetails(allKeys, details, "Giáo viên chưa được khai báo môn phụ trách trong bảng GV_Mon.");
  }

  const { open, suffix } = countAvailability(allKeys, direct, indirect, "Lớp/Môn");
  const summary = minWeek > 0
    ? `Tối thiểu ${minWeek} tiết/tuần · còn ${open}/${allKeys.length} tiết có thể dạy${suffix}.`
    : `Còn ${open}/${allKeys.length} tiết có thể dạy${suffix}.`;
  if (minWeek > 0 && open < minWeek) {
    warnings.push(`Không đủ khung giờ thực tế để đạt mức tối thiểu ${minWeek} tiết/tuần (chỉ còn ${open} tiết mở).`);
  }
  return { summary, warnings, indirect, partial, details };
}

function computeClassImpact(ctx, entityId) {
  const { allKeys, teacherBusy, classBusy, subjectBusy, subjectName, teacherLabel, demands, gvMon } = ctx;
  const direct = setOf(classBusy, entityId);
  const myDemands = demands.filter((r) => r.lop_id === entityId && subjectName.has(r.mon_id));
  const totalNeeded = myDemands.reduce((sum, r) => sum + Number(r.so_tiet_tuan), 0);
  const demandInfo = myDemands.map((demand) => ({
    demand,
    teachers: gvMon
      .filter((r) => r.mon_id === demand.mon_id && teacherLabel.has(r.giao_vien_id) && allowsClass(r, entityId))
      .map((r) => r.giao_vien_id),
  }));
  const indirect = new Map();
  const partial = new Map();
  const details = new Map();
  const warnings = [];

  if (demandInfo.length) {
    for (const key of allKeys) {
      const openItems = [];
      const blockedBySubject = [];
      const blockedByTeachers = [];
      for (const { demand, teachers } of demandInfo) {
        const name = subjectName.get(demand.mon_id);
        const subOff = setOf(subjectBusy, demand.mon_id).has(key);
        const allTeachersOff = teachers.length > 0 && teachers.every((tid) => setOf(teacherBusy, tid).has(key));
        if (!subOff && !allTeachersOff) {
          openItems.push(name);
        } else {
          if (subOff) blockedBySubject.push(name);
          if (allTeachersOff) blockedByTeachers.push(name);
        }
      }
      const sections = [];
      pushSection(sections, `Môn có thể xếp (${openItems.length}/${demandInfo.length})`, "ok", openItems);
      pushSection(sections, `Bị cấm ở bảng Môn (${blockedBySubject.length})`, "warn", blockedBySubject);
      pushSection(sections, `Toàn bộ GV dạy môn đều bận (${blockedByTeachers.length})`, "warn", blockedByTeachers);

      let headline = `Mở hoàn toàn (${openItems.length}/${demandInfo.length} môn của lớp đều xếp được).`;
      if (!openItems.length) {
        headline = indirectHeadline(
          blockedBySubject.length === demandInfo.length,
          blockedByTeachers.length === demandInfo.length,
          {
            both: "Mọi môn lớp cần học đều bị cấm và toàn bộ giáo viên đều bận ở tiết này (từ bảng Môn và Giáo viên).",
            onlyA: "Mọi môn lớp cần học đều bị cấm ở tiết này (từ Giờ môn không thể tổ chức).",
            onlyB: "Toàn bộ giáo viên dạy các môn của lớp đều đang bận ở tiết này (từ Giờ giáo viên không thể dạy).",
            mixed: "Không còn môn nào của lớp có thể học ở tiết này (kết hợp từ bảng Môn và Giáo viên).",
          },
        );
        indirect.set(key, headline);
      } else if (openItems.length < demandInfo.length) {
        headline = `Hạn chế một phần: còn ${openItems.length}/${demandInfo.length} môn có thể xếp ở tiết này.`;
        partial.set(key, headline);
      }
      details.set(key, { headline, sections });
    }
  } else {
    fillUniformDetails(allKeys, details, "Lớp này chưa có nhu cầu tiết học trong bảng NhuCau.");
  }

  const { open, suffix } = countAvailability(allKeys, direct, indirect, "Môn/Giáo viên");
  let summary = `Còn ${open}/${allKeys.length} tiết mở (chưa có nhu cầu tiết học cho lớp này).`;
  if (totalNeeded > 0) {
    const diff = open - totalNeeded;
    summary = `Cần ${totalNeeded} tiết/tuần · còn ${open}/${allKeys.length} tiết mở (${diff >= 0 ? `dư ${diff}` : `thiếu ${-diff}`} tiết)${suffix}.`;
    if (diff < 0) {
      warnings.push(`Lớp thiếu ${-diff} khung giờ so với tổng nhu cầu ${totalNeeded} tiết/tuần — sẽ không thể xếp lịch.`);
    }
  }

  for (const { demand, teachers } of demandInfo) {
    const need = Number(demand.so_tiet_tuan);
    const openForSub = openSlotsForDemand(allKeys, direct, setOf(subjectBusy, demand.mon_id), teachers, teacherBusy);
    if (openForSub < need) {
      warnings.push(`Môn ${subjectName.get(demand.mon_id)} cần ${need} tiết/tuần nhưng sau khi gộp giờ bận liên quan chỉ còn ${openForSub} tiết mở.`);
    }
  }
  return { summary, warnings, indirect, partial, details };
}

function computeSubjectImpact(ctx, entityId, minWeek) {
  const { allKeys, teacherBusy, classBusy, subjectBusy, subjectName, className, teacherLabel, demands, gvMon } = ctx;
  const direct = setOf(subjectBusy, entityId);
  const subDemands = demands.filter((r) => r.mon_id === entityId && className.has(r.lop_id));
  const subTeachers = gvMon.filter((r) => r.mon_id === entityId && teacherLabel.has(r.giao_vien_id));
  const validPairs = [];
  for (const d of subDemands) {
    for (const t of subTeachers) {
      if (allowsClass(t, d.lop_id)) validPairs.push({ classId: d.lop_id, teacherId: t.giao_vien_id });
    }
  }

  const teacherIds = [...new Set((validPairs.length ? validPairs.map((p) => p.teacherId) : subTeachers.map((t) => t.giao_vien_id)))];
  const classIds = [...new Set((validPairs.length ? validPairs.map((p) => p.classId) : subDemands.map((d) => d.lop_id)))];
  const indirect = new Map();
  const partial = new Map();
  const details = new Map();
  const warnings = [];

  for (const key of allKeys) {
    const teachers = partitionByBusy(teacherIds, teacherBusy, key, teacherLabel);
    const classes = partitionByBusy(classIds, classBusy, key, className);

    const sections = [];
    pushSection(sections, `Giáo viên rảnh (${teachers.open.length}/${teacherIds.length})`, "ok", teachers.open);
    pushSection(sections, `Giáo viên bận ở bảng Giáo viên (${teachers.blocked.length}/${teacherIds.length})`, "warn", teachers.blocked);
    pushSection(sections, `Lớp đang mở (${classes.open.length}/${classIds.length})`, "ok", classes.open);
    pushSection(sections, `Lớp đang nghỉ ở bảng Lớp (${classes.blocked.length}/${classIds.length})`, "warn", classes.blocked);

    let headline = "Mở hoàn toàn (toàn bộ lớp và giáo viên liên quan đều rảnh).";
    if (validPairs.length) {
      const openPairs = validPairs.filter(
        ({ classId, teacherId }) => !setOf(classBusy, classId).has(key) && !setOf(teacherBusy, teacherId).has(key),
      );
      if (!openPairs.length) {
        headline = indirectHeadline(
          teachers.blocked.length === teacherIds.length,
          classes.blocked.length === classIds.length,
          {
            both: "Toàn bộ giáo viên dạy môn này đang bận và mọi lớp học môn này đều bận (từ bảng Giáo viên và Lớp).",
            onlyA: "Toàn bộ giáo viên dạy môn này đang bận (từ Giờ giáo viên không thể dạy).",
            onlyB: "Mọi lớp học môn này đều không học tiết này (từ Giờ lớp không thể học).",
            mixed: "Không còn cặp lớp–giáo viên nào cùng rảnh cho môn này (kết hợp từ bảng Lớp và Giáo viên).",
          },
        );
        indirect.set(key, headline);
      } else if (openPairs.length < validPairs.length) {
        headline = `Hạn chế một phần: còn ${teachers.open.length}/${teacherIds.length} GV rảnh · ${classes.open.length}/${classIds.length} lớp mở.`;
        partial.set(key, headline);
      }
    } else {
      const reasons = [];
      if (teacherIds.length && !teachers.open.length) {
        reasons.push("Toàn bộ giáo viên dạy môn này đang bận (từ Giờ giáo viên không thể dạy).");
      }
      if (classIds.length && !classes.open.length) {
        reasons.push("Mọi lớp học môn này đều không học tiết này (từ Giờ lớp không thể học).");
      }
      if (reasons.length) {
        headline = reasons.join(" ");
        indirect.set(key, headline);
      } else if (teachers.blocked.length || classes.blocked.length) {
        headline = "Hạn chế một phần do có giáo viên hoặc lớp bận ở tiết này.";
        partial.set(key, headline);
      }
    }
    details.set(key, { headline, sections });
  }

  const { open, suffix } = countAvailability(allKeys, direct, indirect, "Lớp/Giáo viên");
  const maxNeed = subDemands.reduce((m, d) => Math.max(m, Number(d.so_tiet_tuan)), 0);
  const summary = `${subDemands.length} lớp học${maxNeed ? ` (nhiều nhất ${maxNeed} tiết/tuần/lớp)` : ""} · ${subTeachers.length} giáo viên dạy · còn ${open}/${allKeys.length} tiết mở${suffix}.`;

  for (const d of subDemands) {
    const need = Number(d.so_tiet_tuan);
    const eligible = subTeachers.filter((t) => allowsClass(t, d.lop_id)).map((t) => t.giao_vien_id);
    const openForClass = openSlotsForDemand(allKeys, setOf(classBusy, d.lop_id), direct, eligible, teacherBusy);
    if (openForClass < need) {
      warnings.push(`Lớp ${className.get(d.lop_id)} cần ${need} tiết/tuần nhưng sau khi gộp giờ bận liên quan chỉ còn ${openForClass} tiết mở.`);
    }
  }
  if (minWeek > 0) {
    for (const t of subTeachers) {
      const tid = t.giao_vien_id;
      const tOpen = teacherOpenSlotCount(
        tid, allKeys, teacherBusy, classBusy, subjectBusy, demands, gvMon, className, subjectName,
      );
      if (tOpen < minWeek) {
        warnings.push(`${teacherLabel.get(tid)} chỉ còn ${tOpen} tiết thực tế có thể dạy (thấp hơn mức tối thiểu ${minWeek} tiết/tuần).`);
      }
    }
  }
  return { summary, warnings, indirect, partial, details };
}

function computeImpact(mode, entityId, tables, lessons, minWeek) {
  const ctx = {
    allKeys: lessons.map(busySlotKey),
    teacherBusy: keysByOwner(tables.GV_Ban, "giao_vien_id"),
    classBusy: keysByOwner(tables.Lop_Ban, "lop_id"),
    subjectBusy: keysByOwner(tables.Mon_Ban, "mon_id"),
    subjectName: new Map((tables.Mon || []).map((r) => [r.mon_id, r.ten_mon || r.mon_id])),
    className: new Map((tables.Lop || []).map((r) => [r.lop_id, r.ten_lop || r.lop_id])),
    teacherLabel: new Map((tables.GiaoVien || []).map((r) => [
      r.giao_vien_id, formatTeacherLabel(r.giao_vien_id, r.ten_hien_thi),
    ])),
    demands: (tables.NhuCau || []).filter((r) => Number(r.so_tiet_tuan) > 0),
    gvMon: tables.GV_Mon || [],
  };
  if (mode === "teacher") return computeTeacherImpact(ctx, entityId, minWeek);
  if (mode === "class") return computeClassImpact(ctx, entityId);
  if (mode === "subject") return computeSubjectImpact(ctx, entityId, minWeek);
  return { summary: "", warnings: [], indirect: new Map(), partial: new Map(), details: new Map() };
}

export function applyBusyImpact(board, panel, mode, entityId, tables, lessons, minWeek = 0) {
  const { summary, warnings, indirect, partial, details } = computeImpact(mode, entityId, tables, lessons, minWeek);
  if (panel) {
    const shown = warnings.slice(0, 6);
    const extra = warnings.length - shown.length;
    let html = `<div class="busy-impact-summary">${escapeHtml(summary)}</div>`;
    if (shown.length) {
      html += '<ul class="busy-impact-warnings">' +
        shown.map((msg) => `<li>${escapeHtml(msg)}</li>`).join("") +
        (extra > 0 ? `<li>…và ${extra} cảnh báo khác.</li>` : "") +
        "</ul>";
    }
    html += '<div class="busy-legend muted">' +
      '<span><i class="busy-swatch is-open"></i>Mở hoàn toàn</span>' +
      '<span><i class="busy-swatch is-partial"></i>Hạn chế một phần</span>' +
      '<span><i class="busy-swatch is-indirect"></i>Khóa gián tiếp (!)</span>' +
      '<span><i class="busy-swatch is-blocked"></i>Đã cấm (X)</span>' +
      "</div>";
    panel.className = warnings.length ? "busy-impact status bad" : "busy-impact status";
    panel.innerHTML = html;
  }

  if (board) {
    const setFlag = (el, key, on) => {
      if (on) el.dataset[key] = "true";
      else delete el.dataset[key];
    };
    for (const cell of board.querySelectorAll("[data-busy-key]")) {
      const key = cell.dataset.busyKey;
      const isIndirect = indirect.has(key);
      const isPartial = !isIndirect && partial.has(key);
      const isLocked = isIndirect && cell.getAttribute("aria-pressed") !== "true";
      setFlag(cell, "indirectBusy", isIndirect);
      setFlag(cell, "partialBusy", isPartial);
      setFlag(cell, "indirectLocked", isLocked);
      if (isLocked) cell.setAttribute("aria-disabled", "true");
      else cell.removeAttribute("aria-disabled");
      cell.title = "Bấm chuột trái để xem chi tiết · Bấm đúp để cấm/bỏ cấm nhanh";
    }
  }

  return { indirect, partial, details };
}
