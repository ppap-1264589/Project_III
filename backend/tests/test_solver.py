import unittest
from unittest.mock import patch

from ortools.sat.python import cp_model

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
        self.assertEqual({item["code"] for item in result["diagnostics"]},
                         {"WEEKLY_MINIMUM_EXCEEDS_DEMAND", "TEACHER_WITHOUT_SUBJECT"})
        self.assertTrue(all(item["cause"] and item["action"] for item in result["diagnostics"]))

    def test_lesson_options_apply_to_single_periods_and_blocks(self):
        inputs = {
            "demands": {("C1", "S1"): 2},
            "qualified": {("T1", "S1"), ("T2", "S1")},
            "slots": [{"id": f"P{i}", "weekday": "Thứ Hai", "session": "Sáng", "period": i}
                      for i in range(1, 4)],
            "busy": set(),
            "class_busy": set(),
            "class_names": {"C1": "C1"},
            "subject_names": {"S1": "S1"},
            "teacher_names": {"T1": "T1", "T2": "T2"},
            "min_periods": 0,
            "workers": 1,
            "lesson_options": [
                ("class", "allow", "P2", "C1", "S1", "T1"),
                ("teacher", "forbid", "P1", "C1", "S1", "T1"),
                ("subject", "forbid", "P3", "C1", "S1", "T2"),
            ],
        }
        for block_rules in ({}, {("C1", "S1"): ([2], "same_session", True)}):
            with self.subTest(block_rules=block_rules):
                result = solve_timetable(**inputs, block_rules=block_rules)
                self.assertEqual(result["status"], "optimal")
                self.assertEqual([(row["slot_id"], row["teacher_id"]) for row in result["schedule"]],
                                 [("P2", "T1"), ("P3", "T1")])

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

    def test_subject_balance_only_breaks_ties_in_teacher_gaps(self):
        slots = [{"id": f"P{i}", "weekday": "Thứ Hai", "session": "Sáng", "period": i}
                 for i in range(1, 5)]
        for last_slot, expected in [
            ("P2", [{"S1": 1, "S2": 1}, {"S1": 1, "S2": 1}]),
            ("P4", [{"S1": 2}, {"S2": 2}]),
        ]:
            with self.subTest(last_slot=last_slot):
                result = self.solve(
                    demands={("C1", "S1"): 1, ("C2", "S2"): 1, ("C3", "S1"): 1, ("C4", "S2"): 1},
                    qualified={(teacher, subject) for teacher in ("T1", "T2") for subject in ("S1", "S2")},
                    slots=slots,
                    class_busy={
                        (class_id, slot["weekday"], slot["session"], slot["period"])
                        for class_id, assigned_slot in zip(("C1", "C2", "C3", "C4"),
                                                           ("P1", "P3", "P2", last_slot))
                        for slot in slots if slot["id"] != assigned_slot
                    },
                    lesson_options=[
                        ("class", "allow", "P1", "C1", "S1", "T1"),
                        ("class", "allow", "P3", "C2", "S2", "T2"),
                    ],
                    objective_mode=2,
                    max_periods=2,
                )
                self.assertEqual(result["status"], "optimal")
                self.assertEqual([row["gaps"] for row in result["teacher_loads"]], [0, 0])
                self.assertEqual([row["subject_periods"] for row in result["teacher_loads"]], expected)

    def test_teacher_cannot_be_double_booked(self):
        result = self.solve(
            demands={("C1", "S1"): 1, ("C2", "S1"): 1},
            qualified={("T1", "S1")},
            slots=[{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}],
        )

        self.assertEqual(result["status"], "infeasible")
        self.assertTrue(any("Lớp C1" in reason and "tiết 1" in reason for reason in result["problems"]))
        self.assertTrue(any("Lớp C2" in reason and "tiết 1" in reason for reason in result["problems"]))
        self.assertEqual([item["code"] for item in result["diagnostics"]],
                         ["CONFLICT_DEMAND", "CONFLICT_DEMAND"])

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
        result = self.solve(**inputs, block_rules={pair: ([2, 2], "different_days", True, [[0, 1]])})
        self.assertEqual(result["status"], "infeasible")

    def test_teacher_groups_link_equal_size_blocks_and_keep_other_blocks_free(self):
        pair = ("C1", "S1")
        slots = [
            {"id": f"{day}-{period}", "weekday": day, "session": "Sáng", "period": period}
            for day, length in [("Thứ Hai", 2), ("Thứ Ba", 1), ("Thứ Tư", 1), ("Thứ Năm", 1)]
            for period in range(1, length + 1)
        ]
        rules = {pair: ([2, 1, 1, 1], "different_days", False, [[0], [1, 2]])}
        inputs = {"demands": {pair: 5}, "slots": slots, "block_rules": rules}
        result = self.solve(**inputs, qualified={("T1", "S1"), ("T2", "S1")})
        self.assertEqual(result["status"], "optimal")
        first_teacher = result["schedule"][0]["teacher_id"]
        self.assertEqual(first_teacher, result["schedule"][1]["teacher_id"])
        self.assertGreaterEqual(sum(row["teacher_id"] != first_teacher for row in result["schedule"]), 2)

        result = self.solve(**inputs, qualified={("T1", "S1")})
        self.assertEqual(result["status"], "infeasible")

        inputs["block_rules"] = {pair: ([2, 1, 1, 1], "different_days", False, [])}
        result = self.solve(**inputs, qualified={("T1", "S1")})
        self.assertEqual(result["status"], "optimal")

    def test_ungrouped_block_can_share_a_teacher_with_either_group(self):
        pair = ("C1", "S1")
        days = ("Thứ Hai", "Thứ Ba", "Thứ Tư")
        slots = [
            {"id": f"P{i}", "weekday": day, "session": "Sáng", "period": 1}
            for i, day in enumerate(days)
        ]
        for free_teacher in ("T1", "T2"):
            with self.subTest(free_teacher=free_teacher):
                result = self.solve(
                    demands={pair: 3}, qualified={("T1", "S1"), ("T2", "S1")},
                    slots=slots, max_daily_periods=1,
                    block_rules={pair: ([1, 1, 1], "different_days", False, [[0], [1]])},
                    lesson_options=[
                        ("class", "allow", f"P{i}", *pair, teacher)
                        for i, teacher in enumerate(("T1", "T2", free_teacher))
                    ],
                )
                self.assertEqual(result["status"], "optimal")
                self.assertEqual([row["teacher_id"] for row in result["schedule"]],
                                 ["T1", "T2", free_teacher])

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
        self.assertEqual([item["code"] for item in result["diagnostics"]],
                         ["LESSON_BLOCK_DEMAND_MISMATCH", "MISSING_LESSON_SLOTS"])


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
                if status == "infeasible":
                    self.assertTrue(any(f"T1, Thứ Hai: tối đa {cap} tiết" in reason
                                        for reason in result["problems"]))

    def test_feasible_schedule_names_remaining_gaps(self):
        slots = [{"id": str(i), "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in (1, 2, 3)]
        solve_model = cp_model.CpSolver.Solve

        def stop_after_solution(solver, model):
            self.assertEqual(solve_model(solver, model), cp_model.OPTIMAL)
            return cp_model.FEASIBLE

        with patch.object(cp_model.CpSolver, "Solve", stop_after_solution), \
             patch.object(cp_model.CpSolver, "BestObjectiveBound", return_value=0):
            result = self.solve(
                demands={("C1", "S1"): 2}, qualified={("T1", "S1")}, slots=slots,
                class_busy={("C1", "Thứ Hai", "Sáng", 2)},
            )
        self.assertEqual(result["status"], "feasible")
        self.assertEqual(len(result["schedule"]), 2)
        self.assertIn("đáp ứng toàn bộ ràng buộc bắt buộc", result["message"])
        self.assertIn("T1 · Thứ Hai · Sáng · trống tiết 2.", result["warnings"])

    def test_timeout_does_not_report_a_conflict(self):
        result = self.solve(
            demands={("C1", "S1"): 1}, qualified={("T1", "S1")},
            slots=[{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}],
            time_limit=0,
        )
        self.assertEqual(result["status"], "timeout")
        self.assertNotIn("schedule", result)
        self.assertIn("Chưa đủ thông tin", result["message"])

    def test_returns_first_schedule_if_optimizer_times_out(self):
        slots = [{"id": str(i), "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in (1, 2, 3)]
        solve_model = cp_model.CpSolver.Solve

        def time_out_during_optimization(solver, model):
            if model.HasObjective():
                return cp_model.UNKNOWN
            return solve_model(solver, model)

        with patch.object(cp_model.CpSolver, "Solve", time_out_during_optimization):
            result = self.solve(
                demands={("C1", "S1"): 2}, qualified={("T1", "S1")}, slots=slots,
                class_busy={("C1", "Thứ Hai", "Sáng", 2)},
            )
        self.assertEqual(result["status"], "feasible")
        self.assertEqual({row["slot_id"] for row in result["schedule"]}, {"1", "3"})
        self.assertEqual(result["teacher_loads"][0]["gaps"], 1)


    def test_daily_maximum_counts_every_period_in_a_block(self):
        pair = ("C1", "S1")
        inputs = dict(
            demands={pair: 3},
            qualified={("T1", "S1")},
            slots=[
                {"id": f"{day}-{period}", "weekday": day, "session": "Sáng", "period": period}
                for day, periods in (("Thứ Hai", (1, 2)), ("Thứ Ba", (1,)))
                for period in periods
            ],
            block_rules={pair: ([2, 1], "different_days", True, [[0, 1]])},
        )
        result = self.solve(**inputs, max_daily_periods=2)
        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["slot_id"] for row in result["schedule"]],
                         ["Thứ Hai-1", "Thứ Hai-2", "Thứ Ba-1"])
        result = self.solve(**inputs, max_daily_periods=1)
        self.assertEqual(result["status"], "infeasible")
        self.assertIn("CONFLICT_DAILY_LIMIT", {issue["code"] for issue in result["diagnostics"]})


if __name__ == "__main__":
    unittest.main()
