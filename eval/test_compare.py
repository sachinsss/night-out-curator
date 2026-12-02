import json
import pathlib
import sys
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from eval import baselines, compare_live
from eval.compare_live import (append, done_keys, empty_score, markdown, next_friday, prepare, private_view, score_plan,
                               summarize, verdict)

CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40, "vegan_required": True,
               "max_walk_m": 1200}


def venue(vid, category, vegan=True, price=15):
    return {"id": vid, "name": vid.upper(), "category": category, "vegan": vegan, "price_per_person": price,
            "lat": 33.4255, "lon": -111.94, "close_hour": 26}


def leg(first="d", second="s"):
    return {"from_id": first, "to_id": second, "mode": "walk", "verified": True, "minutes": 5, "distance_m": 300}


def row(system, scenario="a", valid=True, score=1.0, latency=10.0, cost=0.05, presented=True, infeasible=False,
        vegan=True, diet_unsupported=False, evidenced=4, flagged=0, unsupported=0, checks=None, status="valid"):
    total = evidenced + flagged + unsupported
    return {"scenario": scenario, "system": system, "repeat": 0, "expected_infeasible": infeasible, "vegan_required": vegan,
            "presented": presented, "valid": valid, "score": score, "score_excl_budget": score, "valid_excl_budget": valid,
            "latency_seconds": latency, "cost_usd": cost, "status": status, "diet_unsupported": diet_unsupported,
            "checks": checks or {"structure": True, "budget": valid, "dietary": True, "hours": True, "travel": True},
            "audit": {"evidenced": evidenced, "flagged": flagged, "unsupported": unsupported, "total": total,
                      "evidenced_or_flagged": (evidenced + flagged) / total if total else None}}


class ScoringTests(unittest.TestCase):
    def test_a_fully_evidenced_plan_is_valid_and_has_no_unsupported_claims(self):
        facts = {"d": venue("d", "restaurant"), "s": venue("s", "dessert")}
        plan = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}], "legs": [leg()]}
        scored = score_plan(plan, {"constraints": CONSTRAINTS}, facts)
        self.assertTrue(scored["valid"])
        self.assertEqual(scored["audit"]["unsupported"], 0)
        self.assertFalse(scored["diet_unsupported"])

    def test_unverified_vegan_stop_is_an_unflagged_diet_violation_unless_flagged(self):
        facts = {"d": venue("d", "restaurant"), "s": venue("s", "dessert", vegan=None)}
        plan = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}], "legs": [leg()]}
        plain = score_plan(plan, {"constraints": CONSTRAINTS}, facts)
        self.assertFalse(plain["valid"])
        self.assertTrue(plain["diet_unsupported"])
        flagged = score_plan(plan, {"constraints": CONSTRAINTS}, facts, [{"venue_id": "s", "claim": "vegan"}])
        self.assertFalse(flagged["diet_unsupported"])

    def test_score_excluding_budget_ignores_only_the_price_check(self):
        facts = {"d": venue("d", "restaurant", price=None), "s": venue("s", "dessert", price=None)}
        plan = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}], "legs": [leg()]}
        scored = score_plan(plan, {"constraints": CONSTRAINTS}, facts)
        self.assertFalse(scored["valid"])
        self.assertTrue(scored["valid_excl_budget"])
        self.assertEqual(scored["score_excl_budget"], 1.0)


class SummaryTests(unittest.TestCase):
    def test_metric_definitions(self):
        rows = [row("full", "a"), row("full", "b", valid=False, score=0.8, latency=30, cost=0.07, status="provisional",
                                      checks={"structure": True, "budget": False, "dietary": True, "hours": True, "travel": True}),
                row("full", "c", infeasible=True, presented=False, valid=False, score=0.0, evidenced=0),
                row("react", "a", valid=False, score=0.6, diet_unsupported=True, evidenced=2, unsupported=2,
                    checks={"structure": True, "budget": False, "dietary": False, "hours": True, "travel": False}),
                row("react", "b", valid=False, score=0.4, evidenced=0, unsupported=4, presented=True, diet_unsupported=True,
                    checks={"structure": True, "budget": False, "dietary": False, "hours": False, "travel": False})]
        summary = summarize(rows)
        full, react = summary["full"], summary["react"]
        self.assertAlmostEqual(full["hard_constraint_satisfaction"], 0.9)
        self.assertEqual(full["valid_plan_rate"], 0.5)
        self.assertEqual(full["tentative_rate"], 0.5)
        self.assertEqual(full["infeasible_abstention_rate"], 1.0)
        self.assertEqual(full["dietary_unflagged_violation_rate"], 0.0)
        self.assertEqual(full["feasible_runs"], 2)
        self.assertEqual(react["dietary_unflagged_violation_rate"], 1.0)
        self.assertAlmostEqual(react["claims_evidenced_or_flagged"], 2 / 8)
        self.assertEqual(react["per_check_pass_rate"]["dietary"], 0.0)
        self.assertEqual(full["median_seconds"], 10.0)

    def test_flagged_claims_count_as_backed_but_unsupported_ones_do_not(self):
        rows = [row("full", "a", evidenced=2, flagged=1, unsupported=1)]
        self.assertAlmostEqual(summarize(rows)["full"]["claims_evidenced_or_flagged"], 0.75)

    def test_percentile_and_cost(self):
        rows = [row("full", str(i), latency=float(i + 1), cost=0.01 * (i + 1)) for i in range(20)]
        summary = summarize(rows)["full"]
        self.assertEqual(summary["p95_seconds"], 19.0)
        self.assertAlmostEqual(summary["mean_cost_usd"], 0.105)

    def test_target_verdicts(self):
        self.assertEqual(verdict("valid_plan_rate", 0.9), "met")
        self.assertEqual(verdict("valid_plan_rate", 0.5), "NOT met")
        self.assertEqual(verdict("median_seconds", 50), "NOT met")
        self.assertEqual(verdict("dietary_unflagged_violation_rate", 0.0), "met")
        self.assertEqual(verdict("tentative_rate", 0.3), "")

    def test_markdown_lists_systems_and_improvement(self):
        rows = [row("full", "a"), row("listing_only", "a", valid=False, score=0.5)]
        text = markdown(summarize(rows), rows)
        self.assertIn("listing_only", text)
        self.assertIn("Improvement of the full system", text)
        self.assertIn("0.5", text)


class RunFileTests(unittest.TestCase):
    def test_next_friday_is_never_today(self):
        self.assertEqual(next_friday(date(2026, 11, 30)), date(2026, 12, 4))
        self.assertEqual(next_friday(date(2026, 12, 4)), date(2026, 12, 11))

    def test_prepare_does_not_change_the_original_and_keeps_a_given_date(self):
        original = {"name": "x", "constraints": {"target_hour": 19}}
        prepared = prepare(original, "2026-12-04")
        self.assertNotIn("outing_date", original["constraints"])
        self.assertEqual(prepared["constraints"]["outing_date"], "2026-12-04")
        self.assertEqual(prepare({"name": "x", "constraints": {"outing_date": "2026-12-11"}}, "2026-12-04")["constraints"]["outing_date"],
                         "2026-12-11")

    def test_finished_rows_are_recognised_for_resuming(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "rows.jsonl"
            self.assertEqual(done_keys(path), set())
            append(path, {"scenario": "a", "system": "full", "repeat": 0})
            append(path, {"scenario": "a", "system": "react", "repeat": 1})
            self.assertEqual(done_keys(path), {("a", "full", 0), ("a", "react", 1)})

    def test_private_view_holds_names_but_saved_rows_do_not(self):
        facts = {"d": venue("d", "restaurant")}
        view = private_view({"stops": [{"venue_id": "d"}]}, facts, {"name": "s", "request": "r"})
        self.assertEqual(view["stops"], [{"name": "D", "category": "restaurant"}])
        self.assertNotIn("name", json.dumps(empty_score()))

    def test_every_live_scenario_is_well_formed(self):
        scenarios = json.loads((ROOT / "eval" / "live_scenarios.json").read_text())
        self.assertGreaterEqual(len(scenarios), 12)
        self.assertEqual(len({item["name"] for item in scenarios}), len(scenarios))
        for item in scenarios:
            c = item["constraints"]
            self.assertIsInstance(c["target_hour"], int)
            self.assertEqual(c["venue_provider"], "google")
            self.assertTrue(c["stop_types"] and c["budget_pp"] > 0 and c["area"]["name"])
        self.assertTrue(any(item.get("expected_infeasible") for item in scenarios))
        self.assertTrue(any(item["constraints"]["vegan_required"] for item in scenarios))


class FakeRunner:
    def __init__(self, plan=None):
        self.plan = plan or {"stops": [{"venue_id": "d"}, {"venue_id": "s"}], "reasoning": "x"}
        self.payload = None
        self.usage = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.planner_state = None

    def call_model(self, schema, instruction, payload):
        self.payload = payload
        return self.plan

    def planner(self, state):
        self.planner_state = state
        return {"plan": self.plan}


class BaselineTests(unittest.TestCase):
    SCENARIO = {"name": "x", "request": "r", "constraints": CONSTRAINTS}

    def test_listing_only_sees_listings_not_page_evidence_and_is_capped(self):
        candidates = [{**venue(f"v{i}", "restaurant"), "website": "https://x.example", "evidence": {"url": "u"}} for i in range(60)]
        runner = FakeRunner()
        baselines.listing_only(runner, self.SCENARIO, candidates, {})
        seen = runner.payload["candidates"]
        self.assertEqual(len(seen), 40)
        self.assertNotIn("evidence", seen[0])
        self.assertNotIn("facts", runner.payload)

    def test_single_call_uses_the_planner_once_without_loop_state(self):
        runner = FakeRunner()
        plan = baselines.single_call(runner, self.SCENARIO, {"d": venue("d", "restaurant")}, {})
        self.assertEqual(plan, runner.plan)
        self.assertEqual(runner.planner_state["rejected"], [])
        self.assertEqual(runner.planner_state["uncertain"], [])
        self.assertFalse(runner.planner_state["improvable"])

    def test_react_tools_list_by_category_and_read_pages(self):
        candidates = [{**venue(f"r{i}", "restaurant"), "website": f"https://r{i}.example"} for i in range(20)]
        candidates.append({**venue("none", "restaurant"), "website": None})

        class Store:
            def fetch_webpage(self, url):
                if "r1." in url:
                    raise ValueError("blocked")
                return {"text": "Vegan menu " * 1000}

        runner = FakeRunner()
        runner.store = Store()
        tools = {tool.name: tool for tool in baselines.react_tools(runner, self.SCENARIO, candidates, {"temp": 80})}
        listed = json.loads(tools["list_venues"].invoke({"category": "dinner"}))
        self.assertEqual(len(listed), 12)
        self.assertEqual(json.loads(tools["list_venues"].invoke({"category": "bar"})), [])
        self.assertLessEqual(len(tools["read_venue_page"].invoke({"venue_id": "r0"})), 3000)
        self.assertIn("unavailable", tools["read_venue_page"].invoke({"venue_id": "r1"}))
        self.assertIn("No website", tools["read_venue_page"].invoke({"venue_id": "none"}))
        self.assertEqual(json.loads(tools["get_weather"].invoke({})), {"temp": 80})


class RunBaselineTests(unittest.TestCase):
    def test_baseline_plan_is_routed_scored_and_costed_with_shared_work(self):
        scenario = {"name": "x", "request": "r", "constraints": CONSTRAINTS}
        facts = {"d": venue("d", "restaurant"), "s": venue("s", "dessert")}
        reference = {"candidates": [facts["d"], facts["s"]], "facts": facts, "weather": {},
                     "metrics": {"node_seconds": {"discovery": 2.0, "enrichment": 10.0},
                                 "calls": [{"step": "VenueFacts", "input_tokens": 1000, "output_tokens": 50},
                                           {"step": "Plan", "input_tokens": 9000, "output_tokens": 100}]}}

        class Runner(FakeRunner):
            def transit(self, state):
                return {"plan": {**state["plan"], "legs": [leg()]}}

        runner = Runner()
        with patch("multi_agent.MultiAgentRunner", return_value=runner):
            record = {}
            plan, scoring = compare_live.run_baseline("single_call", scenario, record, reference)
        self.assertEqual([stop["venue_id"] for stop in plan["stops"]], ["d", "s"])
        self.assertTrue(record["valid"])
        self.assertGreaterEqual(record["latency_seconds"], 12.0)  # includes the shared discovery and enrichment time
        self.assertEqual(record["input_tokens"], 1000)             # the evidence it consumed, not the Plan call
        self.assertEqual(record["llm_calls"], 1)

    def test_a_baseline_that_returns_no_stops_is_an_abstention(self):
        scenario = {"name": "x", "request": "r", "constraints": CONSTRAINTS}
        reference = {"candidates": [], "facts": {}, "weather": {}, "metrics": {"node_seconds": {}, "calls": []}}
        runner = FakeRunner(plan={"stops": [], "reasoning": ""})
        with patch("multi_agent.MultiAgentRunner", return_value=runner):
            record = {}
            compare_live.run_baseline("listing_only", scenario, record, reference)
        self.assertFalse(record["presented"])
        self.assertEqual(record["status"], "abstained")
        self.assertEqual(record["score"], 0.0)


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.folder.name)
        scenarios = [{"name": "one", "request": "r1", "constraints": CONSTRAINTS},
                     {"name": "two", "request": "r2", "constraints": CONSTRAINTS}]
        (self.root / "scenarios.json").write_text(json.dumps(scenarios))
        self.facts = {"d": venue("d", "restaurant"), "s": venue("s", "dessert")}
        self.full_calls, self.baseline_calls = [], []

    def tearDown(self):
        self.folder.cleanup()

    def args(self, **overrides):
        values = {"scenarios": str(self.root / "scenarios.json"), "systems": "full,react,single_call", "only": "", "limit": 0,
                  "repeats": 1, "date": "2026-12-04", "max_attempts": 3, "time_budget": 120,
                  "output": str(self.root / "rows.jsonl")}
        values.update(overrides)
        return type("Args", (), values)()

    def fake_full(self, scenario, row, max_attempts, time_budget):
        self.full_calls.append(scenario["name"])
        plan = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}]}
        row.update(status="valid", presented=True, latency_seconds=5.0, cost_usd=0.05, **empty_score())
        return {"facts": self.facts, "candidates": list(self.facts.values()), "metrics": {}}, plan

    def fake_baseline(self, system, scenario, row, reference):
        self.baseline_calls.append((scenario["name"], system))
        if system == "react" and scenario["name"] == "two":
            raise RuntimeError("tool loop blew up")
        row.update(status="candidate", presented=True, latency_seconds=3.0, cost_usd=0.01, **empty_score())
        return {"stops": [{"venue_id": "d"}]}, self.facts

    def run_all(self, **overrides):
        with patch.object(compare_live, "ROOT", self.root), patch.object(compare_live, "run_full", self.fake_full), \
                patch.object(compare_live, "run_baseline", self.fake_baseline):
            compare_live.run_all(self.args(**overrides))
        return [json.loads(line) for line in (self.root / "rows.jsonl").read_text().splitlines()]

    def test_every_scenario_and_system_gets_a_row_and_a_failure_does_not_stop_the_run(self):
        rows = self.run_all()
        self.assertEqual(len(rows), 6)
        failed = next(row for row in rows if row["scenario"] == "two" and row["system"] == "react")
        self.assertEqual(failed["error"], "RuntimeError")
        self.assertEqual(failed["score"], 0.0)
        self.assertTrue(any(row["scenario"] == "two" and row["system"] == "single_call" and "error" not in row for row in rows))

    def test_rerunning_repeats_only_the_failed_work(self):
        self.run_all()
        self.assertEqual((self.full_calls, len(self.baseline_calls)), (["one", "two"], 4))
        rows = self.run_all()
        # scenario "one" and the finished single_call run are not repeated; only the failed react run is tried again
        # (its scenario needs the reference run again to supply the evidence)
        self.assertEqual(self.full_calls, ["one", "two", "two"])
        self.assertEqual(self.baseline_calls[4:], [("two", "react")])
        self.assertEqual(len(rows), 7)  # the failed row stays in the file; load_rows keeps the latest per run
        self.assertEqual(len(compare_live.load_rows(self.root / "rows.jsonl")), 6)

    def test_a_clean_run_is_not_repeated_on_resume(self):
        self.fake_baseline = lambda system, scenario, row, reference: (
            self.baseline_calls.append((scenario["name"], system)) or row.update(status="candidate", presented=True, latency_seconds=1.0, cost_usd=0.01, **empty_score())
            or ({"stops": [{"venue_id": "d"}]}, self.facts))
        self.run_all()
        first = (len(self.full_calls), len(self.baseline_calls))
        self.run_all()
        self.assertEqual((len(self.full_calls), len(self.baseline_calls)), first)

    def test_a_failed_full_run_marks_baselines_as_unrunnable_instead_of_crashing(self):
        def broken(scenario, row, max_attempts, time_budget):
            raise TimeoutError("planning")

        with patch.object(compare_live, "ROOT", self.root), patch.object(compare_live, "run_full", broken), \
                patch.object(compare_live, "run_baseline", self.fake_baseline):
            compare_live.run_all(self.args(limit=1))
        rows = [json.loads(line) for line in (self.root / "rows.jsonl").read_text().splitlines()]
        self.assertEqual({row["system"]: row["error"] for row in rows},
                         {"full": "TimeoutError", "react": "ReferenceRunFailed", "single_call": "ReferenceRunFailed"})
        self.assertEqual(self.baseline_calls, [])

    def test_names_go_to_the_private_file_and_never_to_the_saved_rows(self):
        self.run_all(limit=1)
        saved = (self.root / "rows.jsonl").read_text()
        self.assertNotIn('"D"', saved)
        private = (self.root / "artifacts" / "private" / "plans.jsonl").read_text()
        self.assertIn('"name": "D"', private)

    def test_only_and_limit_select_scenarios(self):
        self.run_all(only="two")
        self.assertEqual(set(self.full_calls), {"two"})


if __name__ == "__main__":
    unittest.main()
