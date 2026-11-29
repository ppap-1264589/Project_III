import unittest

from app.solver import solve_timetable


class SolverTests(unittest.TestCase):
    def solve(self, *, demands, qualified, slots, busy=(), class_busy=(), teachers=None, **rules):
        teachers = teachers or {teacher_id: teacher_id for teacher_id, _ in qualified}
        subjects = {subject_id: subject_id for _, subject_id in demands}
        classes = {class_id: class_id for class_id, _ in demands}
        return solve_timetable(
            demands=demands,
            qualified=qualified,
            slots=slots,
            busy=busy,
            class_busy=class_busy,
            teacher_names=teachers,
            class_names=classes,
            subject_names=subjects,
            min_periods=1,
            workers=1,
            **rules,
        )

    def test_minimum_shortfall_makes_schedule_infeasible(self):
        result = self.solve(
            demands={("C1", "S1"): 1},
            qualified={("T1", "S1")},
            slots=[{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}],
            teachers={"T1": "Teacher 1", "T2": "Teacher 2"},
        )

        self.assertEqual(result["status"], "infeasible")
        self.assertNotIn("schedule", result)
        self.assertTrue(any("Teacher 2" in problem for problem in result["problems"]))

    def test_objective_balances_load_when_assignment_allows_it(self):
        result = self.solve(
            demands={("C1", "S1"): 1, ("C2", "S1"): 1},
            qualified={("T1", "S1"), ("T2", "S1")},
            slots=[
                {"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1},
                {"id": "P2", "weekday": "Thứ Hai", "session": "Sáng", "period": 2},
            ],
        )

        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["periods"] for row in result["teacher_loads"]], [1, 1])
        self.assertEqual(result["warnings"], [])

    def test_class_cannot_be_double_booked(self):
        result = self.solve(
            demands={("C1", "S1"): 1, ("C1", "S2"): 1},
            qualified={("T1", "S1"), ("T1", "S2")},
            slots=[{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}],
        )

        self.assertEqual(result["status"], "infeasible")

    def test_teacher_cannot_be_double_booked(self):
        result = self.solve(
            demands={("C1", "S1"): 1, ("C2", "S1"): 1},
            qualified={("T1", "S1")},
            slots=[{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}],
        )

        self.assertEqual(result["status"], "infeasible")

    def test_blocked_class_slot_is_not_assigned(self):
        result = self.solve(
            demands={("C1", "S1"): 1},
            qualified={("T1", "S1")},
            slots=[
                {"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1},
                {"id": "P2", "weekday": "Thứ Ba", "session": "Sáng", "period": 1},
            ],
            class_busy={("C1", "Thứ Hai", "Sáng", 1)},
        )

        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["slot_id"] for row in result["schedule"]], ["P2"])

    def test_blocked_teacher_slot_is_not_assigned(self):
        result = self.solve(
            demands={("C1", "S1"): 1},
            qualified={("T1", "S1")},
            slots=[
                {"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1},
                {"id": "P2", "weekday": "Thứ Ba", "session": "Sáng", "period": 1},
            ],
            busy={("T1", "Thứ Hai", "Sáng", 1)},
        )

        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["slot_id"] for row in result["schedule"]], ["P2"])


    def test_teachers_can_split_blocks_but_each_block_has_one_teacher(self):
        pair = ("C1", "S1")
        slots = [
            {"id": f"{day}-{period}", "weekday": day, "session": "Sáng", "period": period}
            for day in ("Thứ Hai", "Thứ Ba") for period in (1, 2)
        ]
        inputs = {
            "demands": {pair: 4},
            "qualified": {("T1", "S1"), ("T2", "S1")},
            "slots": slots,
            "max_periods": 2,
        }
        result = self.solve(**inputs, block_rules={pair: ([2, 2], "different_days", False)})
        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["periods"] for row in result["teacher_loads"]], [2, 2])
        first, second, third, fourth = result["schedule"]
        self.assertEqual(first["teacher_id"], second["teacher_id"])
        self.assertEqual(third["teacher_id"], fourth["teacher_id"])
        self.assertNotEqual(first["teacher_id"], third["teacher_id"])
        result = self.solve(**inputs, block_rules={pair: ([2, 2], "different_days", True)})
        self.assertEqual(result["status"], "infeasible")

    def test_same_teacher_can_teach_all_blocks_when_available(self):
        pair = ("C1", "S1")
        result = self.solve(
            demands={pair: 4}, qualified={("T1", "S1")},
            slots=[{"id": str(i), "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in range(1, 6)],
            block_rules={pair: ([2, 2], "same_session", True)},
        )
        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["period"] for row in result["schedule"]], [1, 2, 4, 5])
        self.assertEqual({row["teacher_id"] for row in result["schedule"]}, {"T1"})

    def test_distribution_and_touching_blocks(self):
        pair = ("C1", "S1")
        for second_session, expected in [
            ("Sáng", ["infeasible", "infeasible", "infeasible"]),
            ("Chiều", ["optimal", "optimal", "infeasible"]),
        ]:
            slots = [
                {"id": str(i), "weekday": "Thứ Hai", "session": "Sáng" if i <= 2 else second_session,
                 "period": i - 2 if i > 2 and second_session == "Chiều" else i}
                for i in range(1, 5)
            ]
            for distribution, status in zip(("same_session", "different_sessions", "different_days"), expected):
                with self.subTest(second_session=second_session, distribution=distribution):
                    result = self.solve(
                        demands={pair: 4}, qualified={("T1", "S1")}, slots=slots,
                        block_rules={pair: ([2, 2], distribution, False)},
                    )
                    self.assertEqual(result["status"], status)

    def test_changed_demand_requires_updating_rule(self):
        pair = ("C1", "S1")
        result = self.solve(
            demands={pair: 3}, qualified={("T1", "S1")}, slots=[],
            block_rules={pair: ([2, 2], "same_session", False)},
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("nhu cầu 3 tiết/tuần", result["problems"][0])


    def test_daily_minimum_combines_sessions_and_allows_a_day_off(self):
        pair = ("C1", "S1")
        slots = [
            {"id": "morning", "weekday": "Thứ Hai", "session": "Sáng", "period": 1},
            {"id": "afternoon", "weekday": "Thứ 2", "session": "Chiều", "period": 1},
            {"id": "next-day", "weekday": "Thứ Ba", "session": "Sáng", "period": 1},
        ]
        result = self.solve(
            demands={pair: 2}, qualified={("T1", "S1")}, slots=slots, min_daily_periods=2,
        )
        self.assertEqual(result["status"], "optimal")
        self.assertEqual({row["slot_id"] for row in result["schedule"]}, {"morning", "afternoon"})

    def test_daily_maximum_counts_each_period_of_a_block(self):
        pair = ("C1", "S1")
        slots = [{"id": str(i), "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in (1, 2)]
        for cap, status in [(0, "infeasible"), (1, "infeasible"), (2, "optimal")]:
            with self.subTest(cap=cap):
                result = self.solve(
                    demands={pair: 2}, qualified={("T1", "S1")}, slots=slots, max_daily_periods=cap,
                    block_rules={pair: ([2], "same_session", False)},
                )
                self.assertEqual(result["status"], status)


if __name__ == "__main__":
    unittest.main()
