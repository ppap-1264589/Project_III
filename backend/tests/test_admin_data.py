from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app import main, models
from app.database import Base, _checkpoint_after_commit, _configure_sqlite, checkpoint_database
from app.input_schema import SHEETS
from app.routes import data


class AdminDataTests(unittest.TestCase):
    def _make_sessions(self):
        engine = create_engine("sqlite://")
        event.listen(engine, "connect", _configure_sqlite)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)

    def test_get_admin_data_returns_all_tables_and_columns(self):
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
            ])
            session.flush()
            session.add_all([
                models.TeacherUnavailableSlot(
                    teacher_id="TCH-01", weekday="Thứ Hai", session="Sáng", period_number=1,
                ),
                models.ClassUnavailableSlot(
                    class_id="CLS-01", weekday="Thứ Hai", session="Sáng", period_number=1,
                ),
            ])

        with patch.object(data, "SessionLocal", sessions):
            combined = data.get_admin_data()

        self.assertEqual(list(combined["tables"]), list(SHEETS.keys()))
        self.assertEqual(combined["columns"], {name: list(cols) for name, cols in SHEETS.items()})
        self.assertEqual(len(combined["tables"]["GV_Ban"]), 1)
        self.assertEqual(len(combined["tables"]["Lop_Ban"]), 1)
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

    def test_teacher_subject_classes_save_validate_and_prune_on_class_delete(self):
        sessions = self._make_sessions()
        with sessions.begin() as session:
            session.add_all([
                models.SchoolClass(id="CLS-01", name="6A", grade=6),
                models.SchoolClass(id="CLS-02", name="6B", grade=6),
                models.Subject(id="SUB-01", name="Toán"),
                models.Teacher(id="TCH-01", display_name="GV 1"),
            ])

        with patch.object(data, "SessionLocal", sessions):
            saved = data.save_admin_changes({"tables": {
                "GV_Mon": [{"giao_vien_id": "TCH-01", "mon_id": "SUB-01", "lop_ids": ["CLS-02", "CLS-01"]}],
            }})
            self.assertEqual(saved["tables"]["GV_Mon"], [
                {"giao_vien_id": "TCH-01", "mon_id": "SUB-01", "lop_ids": ["CLS-01", "CLS-02"]},
            ])

            with self.assertRaises(HTTPException) as ctx:
                data.save_admin_changes({"tables": {
                    "GV_Mon": [{"giao_vien_id": "TCH-01", "mon_id": "SUB-01", "lop_ids": ["UNKNOWN"]}],
                }})
            self.assertEqual(ctx.exception.status_code, 422)
            self.assertEqual(ctx.exception.detail["errors"][0]["code"], "UNKNOWN_CLASS")
            self.assertEqual(ctx.exception.detail["errors"][0]["row"], 1)

            pruned = data.save_admin_changes({"tables": {
                "Lop": [{"lop_id": "CLS-02", "ten_lop": "6B", "khoi": 6}],
            }})
            self.assertEqual(pruned["tables"]["GV_Mon"], [
                {"giao_vien_id": "TCH-01", "mon_id": "SUB-01", "lop_ids": ["CLS-02"]},
            ])
            self.assertEqual(pruned["removed"]["GV_Mon"], 1)

    def test_subject_unavailability_saves_and_prunes_on_subject_or_slot_delete(self):
        sessions = self._make_sessions()
        with sessions.begin() as session:
            session.add_all([
                models.Subject(id="SUB-01", name="Thể dục"),
                models.TimeSlot(
                    id="TS-1", weekday="Thứ Hai", session="Sáng", period_number=1,
                    start_time="07:00", duration_minutes=45, break_after_minutes=5,
                    slot_type="Tiết học",
                ),
            ])

        with patch.object(data, "SessionLocal", sessions):
            saved = data.save_admin_changes({"tables": {
                "Mon_Ban": [{"mon_id": "SUB-01", "thu": "Thứ Hai", "buoi": "Sáng", "tiet_so": 1}],
            }})
            self.assertEqual(len(saved["tables"]["Mon_Ban"]), 1)
            self.assertEqual(data.data_summary()["counts"]["subject_unavailable_slots"], 1)

            pruned = data.save_admin_changes({"tables": {"Mon": []}})
            self.assertEqual(pruned["tables"]["Mon_Ban"], [])
            self.assertEqual(pruned["removed"]["Mon_Ban"], 1)

    def test_initialize_database_creates_schema_default_minimum_and_lesson_block_cascades(self):
        engine = create_engine("sqlite://")
        event.listen(engine, "connect", _configure_sqlite)
        self.addCleanup(engine.dispose)
        sessions = sessionmaker(bind=engine)

        with patch.object(main, "engine", engine), patch.object(main, "SessionLocal", sessions):
            main.initialize_database()
            main.initialize_database()  # idempotent

        with engine.connect() as conn:
            self.assertEqual(conn.execute(text("PRAGMA foreign_key_check")).fetchall(), [])
            fks = {
                (row[2], row[3], row[4], (row[6] or "").upper())
                for row in conn.execute(text("PRAGMA foreign_key_list(lesson_block_rules)"))
            }
            self.assertEqual(fks, {
                ("classes", "class_id", "class_id", "CASCADE"),
                ("subjects", "subject_id", "subject_id", "CASCADE"),
            })

        with sessions.begin() as session:
            self.assertEqual(session.get(models.AppSetting, "minimum_periods_per_teacher").value, "19")
            session.add_all([
                models.SchoolClass(id="CLS-01", name="6A", grade=6),
                models.SchoolClass(id="CLS-02", name="6B", grade=6),
                models.Subject(id="SUB-01", name="Toán"),
                models.Subject(id="SUB-02", name="Văn"),
            ])
            session.flush()
            session.add_all([
                models.LessonBlockRule(
                    class_id="CLS-01", subject_id="SUB-01", sizes=[2, 2],
                    distribution="different_days", same_teacher=True, teacher_groups=[[0, 1]],
                ),
                models.LessonBlockRule(
                    class_id="CLS-02", subject_id="SUB-02", sizes=[2, 2],
                    distribution="different_days", same_teacher=True, teacher_groups=[[0, 1]],
                ),
            ])

        with patch.object(data, "SessionLocal", sessions):
            data.save_admin_changes({"tables": {"Lop": [{"lop_id": "CLS-02", "ten_lop": "6B", "khoi": 6}]}})
            with sessions() as session:
                self.assertIsNone(session.get(models.LessonBlockRule, ("CLS-01", "SUB-01")))
                self.assertIsNotNone(session.get(models.LessonBlockRule, ("CLS-02", "SUB-02")))

            data.clear_all_data()
            with sessions() as session:
                self.assertIsNone(session.get(models.LessonBlockRule, ("CLS-02", "SUB-02")))
                self.assertIsNotNone(session.get(models.AppSetting, "minimum_periods_per_teacher"))


if __name__ == "__main__":
    unittest.main()
