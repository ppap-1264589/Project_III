import unittest

from app import timetable_diagnostics as diagnostics
from app.solver import _prepare_data

SLOTS = [{"id": "P1", "weekday": "Thứ Hai", "session": "Sáng", "period": 1}]
DATA = _prepare_data({("C1", "S1"): 2}, {("T1", "S1")}, SLOTS, (), (), {"T1": "Teacher 1"})
NAMES = ({"T1": "Teacher 1", "T2": "Teacher 2"}, {"C1": "Class 1"}, {"S1": "Subject 1"})
LIMITS = (5, 1, 0, None)
BLOCK_RULES = {("C1", "S1"): ([1], "same_session", False)}


class PlainTupleInputTests(unittest.TestCase):
    def test_public_functions_accept_plain_tuples(self):
        named_rules = {pair: diagnostics.BlockRule(*rule) for pair, rule in BLOCK_RULES.items()}
        named = (named_rules, diagnostics.Limits(*LIMITS), diagnostics.Names(*NAMES))
        conflict = [("demand", ("C1", "S1")), ("max_week", "T1")]

        result = diagnostics.check_input(DATA, BLOCK_RULES, LIMITS, NAMES)
        self.assertIsNotNone(result)
        self.assertEqual(result, diagnostics.check_input(DATA, *named))

        result = diagnostics.infeasible_result(conflict, DATA, BLOCK_RULES, LIMITS, NAMES)
        self.assertEqual(len(result["diagnostics"]), 2)
        self.assertEqual(result, diagnostics.infeasible_result(conflict, DATA, *named))


if __name__ == "__main__":
    unittest.main()
