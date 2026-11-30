import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base
from app.db_io import TABLES, replace_all
from app.routes import lesson_options


class LessonOptionTests(unittest.TestCase):
    def test_busy_slots_and_choices_are_filtered_for_both_modes(self):
        when = ("Thứ Hai", "Sáng", 1)
        inputs = {
            "class_names": {"C1": "6A", "C2": "6B"},
            "subject_names": {"S": "Toán"},
            "teacher_names": {"T1": "GV 1", "T2": "GV 2"},
            "slots": [{"id": "P", "weekday": when[0], "session": when[1], "period": when[2]}],
            "demands": {("C1", "S"): 1, ("C2", "S"): 1},
            "qualified": {("T1", "S"), ("T2", "S")},
            "class_busy": {("C1", *when)},
            "busy": {("T1", *when)},
            "lesson_options": [],
        }
        self.assertEqual(lesson_options.busy_slot_ids(inputs, "class"), {"C1": ["P"]})
        self.assertEqual(lesson_options.busy_slot_ids(inputs, "teacher"), {"T1": ["P"]})
        self.assertEqual(lesson_options.busy_slot_ids(inputs, "subject"), {})
        for scope, owner, expected in [
            ("class", "C1", set()),
            ("teacher", "T1", set()),
            ("subject", "S", {("C2", "S", "T2")}),
        ]:
            with self.subTest(scope=scope):
                _, choices = lesson_options.editor_data(inputs, scope, owner, "P")
                self.assertEqual(choices, {"allow": expected, "forbid": expected})

    def test_cross_scope_conflicts_and_clearing(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add_all([
                models.SchoolClass(id="C", name="6A", grade=6),
                models.Subject(id="S", name="Toán"),
                models.Teacher(id="T1", display_name="Giáo viên 1"),
                models.Teacher(id="T2", display_name="Giáo viên 2"),
                models.TeacherSubject(teacher_id="T1", subject_id="S"),
                models.TeacherSubject(teacher_id="T2", subject_id="S"),
                models.ClassSubjectDemand(class_id="C", subject_id="S", periods_per_week=1),
                models.TimeSlot(id="P", weekday="Thứ Hai", session="Sáng", period_number=1,
                                start_time="07:00", duration_minutes=45, break_after_minutes=0,
                                slot_type="Tiết học"),
            ])

        first, second = ("C", "S", "T1"), ("C", "S", "T2")
        with patch.object(lesson_options, "SessionLocal", sessions):
            update = lesson_options.OptionUpdate(assignments={first, second}, previous=set())
            lesson_options.save_options("class", "C", "P", "allow", update)
            self.assertEqual(lesson_options.read_options("class", "C", "P")["saved"]["allow"],
                             [first, second])
            self.assertEqual(lesson_options.read_options("teacher", "T1", "P")["choices"]["forbid"], [])
            update = lesson_options.OptionUpdate(assignments={first}, previous=set())
            with self.assertRaises(HTTPException) as conflict:
                lesson_options.save_options("subject", "S", "P", "forbid", update)
            self.assertEqual(conflict.exception.status_code, 409)
            with self.assertRaises(HTTPException) as stale:
                lesson_options.save_options("class", "C", "P", "allow", update)
            self.assertEqual(stale.exception.status_code, 409)

            clear = lesson_options.OptionUpdate(assignments=set(), previous={first, second})
            lesson_options.save_options("class", "C", "P", "allow", clear)
            lesson_options.save_options("subject", "S", "P", "forbid", update)
            self.assertEqual(lesson_options.read_options("class", "C", "P")["choices"]["allow"], [second])
            allowed = ("allow", "P", *second)
            batch = lesson_options.BatchOptionUpdate(rows={allowed}, previous=set())
            lesson_options.save_batch("class", batch, preview=True)
            self.assertEqual(lesson_options.read_options("class")["rows"], [])
            conflicting = lesson_options.BatchOptionUpdate(
                rows={allowed, ("allow", "P", *first)}, previous=set(),
            )
            with self.assertRaises(HTTPException) as invalid_batch:
                lesson_options.save_batch("class", conflicting)
            self.assertEqual(invalid_batch.exception.status_code, 409)
            self.assertEqual(lesson_options.read_options("class")["rows"], [])
            lesson_options.save_batch("class", batch)
            self.assertEqual(lesson_options.read_options("class")["rows"], [allowed])
            delete_scope = lesson_options.BatchOptionUpdate(rows=set(), previous={allowed})
            lesson_options.save_batch("class", delete_scope)
            self.assertEqual(lesson_options.read_options("class")["rows"], [])
            self.assertEqual(lesson_options.read_options("subject")["rows"], [("forbid", "P", *first)])
            overview = lesson_options.read_options()
            self.assertEqual(overview["rows_by_scope"], {
                "class": [],
                "subject": [("forbid", "P", *first)],
                "teacher": [],
            })
            self.assertEqual([slot["id"] for slot in overview["slots"]], ["P"])
            with sessions.begin() as session:
                replace_all(session, {name: [] for name in TABLES})
            self.assertEqual(lesson_options.read_options("subject")["counts"], [])
