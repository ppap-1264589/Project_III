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

function computeImpact(mode, entityId, tables, lessons, minWeek) {
  const allKeys = lessons.map(busySlotKey);
  const total = allKeys.length;
  const teacherBusy = keysByOwner(tables.GV_Ban, "giao_vien_id");
  const classBusy = keysByOwner(tables.Lop_Ban, "lop_id");
  const subjectBusy = keysByOwner(tables.Mon_Ban, "mon_id");
  const subjectName = new Map((tables.Mon || []).map((r) => [r.mon_id, r.ten_mon || r.mon_id]));
  const className = new Map((tables.Lop || []).map((r) => [r.lop_id, r.ten_lop || r.lop_id]));
  const teacherLabel = new Map((tables.GiaoVien || []).map((r) => [
    r.giao_vien_id, formatTeacherLabel(r.giao_vien_id, r.ten_hien_thi),
  ]));
  const demands = (tables.NhuCau || []).filter((r) => Number(r.so_tiet_tuan) > 0);
  const gvMon = tables.GV_Mon || [];
  const indirect = new Map();
  const partial = new Map();
  const details = new Map();
  const warnings = [];
  let summary = "";

  if (mode === "teacher") {
    const direct = setOf(teacherBusy, entityId);
    const { myRules, pairs } = teacherPairs(entityId, demands, gvMon, className, subjectName);
    const mySubjects = [...new Set(myRules.map((r) => r.mon_id))];
    const subjectNames = mySubjects.map((id) => subjectName.get(id));

    if (pairs.length) {
      const pairSubjectIds = [...new Set(pairs.map((p) => p.mon_id))];
      const pairClassIds = [...new Set(pairs.map((p) => p.lop_id))];
      for (const key of allKeys) {
        const openPairs = pairs.filter(
          (p) => !setOf(classBusy, p.lop_id).has(key) && !setOf(subjectBusy, p.mon_id).has(key),
        );
        const openSubNames = [...new Set(openPairs.map((p) => subjectName.get(p.mon_id)))];
        const blockedSubNames = pairSubjectIds
          .filter((sid) => setOf(subjectBusy, sid).has(key))
          .map((sid) => subjectName.get(sid));
        const openClassNames = pairClassIds
          .filter((cid) => !setOf(classBusy, cid).has(key))
          .map((cid) => className.get(cid));
        const blockedClassNames = pairClassIds
          .filter((cid) => setOf(classBusy, cid).has(key))
          .map((cid) => className.get(cid));

        const sections = [];
        if (openSubNames.length) {
          sections.push({ title: `Môn có thể dạy (${openSubNames.length}/${pairSubjectIds.length})`, tone: "ok", items: openSubNames });
        }
        if (blockedSubNames.length) {
          sections.push({ title: `Môn bị cấm ở bảng Môn (${blockedSubNames.length}/${pairSubjectIds.length})`, tone: "warn", items: blockedSubNames });
        }
        if (openClassNames.length) {
          sections.push({ title: `Lớp phụ trách đang mở (${openClassNames.length}/${pairClassIds.length})`, tone: "ok", items: openClassNames });
        }
        if (blockedClassNames.length) {
          sections.push({ title: `Lớp phụ trách đang nghỉ ở bảng Lớp (${blockedClassNames.length}/${pairClassIds.length})`, tone: "warn", items: blockedClassNames });
        }

        let headline = `Mở hoàn toàn (${openPairs.length}/${pairs.length} cặp lớp–môn sẵn sàng).`;
        if (!openPairs.length) {
          const allClassBlocked = pairs.every((p) => setOf(classBusy, p.lop_id).has(key));
          const allSubjectBlocked = pairs.every((p) => setOf(subjectBusy, p.mon_id).has(key));
          if (allClassBlocked && allSubjectBlocked) {
            headline = "Mọi lớp và môn giáo viên phụ trách đều bị khóa ở tiết này (từ bảng Lớp và Môn).";
          } else if (allClassBlocked) {
            headline = "Mọi lớp giáo viên phụ trách đều không học tiết này (từ Giờ lớp không thể học).";
          } else if (allSubjectBlocked) {
            headline = pairSubjectIds.length === 1
              ? `Môn ${subjectName.get(pairSubjectIds[0])} không tổ chức tiết này (từ Giờ môn không thể tổ chức).`
              : "Mọi môn giáo viên dạy đều không tổ chức tiết này (từ Giờ môn không thể tổ chức).";
          } else {
            headline = "Không còn cặp lớp–môn nào giáo viên phụ trách mở ở tiết này (kết hợp từ bảng Lớp và Môn).";
          }
          indirect.set(key, headline);
        } else if (openPairs.length < pairs.length) {
          headline = `Hạn chế một phần: còn ${openPairs.length}/${pairs.length} cặp lớp–môn có thể dạy.`;
          partial.set(key, headline);
        }
        details.set(key, { headline, sections });
      }
    } else if (mySubjects.length) {
      for (const key of allKeys) {
        const blocked = mySubjects.filter((sid) => setOf(subjectBusy, sid).has(key));
        const openIds = mySubjects.filter((sid) => !setOf(subjectBusy, sid).has(key));
        const sections = [];
        if (openIds.length) {
          sections.push({ title: `Môn có thể dạy (${openIds.length}/${mySubjects.length})`, tone: "ok", items: openIds.map((id) => subjectName.get(id)) });
        }
        if (blocked.length) {
          sections.push({ title: `Môn bị cấm ở bảng Môn (${blocked.length}/${mySubjects.length})`, tone: "warn", items: blocked.map((id) => subjectName.get(id)) });
        }
        let headline = "Mở hoàn toàn (chưa có nhu cầu lớp–môn cụ thể cho giáo viên này).";
        if (blocked.length === mySubjects.length) {
          headline = mySubjects.length === 1
            ? `Môn ${subjectNames[0]} không tổ chức tiết này (từ Giờ môn không thể tổ chức).`
            : "Mọi môn giáo viên dạy đều không tổ chức tiết này (từ Giờ môn không thể tổ chức).";
          indirect.set(key, headline);
        } else if (blocked.length > 0) {
          headline = `Hạn chế một phần: còn ${openIds.length}/${mySubjects.length} môn có thể dạy.`;
          partial.set(key, headline);
        }
        details.set(key, { headline, sections });
      }
    } else {
      for (const key of allKeys) {
        details.set(key, {
          headline: "Giáo viên chưa được khai báo môn phụ trách trong bảng GV_Mon.",
          sections: [],
        });
      }
    }

    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    const indirectOnly = allKeys.filter((k) => !direct.has(k) && indirect.has(k)).length;
    const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng Lớp/Môn)` : "";
    summary = minWeek > 0
      ? `Tối thiểu ${minWeek} tiết/tuần · còn ${open}/${total} tiết có thể dạy${suffix}.`
      : `Còn ${open}/${total} tiết có thể dạy${suffix}.`;
    if (minWeek > 0 && open < minWeek) {
      warnings.push(`Không đủ khung giờ thực tế để đạt mức tối thiểu ${minWeek} tiết/tuần (chỉ còn ${open} tiết mở).`);
    }
  } else if (mode === "class") {
    const direct = setOf(classBusy, entityId);
    const myDemands = demands.filter((r) => r.lop_id === entityId && subjectName.has(r.mon_id));
    const totalNeeded = myDemands.reduce((sum, r) => sum + Number(r.so_tiet_tuan), 0);
    const demandInfo = myDemands.map((d) => ({
      demand: d,
      teachers: gvMon
        .filter((r) => r.mon_id === d.mon_id && teacherLabel.has(r.giao_vien_id) && allowsClass(r, entityId))
        .map((r) => r.giao_vien_id),
    }));

    if (demandInfo.length) {
      for (const key of allKeys) {
        const openItems = [];
        const blockedBySubject = [];
        const blockedByTeachers = [];
        for (const item of demandInfo) {
          const { demand, teachers } = item;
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
        if (openItems.length) {
          sections.push({ title: `Môn có thể xếp (${openItems.length}/${demandInfo.length})`, tone: "ok", items: openItems });
        }
        if (blockedBySubject.length) {
          sections.push({ title: `Bị cấm ở bảng Môn (${blockedBySubject.length})`, tone: "warn", items: blockedBySubject });
        }
        if (blockedByTeachers.length) {
          sections.push({ title: `Toàn bộ GV dạy môn đều bận (${blockedByTeachers.length})`, tone: "warn", items: blockedByTeachers });
        }

        let headline = `Mở hoàn toàn (${openItems.length}/${demandInfo.length} môn của lớp đều xếp được).`;
        if (!openItems.length) {
          const allSubBlocked = blockedBySubject.length === demandInfo.length;
          const allTeacherBlocked = blockedByTeachers.length === demandInfo.length;
          if (allSubBlocked && allTeacherBlocked) {
            headline = "Mọi môn lớp cần học đều bị cấm và toàn bộ giáo viên đều bận ở tiết này (từ bảng Môn và Giáo viên).";
          } else if (allSubBlocked) {
            headline = "Mọi môn lớp cần học đều bị cấm ở tiết này (từ Giờ môn không thể tổ chức).";
          } else if (allTeacherBlocked) {
            headline = "Toàn bộ giáo viên dạy các môn của lớp đều đang bận ở tiết này (từ Giờ giáo viên không thể dạy).";
          } else {
            headline = "Không còn môn nào của lớp có thể học ở tiết này (kết hợp từ bảng Môn và Giáo viên).";
          }
          indirect.set(key, headline);
        } else if (openItems.length < demandInfo.length) {
          headline = `Hạn chế một phần: còn ${openItems.length}/${demandInfo.length} môn có thể xếp ở tiết này.`;
          partial.set(key, headline);
        }
        details.set(key, { headline, sections });
      }
    } else {
      for (const key of allKeys) {
        details.set(key, {
          headline: "Lớp này chưa có nhu cầu tiết học trong bảng NhuCau.",
          sections: [],
        });
      }
    }

    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    const indirectOnly = allKeys.filter((k) => !direct.has(k) && indirect.has(k)).length;
    const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng Môn/Giáo viên)` : "";
    if (totalNeeded > 0) {
      const diff = open - totalNeeded;
      summary = `Cần ${totalNeeded} tiết/tuần · còn ${open}/${total} tiết mở (${diff >= 0 ? `dư ${diff}` : `thiếu ${-diff}`} tiết)${suffix}.`;
      if (diff < 0) {
        warnings.push(`Lớp thiếu ${-diff} khung giờ so với tổng nhu cầu ${totalNeeded} tiết/tuần — sẽ không thể xếp lịch.`);
      }
    } else {
      summary = `Còn ${open}/${total} tiết mở (chưa có nhu cầu tiết học cho lớp này).`;
    }

    for (const { demand, teachers } of demandInfo) {
      const subBlocked = setOf(subjectBusy, demand.mon_id);
      const need = Number(demand.so_tiet_tuan);
      const openForSub = allKeys.filter((k) =>
        !direct.has(k)
        && !subBlocked.has(k)
        && (!teachers.length || teachers.some((tid) => !setOf(teacherBusy, tid).has(k))),
      ).length;
      if (openForSub < need) {
        warnings.push(`Môn ${subjectName.get(demand.mon_id)} cần ${need} tiết/tuần nhưng sau khi gộp giờ bận liên quan chỉ còn ${openForSub} tiết mở.`);
      }
    }
  } else if (mode === "subject") {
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

    for (const key of allKeys) {
      const freeTeachers = teacherIds.filter((tid) => !setOf(teacherBusy, tid).has(key)).map((tid) => teacherLabel.get(tid));
      const busyTeachers = teacherIds.filter((tid) => setOf(teacherBusy, tid).has(key)).map((tid) => teacherLabel.get(tid));
      const openClasses = classIds.filter((cid) => !setOf(classBusy, cid).has(key)).map((cid) => className.get(cid));
      const busyClasses = classIds.filter((cid) => setOf(classBusy, cid).has(key)).map((cid) => className.get(cid));

      const sections = [];
      if (freeTeachers.length) {
        sections.push({ title: `Giáo viên rảnh (${freeTeachers.length}/${teacherIds.length})`, tone: "ok", items: freeTeachers });
      }
      if (busyTeachers.length) {
        sections.push({ title: `Giáo viên bận ở bảng Giáo viên (${busyTeachers.length}/${teacherIds.length})`, tone: "warn", items: busyTeachers });
      }
      if (openClasses.length) {
        sections.push({ title: `Lớp đang mở (${openClasses.length}/${classIds.length})`, tone: "ok", items: openClasses });
      }
      if (busyClasses.length) {
        sections.push({ title: `Lớp đang nghỉ ở bảng Lớp (${busyClasses.length}/${classIds.length})`, tone: "warn", items: busyClasses });
      }

      let headline = "Mở hoàn toàn (toàn bộ lớp và giáo viên liên quan đều rảnh).";
      if (validPairs.length) {
        const openPairs = validPairs.filter(
          ({ classId, teacherId }) => !setOf(classBusy, classId).has(key) && !setOf(teacherBusy, teacherId).has(key),
        );
        if (!openPairs.length) {
          const allTeacherBlocked = busyTeachers.length === teacherIds.length;
          const allClassBlocked = busyClasses.length === classIds.length;
          if (allTeacherBlocked && allClassBlocked) {
            headline = "Toàn bộ giáo viên dạy môn này đang bận và mọi lớp học môn này đều bận (từ bảng Giáo viên và Lớp).";
          } else if (allTeacherBlocked) {
            headline = "Toàn bộ giáo viên dạy môn này đang bận (từ Giờ giáo viên không thể dạy).";
          } else if (allClassBlocked) {
            headline = "Mọi lớp học môn này đều không học tiết này (từ Giờ lớp không thể học).";
          } else {
            headline = "Không còn cặp lớp–giáo viên nào cùng rảnh cho môn này (kết hợp từ bảng Lớp và Giáo viên).";
          }
          indirect.set(key, headline);
        } else if (openPairs.length < validPairs.length) {
          headline = `Hạn chế một phần: còn ${freeTeachers.length}/${teacherIds.length} GV rảnh · ${openClasses.length}/${classIds.length} lớp mở.`;
          partial.set(key, headline);
        }
      } else {
        const reasons = [];
        if (teacherIds.length && busyTeachers.length === teacherIds.length) {
          reasons.push("Toàn bộ giáo viên dạy môn này đang bận (từ Giờ giáo viên không thể dạy).");
        }
        if (classIds.length && busyClasses.length === classIds.length) {
          reasons.push("Mọi lớp học môn này đều không học tiết này (từ Giờ lớp không thể học).");
        }
        if (reasons.length) {
          headline = reasons.join(" ");
          indirect.set(key, headline);
        } else if (busyTeachers.length || busyClasses.length) {
          headline = "Hạn chế một phần do có giáo viên hoặc lớp bận ở tiết này.";
          partial.set(key, headline);
        }
      }
      details.set(key, { headline, sections });
    }

    const open = allKeys.filter((k) => !direct.has(k) && !indirect.has(k)).length;
    const indirectOnly = allKeys.filter((k) => !direct.has(k) && indirect.has(k)).length;
    const maxNeed = subDemands.reduce((m, d) => Math.max(m, Number(d.so_tiet_tuan)), 0);
    const suffix = indirectOnly ? ` (${indirectOnly} tiết bị khóa gián tiếp từ bảng Lớp/Giáo viên)` : "";
    summary = `${subDemands.length} lớp học${maxNeed ? ` (nhiều nhất ${maxNeed} tiết/tuần/lớp)` : ""} · ${subTeachers.length} giáo viên dạy · còn ${open}/${total} tiết mở${suffix}.`;

    for (const d of subDemands) {
      const need = Number(d.so_tiet_tuan);
      const cBlocked = setOf(classBusy, d.lop_id);
      const eligible = subTeachers.filter((t) => allowsClass(t, d.lop_id)).map((t) => t.giao_vien_id);
      const openForClass = allKeys.filter((k) =>
        !direct.has(k)
        && !cBlocked.has(k)
        && (!eligible.length || eligible.some((tid) => !setOf(teacherBusy, tid).has(k))),
      ).length;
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
  }

  return { summary, warnings, indirect, partial, details };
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
    for (const cell of board.querySelectorAll("[data-busy-key]")) {
      const key = cell.dataset.busyKey;
      const indirectReason = indirect.get(key);
      const partialReason = partial.get(key);
      const isPressed = cell.getAttribute("aria-pressed") === "true";
      if (indirectReason) {
        cell.dataset.indirectBusy = "true";
        delete cell.dataset.partialBusy;
        if (isPressed) {
          delete cell.dataset.indirectLocked;
          cell.removeAttribute("aria-disabled");
        } else {
          cell.dataset.indirectLocked = "true";
          cell.setAttribute("aria-disabled", "true");
        }
      } else if (partialReason) {
        delete cell.dataset.indirectBusy;
        delete cell.dataset.indirectLocked;
        cell.removeAttribute("aria-disabled");
        cell.dataset.partialBusy = "true";
      } else {
        delete cell.dataset.indirectBusy;
        delete cell.dataset.indirectLocked;
        delete cell.dataset.partialBusy;
        cell.removeAttribute("aria-disabled");
      }
      cell.title = "Bấm chuột trái để xem chi tiết · Bấm đúp để cấm/bỏ cấm nhanh";
    }
  }

  return { indirect, partial, details };
}
