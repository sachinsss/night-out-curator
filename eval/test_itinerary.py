import unittest

from eval.itinerary import infeasible_reason, tentative_assessment, verify


class ItineraryTests(unittest.TestCase):
    def setUp(self):
        self.constraints = {"stop_types": ["dinner", "dessert", "bar"],
                            "target_hour": 19, "budget_pp": 50, "max_walk_m": 1200}
        self.plan = {"stops": [{"venue_id": name} for name in
                               ["pita_jungle", "gelato_spot", "caseys"]]}

    def test_three_stops(self):
        self.assertTrue(verify(self.plan, self.constraints)["valid"])

    def test_requested_cuisine_is_checked(self):
        self.constraints["cuisine"] = "indian"
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["cuisine"])

    def test_missing_stop(self):
        self.plan["stops"].pop()
        self.assertFalse(verify(self.plan, self.constraints)["valid"])

    def test_all_legs_checked(self):
        self.constraints["max_walk_m"] = 100
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["travel"])

    def test_later_arrival_checked(self):
        self.constraints["target_hour"] = 22
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["hours"])

    def test_diet_applies_to_all_stops(self):
        self.constraints["vegan_required"] = True
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["dietary"])

    def test_estimated_transit_not_verified(self):
        self.constraints.update(max_walk_m=0, allow_transit=True)
        self.plan["legs"] = [{"mode": "transit", "minutes": 1, "verified": False}]
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["travel"])


if __name__ == "__main__":
    unittest.main()

class InfeasibleReasonTests(unittest.TestCase):
    def venue(self, vid, category, **extra):
        return {"id": vid, "category": category, **extra}

    def setUp(self):
        self.constraints = {"stop_types": ["dinner", "after"], "budget_pp": 40, "vegan_required": True}

    def test_feasible_pool_returns_none(self):
        facts = {"a": self.venue("a", "restaurant", vegan=True, price_per_person=18),
                 "b": self.venue("b", "dessert", vegan=True, price_per_person=7)}
        self.assertIsNone(infeasible_reason(self.constraints, facts))

    def test_missing_stop_type(self):
        facts = {"a": self.venue("a", "restaurant", vegan=True)}
        self.assertEqual(infeasible_reason(self.constraints, facts)[0], "no_candidates")

    def test_unknown_vegan_is_not_a_pass(self):
        facts = {"a": self.venue("a", "restaurant", vegan=None), "b": self.venue("b", "bar", vegan=True),
                 "c": self.venue("c", "restaurant")}
        code, detail = infeasible_reason(self.constraints, facts)
        self.assertEqual(code, "vegan_unverified")
        self.assertIn("dinner", detail)

    def test_vegan_not_required_ignores_diet(self):
        facts = {"a": self.venue("a", "restaurant"), "b": self.venue("b", "bar")}
        self.assertIsNone(infeasible_reason({**self.constraints, "vegan_required": False}, facts))

    def test_budget_uses_cheapest_eligible_option(self):
        facts = {"a": self.venue("a", "restaurant", vegan=False, price_per_person=1),
                 "b": self.venue("b", "restaurant", vegan=True, price_per_person=30),
                 "c": self.venue("c", "dessert", vegan=True, price_per_person=15)}
        code, _ = infeasible_reason(self.constraints, facts)
        self.assertEqual(code, "budget_unattainable")

    def test_guidance_price_floor_counts_when_no_exact_price(self):
        facts = {"a": self.venue("a", "restaurant", vegan=True, price_range_pp={"low": 30, "high": 50}),
                 "b": self.venue("b", "bar", vegan=True, price_range_pp={"low": 20, "high": 30})}
        self.assertEqual(infeasible_reason(self.constraints, facts)[0], "budget_unattainable")

    def test_unknown_prices_never_prove_infeasibility(self):
        facts = {"a": self.venue("a", "restaurant", vegan=True), "b": self.venue("b", "bar", vegan=True)}
        self.assertIsNone(infeasible_reason(self.constraints, facts))

    def test_evidence_gaps_recorded_by_verify(self):
        constraints = {**self.constraints, "target_hour": 19}
        facts = {"a": {**self.venue("a", "restaurant", vegan=None, close_hour=23, lat=33.4, lon=-111.9)},
                 "b": {**self.venue("b", "bar", vegan=False, price_per_person=10, close_hour=26, lat=33.4, lon=-111.9)}}
        plan = {"stops": [{"venue_id": "a"}, {"venue_id": "b"}]}
        gaps = verify(plan, constraints, facts)["details"]["evidence_gaps"]
        self.assertEqual(gaps, [{"stop": 0, "missing": ["vegan_unknown", "price_unknown"]},
                                {"stop": 1, "missing": ["vegan_false"]}])


class TentativeAssessmentTests(unittest.TestCase):
    CONSTRAINTS = {"stop_types": ["dinner", "after"], "budget_pp": 40, "vegan_required": True, "target_hour": 19}
    PLAN = {"stops": [{"venue_id": "d"}, {"venue_id": "a"}]}

    def report(self, **overrides):
        checks = {"structure": True, "budget": False, "dietary": False, "hours": True, "travel": True}
        checks.update(overrides)
        return {"checks": checks, "valid": all(checks.values())}

    def facts(self, dinner=None, after=None):
        return {"d": {"id": "d", "category": "restaurant", "vegan": True, "price_range_pp": {"low": 15, "high": 25}, **(dinner or {})},
                "a": {"id": "a", "category": "cafe", "vegan": None, **(after or {})}}

    def assess(self, facts, report=None, constraints=None):
        result = tentative_assessment(self.PLAN, constraints or self.CONSTRAINTS, facts, report or self.report())
        self.blocker = result.get("blocker")
        return result if "uncertain" in result else None

    def test_unknown_diet_and_price_are_flagged_not_failed(self):
        result = self.assess(self.facts())
        claims = sorted((item["stop"], item["claim"]) for item in result["uncertain"])
        self.assertEqual(claims, [(0, "price"), (1, "price"), (1, "vegan")])

    def test_known_non_vegan_stop_is_never_tentative(self):
        self.assertIsNone(self.assess(self.facts(after={"vegan": False})))

    def test_known_price_over_budget_is_never_tentative(self):
        self.assertIsNone(self.assess(self.facts(dinner={"price_per_person": 45})))

    def test_guidance_ceiling_over_budget_is_flagged_not_rejected(self):
        facts = self.facts(dinner={"price_range_pp": {"low": 20, "high": 35}}, after={"price_range_pp": {"low": 5, "high": 15}})
        result = self.assess(facts)
        self.assertIn("budget", {item["claim"] for item in result["uncertain"]})

    def test_blocker_names_the_reason(self):
        self.assess(self.facts(after={"vegan": False}))
        self.assertEqual(self.blocker, "known_non_vegan_stop")
        self.assess(self.facts(dinner={"price_per_person": 45}))
        self.assertEqual(self.blocker, "known_prices_exceed_budget")
        self.assess(self.facts(), self.report(hours=False))
        self.assertEqual(self.blocker, "structure_hours_or_travel_failed")

    def test_failed_hours_or_travel_is_never_tentative(self):
        self.assertIsNone(self.assess(self.facts(), self.report(hours=False)))
        self.assertIsNone(self.assess(self.facts(), self.report(travel=False)))

    def test_valid_plan_is_not_tentative(self):
        self.assertIsNone(self.assess(self.facts(), {"checks": {"structure": True}, "valid": True}))

    def test_price_note_says_when_no_guidance_exists(self):
        notes = [item["note"] for item in self.assess(self.facts())["uncertain"] if item["stop"] == 1 and item["claim"] == "price"]
        self.assertIn("no price guidance", notes[0])
