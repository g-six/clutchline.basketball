import unittest

from src.report import render


class ReportTests(unittest.TestCase):
    def test_legacy_and_split_box_scores_reconcile(self):
        known = {"team": "HOME", "team_name": "SJP", "jersey_number": "00", "PTS": "35"}
        unknown = dict(known, jersey_number="UNKNOWN", PTS="2")
        total = {"team": "HOME", "team_name": "SJP", "PTS": 37}
        legacy = render([known, unknown])
        self.assertEqual(legacy, render([known], [total]))
        self.assertEqual(legacy, render([known, unknown], [total]))
        self.assertIn("Unattributed / Team</th><td>2</td>", legacy)
        self.assertIn("#00</th>", legacy)
        self.assertNotIn(">MIN<", legacy)
        self.assertNotIn(">+/-<", legacy)
