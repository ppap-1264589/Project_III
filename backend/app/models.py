import datetime as dt

from sqlalchemy import JSON, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class SchoolClass(Base):
    __tablename__ = "classes"
    id: Mapped[str] = mapped_column("class_id", String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    grade: Mapped[int] = mapped_column(Integer, nullable=False)


class Subject(Base):
    __tablename__ = "subjects"
    id: Mapped[str] = mapped_column("subject_id", String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)


class Teacher(Base):
    __tablename__ = "teachers"
    id: Mapped[str] = mapped_column("teacher_id", String(40), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)


class TeacherSubject(Base):
    __tablename__ = "teacher_subjects"
    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="CASCADE"), primary_key=True)
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id", ondelete="CASCADE"), primary_key=True)
    class_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class ClassSubjectDemand(Base):
    __tablename__ = "class_subject_demands"
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id", ondelete="CASCADE"), primary_key=True)
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id", ondelete="CASCADE"), primary_key=True)
    periods_per_week: Mapped[int] = mapped_column(Integer, nullable=False)


class LessonBlockRule(Base):
    __tablename__ = "lesson_block_rules"
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id", ondelete="CASCADE"), primary_key=True)
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id", ondelete="CASCADE"), primary_key=True)
    sizes: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    distribution: Mapped[str] = mapped_column(String(20), nullable=False)
    same_teacher: Mapped[bool] = mapped_column(nullable=False)
    teacher_groups: Mapped[list[list[int]] | None] = mapped_column(JSON, nullable=True)

    @property
    def assigned_teacher_groups(self) -> list[list[int]]:
        if self.teacher_groups is not None:
            return self.teacher_groups
        return [list(range(len(self.sizes)))] if self.same_teacher else []


class SemesterConfig(Base):
    __tablename__ = "semester_config"
    id: Mapped[str] = mapped_column("semester_id", String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    duration_weeks: Mapped[int] = mapped_column(Integer, nullable=False)


class SchoolHoliday(Base):
    __tablename__ = "school_holidays"
    id: Mapped[str] = mapped_column("holiday_id", String(50), primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)


class TimeSlot(Base):
    __tablename__ = "time_slots"
    id: Mapped[str] = mapped_column("time_slot_id", String(60), primary_key=True)
    weekday: Mapped[str] = mapped_column(String(20), nullable=False)
    session: Mapped[str] = mapped_column(String(20), nullable=False)
    period_number: Mapped[int] = mapped_column(Integer, nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    break_after_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    slot_type: Mapped[str] = mapped_column(String(30), nullable=False)
    __table_args__ = (UniqueConstraint("weekday", "session", "slot_type", "period_number", name="uq_slot_day_session_kind_period"),)


class ClassUnavailableSlot(Base):
    __tablename__ = "class_unavailable_slots"

    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id", ondelete="CASCADE"), primary_key=True)
    weekday: Mapped[str] = mapped_column(String(20), primary_key=True)
    session: Mapped[str] = mapped_column(String(20), primary_key=True)
    period_number: Mapped[int] = mapped_column(Integer, primary_key=True)


class SubjectUnavailableSlot(Base):
    __tablename__ = "subject_unavailable_slots"

    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id", ondelete="CASCADE"), primary_key=True)
    weekday: Mapped[str] = mapped_column(String(20), primary_key=True)
    session: Mapped[str] = mapped_column(String(20), primary_key=True)
    period_number: Mapped[int] = mapped_column(Integer, primary_key=True)


class TeacherUnavailableSlot(Base):
    __tablename__ = "teacher_unavailable_slots"

    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.teacher_id", ondelete="CASCADE"), primary_key=True)
    weekday: Mapped[str] = mapped_column(String(20), primary_key=True)
    session: Mapped[str] = mapped_column(String(20), primary_key=True)
    period_number: Mapped[int] = mapped_column(Integer, primary_key=True)

class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(300), nullable=False)


SAVED_TIMETABLE_ID = 1  # Chỉ lưu một lời giải, luôn ở dòng này.


class SavedTimetable(Base):
    __tablename__ = "saved_timetable"
    id: Mapped[int] = mapped_column(primary_key=True)
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
