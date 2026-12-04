import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base
from app.routes import timetable
from app.timetable_export import WeeklyGrid, export_weekly_grid
from app.timetable_stats import build_timetable_stats, build_timetable_stats_from_result


class TimetableStatsTests(unittest.TestCase):
    def _sample_schedule(self):
        # 6A1: Toán (T1 Sáng T1), KHTN.L (T1 Chiều T1), Ngữ văn (T2 Sáng T3, T3 Thứ Ba Sáng T1)
        # 6A2: Toán (T1 Sáng T3), Ngữ văn (T2 Sáng T1)
        return [
            {
                "class_id": "C1", "class": "6A1", "subject": "Toán",
                "teacher_id": "T1", "teacher": "GV A",
                "weekday": "Thứ Hai", "session": "Sáng", "period": 1, "slot_id": "S1",
            },
            {
                "class_id": "C1", "class": "6A1", "subject": "KHTN.L",
                "teacher_id": "T1", "teacher": "GV A",
                "weekday": "Thứ Hai", "session": "Chiều", "period": 1, "slot_id": "S2",
            },
            {
                "class_id": "C1", "class": "6A1", "subject": "Ngữ văn",
                "teacher_id": "T2", "teacher": "GV B",
                "weekday": "Thứ Hai", "session": "Sáng", "period": 3, "slot_id": "S3",
            },
            {
                "class_id": "C1", "class": "6A1", "subject": "Ngữ văn",
                "teacher_id": "T3", "teacher": "GV C",
                "weekday": "Thứ Ba", "session": "Sáng", "period": 1, "slot_id": "S4",
            },
            {
                "class_id": "C2", "class": "6A2", "subject": "Toán",
                "teacher_id": "T1", "teacher": "GV A",
                "weekday": "Thứ Hai", "session": "Sáng", "period": 3, "slot_id": "S3",
            },
            {
                "class_id": "C2", "class": "6A2", "subject": "Ngữ văn",
                "teacher_id": "T2", "teacher": "GV B",
                "weekday": "Thứ Hai", "session": "Sáng", "period": 1, "slot_id": "S1",
            },
        ]

    def _sample_slots(self):
        return [
            {"id": "S1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1, "day": 0, "session_order": 0},
            {"id": "S2", "weekday": "Thứ Hai", "session": "Chiều", "period": 1, "day": 0, "session_order": 1},
            {"id": "S3", "weekday": "Thứ Hai", "session": "Sáng", "period": 3, "day": 0, "session_order": 0},
            {"id": "S4", "weekday": "Thứ Ba", "session": "Sáng", "period": 1, "day": 1, "session_order": 0},
        ]

    def test_build_timetable_stats_counts_teachers_matrix_and_daily_distribution(self):
        loads = [
            {"teacher_id": "T1", "teacher": "GV A", "periods": 3, "gaps": 1, "subject_periods": {"Toán": 2, "KHTN.L": 1}},
            {"teacher_id": "T2", "teacher": "GV B", "periods": 2, "gaps": 1, "subject_periods": {"Ngữ văn": 2}},
            {"teacher_id": "T3", "teacher": "GV C", "periods": 1, "gaps": 0, "subject_periods": {"Ngữ văn": 1}},
        ]
        stats = build_timetable_stats(
            schedule=self._sample_schedule(),
            teacher_loads=loads,
            classes={"C1": "6A1", "C2": "6A2"},
            slots=self._sample_slots(),
            subject_order=["Toán", "Ngữ văn", "KHTN.L"],
        )

        # 1. Thống kê giáo viên
        by_id = {t["id"]: t for t in stats["teachers"]}
        self.assertEqual(by_id["T1"]["class_count"], 2)
        self.assertEqual(by_id["T1"]["classes"], ["6A1", "6A2"])
        self.assertEqual(by_id["T2"]["gaps"], 1)
        self.assertEqual(by_id["T3"]["class_count"], 1)

        # 2. Ma trận lớp–môn: 6A1 học Toán+KHTN.L với cùng GV A, Ngữ văn với 2 GV => tổng 3 GV khác nhau
        matrix = stats["class_subject_matrix"]
        self.assertEqual(matrix["subjects"], ["Toán", "Ngữ văn", "KHTN.L"])
        row_6a1 = matrix["rows"][0]
        self.assertEqual([cell["count"] for cell in row_6a1["cells"]], [1, 2, 1])
        self.assertEqual(row_6a1["total_teachers"], 3)
        row_6a2 = matrix["rows"][1]
        self.assertEqual([cell["count"] for cell in row_6a2["cells"]], [1, 1, 0])
        self.assertEqual(row_6a2["total_teachers"], 2)

        # 3. Phân bố buổi & tiết theo ngày của từng giáo viên
        daily = stats["teacher_daily_distribution"]
        self.assertEqual([d["label"] for d in daily["days"]], ["Thứ Hai", "Thứ Ba"])
        rows = {row["id"]: row for row in daily["rows"]}

        # T1: Thứ Hai Sáng 2 tiết (T1, T3) + Chiều 1 tiết (T1) => 1 ngày, 2 buổi, 1 buổi lẻ 1 tiết
        self.assertEqual(rows["T1"]["days_taught"], 1)
        self.assertEqual(rows["T1"]["sessions_taught"], 2)
        self.assertEqual(rows["T1"]["single_period_sessions"], 1)
        self.assertEqual(rows["T1"]["min_per_day"], 3)
        self.assertEqual(rows["T1"]["max_per_day"], 3)
        self.assertEqual(rows["T1"]["cells"][0]["total"], 3)
        self.assertEqual(rows["T1"]["cells"][0]["sessions"], [
            {"session": "Sáng", "count": 2, "periods": [1, 3]},
            {"session": "Chiều", "count": 1, "periods": [1]},
        ])
        self.assertEqual(rows["T1"]["cells"][1]["total"], 0)

        # T2: Thứ Hai Sáng 2 tiết => 1 ngày, 1 buổi, 0 buổi lẻ
        self.assertEqual(rows["T2"]["days_taught"], 1)
        self.assertEqual(rows["T2"]["sessions_taught"], 1)
        self.assertEqual(rows["T2"]["single_period_sessions"], 0)

        # T3: Thứ Ba Sáng 1 tiết => 1 ngày, 1 buổi, 1 buổi lẻ
        self.assertEqual(rows["T3"]["days_taught"], 1)
        self.assertEqual(rows["T3"]["sessions_taught"], 1)
        self.assertEqual(rows["T3"]["single_period_sessions"], 1)
        self.assertEqual(daily["total_single_sessions"], 2)
        self.assertEqual(daily["day_totals"], [
            {
                "total": 5,
                "sessions": [
                    {"session": "Sáng", "count": 4},
                    {"session": "Chiều", "count": 1},
                ],
            },
            {
                "total": 1,
                "sessions": [
                    {"session": "Sáng", "count": 1},
                ],
            },
        ])

    def test_legacy_saved_result_recovers_sample_week_without_precomputed_stats(self):
        sample = self._sample_schedule()
        lessons = [
            {**row, "week": week, "date": f"2026-09-0{week}"}
            for week in (1, 2)
            for row in sample
        ]
        legacy_result = {
            "status": "optimal",
            "lessons": lessons,
            "teacher_loads": [
                {"teacher_id": "T1", "teacher": "GV A", "periods": 3, "gaps": 1},
                {"teacher_id": "T2", "teacher": "GV B", "periods": 2, "gaps": 1},
                {"teacher_id": "T3", "teacher": "GV C", "periods": 1, "gaps": 0},
            ],
            "classes": {"C1": "6A1", "C2": "6A2"},
            "slots": self._sample_slots(),
        }
        stats = build_timetable_stats_from_result(legacy_result, subject_order=["Toán", "Ngữ văn", "KHTN.L"])
        by_id = {t["id"]: t for t in stats["teachers"]}
        self.assertEqual(by_id["T1"]["subject_periods"], {"Toán": 2, "KHTN.L": 1})
        self.assertEqual(by_id["T1"]["class_count"], 2)
        self.assertEqual(stats["class_subject_matrix"]["rows"][0]["total_teachers"], 3)
        self.assertEqual(stats["teacher_daily_distribution"]["total_single_sessions"], 2)
        self.assertEqual([d["total"] for d in stats["teacher_daily_distribution"]["day_totals"]], [5, 1])

    def test_saved_stats_without_day_totals_gets_enriched(self):
        base = build_timetable_stats(
            schedule=self._sample_schedule(),
            teacher_loads=[
                {"teacher_id": "T1", "teacher": "GV A", "periods": 3, "gaps": 1},
                {"teacher_id": "T2", "teacher": "GV B", "periods": 2, "gaps": 1},
                {"teacher_id": "T3", "teacher": "GV C", "periods": 1, "gaps": 0},
            ],
            classes={"C1": "6A1", "C2": "6A2"},
            slots=self._sample_slots(),
            subject_order=["Toán", "Ngữ văn", "KHTN.L"],
        )
        old_daily = {k: v for k, v in base["teacher_daily_distribution"].items() if k != "day_totals"}
        cached_result = {"stats": {**base, "teacher_daily_distribution": old_daily}}
        enriched = build_timetable_stats_from_result(cached_result)
        self.assertEqual(
            enriched["teacher_daily_distribution"]["day_totals"],
            base["teacher_daily_distribution"]["day_totals"],
        )

    def test_get_timetable_stats_endpoint_with_and_without_saved_timetable(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add_all([
                models.Teacher(id="T1", display_name="GV A"),
                models.Subject(id="SUB1", name="Toán"),
            ])

        with patch.object(timetable, "SessionLocal", sessions):
            empty = timetable.get_timetable_stats()
            self.assertFalse(empty["has_saved_timetable"])
            self.assertEqual(len(empty["teachers"]), 1)
            self.assertIsNone(empty["class_subject_matrix"])
            self.assertIsNone(empty["teacher_daily_distribution"])

            with sessions.begin() as session:
                session.add(models.SavedTimetable(
                    id=models.SAVED_TIMETABLE_ID,
                    result={
                        "status": "optimal",
                        "lessons": [{**self._sample_schedule()[0], "week": 1, "date": "2026-09-07"}],
                        "teacher_loads": [{"teacher_id": "T1", "teacher": "GV A", "periods": 1, "gaps": 0}],
                        "classes": {"C1": "6A1"},
                        "slots": self._sample_slots()[:1],
                    },
                ))
            populated = timetable.get_timetable_stats()
            self.assertTrue(populated["has_saved_timetable"])
            self.assertEqual(populated["teachers"][0]["class_count"], 1)
            self.assertEqual(populated["class_subject_matrix"]["rows"][0]["total_teachers"], 1)
            self.assertEqual(populated["teacher_daily_distribution"]["total_single_sessions"], 1)

    def test_save_and_load_saved_timetable_preserves_solve_seconds(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add(models.Subject(id="SUB1", name="Toán"))

        payload = timetable.SavedResult(
            status="optimal",
            message="Đã xếp 1 tiết cho một tuần mẫu, tổng 0 tiết trống xen kẽ của giáo viên.",
            warnings=[],
            semester={"name": "HK1", "start_date": "2026-09-07", "end_date": "2026-09-13", "weeks": 1},
            weeks=[{"week": 1, "start": "2026-09-07", "end": "2026-09-13", "lesson_count": 1, "holidays": []}],
            lessons=[{**self._sample_schedule()[0], "week": 1, "date": "2026-09-07"}],
            teacher_loads=[timetable.TeacherLoad(teacher_id="T1", teacher="GV A", periods=1, gaps=0)],
            classes={"C1": "6A1"},
            slots=self._sample_slots()[:1],
            objective_mode=1,
            solve_seconds=4.56,
        )
        with patch.object(timetable, "SessionLocal", sessions):
            self.assertEqual(timetable.save_timetable(payload), {"saved": True})
            loaded = timetable.load_saved_timetable()
            self.assertAlmostEqual(loaded["solve_seconds"], 4.56)

            legacy_payload = payload.model_copy(update={"solve_seconds": None})
            self.assertEqual(timetable.save_timetable(legacy_payload), {"saved": True})
            loaded_legacy = timetable.load_saved_timetable()
            self.assertIsNone(loaded_legacy["solve_seconds"])

    def test_export_weekly_grid_highlights_subject_cells_and_expands_multiline_height(self):
        from io import BytesIO
        from openpyxl import load_workbook

        response = export_weekly_grid(WeeklyGrid(
            title="Thời khóa biểu môn Toán",
            subtitle="HK1 · Tuần 1",
            headings=["Buổi / Tiết", "Thứ Hai\n07/09/26", "Thứ Ba\n08/09/26"],
            rows=[
                ["Sáng · Tiết 1", "6A · GV A", "—"],
                ["Sáng · Tiết 2", "6A · GV A\n6B · GV B\n7A · GV C\n8A · GV D", ""],
            ],
        ))
        wb = load_workbook(BytesIO(response.body))
        ws = wb.active
        self.assertEqual(ws.cell(4, 2).fill.fgColor.rgb[-6:], "E8F1FA")
        self.assertNotEqual(ws.cell(4, 3).fill.fgColor.rgb[-6:], "E8F1FA")
        self.assertNotEqual(ws.cell(5, 3).fill.fgColor.rgb[-6:], "E8F1FA")
        self.assertEqual(ws.row_dimensions[4].height, 38)
        self.assertGreater(ws.row_dimensions[5].height, 38)


if __name__ == "__main__":
    unittest.main()
