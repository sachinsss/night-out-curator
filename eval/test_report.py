import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))


def load_report_module():
    spec = importlib.util.spec_from_file_location("make_report", ROOT / "scripts" / "make_report.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def system(score, valid, claims=0.95, seconds=20.0, cost=0.06, violations=0.0):
    return {"hard_constraint_satisfaction": score, "valid_plan_rate": valid, "valid_excluding_price_rate": valid,
            "claims_evidenced_or_flagged": claims, "median_seconds": seconds, "p95_seconds": seconds * 2,
            "mean_cost_usd": cost, "dietary_unflagged_violation_rate": violations}


class ReportTests(unittest.TestCase):
    def build(self, extra=None):
        module = load_report_module()
        folder = tempfile.TemporaryDirectory()
        root = pathlib.Path(folder.name)
        (root / "artifacts").mkdir()
        (root / "reports").mkdir()
        summaries = {"full": system(0.97, 0.9), "react": system(0.6, 0.1, claims=0.4, violations=0.5)}
        (root / "artifacts" / "compare_live_summary.json").write_text(json.dumps(summaries))
        for name, content in (extra or {}).items():
            (root / "artifacts" / name).write_text(json.dumps(content))
        module.ROOT = root
        module.main()
        return folder, (root / "reports" / "results.md").read_text()

    def test_report_states_measured_numbers_and_verdicts(self):
        folder, text = self.build()
        self.addCleanup(folder.cleanup)
        self.assertIn("| Hard-constraint satisfaction >= 0.95 | 0.97 | met |", text)
        self.assertIn("| Valid-plan rate >= 0.85 | 0.9 | met |", text)
        self.assertIn("| react | 0.6 | 0.1 |", text)
        self.assertIn("Unknown never counts as a pass", text)
        self.assertNotIn("## Human ratings", text)

    def test_misses_are_reported_as_not_met(self):
        module = load_report_module()
        self.assertEqual(module.verdict("valid_plan_rate", 0.4), "NOT met")

    def test_optional_human_results_are_included_when_present(self):
        ratings = {"systems": {"full": {"mood_mean": 4.2, "usefulness_mean": 4.1, "would_follow_rate": 0.8, "items": 12, "meets_4_0": True}},
                   "agreement": {"within_one_point_rate": 0.9, "multi_rater_items": 12}}
        factcheck = {"factual_accuracy": 0.96, "judged": 40, "meets_95": True}
        folder, text = self.build({"rating_results.json": ratings, "factcheck_results.json": factcheck})
        self.addCleanup(folder.cleanup)
        self.assertIn("| Factual accuracy >= 0.95 | 0.96 (40 judged) | met |", text)
        self.assertIn("| Mood and usefulness >= 4.0 | 4.2 / 4.1 (12 plans) | met |", text)
        self.assertIn("## Human ratings", text)

    def test_failed_human_targets_are_marked_not_met(self):
        ratings = {"systems": {"full": {"mood_mean": 3.1, "usefulness_mean": 3.9, "would_follow_rate": 0.4, "items": 9, "meets_4_0": False}},
                   "agreement": {"within_one_point_rate": None, "multi_rater_items": 0}}
        factcheck = {"factual_accuracy": 0.8, "judged": 20, "meets_95": False}
        folder, text = self.build({"rating_results.json": ratings, "factcheck_results.json": factcheck})
        self.addCleanup(folder.cleanup)
        self.assertIn("| Factual accuracy >= 0.95 | 0.8 (20 judged) | NOT met |", text)
        self.assertIn("| Mood and usefulness >= 4.0 | 3.1 / 3.9 (9 plans) | NOT met |", text)

    def test_missing_summary_stops_with_a_clear_message(self):
        module = load_report_module()
        with tempfile.TemporaryDirectory() as folder:
            module.ROOT = pathlib.Path(folder)
            (pathlib.Path(folder) / "artifacts").mkdir()
            with self.assertRaises(SystemExit):
                module.main()


if __name__ == "__main__":
    unittest.main()
