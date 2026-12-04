import unittest
from unittest.mock import patch

from ortools.sat.python import cp_model

from app.solver import solve_timetable


class SolverTests(unittest.TestCase):
    def solve(self, *, demands, qualified, slots, teacher_busy=(), class_busy=(), teachers=None, **rules):
        teachers = teachers or {teacher_id: teacher_id for teacher_id, _ in qualified}
        subjects = {subject_id: subject_id for _, subject_id in demands}
        classes = {class_id: class_id for class_id, _ in demands}
        return solve_timetable(
            demands=demands,
            teacher_subjects=qualified,
            slots=slots,
            teacher_busy=teacher_busy,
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

    def test_qualified_classes_restrict_single_periods_and_blocks(self):
        slots = [{"id": f"P{i}", "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in range(1, 5)]
        inputs = {
            "demands": {("C1", "S1"): 2, ("C2", "S1"): 2},
            "teacher_subjects": {("T1", "S1"), ("T2", "S1")},
            "teacher_subject_classes": {("T1", "S1"): {"C1"}, ("T2", "S1"): {"C2"}},
            "slots": slots,
            "teacher_busy": set(),
            "class_busy": set(),
            "class_names": {"C1": "6A", "C2": "6B"},
            "subject_names": {"S1": "Toán"},
            "teacher_names": {"T1": "GV 1", "T2": "GV 2"},
            "min_periods": 0,
            "workers": 1,
        }
        for block_rules in ({}, {("C1", "S1"): ([2], "same_session", True), ("C2", "S1"): ([2], "same_session", True)}):
            with self.subTest(block_rules=block_rules):
                result = solve_timetable(**inputs, block_rules=block_rules)
                self.assertEqual(result["status"], "optimal")
                by_class = {row["class_id"]: row["teacher_id"] for row in result["schedule"]}
                self.assertEqual(by_class, {"C1": "T1", "C2": "T2"})

        infeasible = solve_timetable(**{**inputs, "teacher_subject_classes": {("T1", "S1"): {"C1"}, ("T2", "S1"): {"C1"}}})
        self.assertEqual(infeasible["status"], "infeasible")
        self.assertEqual([item["code"] for item in infeasible["diagnostics"]], ["CLASS_SUBJECT_WITHOUT_TEACHER"])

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

    def test_objective_mode_zero_skips_gap_optimization(self):
        slots = [{"id": str(i), "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in (1, 2, 3)]
        solve_model = cp_model.CpSolver.Solve
        calls = []

        def record_solve(solver, model):
            calls.append(model.HasObjective())
            return solve_model(solver, model)

        with patch.object(cp_model.CpSolver, "Solve", record_solve):
            result = self.solve(
                demands={("C1", "S1"): 2}, qualified={("T1", "S1")}, slots=slots,
                class_busy={("C1", "Thứ Hai", "Sáng", 2)},
                objective_mode=0,
            )
        self.assertEqual(result["status"], "feasible")
        self.assertEqual(result["objective_mode"], 0)
        self.assertEqual(calls, [False])
        self.assertEqual(result["warnings"], [])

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
            teacher_busy={("T1", "Thứ Hai", "Sáng", 1)},
        )

        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["slot_id"] for row in result["schedule"]], ["P2"])

    def test_blocked_subject_slot_applies_to_singles_blocks_and_diagnostics(self):
        slots = [
            {"id": "M1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1},
            {"id": "M2", "weekday": "Thứ Hai", "session": "Sáng", "period": 2},
            {"id": "T1", "weekday": "Thứ Ba", "session": "Sáng", "period": 1},
            {"id": "T2", "weekday": "Thứ Ba", "session": "Sáng", "period": 2},
        ]
        for block_rules in ({}, {("C1", "S1"): ([2], "same_session", True)}):
            with self.subTest(block_rules=block_rules):
                result = self.solve(
                    demands={("C1", "S1"): 2},
                    qualified={("T1", "S1")},
                    slots=slots,
                    subject_busy={("S1", "Thứ Hai", "Sáng", 1), ("S1", "Thứ Hai", "Sáng", 2)},
                    block_rules=block_rules,
                )
                self.assertEqual(result["status"], "optimal")
                self.assertEqual([row["slot_id"] for row in result["schedule"]], ["T1", "T2"])

        infeasible = self.solve(
            demands={("C1", "S1"): 2},
            qualified={("T1", "S1")},
            slots=slots[:2],
            class_busy={("C1", "Thứ Hai", "Sáng", 1)},
            subject_busy={("S1", "Thứ Hai", "Sáng", 2)},
        )
        self.assertEqual(infeasible["status"], "infeasible")
        self.assertIn("CLASS_SUBJECT_INSUFFICIENT_SLOTS", {d["code"] for d in infeasible["diagnostics"]})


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
        for free_teacher, other_teacher in (("T1", "T2"), ("T2", "T1")):
            with self.subTest(free_teacher=free_teacher):
                result = self.solve(
                    demands={pair: 3}, qualified={("T1", "S1"), ("T2", "S1")},
                    slots=slots, max_daily_periods=1,
                    block_rules={pair: ([1, 1, 1], "different_days", False, [[0], [1]])},
                    teacher_busy={
                        ("T2", days[0], "Sáng", 1),
                        ("T1", days[1], "Sáng", 1),
                        (other_teacher, days[2], "Sáng", 1),
                    },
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

    def test_span_gap_ignores_teacher_busy_slot_and_counts_only_free_holes(self):
        slots = [{"id": f"P{i}", "weekday": "Thứ Hai", "session": "Sáng", "period": i} for i in range(1, 5)]
        # P2 bị chặn bởi GV_Ban (không phải tiết trống xen kẽ), P3 bị chặn bởi Lop_Ban (GV rảnh -> là tiết trống xen kẽ).
        result = self.solve(
            demands={("C1", "S1"): 2},
            qualified={("T1", "S1")},
            slots=slots,
            teacher_busy={("T1", "Thứ Hai", "Sáng", 2)},
            class_busy={("C1", "Thứ Hai", "Sáng", 3)},
        )
        self.assertEqual(result["status"], "optimal")
        self.assertEqual([row["slot_id"] for row in result["schedule"]], ["P1", "P4"])
        self.assertEqual(result["teacher_loads"][0]["gaps"], 1)

        # Khi cả P2 và P3 đều nằm trong GV_Ban thì không tính là tiết trống xen kẽ.
        result_no_gap = self.solve(
            demands={("C1", "S1"): 2},
            qualified={("T1", "S1")},
            slots=slots,
            teacher_busy={("T1", "Thứ Hai", "Sáng", 2), ("T1", "Thứ Hai", "Sáng", 3)},
        )
        self.assertEqual(result_no_gap["status"], "optimal")
        self.assertEqual(result_no_gap["teacher_loads"][0]["gaps"], 0)

    def test_grouped_blocks_infeasible_reports_conflict_core(self):
        slots = [
            {"id": f"{day}-{p}", "weekday": day, "session": "Sáng", "period": p}
            for day in ("Thứ Hai", "Thứ Ba") for p in (1, 2)
        ]
        result = self.solve(
            demands={("C1", "S1"): 4, ("C2", "S1"): 2},
            qualified={("T1", "S1"), ("T2", "S1")},
            slots=slots,
            max_periods=3,
            block_rules={("C1", "S1"): ([2, 2], "different_days", True, [[0, 1]])},
        )
        self.assertEqual(result["status"], "infeasible")
        codes = {issue["code"] for issue in result["diagnostics"]}
        self.assertIn("CONFLICT_LESSON_BLOCK", codes)
        self.assertIn("CONFLICT_WEEKLY_MAXIMUM", codes)

    def test_teacher_minimum_detects_cross_table_intersection_shortfall(self):
        slots = [
            {"id": f"S{p}", "weekday": "Thứ Hai", "session": "Sáng", "period": p} for p in (1, 2, 3)
        ] + [
            {"id": f"C{p}", "weekday": "Thứ Hai", "session": "Chiều", "period": p} for p in (1, 2, 3)
        ]
        # T1 bận Sáng T1, T2 (còn 4 khung rảnh cá nhân >= min=2), nhưng môn S1 cấm toàn bộ buổi Chiều -> chỉ còn 1 khung thực tế (S3).
        result = solve_timetable(
            demands={("C1", "S1"): 2},
            teacher_subjects={("T1", "S1")},
            slots=slots,
            teacher_busy={("T1", "Thứ Hai", "Sáng", 1), ("T1", "Thứ Hai", "Sáng", 2)},
            subject_busy={("S1", "Thứ Hai", "Chiều", p) for p in (1, 2, 3)},
            teacher_names={"T1": "GV A"},
            class_names={"C1": "6A"},
            subject_names={"S1": "Thể dục"},
            min_periods=2,
            workers=1,
        )
        self.assertEqual(result["status"], "infeasible")
        codes = {issue["code"] for issue in result["diagnostics"]}
        self.assertIn("TEACHER_INSUFFICIENT_USABLE_SLOTS", codes)


if __name__ == "__main__":
    unittest.main()
