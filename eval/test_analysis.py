import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from eval.compare_live import (conditions_table, difference_table, full_report, paired_difference, record_conditions,
                               split_by_dataset, dataset_table)


def row(scenario, system, score, valid=None, dataset="standard", repeat=0, infeasible=False, presented=True):
    valid = score >= 1 if valid is None else valid
    return {"scenario": scenario, "dataset": dataset, "system": system, "repeat": repeat, "expected_infeasible": infeasible,
            "vegan_required": False, "score": score, "valid": valid, "valid_excl_budget": valid, "score_excl_budget": score,
            "checks": {"structure": True, "budget": valid, "dietary": True, "hours": True, "travel": True},
            "status": "valid" if valid else "provisional", "presented": presented, "latency_seconds": 20.0, "cost_usd": 0.05,
            "audit": {"evidenced": 3, "flagged": 1, "unsupported": 0, "total": 4, "evidenced_or_flagged": 1.0}, "diet_unsupported": False}


def pair(rows, scenarios, full, base, **extra):
    for name in scenarios:
        rows.append(row(name, "full", full, **extra))
        rows.append(row(name, "react", base, **extra))
    return rows


class PairedDifferenceTests(unittest.TestCase):
    NAMES = [f"s{i}" for i in range(8)]

    def test_clear_gain_is_reported_as_better(self):
        result = paired_difference(pair([], self.NAMES, 1.0, 0.4), "react", "score")
        self.assertEqual(result["reading"], "better")
        self.assertAlmostEqual(result["mean"], 0.6)
        self.assertGreater(result["low"], 0)
        self.assertEqual(result["scenarios"], 8)

    def test_noisy_gain_is_comparable_not_better(self):
        rows = []
        for index, name in enumerate(self.NAMES):
            rows += [row(name, "full", 0.9 if index % 2 else 0.5), row(name, "react", 0.7)]
        result = paired_difference(rows, "react", "score")
        self.assertEqual(result["reading"], "comparable")
        self.assertLess(result["low"], 0 < result["high"])

    def test_clear_loss_is_reported_as_worse(self):
        self.assertEqual(paired_difference(pair([], self.NAMES, 0.5, 0.9), "react", "score")["reading"], "worse")

    def test_too_few_scenarios_are_not_called_better(self):
        self.assertEqual(paired_difference(pair([], ["a", "b"], 1.0, 0.0), "react", "score")["reading"], "too few scenarios")

    def test_repeats_are_averaged_per_scenario(self):
        rows = []
        for name in self.NAMES:
            for repeat in range(3):
                rows += [row(name, "full", 1.0, repeat=repeat), row(name, "react", 0.5, repeat=repeat)]
        self.assertEqual(paired_difference(rows, "react", "score")["scenarios"], 8)

    def test_impossible_requests_do_not_count(self):
        rows = pair([], self.NAMES, 1.0, 0.4) + pair([], ["x1", "x2"], 0.0, 1.0, infeasible=True)
        self.assertEqual(paired_difference(rows, "react", "score")["scenarios"], 8)

    def test_a_baseline_with_no_plan_scores_zero(self):
        rows = []
        for name in self.NAMES:
            rows += [row(name, "full", 1.0), row(name, "react", 0.0, presented=False)]
        self.assertAlmostEqual(paired_difference(rows, "react", "score")["mean"], 1.0)

    def test_result_is_repeatable(self):
        rows = pair([], self.NAMES, 0.9, 0.7)
        self.assertEqual(paired_difference(rows, "react", "score"), paired_difference(rows, "react", "score"))

    def test_no_baseline_rows_gives_no_data(self):
        self.assertEqual(paired_difference([row("a", "full", 1.0)], "react", "score")["reading"], "no data")


class TablesTests(unittest.TestCase):
    def rows(self):
        rows = pair([], [f"a{i}" for i in range(4)], 1.0, 0.5, dataset="standard")
        rows += pair([], [f"b{i}" for i in range(3)], 0.8, 0.8, dataset="stress")
        rows += pair([], ["imp"], 0.0, 0.0, dataset="stress", infeasible=True, presented=False)
        return rows

    def test_split_by_dataset(self):
        parts = split_by_dataset(self.rows())
        self.assertEqual(sorted(parts), ["standard", "stress"])
        self.assertEqual(len(parts["stress"]), 8)

    def test_dataset_table_states_sizes_and_run_counts(self):
        table = dataset_table(self.rows())
        self.assertIn("| standard | 4 | 4 / 0 | full 4, react 4 | 0 |", table)
        self.assertIn("| stress | 4 | 3 / 1 | full 4, react 4 | 0 |", table)

    def test_difference_table_covers_each_dataset_and_all(self):
        table = difference_table(self.rows())
        for name in ("| standard |", "| stress |", "| all |"):
            self.assertIn(name, table)
        self.assertIn("hard-constraint score", table)

    def test_full_report_has_every_section(self):
        log = [{"started_at": "2026-12-02T01:00:00+00:00", "provider": "google_genai", "model": "m", "outing_date": "2026-12-04",
                "scenarios": 13, "repeats": 3, "commit": "abc1234", "uncommitted_changes": False}]
        text = full_report(self.rows(), log)
        for heading in ("## Conditions", "## Datasets and sample counts", "## Dataset: standard", "## Dataset: stress",
                        "## All scenarios", "## Full system compared with each baseline"):
            self.assertIn(heading, text)
        self.assertIn("abc1234", text)

    def test_conditions_are_appended_not_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "c.json"
            entry = {"started_at": "t1", "provider": "p", "model": "m", "outing_date": "d", "scenarios": 1, "repeats": 3, "commit": None}
            record_conditions(path, entry)
            record_conditions(path, {**entry, "started_at": "t2", "uncommitted_changes": True})
            log = json.loads(path.read_text())
        self.assertEqual([item["started_at"] for item in log], ["t1", "t2"])
        self.assertIn("(uncommitted changes)", conditions_table(log))


class ScenarioFileTests(unittest.TestCase):
    def test_two_named_datasets_with_the_impossible_requests_in_stress(self):
        scenarios = json.loads((ROOT / "eval" / "live_scenarios.json").read_text())
        names = {item["dataset"] for item in scenarios}
        self.assertEqual(names, {"standard", "stress"})
        for dataset in names:
            self.assertGreaterEqual(sum(item["dataset"] == dataset for item in scenarios), 6)
        self.assertEqual({item["name"] for item in scenarios if item.get("expected_infeasible")} & {i["name"] for i in scenarios if i["dataset"] == "standard"}, set())


class ReportSectionTests(unittest.TestCase):
    def build(self, detail=None):
        spec = importlib.util.spec_from_file_location("make_report", ROOT / "scripts" / "make_report.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = pathlib.Path(folder.name)
        (root / "artifacts").mkdir()
        (root / "reports").mkdir()
        summary = {"hard_constraint_satisfaction": 0.9, "valid_plan_rate": 0.5, "valid_excluding_price_rate": 0.8, "claims_evidenced_or_flagged": 0.95,
                   "median_seconds": 20.0, "p95_seconds": 40.0, "mean_cost_usd": 0.05, "dietary_unflagged_violation_rate": 0.0,
                   "runs": 21, "feasible_runs": 18, "errors": 0, "infeasible_abstention_rate": 1.0}
        (root / "artifacts" / "compare_live_summary.json").write_text(json.dumps({"full": summary}))
        if detail:
            (root / "artifacts" / "compare_live_detail.json").write_text(json.dumps(detail))
        module.ROOT = root
        module.main()
        return (root / "reports" / "results.md").read_text()

    def test_human_targets_say_not_measured_without_a_reason(self):
        text = self.build()
        self.assertIn("| Factual accuracy >= 0.95 | not measured | n/a |", text)
        self.assertIn("| Mood and usefulness >= 4.0 | not measured | n/a |", text)
        self.assertNotIn("independent parts", text)

    def test_dataset_and_difference_sections_come_from_the_detail_file(self):
        summary = {"runs": 21, "feasible_runs": 18, "errors": 1, "hard_constraint_satisfaction": 0.9, "valid_plan_rate": 0.5,
                   "valid_excluding_price_rate": 0.8, "infeasible_abstention_rate": 1.0}
        detail = {"datasets": {"standard": {"full": summary}}, "conditions": [],
                  "differences": {"standard|react|score": {"mean": 0.25, "low": 0.1, "high": 0.4, "scenarios": 7, "reading": "better"}}}
        text = self.build(detail)
        self.assertIn("| standard | full | 21 | 18 | 1 |", text)
        self.assertIn("| standard | react | hard-constraint score | +0.250 (+0.100 to +0.400) | 7 | better |", text)


if __name__ == "__main__":
    unittest.main()


class ErrorRowTests(unittest.TestCase):
    def test_summary_survives_rows_from_failed_runs(self):
        from eval.compare_live import summarize
        failed = row("a", "full", 0.0, presented=False)
        del failed["status"]
        failed.update(error="TimeoutError")
        rows = [failed, row("b", "full", 1.0)]
        summary = summarize(rows)["full"]
        self.assertEqual((summary["runs"], summary["errors"]), (2, 1))
        self.assertAlmostEqual(summary["tentative_rate"], 0.0)
        self.assertIn("full", full_report(rows))
