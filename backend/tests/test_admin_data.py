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

    def test_initialize_database_migrates_teacher_subjects_and_drops_lesson_options(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        sessions = sessionmaker(bind=engine)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE teachers (giao_vien_id VARCHAR(40) PRIMARY KEY, ten_hien_thi VARCHAR(100) NOT NULL)"))
            conn.execute(text("CREATE TABLE subjects (mon_id VARCHAR(40) PRIMARY KEY, ten_mon VARCHAR(100) NOT NULL)"))
            conn.execute(text(
                "CREATE TABLE teacher_subjects (teacher_id VARCHAR(40), subject_id VARCHAR(40), PRIMARY KEY (teacher_id, subject_id))"
            ))
            conn.execute(text("CREATE TABLE lesson_options (scope VARCHAR(10) PRIMARY KEY)"))
            conn.execute(text("INSERT INTO teachers VALUES ('TCH-01', 'GV 1')"))
            conn.execute(text("INSERT INTO subjects VALUES ('SUB-01', 'Toán')"))
            conn.execute(text("INSERT INTO teacher_subjects VALUES ('TCH-01', 'SUB-01')"))

        with patch.object(main, "engine", engine), patch.object(main, "SessionLocal", sessions):
            main.initialize_database()

        with engine.connect() as conn:
            tables = {row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
            self.assertNotIn("lesson_options", tables)
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(teacher_subjects)"))}
            self.assertIn("class_ids", cols)
            teacher_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(teachers)"))}
            self.assertEqual(teacher_cols, {"teacher_id", "display_name"})
            subject_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(subjects)"))}
            self.assertEqual(subject_cols, {"subject_id", "name"})
        with sessions() as session:
            row = session.get(models.TeacherSubject, ("TCH-01", "SUB-01"))
            self.assertEqual(row.class_ids, [])

    def test_initialize_database_migrates_vietnamese_columns_and_drops_teacher_busy_note(self):
        engine = create_engine("sqlite://")
        event.listen(engine, "connect", _configure_sqlite)
        self.addCleanup(engine.dispose)
        sessions = sessionmaker(bind=engine)
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE classes (lop_id VARCHAR(40) PRIMARY KEY, ten_lop VARCHAR(80) NOT NULL, khoi INTEGER NOT NULL)"))
            conn.execute(text("CREATE TABLE subjects (mon_id VARCHAR(40) PRIMARY KEY, ten_mon VARCHAR(100) NOT NULL)"))
            conn.execute(text("CREATE TABLE teachers (giao_vien_id VARCHAR(40) PRIMARY KEY, ten_hien_thi VARCHAR(100) NOT NULL)"))
            conn.execute(text(
                "CREATE TABLE semester_config (hoc_ky_id VARCHAR(50) PRIMARY KEY, ten_hoc_ky VARCHAR(100) NOT NULL, "
                "ngay_bat_dau DATE NOT NULL, so_tuan INTEGER NOT NULL)"
            ))
            conn.execute(text(
                "CREATE TABLE school_holidays (ngay_nghi_id VARCHAR(50) PRIMARY KEY, ngay DATE NOT NULL, ten_ngay_nghi VARCHAR(100) NOT NULL)"
            ))
            conn.execute(text(
                "CREATE TABLE time_slots (khung_gio_id VARCHAR(60) PRIMARY KEY, thu VARCHAR(20) NOT NULL, buoi VARCHAR(20) NOT NULL, "
                "tiet_so INTEGER NOT NULL, gio_bat_dau VARCHAR(5) NOT NULL, thoi_luong_phut INTEGER NOT NULL, "
                "nghi_sau_tiet_phut INTEGER NOT NULL, loai_khung VARCHAR(30) NOT NULL, ghi_chu VARCHAR(300) NOT NULL, "
                "CONSTRAINT uq_slot_day_session_kind_period UNIQUE (thu, buoi, loai_khung, tiet_so))"
            ))
            conn.execute(text(
                "CREATE TABLE teacher_unavailable_slots (teacher_id VARCHAR(40) NOT NULL, thu VARCHAR(20) NOT NULL, "
                "buoi VARCHAR(20) NOT NULL, tiet_so INTEGER NOT NULL, ghi_chu VARCHAR(300) NOT NULL, "
                "PRIMARY KEY (teacher_id, thu, buoi, tiet_so), "
                "FOREIGN KEY(teacher_id) REFERENCES teachers (giao_vien_id) ON DELETE CASCADE)"
            ))
            conn.execute(text("INSERT INTO classes VALUES ('CLS-01', '6A', 6)"))
            conn.execute(text("INSERT INTO subjects VALUES ('SUB-01', 'Toán')"))
            conn.execute(text("INSERT INTO teachers VALUES ('TCH-01', 'GV 1')"))
            conn.execute(text("INSERT INTO semester_config VALUES ('HK1', 'Học kỳ 1', '2026-09-07', 18)"))
            conn.execute(text("INSERT INTO school_holidays VALUES ('NN1', '2026-09-02', 'Quốc khánh')"))
            conn.execute(text("INSERT INTO time_slots VALUES ('T2-S-T1', 'Thứ Hai', 'Sáng', 1, '07:00', 45, 5, 'Tiết học', '')"))
            conn.execute(text("INSERT INTO teacher_unavailable_slots VALUES ('TCH-01', 'Thứ Hai', 'Sáng', 1, 'Họp')"))

        with patch.object(main, "engine", engine), patch.object(main, "SessionLocal", sessions):
            main.initialize_database()
            main.initialize_database()  # idempotent on already-migrated DB

        with engine.connect() as conn:
            self.assertEqual(conn.execute(text("PRAGMA foreign_key_check")).fetchall(), [])
            expected_columns = {
                "classes": ["class_id", "name", "grade"],
                "subjects": ["subject_id", "name"],
                "teachers": ["teacher_id", "display_name"],
                "semester_config": ["semester_id", "name", "start_date", "duration_weeks"],
                "school_holidays": ["holiday_id", "date", "name"],
                "time_slots": [
                    "time_slot_id", "weekday", "session", "period_number", "start_time",
                    "duration_minutes", "break_after_minutes", "slot_type",
                ],
                "teacher_unavailable_slots": ["teacher_id", "weekday", "session", "period_number"],
            }
            for table, cols in expected_columns.items():
                actual = [row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))]
                self.assertEqual(actual, cols)

        with patch.object(data, "SessionLocal", sessions):
            admin_data = data.get_admin_data()
            self.assertEqual(admin_data["tables"]["GV_Ban"], [
                {"giao_vien_id": "TCH-01", "thu": "Thứ Hai", "buoi": "Sáng", "tiet_so": 1},
            ])
            self.assertEqual(admin_data["columns"]["GV_Ban"], ["giao_vien_id", "thu", "buoi", "tiet_so"])


if __name__ == "__main__":
    unittest.main()
