import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from eval.itinerary import estimate_price, plan_rank, tentative_assessment, uncertainty_cost
from multi_agent import MultiAgentRunner, VenueFacts, ground_menu_prices, planner_view


class SlowLlm:
    def bind(self, **kwargs):
        return self


class EstimateTests(unittest.TestCase):
    def test_restaurant_uses_the_median_entree(self):
        result = estimate_price({"category": "restaurant", "entree_prices": [12, 30, 18, 22]})
        self.assertEqual(result["amount"], 20.0)
        self.assertIn("median of 4 entrée prices", result["basis"])
        self.assertIn("$12-$30", result["basis"])

    def test_bar_assumes_two_drinks(self):
        result = estimate_price({"category": "bar", "drink_prices": [8, 9, 10]})
        self.assertEqual(result["amount"], 18.0)
        self.assertIn("2 x the median", result["basis"])

    def test_dessert_and_cafe_use_their_own_lists(self):
        self.assertEqual(estimate_price({"category": "dessert", "dessert_prices": [6, 7, 8], "entree_prices": [99, 99, 99]})["amount"], 7.0)
        self.assertEqual(estimate_price({"category": "cafe", "drink_prices": [4, 5, 6]})["amount"], 10.0)

    def test_too_few_prices_give_no_estimate(self):
        self.assertIsNone(estimate_price({"category": "restaurant", "entree_prices": [12, 30]}))
        self.assertIsNone(estimate_price({"category": "restaurant"}))
        self.assertIsNone(estimate_price({"category": "restaurant", "entree_prices": [0, 0, 0, -5]}))

    def test_wrong_list_for_the_category_is_ignored(self):
        self.assertIsNone(estimate_price({"category": "restaurant", "drink_prices": [8, 9, 10]}))


class GroundingTests(unittest.TestCase):
    PAGE = "Pad Thai $14.50  Green Curry $16  Mango Sticky Rice 7.00  Open 11-9, 123 Main St"

    def test_prices_missing_from_the_page_are_dropped(self):
        out = ground_menu_prices({"entree_prices": [14.5, 16, 25], "dessert_prices": [7.0, 5.0], "drink_prices": []}, self.PAGE)
        self.assertEqual((out["entree_prices"], out["dessert_prices"]), ([14.5, 16], [7.0]))

    def test_bare_integers_do_not_count_as_prices(self):
        self.assertEqual(ground_menu_prices({"entree_prices": [11, 9, 123]}, self.PAGE)["entree_prices"], [])

    def test_thousands_separator_and_missing_fields(self):
        self.assertEqual(ground_menu_prices({"entree_prices": [1200.0]}, "Tasting menu $1,200")["entree_prices"], [1200.0])
        self.assertEqual(ground_menu_prices({}, self.PAGE)["drink_prices"], [])


class AssessmentTests(unittest.TestCase):
    REPORT = {"valid": False, "checks": {"structure": True, "hours": True, "travel": True, "budget": False, "dietary": True}}

    def assess(self, venues, budget=40):
        plan = {"stops": [{"venue_id": v["id"]} for v in venues]}
        return tentative_assessment(plan, {"budget_pp": budget}, {v["id"]: v for v in venues}, self.REPORT)

    def venue(self, vid, category, **extra):
        return {"id": vid, "name": vid, "category": category, **extra}

    def test_estimate_replaces_the_unknown_price_note(self):
        out = self.assess([self.venue("a", "restaurant", entree_prices=[14, 16, 18])])
        item = out["uncertain"][0]
        self.assertEqual((item["claim"], item["estimate"]), ("price", 16.0))
        self.assertIn("not a verified price", item["note"])
        self.assertEqual(out["estimated_total_pp"], 16.0)

    def test_estimated_total_over_budget_is_flagged_and_costs_more(self):
        out = self.assess([self.venue("a", "restaurant", entree_prices=[30, 32, 34]), self.venue("b", "bar", drink_prices=[9, 10, 11])], budget=40)
        budget_item = [i for i in out["uncertain"] if i["claim"] == "budget"][0]
        self.assertTrue(budget_item["estimated"])
        self.assertEqual(out["estimated_total_pp"], 52.0)
        self.assertGreater(uncertainty_cost(out["uncertain"]), 3)

    def test_estimated_total_within_budget_adds_no_budget_flag(self):
        out = self.assess([self.venue("a", "restaurant", entree_prices=[14, 16, 18]), self.venue("b", "dessert", dessert_prices=[6, 7, 8])])
        self.assertFalse([i for i in out["uncertain"] if i["claim"] == "budget"])
        self.assertEqual(out["estimated_total_pp"], 23.0)

    def test_partial_estimates_give_no_total(self):
        out = self.assess([self.venue("a", "restaurant", entree_prices=[14, 16, 18]), self.venue("b", "bar")])
        self.assertNotIn("estimated_total_pp", out)

    def test_an_estimate_never_makes_a_plan_verified(self):
        out = self.assess([self.venue("a", "restaurant", entree_prices=[14, 16, 18], price_estimate_pp=16)])
        self.assertIn("uncertain", out)
        self.assertEqual(out["uncertain"][0]["claim"], "price")

    def test_estimate_backed_plans_outrank_plans_with_no_price_at_all(self):
        with_estimate = [{"claim": "price", "estimate": 16.0}]
        without = [{"claim": "price"}]
        self.assertLess(uncertainty_cost(with_estimate), uncertainty_cost(without))
        self.assertGreater(plan_rank("provisional", uncertainty_cost(with_estimate)), plan_rank("provisional", uncertainty_cost(without)))


class EnrichmentTests(unittest.TestCase):
    def enrich(self, extracted, text="Pad Thai $14  Green Curry $16  Red Curry $18"):
        with patch("llm.get_llm", return_value=SlowLlm()):
            runner = MultiAgentRunner(mock=False, live_discovery=True)
        page = {"url": "https://venue.example/", "text": text, "source": "live_approved_venue_page",
                "cache_hit": False, "mentions": {"vegan": True}}
        venue = {"id": "v1", "name": "V", "category": "restaurant", "website": "https://venue.example/"}
        state = {"scenario": {"constraints": {"vegan_required": False}}}
        with patch.object(runner.store, "fetch_webpage", return_value=page), patch.object(runner, "call_model", return_value=extracted):
            return runner.enrich_venue(state, venue)[0]

    def test_grounded_prices_become_a_labelled_estimate_not_a_price(self):
        record = self.enrich({"entree_prices": [14, 16, 18]})
        self.assertEqual(record["price_estimate_pp"], 16.0)
        self.assertNotIn("price_per_person", record)

    def test_invented_prices_never_reach_an_estimate(self):
        record = self.enrich({"entree_prices": [14, 20, 25]})
        self.assertNotIn("price_estimate_pp", record)

    def test_price_lists_and_basis_stay_out_of_the_planner_prompt(self):
        view = planner_view(self.enrich({"entree_prices": [14, 16, 18]}))
        self.assertIn("price_estimate_pp", view)
        for hidden in ("entree_prices", "price_estimate_basis"):
            self.assertNotIn(hidden, view)

    def test_schema_defaults_are_empty_lists(self):
        self.assertEqual(VenueFacts().entree_prices, [])


if __name__ == "__main__":
    unittest.main()
