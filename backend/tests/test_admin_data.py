from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base, _checkpoint_after_commit, _configure_sqlite, checkpoint_database
from app.input_schema import INPUT_SHEETS
from app.routes import data


class AdminDataTests(unittest.TestCase):
    def _make_sessions(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)

    def test_get_admin_data_combines_input_and_availability_tables(self):
        sessions = self._make_sessions()
        with sessions.begin() as session:
            session.add_all([
                models.SchoolClass(id="CLS-01", name="6A", grade=6),
                models.Teacher(id="TCH-01", display_name="GV 1"),
                models.TimeSlot(
                    id="TS-1", weekday="Thứ Hai", session="Sáng", period_number=1,
                    start_time="07:00", duration_minutes=45, break_after_minutes=5,
                    slot_type="Tiết học",
                ),
                models.TeacherUnavailableSlot(
                    teacher_id="TCH-01", weekday="Thứ Hai", session="Sáng", period_number=1, note="Họp",
                ),
                models.ClassUnavailableSlot(
                    class_id="CLS-01", weekday="Thứ Hai", session="Sáng", period_number=1,
                ),
            ])

        with patch.object(data, "SessionLocal", sessions):
            combined = data.get_admin_data()
            expected_tables = {
                **data.get_input_data()["tables"],
                **data.get_teacher_unavailability()["tables"],
                **data.get_class_unavailability()["tables"],
            }
            expected_columns = {
                **data.get_input_data()["columns"],
                **data.get_teacher_unavailability()["columns"],
                **data.get_class_unavailability()["columns"],
            }

        self.assertEqual(list(combined["tables"]), [*INPUT_SHEETS.keys(), "GV_Ban", "Lop_Ban"])
        self.assertEqual(combined["tables"], expected_tables)
        self.assertEqual(combined["columns"], expected_columns)
        self.assertTrue(combined["has_clearable_data"])

    def test_saved_timetable_detection_without_other_rows(self):
        sessions = self._make_sessions()
        with patch.object(data, "SessionLocal", sessions):
            self.assertFalse(data.get_admin_data()["has_clearable_data"])
            self.assertFalse(data.data_summary()["has_saved_timetable"])

        with sessions.begin() as session:
            session.add(models.SavedTimetable(id=models.SAVED_TIMETABLE_ID, result={"status": "optimal"}))

        with patch.object(data, "SessionLocal", sessions):
            self.assertTrue(data.get_admin_data()["has_clearable_data"])
            self.assertTrue(data.get_input_data()["has_clearable_data"])
            self.assertTrue(data.data_summary()["has_saved_timetable"])

    def test_objective_setting_only_allows_feasible_or_gap_minimization(self):
        sessions = self._make_sessions()
        with patch.object(data, "SessionLocal", sessions):
            self.assertEqual(data.get_objective(), {"objective_mode": 0})
            self.assertEqual(data.update_objective(data.ObjectiveUpdate(objective_mode=1)), {"objective_mode": 1})
            self.assertEqual(data.get_objective(), {"objective_mode": 1})
            self.assertEqual(data.update_objective(data.ObjectiveUpdate(objective_mode=0)), {"objective_mode": 0})
            with self.assertRaises(ValidationError):
                data.ObjectiveUpdate(objective_mode=2)

        with sessions.begin() as session:
            session.merge(models.AppSetting(key="objective_mode", value="2"))
        with patch.object(data, "SessionLocal", sessions):
            self.assertEqual(data.get_objective(), {"objective_mode": 1})

    def test_wal_checkpoint_flushes_writes_into_main_db_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "sample.db"
            file_engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
            event.listen(file_engine, "connect", _configure_sqlite)
            Base.metadata.create_all(file_engine)
            sessions = sessionmaker(bind=file_engine, autoflush=False, expire_on_commit=False)
            event.listen(sessions, "after_commit", _checkpoint_after_commit)
            try:
                with sessions.begin() as session:
                    session.add(models.SavedTimetable(
                        id=models.SAVED_TIMETABLE_ID,
                        result={"status": "optimal", "payload": "x" * 20000},
                    ))
                wal_path = Path(f"{db_path}-wal")
                self.assertTrue(db_path.exists())
                self.assertGreater(db_path.stat().st_size, 20000)
                if wal_path.exists():
                    self.assertEqual(wal_path.stat().st_size, 0)
            finally:
                checkpoint_database(file_engine)
                file_engine.dispose()
            self.assertFalse(Path(f"{db_path}-wal").exists())
            self.assertFalse(Path(f"{db_path}-shm").exists())


if __name__ == "__main__":
    unittest.main()
