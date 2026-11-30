"""API xếp thời khóa biểu: giải 1 tuần mẫu rồi nhân ra cả học kỳ."""
import json
import logging
import sys
from pathlib import Path
from subprocess import PIPE, Popen
from threading import Event, Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert

from .. import models
from ..calendar_expand import expand_to_semester
from ..database import SessionLocal
from ..db_io import DAILY_MAXIMUM_KEY, DAILY_MINIMUM_KEY, get_maximum, get_minimum, get_objective_mode, get_optional_limit
from ..helpers import session_order, teacher_subject_periods, weekday_index
from ..solver import solve_timetable
from ..timetable_diagnostics import missing_semester_result
from ..timetable_export import WeeklyGrid, export_weekly_grid

router = APIRouter(prefix="/api")
logger = logging.getLogger("uvicorn.error")
active_solves = {}
active_solves_lock = Lock()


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
    objective_mode: int | None = Field(default=None, ge=0, le=2)


@router.head("/timetable/saved")
def saved_timetable_status():
    with SessionLocal() as session:
        exists = session.scalar(select(models.SavedTimetable.id).where(models.SavedTimetable.id == models.SAVED_TIMETABLE_ID))
    return Response(status_code=200 if exists is not None else 204)


@router.get("/timetable/saved")
def load_saved_timetable() -> dict:
    with SessionLocal() as session:
        saved = session.get(models.SavedTimetable, models.SAVED_TIMETABLE_ID)
        if saved is None:
            raise HTTPException(status_code=404, detail="Chưa có thời khóa biểu đã lưu.")
        result = saved.result
        subjects = teacher_subject_periods(result)
        return {**result, "teacher_loads": [
            {**teacher, "subject_periods": subjects[teacher["teacher_id"]]}
            for teacher in result["teacher_loads"]
        ]}


@router.put("/timetable/saved")
def save_timetable(payload: SavedResult) -> dict:
    statement = insert(models.SavedTimetable).values(id=models.SAVED_TIMETABLE_ID, result=payload.model_dump())
    with SessionLocal.begin() as session:
        session.execute(statement.on_conflict_do_update(index_elements=["id"], set_={"result": statement.excluded.result}))
    return {"saved": True}


def load_solver_input(session) -> dict:
    """Đọc database và đổi thành dữ liệu thường để đưa cho solver."""
    return {
        "demands": {(r.class_id, r.subject_id): r.periods_per_week
                    for r in session.scalars(select(models.ClassSubjectDemand))},
        "qualified": {(r.teacher_id, r.subject_id) for r in session.scalars(select(models.TeacherSubject))},
        "slots": [{"id": s.id, "weekday": s.weekday, "session": s.session, "period": s.period_number}
                  for s in session.scalars(select(models.TimeSlot)) if s.slot_type == "Tiết học"],
        "busy": {(r.teacher_id, r.weekday, r.session, r.period_number)
                 for r in session.scalars(select(models.TeacherUnavailableSlot))},
        "class_busy": {(r.class_id, r.weekday, r.session, r.period_number)
                       for r in session.scalars(select(models.ClassUnavailableSlot))},
        "teacher_names": {t.id: t.display_name for t in session.scalars(select(models.Teacher))},
        "class_names": {c.id: c.name for c in session.scalars(select(models.SchoolClass))},
        "subject_names": {s.id: s.name for s in session.scalars(select(models.Subject))},
        "min_periods": get_minimum(session) or 0,
        "max_periods": get_maximum(session),
        "min_daily_periods": get_optional_limit(session, DAILY_MINIMUM_KEY) or 0,
        "max_daily_periods": get_optional_limit(session, DAILY_MAXIMUM_KEY),
        "lesson_options": [
            (r.scope, r.mode, r.slot_id, r.class_id, r.subject_id, r.teacher_id)
            for r in session.scalars(select(models.LessonOption))
        ],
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
        result["semester"] = {"name": semester_name, "start_date": start_date.isoformat(), "weeks": weeks}
        result["classes"] = inputs["class_names"]
        result["slots"] = [
            {**slot, "day": weekday_index(slot["weekday"]), "session_order": session_order(slot["session"])}
            for slot in inputs["slots"]
        ]
    return result


@router.post("/solve")
def solve(time_limit: Annotated[int, Query(ge=1, le=3600)] = 30, run_id: UUID | None = None) -> dict:
    logger.info("Đã nhận yêu cầu xếp lịch | run_id=%s | giới hạn=%ss", run_id or "-", time_limit)
    if run_id is None:
        return _solve_timetable_request(time_limit)

    cancelled = Event()
    with active_solves_lock:
        if run_id in active_solves:
            raise HTTPException(409, "Lượt xếp lịch này đang chạy.")
        process = Popen(
            [sys.executable, "-m", "app.routes.timetable", str(time_limit)],
            cwd=Path(__file__).resolve().parents[2],
            stdout=PIPE,
        )
        active_solves[run_id] = (process, cancelled)

    try:
        output, _ = process.communicate()
    finally:
        with active_solves_lock:
            del active_solves[run_id]
        if process.poll() is None:
            process.terminate()
            process.wait()

    if cancelled.is_set():
        return {"status": "cancelled", "message": "Đã dừng bộ giải."}
    if process.returncode != 0:
        raise HTTPException(500, "Bộ giải đã kết thúc mà chưa trả kết quả.")
    status, result = json.loads(output)
    if status != 200:
        raise HTTPException(status, result)
    return result


@router.delete("/solve/{run_id}", status_code=204)
async def stop_solve(run_id: UUID) -> Response:
    with active_solves_lock:
        if run_id not in active_solves:
            raise HTTPException(404, "Lượt xếp lịch chưa bắt đầu hoặc đã kết thúc.")
        process, cancelled = active_solves[run_id]
        if not cancelled.is_set():
            process.terminate()
            cancelled.set()
    return Response(status_code=204)


@router.post("/timetable/export")
def export_timetable(grid: WeeklyGrid):
    return export_weekly_grid(grid)


if __name__ == "__main__":
    try:
        response = (200, _solve_timetable_request(int(sys.argv[1])))
    except HTTPException as error:
        response = (error.status_code, error.detail)
    print(json.dumps(response))
