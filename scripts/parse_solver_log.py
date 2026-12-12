"""Phân tích log thô của OR-Tools CP-SAT (`logs/raw_log.txt`) thành báo cáo tiếng Việt dễ đọc (`logs/parsed_log.txt`).

Cách chạy thủ công từ thư mục gốc dự án:
    python scripts/parse_solver_log.py
    python scripts/parse_solver_log.py logs/raw_log.txt logs/parsed_log.txt
"""
from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RAW_LOG = ROOT_DIR / "logs" / "raw_log.txt"
DEFAULT_PARSED_LOG = ROOT_DIR / "logs" / "parsed_log.txt"

STATUS_EXPLANATIONS = {
    "OPTIMAL": "Tối ưu tuyệt đối (đã chứng minh không còn lịch nào tốt hơn)",
    "FEASIBLE": "Hợp lệ (thỏa đủ ràng buộc cứng, chưa chứng minh tối ưu tuyệt đối)",
    "INFEASIBLE": "Vô nghiệm (các ràng buộc hiện tại mâu thuẫn nhau)",
    "UNKNOWN": "Chưa có kết luận (hết thời gian trước khi tìm ra nghiệm hoặc chứng minh vô nghiệm)",
    "MODEL_INVALID": "Mô hình không hợp lệ",
}

RE_START = re.compile(r"^Starting CP-SAT solver\s*(.*)$")
RE_PARAMS = re.compile(r"^Parameters:\s*(.*)$")
RE_WORKERS = re.compile(r"^Setting number of workers to\s+(\d+)")
RE_MODEL_HEADER = re.compile(r"^(Initial|Presolved)\s+(satisfaction|optimization)\s+model\b")
RE_VARIABLES = re.compile(r"^#Variables:\s*([\d',]+)\s*(.*)$")
RE_CONSTRAINT = re.compile(r"^#(k\w+):\s*([\d',]+)")
RE_MODEL_LINE = re.compile(r"^#Model\s+([\d.]+s)\s+var:(\d+)/(\d+)\s+constraints:(\d+)/(\d+)")
RE_SEARCH_START = re.compile(r"^Starting search at\s+([\d.]+s)\s+with\s+(\d+)\s+workers?\.")
RE_HINT = re.compile(r"^The solution hint\b(.*)$")
RE_SOLUTION = re.compile(
    r"^#(\d+)\s+([\d.]+s)\s+best:([^\s]+)\s+next:\[([^\]]*)\]\s*(.*)$"
)
RE_SAT_SOLUTION = re.compile(r"^#(\d+)\s+([\d.]+s)\s+(.+)$")
RE_BOUND = re.compile(
    r"^#Bound\s+([\d.]+s)\s+best:([^\s]+)\s+next:\[([^\]]*)\]\s*(.*)$"
)
RE_SUMMARY_KV = re.compile(r"^([a-z_]+):\s*(.+)$")
RE_QUOTED_COUNT = re.compile(r"^\s*'([^']+)':\s*(\d+)")


@dataclass
class ModelStats:
    variables: int | None = None
    variables_note: str = ""
    constraints: dict[str, int] = field(default_factory=dict)

    @property
    def total_constraints(self) -> int:
        return sum(self.constraints.values())


@dataclass
class SearchEvent:
    kind: str           # "solution" | "bound"
    index: int | None   # số thứ tự nghiệm (#1, #2...) hoặc None nếu là #Bound
    time: str
    best: str
    next_range: str
    worker: str


@dataclass
class SolverBlock:
    version: str = ""
    parameters: str = ""
    workers: int | None = None
    model_kind: str = ""           # "satisfaction" | "optimization"
    initial_model: ModelStats = field(default_factory=ModelStats)
    presolved_model: ModelStats = field(default_factory=ModelStats)
    presolve_elapsed: str | None = None
    loaded_vars: str | None = None
    loaded_constraints: str | None = None
    search_start: str | None = None
    hint_line: str | None = None
    events: list[SearchEvent] = field(default_factory=list)
    solution_workers: list[tuple[str, int]] = field(default_factory=list)
    bound_workers: list[tuple[str, int]] = field(default_factory=list)
    summary: dict[str, str] = field(default_factory=dict)


def _split_blocks(lines: list[str]) -> list[list[str]]:
    """Tách log thô thành từng lượt chạy CP-SAT dựa vào dòng `Starting CP-SAT solver`."""
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if RE_START.match(line):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append(current)
    return blocks


def _parse_int(value: str) -> int:
    return int(value.replace(",", "").replace("'", "").strip())


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _format_int(value: int | str | None) -> str:
    if value is None:
        return "—"
    try:
        number = _parse_int(str(value))
        return f"{number:,}".replace(",", ".")
    except ValueError:
        return str(value)


def _format_seconds(value: str | float | None) -> str:
    number = _parse_float(str(value)) if value is not None else None
    if number is None:
        return "—"
    if number < 60:
        return f"{number:.2f} giây"
    minutes, seconds = divmod(number, 60)
    if minutes < 60:
        return f"{int(minutes)} phút {seconds:.1f} giây ({number:.2f}s)"
    hours, minutes = divmod(int(minutes), 60)
    return f"{hours} giờ {minutes} phút {seconds:.1f} giây ({number:.2f}s)"


def _parse_lower_bound(next_range: str, best: str) -> str:
    """Trích cận dưới từ trường `next:[lo,hi]` của CP-SAT."""
    cleaned = next_range.strip()
    if not cleaned:
        return best if best not in ("", "inf", "-inf") else "—"
    parts = [part.strip() for part in cleaned.split(",")]
    return parts[0] if parts else "—"


def _parse_block(lines: list[str]) -> SolverBlock:
    block = SolverBlock()
    section: str | None = None  # "initial" | "presolved" | "summary" | "solutions" | "bounds"

    for line in lines:
        stripped = line.strip()

        if match := RE_START.match(line):
            block.version = match.group(1).strip()
            continue

        if match := RE_PARAMS.match(line):
            block.parameters = match.group(1).strip()
            continue

        if match := RE_WORKERS.match(line):
            block.workers = int(match.group(1))
            continue

        if match := RE_MODEL_HEADER.match(line):
            stage, kind = match.group(1), match.group(2)
            if not block.model_kind:
                block.model_kind = kind
            section = "initial" if stage == "Initial" else "presolved"
            continue

        if line.startswith("CpSolverResponse summary:"):
            section = "summary"
            continue

        if line.startswith("Solutions ("):
            section = "solutions"
            continue

        if line.startswith("Objective bounds"):
            section = "bounds"
            continue

        if not stripped:
            if section in ("initial", "presolved", "solutions", "bounds"):
                section = None
            continue

        if section in ("initial", "presolved"):
            target = block.initial_model if section == "initial" else block.presolved_model
            if match := RE_VARIABLES.match(line):
                target.variables = _parse_int(match.group(1))
                target.variables_note = match.group(2).strip()
                continue
            if match := RE_CONSTRAINT.match(line):
                target.constraints[match.group(1)] = _parse_int(match.group(2))
                continue

        if section == "summary":
            if match := RE_SUMMARY_KV.match(line):
                block.summary[match.group(1)] = match.group(2).strip()
            continue

        if section == "solutions":
            if match := RE_QUOTED_COUNT.match(line):
                block.solution_workers.append((match.group(1), int(match.group(2))))
            continue

        if section == "bounds":
            if match := RE_QUOTED_COUNT.match(line):
                block.bound_workers.append((match.group(1), int(match.group(2))))
            continue

        if match := RE_MODEL_LINE.match(line):
            block.presolve_elapsed = match.group(1)
            block.loaded_vars = f"{_format_int(match.group(2))}/{_format_int(match.group(3))}"
            block.loaded_constraints = f"{_format_int(match.group(4))}/{_format_int(match.group(5))}"
            continue

        if match := RE_SEARCH_START.match(line):
            block.search_start = match.group(1)
            block.workers = int(match.group(2))
            continue

        if RE_HINT.match(line):
            block.hint_line = stripped
            continue

        if match := RE_BOUND.match(line):
            block.events.append(SearchEvent(
                kind="bound",
                index=None,
                time=match.group(1),
                best=match.group(2),
                next_range=match.group(3),
                worker=match.group(4).strip(),
            ))
            continue

        if match := RE_SOLUTION.match(line):
            block.events.append(SearchEvent(
                kind="solution",
                index=int(match.group(1)),
                time=match.group(2),
                best=match.group(3),
                next_range=match.group(4),
                worker=match.group(5).strip(),
            ))
            continue

        if block.model_kind == "satisfaction" and (match := RE_SAT_SOLUTION.match(line)):
            block.events.append(SearchEvent(
                kind="solution",
                index=int(match.group(1)),
                time=match.group(2),
                best="Hợp lệ",
                next_range="",
                worker=match.group(3).strip(),
            ))

    return block


def _classify_blocks(blocks: list[SolverBlock]) -> list[str]:
    """Đặt tên tiếng Việt dễ hiểu cho từng lượt chạy CP-SAT trong log."""
    titles: list[str] = []
    for idx, block in enumerate(blocks):
        if idx == 0 and block.model_kind == "satisfaction":
            titles.append("PHA 1 — Tìm lịch hợp lệ thỏa đủ ràng buộc cứng")
        elif block.model_kind == "optimization":
            titles.append("PHA 2 — Tối ưu giảm tiết trống xen kẽ và buổi 1 tiết")
        elif idx > 0 and blocks[idx - 1].summary.get("status") == "INFEASIBLE":
            titles.append("CHẨN ĐOÁN — Khoanh vùng nguyên nhân vô nghiệm (UNSAT core)")
        else:
            kind_text = "Tối ưu" if block.model_kind == "optimization" else "Tìm nghiệm hợp lệ"
            titles.append(f"LƯỢT GIẢI #{idx + 1} — {kind_text}")
    return titles


def _reduction_text(before: int | None, after: int | None) -> str:
    if before is None or after is None or before <= 0:
        return ""
    pct = (before - after) * 100.0 / before
    return f" (giảm {pct:.1f}%)" if pct >= 0 else f" (tăng {-pct:.1f}%)"


def _explain_hint(hint_line: str) -> str:
    if "complete and is feasible" in hint_line:
        obj_match = re.search(r"objective value is\s+([^\s.]+)", hint_line)
        if obj_match:
            return f"Gợi ý nghiệm từ Pha 1 hợp lệ, tổng điểm phạt ban đầu = {obj_match.group(1)}."
        return "Gợi ý nghiệm từ Pha 1 hợp lệ."
    incomplete_match = re.search(r"incomplete:\s*([\d',]+)\s+out of\s+([\d',]+)", hint_line)
    if incomplete_match:
        hinted = _format_int(incomplete_match.group(1))
        total = _format_int(incomplete_match.group(2))
        return f"Gợi ý một phần từ Pha 1: đã gán sẵn {hinted}/{total} biến (các biến phụ mục tiêu Pha 2 tự suy luận tiếp)."
    if "infeasible" in hint_line.lower():
        return f"Gợi ý nghiệm không hợp lệ ({hint_line})."
    return hint_line


def _render_block(title: str, block: SolverBlock) -> list[str]:
    out: list[str] = []
    out.append("=" * 72)
    out.append(title)
    out.append("=" * 72)

    # 1. Thông tin chung
    meta = []
    if block.version:
        meta.append(f"CP-SAT {block.version}")
    if block.workers is not None:
        meta.append(f"{block.workers} luồng (workers)")
    if block.parameters:
        time_match = re.search(r"max_time_in_seconds:\s*([\d.]+)", block.parameters)
        if time_match:
            meta.append(f"giới hạn thời gian {float(time_match.group(1)):g}s")
    if meta:
        out.append("Cấu hình: " + " | ".join(meta))

    # 2. Quy mô mô hình trước & sau presolve
    out.append("")
    out.append("1. Quy mô mô hình & tiền xử lý (Presolve)")
    init = block.initial_model
    pres = block.presolved_model
    if init.variables is not None:
        out.append(
            f"   - Trước presolve : {_format_int(init.variables)} biến, "
            f"{_format_int(init.total_constraints)} ràng buộc"
        )
        if init.constraints:
            top = sorted(init.constraints.items(), key=lambda item: item[1], reverse=True)
            detail = ", ".join(f"{name}={_format_int(count)}" for name, count in top)
            out.append(f"     Chi tiết ràng buộc: {detail}")
    if pres.variables is not None:
        var_red = _reduction_text(init.variables, pres.variables)
        con_red = _reduction_text(init.total_constraints, pres.total_constraints)
        out.append(
            f"   - Sau presolve   : {_format_int(pres.variables)} biến{var_red}, "
            f"{_format_int(pres.total_constraints)} ràng buộc{con_red}"
        )
    if block.presolve_elapsed:
        out.append(
            f"   - Thời gian presolve: {block.presolve_elapsed} "
            f"(nạp tìm kiếm: {block.loaded_vars} biến, {block.loaded_constraints} ràng buộc)"
        )
    if block.hint_line:
        out.append(f"   - Gợi ý nghiệm   : {_explain_hint(block.hint_line)}")

    # 3. Tiến trình tìm kiếm
    out.append("")
    out.append("2. Tiến trình tìm kiếm")
    solutions = [event for event in block.events if event.kind == "solution"]
    bounds = [event for event in block.events if event.kind == "bound"]

    if block.model_kind == "optimization":
        if solutions:
            out.append(f"   Đã tìm thấy {len(solutions)} mốc cải thiện điểm phạt (tiết trống xen kẽ + buổi 1 tiết):")
            out.append(f"   {'Mốc':<6} {'Thời điểm':<11} {'Điểm phạt':<12} {'Cận dưới':<11} {'Khoảng cách':<13} Worker")
            for event in solutions:
                lb = _parse_lower_bound(event.next_range, event.best)
                best_num = _parse_float(event.best)
                lb_num = _parse_float(lb)
                gap_str = f"{best_num - lb_num:g}" if (best_num is not None and lb_num is not None) else "—"
                out.append(
                    f"   #{event.index:<5} {event.time:<11} {event.best:<12} {lb:<11} {gap_str:<13} {event.worker}"
                )
        else:
            out.append("   Chưa ghi nhận mốc nghiệm mới trong quá trình tìm kiếm.")

        if bounds:
            first_lb = _parse_lower_bound(bounds[0].next_range, bounds[0].best)
            last_lb = _parse_lower_bound(bounds[-1].next_range, bounds[-1].best)
            out.append(
                f"   Cập nhật cận dưới (#Bound): {len(bounds)} lần "
                f"(từ {first_lb} lên {last_lb}, gần nhất lúc {bounds[-1].time} bởi {bounds[-1].worker})."
            )
    else:
        if solutions:
            first = solutions[0]
            out.append(f"   Tìm được lịch hợp lệ đầu tiên lúc {first.time} (worker: {first.worker}).")
        else:
            out.append("   Không tìm thấy lịch hợp lệ trong lượt này.")

    if block.solution_workers:
        contrib = ", ".join(f"{name} ({count})" for name, count in block.solution_workers)
        out.append(f"   Worker đóng góp nghiệm   : {contrib}")
    if block.bound_workers:
        contrib = ", ".join(f"{name} ({count})" for name, count in block.bound_workers)
        out.append(f"   Worker nâng cận dưới     : {contrib}")

    # 4. Kết quả tổng kết
    out.append("")
    out.append("3. Tổng kết kết quả")
    if not block.summary:
        out.append("   Tiến trình kết thúc hoặc bị dừng giữa chừng trước khi CP-SAT xuất bảng tổng kết.")
        if solutions:
            last = solutions[-1]
            lb = _parse_lower_bound(last.next_range, last.best)
            out.append(f"   Mốc tốt nhất ghi nhận được trước khi dừng: điểm phạt = {last.best}, cận dưới = {lb} (lúc {last.time}).")
        return out

    status = block.summary.get("status", "UNKNOWN")
    if status == "OPTIMAL" and block.model_kind == "satisfaction":
        explanation = "Đã tìm được lịch hợp lệ thỏa đủ ràng buộc cứng"
    else:
        explanation = STATUS_EXPLANATIONS.get(status, status)
    out.append(f"   - Trạng thái           : {status} — {explanation}")

    if block.model_kind == "optimization" and "objective" in block.summary:
        obj = block.summary.get("objective")
        bound = block.summary.get("best_bound")
        obj_num = _parse_float(obj)
        bound_num = _parse_float(bound)
        gap_text = ""
        if obj_num is not None and bound_num is not None:
            diff = max(0.0, obj_num - bound_num)
            gap_text = f" (chênh lệch tối đa {diff:g} điểm so với tối ưu tuyệt đối)"
        out.append(f"   - Điểm phạt tốt nhất   : {obj} | Cận dưới: {bound}{gap_text}")

    out.append(
        f"   - Thời gian chạy thực  : {_format_seconds(block.summary.get('walltime'))} "
        f"| Tổng CPU: {_format_seconds(block.summary.get('usertime'))}"
    )
    out.append(
        f"   - Chỉ số tìm kiếm      : "
        f"xung đột (conflicts)={_format_int(block.summary.get('conflicts'))}, "
        f"phân nhánh (branches)={_format_int(block.summary.get('branches'))}, "
        f"lan truyền (propagations)={_format_int(block.summary.get('propagations'))}, "
        f"khởi động lại (restarts)={_format_int(block.summary.get('restarts'))}"
    )
    lp_iter = block.summary.get("lp_iterations")
    if lp_iter is not None:
        out.append(
            f"   - Biến nội bộ & LP     : "
            f"booleans={_format_int(block.summary.get('booleans'))}, "
            f"integers={_format_int(block.summary.get('integers'))}, "
            f"lp_iterations={_format_int(lp_iter)}"
        )

    return out


def parse_raw_log(raw_text: str) -> str:
    """Chuyển toàn bộ nội dung `raw_log.txt` sang báo cáo tiếng Việt dễ đọc."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    raw_blocks = _split_blocks(raw_text.splitlines())

    if not raw_blocks:
        return "\n".join([
            f"BÁO CÁO PHÂN TÍCH LOG CP-SAT (tạo lúc {timestamp})",
            "-" * 72,
            "Không có dữ liệu log CP-SAT nào trong raw_log.txt.",
            "Nguyên nhân thường gặp: dữ liệu đầu vào chưa hợp lệ nên bị dừng ngay ở bước kiểm tra trước khi gọi bộ giải.",
            "",
        ])

    blocks = [_parse_block(chunk) for chunk in raw_blocks]
    titles = _classify_blocks(blocks)

    total_walltime = sum(_parse_float(b.summary.get("walltime")) or 0.0 for b in blocks)
    lines: list[str] = [
        f"BÁO CÁO PHÂN TÍCH LOG CP-SAT (tạo lúc {timestamp})",
        "-" * 72,
        f"Số pha/lượt CP-SAT đã ghi nhận : {len(blocks)}",
        f"Tổng thời gian chạy thực       : {_format_seconds(total_walltime)}" if total_walltime > 0
        else "Tổng thời gian chạy thực       : chưa có bảng tổng kết (có thể bị dừng giữa chừng)",
    ]

    for title, block in zip(titles, blocks):
        status = block.summary.get("status")
        if status:
            extra = ""
            if block.model_kind == "optimization" and "objective" in block.summary:
                extra = f", điểm phạt={block.summary['objective']}, cận dưới={block.summary.get('best_bound', '—')}"
            lines.append(f"  • {title}: {status} ({_format_seconds(block.summary.get('walltime'))}{extra})")
        else:
            lines.append(f"  • {title}: chưa hoàn tất (dừng giữa chừng)")

    for title, block in zip(titles, blocks):
        lines.append("")
        lines.extend(_render_block(title, block))

    lines.append("")
    return "\n".join(lines)


def parse_log_file(
    raw_path: str | Path = DEFAULT_RAW_LOG,
    parsed_path: str | Path = DEFAULT_PARSED_LOG,
) -> str:
    """Đọc `raw_path`, phân tích và ghi đè báo cáo tiếng Việt ra `parsed_path`."""
    source = Path(raw_path)
    target = Path(parsed_path)
    raw_text = source.read_text(encoding="utf-8", errors="replace") if source.is_file() else ""
    report = parse_raw_log(raw_text)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report, encoding="utf-8", newline="\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Phân tích log thô CP-SAT (raw_log.txt) sang báo cáo tiếng Việt (parsed_log.txt)."
    )
    parser.add_argument("raw_log", nargs="?", default=str(DEFAULT_RAW_LOG), help="Đường dẫn file raw_log.txt")
    parser.add_argument("parsed_log", nargs="?", default=str(DEFAULT_PARSED_LOG), help="Đường dẫn file parsed_log.txt")
    args = parser.parse_args()
    parse_log_file(args.raw_log, args.parsed_log)
    print(f"Đã tạo báo cáo phân tích log tại: {args.parsed_log}")


if __name__ == "__main__":
    main()
