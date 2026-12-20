"""API xếp thời khóa biểu: giải 1 tuần mẫu rồi nhân ra cả học kỳ."""
import asyncio
from collections import deque
import datetime as dt
import importlib.util
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from logging.config import dictConfig
from pathlib import Path
from subprocess import PIPE, Popen, TimeoutExpired
from threading import Lock, Thread
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .. import models
from ..calendar_expand import expand_to_semester
from ..database import SessionLocal, read_session, write_session
from ..db_io import (
    DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, MAXIMUM_KEY, MINIMUM_KEY, compute_input_fingerprint,
    get_objective_mode, get_optional_limit, has_saved_timetable,
)
from ..helpers import natural_sort_key, session_order, weekday_index
from ..solver import solve_timetable
from ..timetable_diagnostics import missing_semester_result
from ..timetable_export import WeeklyGrid, export_weekly_grid
from ..timetable_stats import build_timetable_stats

router = APIRouter(prefix="/api")
logger = logging.getLogger("uvicorn.error")
SOLVE_RESULT_TTL = 15 * 60
PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOGS_DIR = PROJECT_ROOT / "logs"
RAW_SOLVER_LOG_PATH = LOGS_DIR / "raw_log.txt"
PARSED_SOLVER_LOG_PATH = LOGS_DIR / "parsed_log.txt"
PARSE_LOG_SCRIPT = PROJECT_ROOT / "scripts" / "parse_solver_log.py"


_parse_log_fn = None


def _parse_solver_log(
    raw_path: Path = RAW_SOLVER_LOG_PATH,
    parsed_path: Path = PARSED_SOLVER_LOG_PATH,
) -> None:
    """Gọi `scripts/parse_solver_log.py` để dịch `raw_log.txt` sang `parsed_log.txt`."""
    global _parse_log_fn
    if not PARSE_LOG_SCRIPT.is_file():
        return
    try:
        if _parse_log_fn is None:
            spec = importlib.util.spec_from_file_location("parse_solver_log", PARSE_LOG_SCRIPT)
            if spec is None or spec.loader is None:
                return
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            _parse_log_fn = module.parse_log_file
        _parse_log_fn(raw_path, parsed_path)
    except Exception:
        logger.warning("Không thể phân tích log bộ giải từ %s.", raw_path, exc_info=True)


@dataclass
class SolveRun:
    process: Popen
    time_limit: int
    started_at: float
    cancelled: bool = False
    status_code: int = 200
    result: dict | None = None
    expires_at: float | None = None
    subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = field(default_factory=set)


solve_runs: dict[UUID, SolveRun] = {}
solve_runs_lock = Lock()


class TeacherLoad(BaseModel):
    teacher_id: str
    teacher: str
    periods: int = Field(ge=0)
    subject_periods: dict[str, int] = Field(default_factory=dict)
    gaps: int = Field(default=0, ge=0)


class SemesterInfo(BaseModel):
    name: str
    start_date: dt.date
    end_date: dt.date
    weeks: int = Field(ge=1)


class SavedResult(BaseModel):
    status: Literal["optimal", "feasible"]
    message: str
    warnings: list[str]
    semester: SemesterInfo
    weeks: list[dict] | None = None
    lessons: list[dict] | None = None
    schedule: list[dict] | None = None
    holidays: dict[str, str] | None = None
    teacher_loads: list[TeacherLoad]
    classes: dict[str, str]
    slots: list[dict] = Field(min_length=1)
    class_unavailable: dict[str, list[str]] | None = None
    teacher_unavailable: dict[str, list[str]] | None = None
    subject_unavailable: dict[str, list[str]] | None = None
    objective_mode: int = Field(ge=0, le=1)
    solve_seconds: float = Field(ge=0, allow_inf_nan=False)
    stats: dict
    input_fingerprint: str | None = None


def _unavailable_slot_ids_by_owner(
    slots: list[dict],
    busy_coords: set[tuple[str, str, str, int]],
    rename: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Đổi tập giờ bận `(mã, thứ, buổi, tiết)` thành `{mã/tên: [slot_id, ...]}` cho giao diện TKB."""
    coord_to_slot_id = {(s["weekday"], s["session"], s["period"]): s["id"] for s in slots}
    by_owner: dict[str, list[str]] = {}
    for owner_id, weekday, session_name, period in busy_coords:
        slot_id = coord_to_slot_id.get((weekday, session_name, period))
        if slot_id is None:
            continue
        key = rename.get(owner_id, owner_id) if rename is not None else owner_id
        by_owner.setdefault(key, []).append(slot_id)
    for slot_ids in by_owner.values():
        slot_ids.sort()
    return by_owner


def _read_unavailable_coords(session) -> tuple[set, set, set]:
    """Đọc tập tọa độ giờ bận `(mã, thứ, buổi, tiết)` của lớp, giáo viên và môn học."""
    return (
        {(r.class_id, r.weekday, r.session, r.period_number) for r in session.scalars(select(models.ClassUnavailableSlot))},
        {(r.teacher_id, r.weekday, r.session, r.period_number) for r in session.scalars(select(models.TeacherUnavailableSlot))},
        {(r.subject_id, r.weekday, r.session, r.period_number) for r in session.scalars(select(models.SubjectUnavailableSlot))},
    )


def _load_unavailable_maps(session, slots: list[dict]) -> dict[str, dict[str, list[str]]]:
    """Đọc các bảng giờ bận hiện tại từ DB (dùng bù cho lời giải đã lưu bản cũ)."""
    class_busy, teacher_busy, subject_busy = _read_unavailable_coords(session)
    subject_names = {s.subject_id: s.name for s in session.scalars(select(models.Subject))}
    return {
        "class_unavailable": _unavailable_slot_ids_by_owner(slots, class_busy),
        "teacher_unavailable": _unavailable_slot_ids_by_owner(slots, teacher_busy),
        "subject_unavailable": _unavailable_slot_ids_by_owner(slots, subject_busy, rename=subject_names),
    }


def _compact_saved(raw: dict) -> dict:
    """Chỉ lưu tuần mẫu + ngày nghỉ vào SQLite thay vì lặp lại cả học kỳ."""
    data = {k: v for k, v in raw.items() if k != "is_stale"}
    if isinstance(data.get("schedule"), list):
        data.pop("weeks", None)
        data.pop("lessons", None)
        data.setdefault("holidays", {})
    return data


def _hydrate_saved(raw: dict, session) -> dict:
    """Bung lại lịch học kỳ từ tuần mẫu đã lưu và gắn cờ `is_stale` nếu dữ liệu đã đổi."""
    result = dict(raw)
    if "lessons" not in result and isinstance(result.get("schedule"), list):
        sem = result["semester"]
        holidays = {dt.date.fromisoformat(d): name for d, name in (result.get("holidays") or {}).items()}
        result["weeks"], result["lessons"] = expand_to_semester(
            result["schedule"], dt.date.fromisoformat(sem["start_date"]), int(sem["weeks"]), holidays,
        )
    fp = result.get("input_fingerprint")
    result["is_stale"] = bool(fp and fp != compute_input_fingerprint(session))
    if isinstance(result.get("slots"), list) and any(
        k not in result for k in ("class_unavailable", "teacher_unavailable", "subject_unavailable")
    ):
        fallback = _load_unavailable_maps(session, result["slots"])
        for key, value in fallback.items():
            result.setdefault(key, value)
    return result


@router.head("/timetable/saved")
def saved_timetable_status():
    with read_session(SessionLocal) as session:
        exists = has_saved_timetable(session)
    return Response(status_code=200 if exists else 204)


@router.get("/timetable/stats")
def get_timetable_stats() -> dict:
    """Trả thống kê tuần mẫu của thời khóa biểu đã lưu (gọn nhẹ cho Trang chủ)."""
    with read_session(SessionLocal) as session:
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None and isinstance(saved.result, dict) and isinstance(saved.result.get("stats"), dict):
            fp = saved.result.get("input_fingerprint")
            return {
                "has_saved_timetable": True,
                "is_stale": bool(fp and fp != compute_input_fingerprint(session)),
                **saved.result["stats"],
            }
        teachers = sorted(session.scalars(select(models.Teacher)), key=lambda t: natural_sort_key(t.teacher_id))
        return {
            "has_saved_timetable": False,
            "is_stale": False,
            "teachers": [
                {
                    "id": t.teacher_id, "name": t.display_name, "assigned_periods": 0,
                    "gaps": None, "subject_periods": {}, "class_count": 0, "classes": [],
                }
                for t in teachers
            ],
            "class_subject_matrix": None,
            "teacher_daily_distribution": None,
        }


@router.get("/timetable/saved")
def load_saved_timetable() -> dict:
    with read_session(SessionLocal) as session:
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is None:
            raise HTTPException(status_code=404, detail="Chưa có thời khóa biểu đã lưu.")
        return _hydrate_saved(saved.result, session)


@router.put("/timetable/saved")
def save_timetable(payload: SavedResult) -> dict:
    if payload.schedule is None and (not payload.weeks or payload.lessons is None):
        raise HTTPException(422, "Thiếu dữ liệu thời khóa biểu để lưu.")
    compact = _compact_saved(payload.model_dump(mode="json", exclude_none=True))
    statement = insert(models.SavedTimetable).values(id=models.SAVED_TIMETABLE_ID, result=compact)
    with write_session(SessionLocal) as session:
        session.execute(statement.on_conflict_do_update(index_elements=["id"], set_={"result": statement.excluded.result}))
    return {"saved": True}


def load_solver_input(session) -> dict:
    """Đọc database và đổi thành dữ liệu thường để đưa cho solver."""
    teacher_subjects = list(session.scalars(select(models.TeacherSubject)))
    class_busy, teacher_busy, subject_busy = _read_unavailable_coords(session)
    return {
        "demands": {(r.class_id, r.subject_id): r.periods_per_week
                    for r in session.scalars(select(models.ClassSubjectDemand))},
        "teacher_subjects": {(r.teacher_id, r.subject_id) for r in teacher_subjects},
        "teacher_subject_excluded_classes": {(r.teacher_id, r.subject_id): set(r.excluded_class_ids)
                                             for r in teacher_subjects if r.excluded_class_ids},
        "slots": [{"id": s.time_slot_id, "weekday": s.weekday, "session": s.session, "period": s.period_number}
                  for s in session.scalars(select(models.TimeSlot)) if s.slot_type == "Tiết học"],
        "teacher_busy": teacher_busy,
        "class_busy": class_busy,
        "subject_busy": subject_busy,
        "teacher_names": {t.teacher_id: t.display_name for t in session.scalars(select(models.Teacher))},
        "class_names": {c.class_id: c.name for c in session.scalars(select(models.SchoolClass))},
        "subject_names": {s.subject_id: s.name for s in session.scalars(select(models.Subject))},
        "min_periods": get_optional_limit(session, MINIMUM_KEY),
        "max_periods": get_optional_limit(session, MAXIMUM_KEY),
        "min_daily_periods": get_optional_limit(session, DAILY_MINIMUM_KEY),
        "max_daily_periods": get_optional_limit(session, DAILY_MAXIMUM_KEY),
        "block_rules": {
            (r.class_id, r.subject_id): (r.sizes, r.distribution, r.teacher_groups)
            for r in session.scalars(select(models.LessonBlockRule))
        },
    }


def _solve_timetable_request(time_limit: int, *, parse_log: bool = True) -> dict:
    with read_session(SessionLocal) as session:
        semester = session.scalars(select(models.SemesterConfig)).first()
        if semester is None:
            return missing_semester_result()
        inputs = load_solver_input(session)
        objective_mode = get_objective_mode(session)
        holidays = {h.date: h.name for h in session.scalars(select(models.SchoolHoliday))}
        input_fingerprint = compute_input_fingerprint(session)
        start_date, weeks, semester_name = semester.start_date, semester.duration_weeks, semester.name

    started = monotonic()
    try:
        result = solve_timetable(
            **inputs,
            time_limit=time_limit,
            objective_mode=objective_mode,
            log_path=RAW_SOLVER_LOG_PATH,
        )
    finally:
        if parse_log:
            _parse_solver_log()
    result["solve_seconds"] = monotonic() - started
    schedule = result.pop("schedule", None)
    if schedule is not None:
        result["schedule"] = schedule
        result["holidays"] = {d.isoformat(): name for d, name in sorted(holidays.items())}
        result["input_fingerprint"] = input_fingerprint
        result["weeks"], result["lessons"] = expand_to_semester(schedule, start_date, weeks, holidays)
        result["semester"] = {
            "name": semester_name,
            "start_date": start_date.isoformat(),
            "end_date": (start_date + timedelta(days=weeks * 7 - 1)).isoformat(),
            "weeks": weeks,
        }
        result["classes"] = inputs["class_names"]
        result["slots"] = [
            {**slot, "day": weekday_index(slot["weekday"]), "session_order": session_order(slot["session"])}
            for slot in inputs["slots"]
        ]
        result["class_unavailable"] = _unavailable_slot_ids_by_owner(inputs["slots"], inputs["class_busy"])
        result["teacher_unavailable"] = _unavailable_slot_ids_by_owner(inputs["slots"], inputs["teacher_busy"])
        result["subject_unavailable"] = _unavailable_slot_ids_by_owner(
            inputs["slots"], inputs["subject_busy"], rename=inputs["subject_names"],
        )
        result["stats"] = build_timetable_stats(
            schedule=schedule,
            teacher_loads=result["teacher_loads"],
            classes=result["classes"],
            slots=result["slots"],
            subject_order=list(inputs["subject_names"].values()),
        )
    return result


def _active_run_locked() -> tuple[UUID, SolveRun] | None:
    return next(
        ((k, r) for k, r in solve_runs.items() if r.result is None and not r.cancelled and r.process.poll() is None),
        None,
    )


def _get_run_locked(run_id: UUID, *, no_store_error: bool = True) -> SolveRun:
    run = solve_runs.get(run_id)
    if run is None or (run.expires_at is not None and run.expires_at <= monotonic()):
        headers = {"Cache-Control": "no-store"} if no_store_error else None
        raise HTTPException(404, "Không tìm thấy lượt giải hoặc kết quả đã hết hạn.", headers=headers)
    return run


def _terminate_process(process: Popen, timeout: float) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=timeout)
    except TimeoutExpired:
        process.kill()
        process.wait()


def _notify_subscribers(subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]]) -> None:
    for loop, event in subscribers:
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass


def _drain_stderr(stream, tail: deque[str]) -> None:
    if stream is None:
        return
    try:
        for raw_line in iter(stream.readline, b""):
            text_line = raw_line.decode("utf-8", errors="replace")
            tail.append(text_line.rstrip())
            try:
                sys.stderr.write(text_line)
                sys.stderr.flush()
            except OSError:
                pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def collect_solve_result(run_id: UUID, run: SolveRun) -> None:
    process = run.process
    stderr_tail: deque[str] = deque(maxlen=20)
    stderr_thread = None
    if process.stderr is not None:
        stderr_thread = Thread(target=_drain_stderr, args=(process.stderr, stderr_tail), daemon=True)
        stderr_thread.start()
    try:
        output = process.stdout.read() if process.stdout is not None else b""
        if process.stdout is not None:
            process.stdout.close()
        process.wait()
        if stderr_thread is not None:
            stderr_thread.join(timeout=2)
        if process.returncode == 0:
            status_code, result = 200, json.loads(output)
        else:
            if stderr_tail and not run.cancelled:
                logger.error("Tiến trình bộ giải thoát lỗi (mã %s) | run_id=%s\n%s",
                             process.returncode, run_id.hex, "\n".join(stderr_tail))
            status_code, result = 500, {"detail": "Bộ giải đã kết thúc mà chưa trả kết quả."}
    except Exception:
        logger.exception("Lỗi khi đọc kết quả xếp lịch | run_id=%s", run_id.hex)
        status_code, result = 500, {"detail": "Không đọc được kết quả từ bộ giải."}
    finally:
        if process.poll() is None:
            _terminate_process(process, timeout=5)

    # Tự động phân tích `logs/raw_log.txt` -> `logs/parsed_log.txt` ngay khi tiến trình giải kết thúc (kể cả khi bị dừng).
    _parse_solver_log()

    with solve_runs_lock:
        if run.cancelled:
            status_code, result = 200, {"status": "cancelled", "message": "Đã dừng bộ giải."}
        run.status_code = status_code
        run.result = result
        run.expires_at = monotonic() + SOLVE_RESULT_TTL
        subscribers = list(run.subscribers)
        run.subscribers.clear()
    _notify_subscribers(subscribers)
    status_label = result.get("status", f"HTTP {status_code}") if isinstance(result, dict) else f"HTTP {status_code}"
    logger.info("Đã kết thúc xếp lịch | run_id=%s | trạng thái=%s", run_id.hex, status_label)


def shutdown_solve_runs() -> None:
    """Dừng các tiến trình bộ giải đang chạy khi máy chủ tắt."""
    subscribers = []
    with solve_runs_lock:
        active = [run for run in solve_runs.values() if run.result is None and run.process.poll() is None]
        for run in active:
            run.cancelled = True
            run.process.terminate()
            subscribers.extend(run.subscribers)
            run.subscribers.clear()
    _notify_subscribers(subscribers)
    for run in active:
        _terminate_process(run.process, timeout=3)


@router.get("/solve/active")
def get_active_solve(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with solve_runs_lock:
        active = _active_run_locked()
        if active is None:
            return {"active": False}
        run_id, run = active
        return {
            "active": True,
            "run_id": run_id.hex,
            "time_limit": run.time_limit,
            "elapsed_seconds": max(0, int(monotonic() - run.started_at)),
        }


@router.post("/solve")
def solve(
    response: Response,
    time_limit: Annotated[int, Query(ge=1, le=3600)] = 30,
    run_id: UUID | None = None,
) -> dict:
    if run_id is None:
        with solve_runs_lock:
            if _active_run_locked() is not None:
                raise HTTPException(409, "Đang có một lượt xếp lịch khác đang chạy. Hãy chờ xong hoặc bấm Dừng bộ giải.")
        logger.info("Đã nhận yêu cầu xếp lịch | run_id=- | giới hạn=%ss", time_limit)
        return _solve_timetable_request(time_limit)

    with solve_runs_lock:
        now = monotonic()
        for expired_id in [k for k, r in solve_runs.items() if r.expires_at is not None and r.expires_at <= now]:
            del solve_runs[expired_id]
        run = solve_runs.get(run_id)
        if run is None:
            if _active_run_locked() is not None:
                raise HTTPException(409, "Đang có một lượt xếp lịch khác đang chạy. Hãy chờ xong hoặc bấm Dừng bộ giải.")
            logger.info("Đã nhận yêu cầu xếp lịch | run_id=%s | giới hạn=%ss", run_id.hex, time_limit)
            process = Popen(
                [sys.executable, "-m", "app.routes.timetable", str(time_limit)],
                cwd=Path(__file__).resolve().parents[2],
                stdout=PIPE,
                stderr=PIPE,
            )
            run = solve_runs[run_id] = SolveRun(process, time_limit, now)
            Thread(target=collect_solve_result, args=(run_id, run), daemon=True).start()
        elif run.time_limit != time_limit:
            raise HTTPException(409, "Mã lượt giải đã được dùng với giới hạn khác.")
    response.status_code = 202
    response.headers["Location"] = f"/api/solve/{run_id.hex}"
    return {"run_id": run_id.hex}


@router.get("/solve/{run_id}")
def get_solve_result(run_id: UUID, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with solve_runs_lock:
        run = _get_run_locked(run_id)
        if run.result is None:
            response.status_code = 202
            return {"status": "running"}
        response.status_code = run.status_code
        return run.result


@router.get("/solve/{run_id}/events")
async def solve_events(run_id: UUID) -> StreamingResponse:
    loop = asyncio.get_running_loop()
    done_event = asyncio.Event()
    subscriber = (loop, done_event)
    with solve_runs_lock:
        run = _get_run_locked(run_id)
        if run.result is not None:
            done_event.set()
        else:
            run.subscribers.add(subscriber)

    async def events():
        try:
            if done_event.is_set():
                yield "event: complete\ndata: {}\n\n"
                return
            yield "event: heartbeat\ndata: {}\n\n"
            while True:
                try:
                    await asyncio.wait_for(done_event.wait(), timeout=10.0)
                    yield "event: complete\ndata: {}\n\n"
                    return
                except asyncio.TimeoutError:
                    yield "event: heartbeat\ndata: {}\n\n"
        finally:
            with solve_runs_lock:
                run.subscribers.discard(subscriber)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.delete("/solve/{run_id}", status_code=204)
def stop_solve(run_id: UUID) -> Response:
    with solve_runs_lock:
        run = _get_run_locked(run_id, no_store_error=False)
        if run.result is None and not run.cancelled and run.process.poll() is None:
            run.process.terminate()
            run.cancelled = True
    return Response(status_code=204)


@router.post("/timetable/export")
def export_timetable(grid: WeeklyGrid):
    return export_weekly_grid(grid)


if __name__ == "__main__":
    # Chuyển mọi print phụ sang stderr, chỉ ghi JSON sạch ra stdout ban đầu.
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    log_config_path = Path(__file__).resolve().parents[2] / "uvicorn-log.json"
    dictConfig(json.loads(log_config_path.read_text(encoding="utf-8")))
    real_stdout.write(json.dumps(_solve_timetable_request(int(sys.argv[1]), parse_log=False), separators=(",", ":")))
