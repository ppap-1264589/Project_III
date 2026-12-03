"""API xếp thời khóa biểu: giải 1 tuần mẫu rồi nhân ra cả học kỳ."""
import json
import logging
from logging.config import dictConfig
import sys
from asyncio import sleep
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from subprocess import PIPE, Popen, TimeoutExpired
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert

from .. import models
from ..calendar_expand import expand_to_semester
from ..database import SessionLocal
from ..db_io import DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, get_maximum, get_minimum, get_objective_mode, get_optional_limit
from ..helpers import natural_sort_key, session_order, teacher_subject_periods, weekday_index
from ..solver import solve_timetable
from ..timetable_diagnostics import missing_semester_result
from ..timetable_export import WeeklyGrid, export_weekly_grid
from ..timetable_stats import build_timetable_stats, build_timetable_stats_from_result

router = APIRouter(prefix="/api")
logger = logging.getLogger("uvicorn.error")
SOLVE_RESULT_TTL = 15 * 60


@dataclass
class SolveRun:
    process: Popen
    time_limit: int
    cancelled: bool = False
    status_code: int = 200
    result: dict | None = None
    expires_at: float | None = None


solve_runs: dict[UUID, SolveRun] = {}
solve_runs_lock = Lock()


class TeacherLoad(BaseModel):
    teacher_id: str
    teacher: str
    periods: int = Field(ge=0)
    subject_periods: dict[str, int] | None = None
    gaps: int | None = Field(default=None, ge=0)  # lời giải lưu trước khi có cột này không có số liệu


class SavedResult(BaseModel):
    status: Literal["optimal", "feasible"]
    message: str
    warnings: list[str]
    semester: dict
    weeks: list[dict] = Field(min_length=1)
    lessons: list[dict]
    teacher_loads: list[TeacherLoad]
    classes: dict[str, str]
    slots: list[dict] = Field(min_length=1)
    objective_mode: int | None = Field(default=None, ge=0, le=1)
    solve_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    stats: dict | None = None


@router.head("/timetable/saved")
def saved_timetable_status():
    with SessionLocal() as session:
        exists = session.scalar(select(models.SavedTimetable.id).where(models.SavedTimetable.id == models.SAVED_TIMETABLE_ID))
    return Response(status_code=200 if exists is not None else 204)


@router.get("/timetable/stats")
def get_timetable_stats() -> dict:
    """Trả thống kê tuần mẫu của thời khóa biểu đã lưu (gọn nhẹ cho Trang chủ)."""
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is not None:
            subject_order = [s.name for s in session.scalars(select(models.Subject))]
            stats = build_timetable_stats_from_result(saved.result, subject_order=subject_order)
            return {"has_saved_timetable": True, **stats}
        teachers = sorted(session.scalars(select(models.Teacher)), key=lambda t: natural_sort_key(t.id))
        return {
            "has_saved_timetable": False,
            "teachers": [
                {
                    "id": t.id, "name": t.display_name, "assigned_periods": 0,
                    "gaps": None, "subject_periods": {}, "class_count": 0, "classes": [],
                }
                for t in teachers
            ],
            "class_subject_matrix": None,
            "teacher_daily_distribution": None,
        }


@router.get("/timetable/saved")
def load_saved_timetable() -> dict:
    with SessionLocal() as session:
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is None:
            raise HTTPException(status_code=404, detail="Chưa có thời khóa biểu đã lưu.")
        result = saved.result
        subject_order = [s.name for s in session.scalars(select(models.Subject))]
        subjects = teacher_subject_periods(result)
        return {
            **result,
            "teacher_loads": [
                {**teacher, "subject_periods": subjects[teacher["teacher_id"]]}
                for teacher in result["teacher_loads"]
            ],
            "stats": build_timetable_stats_from_result(result, subject_order=subject_order),
        }


@router.put("/timetable/saved")
def save_timetable(payload: SavedResult) -> dict:
    statement = insert(models.SavedTimetable).values(id=models.SAVED_TIMETABLE_ID, result=payload.model_dump())
    with SessionLocal.begin() as session:
        session.execute(statement.on_conflict_do_update(index_elements=["id"], set_={"result": statement.excluded.result}))
    return {"saved": True}


def load_solver_input(session) -> dict:
    """Đọc database và đổi thành dữ liệu thường để đưa cho solver."""
    teacher_subjects = list(session.scalars(select(models.TeacherSubject)))
    return {
        "demands": {(r.class_id, r.subject_id): r.periods_per_week
                    for r in session.scalars(select(models.ClassSubjectDemand))},
        "teacher_subjects": {(r.teacher_id, r.subject_id) for r in teacher_subjects},
        "teacher_subject_classes": {(r.teacher_id, r.subject_id): set(r.class_ids)
                                    for r in teacher_subjects if r.class_ids},
        "slots": [{"id": s.id, "weekday": s.weekday, "session": s.session, "period": s.period_number}
                  for s in session.scalars(select(models.TimeSlot)) if s.slot_type == "Tiết học"],
        "teacher_busy": {(r.teacher_id, r.weekday, r.session, r.period_number)
                         for r in session.scalars(select(models.TeacherUnavailableSlot))},
        "class_busy": {(r.class_id, r.weekday, r.session, r.period_number)
                       for r in session.scalars(select(models.ClassUnavailableSlot))},
        "subject_busy": {(r.subject_id, r.weekday, r.session, r.period_number)
                         for r in session.scalars(select(models.SubjectUnavailableSlot))},
        "teacher_names": {t.id: t.display_name for t in session.scalars(select(models.Teacher))},
        "class_names": {c.id: c.name for c in session.scalars(select(models.SchoolClass))},
        "subject_names": {s.id: s.name for s in session.scalars(select(models.Subject))},
        "min_periods": get_minimum(session) or 0,
        "max_periods": get_maximum(session),
        "min_daily_periods": get_optional_limit(session, DAILY_MINIMUM_KEY) or 0,
        "max_daily_periods": get_optional_limit(session, DAILY_MAXIMUM_KEY),
        "block_rules": {
            (r.class_id, r.subject_id): (r.sizes, r.distribution, r.same_teacher, r.assigned_teacher_groups)
            for r in session.scalars(select(models.LessonBlockRule))
        },
    }


def _solve_timetable_request(time_limit: int) -> dict:
    with SessionLocal() as session:
        session.execute(text("BEGIN"))
        semester = session.scalars(select(models.SemesterConfig)).first()
        if semester is None:
            return missing_semester_result()
        inputs = load_solver_input(session)
        objective_mode = get_objective_mode(session)
        holidays = {h.date: h.name for h in session.scalars(select(models.SchoolHoliday))}
        start_date, weeks, semester_name = semester.start_date, semester.duration_weeks, semester.name

    started = monotonic()
    result = solve_timetable(**inputs, time_limit=time_limit, objective_mode=objective_mode)
    result["solve_seconds"] = monotonic() - started
    schedule = result.pop("schedule", None)
    if schedule is not None:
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
        result["stats"] = build_timetable_stats(
            schedule=schedule,
            teacher_loads=result["teacher_loads"],
            classes=result["classes"],
            slots=result["slots"],
            subject_order=list(inputs["subject_names"].values()),
        )
    return result


def collect_solve_result(run_id: UUID, run: SolveRun) -> None:
    process = run.process
    try:
        output, _ = process.communicate()
        if process.returncode == 0:
            status_code, result = json.loads(output)
            if status_code != 200:
                result = {"detail": result}
        else:
            status_code, result = 500, {"detail": "Bộ giải đã kết thúc mà chưa trả kết quả."}
    except Exception:
        logger.exception("Lỗi khi đọc kết quả xếp lịch | run_id=%s", run_id.hex)
        status_code, result = 500, {"detail": "Không đọc được kết quả từ bộ giải."}
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except TimeoutExpired:
                process.kill()
                process.wait()

    with solve_runs_lock:
        if run.cancelled:
            status_code, result = 200, {"status": "cancelled", "message": "Đã dừng bộ giải."}
        run.status_code = status_code
        run.result = result
        run.expires_at = monotonic() + SOLVE_RESULT_TTL
    logger.info("Đã kết thúc xếp lịch | run_id=%s | trạng thái=%s",
                run_id.hex, result.get("status", f"HTTP {status_code}"))


def shutdown_solve_runs() -> None:
    """Dừng các tiến trình bộ giải đang chạy khi máy chủ tắt."""
    with solve_runs_lock:
        active = [run for run in solve_runs.values() if run.result is None and run.process.poll() is None]
        for run in active:
            run.cancelled = True
            run.process.terminate()
    for run in active:
        try:
            run.process.wait(timeout=3)
        except TimeoutExpired:
            run.process.kill()
            run.process.wait()


@router.post("/solve")
def solve(
    response: Response,
    background_tasks: BackgroundTasks,
    time_limit: Annotated[int, Query(ge=1, le=3600)] = 30,
    run_id: UUID | None = None,
) -> dict:
    if run_id is None:
        logger.info("Đã nhận yêu cầu xếp lịch | run_id=- | giới hạn=%ss", time_limit)
        return _solve_timetable_request(time_limit)

    with solve_runs_lock:
        now = monotonic()
        for expired_id in [
            key for key, run in solve_runs.items()
            if run.expires_at is not None and run.expires_at <= now
        ]:
            del solve_runs[expired_id]
        run = solve_runs.get(run_id)
        if run is None:
            logger.info("Đã nhận yêu cầu xếp lịch | run_id=%s | giới hạn=%ss", run_id.hex, time_limit)
            process = Popen(
                [sys.executable, "-m", "app.routes.timetable", str(time_limit)],
                cwd=Path(__file__).resolve().parents[2],
                stdout=PIPE,
            )
            run = solve_runs[run_id] = SolveRun(process, time_limit)
            background_tasks.add_task(collect_solve_result, run_id, run)
        elif run.time_limit != time_limit:
            raise HTTPException(409, "Mã lượt giải đã được dùng với giới hạn khác.")
    response.status_code = 202
    response.headers["Location"] = f"/api/solve/{run_id.hex}"
    return {"run_id": run_id.hex}


@router.get("/solve/{run_id}")
async def get_solve_result(run_id: UUID, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with solve_runs_lock:
        run = solve_runs.get(run_id)
        if run is None or (run.expires_at is not None and run.expires_at <= monotonic()):
            raise HTTPException(404, "Không tìm thấy lượt giải hoặc kết quả đã hết hạn.",
                                headers={"Cache-Control": "no-store"})
        if run.result is None:
            response.status_code = 202
            return {"status": "running"}
        response.status_code = run.status_code
        return run.result


@router.get("/solve/{run_id}/events")
async def solve_events(run_id: UUID) -> StreamingResponse:
    with solve_runs_lock:
        run = solve_runs.get(run_id)
        if run is None or (run.expires_at is not None and run.expires_at <= monotonic()):
            raise HTTPException(404, "Không tìm thấy lượt giải hoặc kết quả đã hết hạn.",
                                headers={"Cache-Control": "no-store"})

    async def events():
        next_heartbeat = monotonic()
        while True:
            with solve_runs_lock:
                finished = run.result is not None
            if finished:
                yield "event: complete\ndata: {}\n\n"
                return
            now = monotonic()
            if now >= next_heartbeat:
                yield "event: heartbeat\ndata: {}\n\n"
                next_heartbeat = now + 10
            await sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.delete("/solve/{run_id}", status_code=204)
async def stop_solve(run_id: UUID) -> Response:
    with solve_runs_lock:
        run = solve_runs.get(run_id)
        if run is None or (run.expires_at is not None and run.expires_at <= monotonic()):
            raise HTTPException(404, "Không tìm thấy lượt giải hoặc kết quả đã hết hạn.")
        if run.result is None and not run.cancelled and run.process.poll() is None:
            run.process.terminate()
            run.cancelled = True
    return Response(status_code=204)


@router.post("/timetable/export")
def export_timetable(grid: WeeklyGrid):
    return export_weekly_grid(grid)


if __name__ == "__main__":
    # stdout chứa JSON trả về cho tiến trình cha, log đi qua stderr.
    log_config_path = Path(__file__).resolve().parents[2] / "uvicorn-log.json"
    dictConfig(json.loads(log_config_path.read_text(encoding="utf-8")))
    try:
        response = (200, _solve_timetable_request(int(sys.argv[1])))
    except HTTPException as error:
        response = (error.status_code, error.detail)
    print(json.dumps(response))
