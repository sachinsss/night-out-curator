import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from eval.audit import _clock, claim_evidence
from multi_agent import MultiAgentRunner


class ClockTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual((_clock(19), _clock(19.5), _clock(24.25), _clock(12), _clock(0)), ("7:00 PM", "7:30 PM", "12:15 AM", "12:00 PM", "12:00 AM"))
        self.assertEqual(_clock(18.999), "7:00 PM")


class EvidenceTests(unittest.TestCase):
    CONSTRAINTS = {"vegan_required": True, "budget_pp": 40, "target_hour": 19, "outing_date": "2099-01-05"}

    def facts(self):
        return {"a": {"id": "a", "name": "A", "category": "restaurant", "vegan": True, "vegan_quote": "Vegan tacos and bowls",
                      "price_per_person": 22.0, "close_hour": 22, "evidence": {"source": "page", "url": "https://a.example/menu"}},
                "b": {"id": "b", "name": "B", "category": "dessert", "website": "http://b.example",
                      "price_range_pp": {"low": 8, "high": 15}}}

    def rows(self, uncertain=(), legs=None):
        plan = {"stops": [{"venue_id": "a"}, {"venue_id": "b"}],
                "legs": legs if legs is not None else [{"from_id": "a", "to_id": "b", "mode": "walk", "minutes": 7, "verified": True, "source": "Google Routes"}]}
        return claim_evidence(plan, self.CONSTRAINTS, self.facts(), uncertain)

    def find(self, rows, claim, stop):
        return next(row for row in rows if row["claim"] == claim and row["stop"] == stop)

    def test_evidenced_claims_carry_their_proof_and_source_link(self):
        rows = self.rows()
        diet = self.find(rows, "diet", 0)
        self.assertEqual(diet["status"], "evidenced")
        self.assertEqual(diet["detail"], 'Page says: "Vegan tacos and bowls"')
        self.assertEqual(diet["url"], "https://a.example/menu")
        self.assertEqual(self.find(rows, "price", 0)["detail"], "$22 per person, from the venue's page.")
        self.assertEqual(self.find(rows, "travel", 0)["detail"], "Walk, 7 min, measured by Google Routes.")

    def test_flagged_claims_show_the_note_and_listing_guidance(self):
        uncertain = [{"venue_id": "b", "claim": "vegan", "note": "Vegan options are not verified; confirm with the venue."},
                     {"venue_id": "b", "claim": "price", "note": "Exact price per person is not verified."}]
        rows = self.rows(uncertain)
        diet = self.find(rows, "diet", 1)
        self.assertEqual((diet["status"], diet["detail"]), ("flagged", "Vegan options are not verified; confirm with the venue."))
        self.assertIsNone(diet["url"])
        price = self.find(rows, "price", 1)
        self.assertEqual(price["status"], "flagged")
        self.assertIn("Listing guidance: $8-$15", price["detail"])

    def test_estimate_note_comes_first_labelled_as_not_verified(self):
        uncertain = [{"venue_id": "b", "claim": "price", "estimate": 7.0, "note": "Estimated $7 per person from the median of 3 dessert prices on the venue's page ($6-$8); not a verified price, before tax and tip."}]
        detail = self.find(self.rows(uncertain), "price", 1)["detail"]
        self.assertTrue(detail.startswith("Estimated $7 per person"))
        self.assertIn("not a verified price", detail)

    def test_unsupported_claims_say_so(self):
        rows = self.rows()
        self.assertEqual(self.find(rows, "diet", 1)["status"], "unsupported")
        self.assertEqual(self.find(rows, "diet", 1)["detail"], "No evidence of vegan options.")
        self.assertEqual(self.find(rows, "hours", 1)["status"], "unsupported")

    def test_unverified_route_is_not_presented_as_measured(self):
        rows = self.rows(legs=[{"from_id": "a", "to_id": "b", "mode": "walk", "minutes": 7, "verified": False, "source": "estimate"}])
        travel = self.find(rows, "travel", 0)
        self.assertEqual(travel["status"], "unsupported")
        self.assertEqual(travel["detail"], "This route was not verified by a routing service.")

    def test_insecure_links_are_never_offered(self):
        facts = self.facts()
        facts["b"].update(vegan=True, vegan_quote="vegan", evidence={"url": "http://b.example"})
        plan = {"stops": [{"venue_id": "b"}], "legs": []}
        row = next(r for r in claim_evidence(plan, self.CONSTRAINTS, facts) if r["claim"] == "diet")
        self.assertEqual((row["status"], row["url"]), ("evidenced", None))

    def test_budget_flag_is_reported(self):
        rows = self.rows([{"venue_id": None, "claim": "budget", "estimated": True, "note": "Menu-price estimates add up to about $52 per person, above the $40 budget."}])
        budget = next(row for row in rows if row["claim"] == "budget")
        self.assertEqual((budget["status"], budget["stop"]), ("flagged", None))
        self.assertIn("$52", budget["detail"])

    def test_empty_plan_gives_no_rows(self):
        self.assertEqual(claim_evidence({"stops": []}, self.CONSTRAINTS, {}), [])


class PipelineTests(unittest.TestCase):
    def test_run_result_includes_claims_and_summary(self):
        import json
        scenarios = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())
        result = MultiAgentRunner(mock=True).run(scenarios["standard"][0])
        self.assertTrue(result["claims"])
        summary = result["claim_summary"]
        self.assertEqual(summary["total"], len(result["claims"]))
        self.assertEqual(summary["evidenced"] + summary["flagged"] + summary["unsupported"], summary["total"])
        for row in result["claims"]:
            self.assertTrue(row["detail"], row)


if __name__ == "__main__":
    unittest.main()
