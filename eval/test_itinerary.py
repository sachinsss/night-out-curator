import unittest

from eval.itinerary import (uncertainty_cost, arrival_hours, better_alternative_exists, infeasible_reason, plan_rank, price_fit,
                            tentative_assessment, verify)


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


    def test_budget_counts_each_stop_per_person(self):
        self.constraints["budget_pp"] = 40  # 18 + 7 + 15: one person's share of every stop
        self.assertTrue(verify(self.plan, self.constraints)["checks"]["budget"])

    def test_budget_fails_when_per_person_total_is_over(self):
        self.constraints["budget_pp"] = 39
        self.assertFalse(verify(self.plan, self.constraints)["checks"]["budget"])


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


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.constraints = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 80, "max_walk_m": 1200}
        self.place = {"lat": 33.4255, "lon": -111.94}
        self.plan = {"stops": [{"venue_id": "a"}, {"venue_id": "b"}]}

    def facts(self, dessert_close=24):
        return {"a": {"id": "a", "category": "restaurant", "close_hour": 23, "price_per_person": 20, **self.place},
                "b": {"id": "b", "category": "dessert", "close_hour": dessert_close, "price_per_person": 10, **self.place}}

    def leg(self, minutes):
        return {"stops": self.plan["stops"], "legs": [{"from_id": "a", "to_id": "b", "mode": "walk", "minutes": minutes}]}

    def test_arrival_adds_time_at_stop_and_measured_travel(self):
        facts = self.facts()
        hours = arrival_hours(self.leg(30), self.constraints, [facts["a"], facts["b"]])
        self.assertEqual(hours, [19, 21.5])

    def test_travel_estimated_when_no_leg_yet(self):
        facts = self.facts()
        far = {**facts["b"], "lat": 33.4255 + 0.0108}  # about 1.2 km north
        hours = arrival_hours({"stops": self.plan["stops"]}, self.constraints, [facts["a"], far])
        self.assertGreater(hours[1], 21.2)
        self.assertLess(hours[1], 21.3)

    def test_dwell_time_can_be_changed(self):
        facts = self.facts()
        hours = arrival_hours(self.leg(0), {**self.constraints, "dwell_hours": 1.5}, [facts["a"], facts["b"]])
        self.assertEqual(hours[1], 20.5)

    def test_long_leg_pushes_arrival_past_closing(self):
        facts = self.facts(dessert_close=21.25)
        quick = verify({**self.plan, **self.leg(5)}, self.constraints, facts)
        slow = verify({**self.plan, **self.leg(20)}, self.constraints, facts)
        self.assertTrue(quick["checks"]["hours"])
        self.assertFalse(slow["checks"]["hours"])
        self.assertEqual(slow["details"]["arrival_hours"], [19, 21.333])

    def test_unknown_closing_time_is_not_a_pass(self):
        facts = self.facts()
        facts["b"].pop("close_hour")
        self.assertFalse(verify({**self.plan, **self.leg(5)}, self.constraints, facts)["checks"]["hours"])


class ClosedEarlyExitTests(unittest.TestCase):
    def setUp(self):
        self.constraints = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "max_walk_m": 1200}

    def facts(self, dinner_close=23, dessert_close=24):
        return {"a": {"id": "a", "category": "restaurant", "close_hour": dinner_close},
                "b": {"id": "b", "category": "dessert", "close_hour": dessert_close}}

    def test_all_dinner_venues_closed_is_impossible(self):
        code, detail = infeasible_reason(self.constraints, self.facts(dinner_close=18))
        self.assertEqual(code, "closed_at_requested_time")
        self.assertIn("dinner", detail)

    def test_second_stop_checked_at_its_own_later_time(self):
        code, _ = infeasible_reason(self.constraints, self.facts(dessert_close=20))
        self.assertEqual(code, "closed_at_requested_time")

    def test_open_venue_means_not_impossible(self):
        self.assertIsNone(infeasible_reason(self.constraints, self.facts()))

    def test_unknown_hours_never_prove_impossibility(self):
        facts = self.facts()
        facts["a"].pop("close_hour")
        self.assertIsNone(infeasible_reason(self.constraints, facts))

    def test_one_open_venue_among_closed_ones_is_enough(self):
        facts = self.facts(dinner_close=18)
        facts["c"] = {"id": "c", "category": "restaurant", "close_hour": 23}
        self.assertIsNone(infeasible_reason(self.constraints, facts))


class PriceAwareTests(unittest.TestCase):
    def test_price_fit_uses_exact_price_then_guidance_ceiling(self):
        self.assertTrue(price_fit({"price_per_person": 15}, 20))
        self.assertFalse(price_fit({"price_per_person": 25}, 20))
        self.assertFalse(price_fit({"price_range_pp": {"low": 10, "high": 30}}, 20))
        self.assertTrue(price_fit({"price_range_pp": {"low": 10, "high": 18}}, 20))
        self.assertIsNone(price_fit({}, 20))
        self.assertIsNone(price_fit({"price_per_person": 5}, None))

    def test_plan_rank_orders_valid_over_tentative_over_unresolved(self):
        self.assertGreater(plan_rank("valid", 0), plan_rank("provisional", 0))
        self.assertGreater(plan_rank("provisional", 1), plan_rank("provisional", 3))
        self.assertGreater(plan_rank("provisional", 9), plan_rank("unresolved", 0))


class UncertaintyCostTests(unittest.TestCase):
    def test_an_unverified_vegan_claim_outweighs_unverified_prices(self):
        vegan = [{"claim": "vegan"}]
        prices = [{"claim": "price"}, {"claim": "price"}, {"claim": "budget"}]
        self.assertGreater(uncertainty_cost(vegan), uncertainty_cost(prices))
        self.assertEqual(uncertainty_cost([]), 0)


class BetterAlternativeTests(unittest.TestCase):
    CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40, "max_walk_m": 1200}

    def venue(self, vid, category, high):
        return {"id": vid, "category": category, "close_hour": 26, "lat": 33.4255, "lon": -111.94,
                "price_range_pp": {"low": high - 10, "high": high}}

    def facts(self, cheap_dinner=True):
        return {"pricey": self.venue("pricey", "restaurant", 45), "sweet": self.venue("sweet", "dessert", 12),
                **({"cheap": self.venue("cheap", "restaurant", 25)} if cheap_dinner else {})}

    def current_rank(self):  # the pricey plan is tentative with price + budget unknowns flagged
        return plan_rank("provisional", 3)

    def test_cheaper_untried_combination_is_found(self):
        self.assertTrue(better_alternative_exists({}, self.facts(), self.CONSTRAINTS, [["pricey", "sweet"]], self.current_rank()))

    def test_no_alternative_when_nothing_is_better(self):
        self.assertFalse(better_alternative_exists({}, self.facts(cheap_dinner=False), self.CONSTRAINTS,
                                                   [["pricey", "sweet"]], self.current_rank()))

    def test_already_tried_combinations_are_not_counted(self):
        tried = [["pricey", "sweet"], ["cheap", "sweet"]]
        self.assertFalse(better_alternative_exists({}, self.facts(), self.CONSTRAINTS, tried, self.current_rank()))


class ClaimAuditTests(unittest.TestCase):
    CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40, "vegan_required": True}

    def facts(self, **overrides):
        base = {"lat": 33.4255, "lon": -111.94, "close_hour": 26}
        return {"d": {"id": "d", "category": "restaurant", "vegan": True, "price_per_person": 20, **base},
                "s": {"id": "s", "category": "dessert", "vegan": overrides.get("vegan", True),
                      "price_per_person": overrides.get("price"), **base}}

    def plan(self, verified=True):
        return {"stops": [{"venue_id": "d"}, {"venue_id": "s"}],
                "legs": [{"from_id": "d", "to_id": "s", "mode": "walk", "verified": verified, "minutes": 5}]}

    def statuses(self, audit):
        return {(item["claim"], item["stop"]): item["status"] for item in audit}

    def test_fully_evidenced_plan_has_no_unsupported_claims(self):
        from eval.audit import audit_summary, claim_audit
        audit = claim_audit(self.plan(), self.CONSTRAINTS, self.facts(price=15))
        self.assertEqual(audit_summary(audit)["unsupported"], 0)
        self.assertEqual(audit_summary(audit)["evidenced_or_flagged"], 1.0)

    def test_missing_evidence_is_unsupported_unless_flagged(self):
        from eval.audit import claim_audit
        facts = self.facts(vegan=None, price=None)
        plain = self.statuses(claim_audit(self.plan(), self.CONSTRAINTS, facts))
        self.assertEqual(plain[("diet", 1)], "unsupported")
        self.assertEqual(plain[("price", 1)], "unsupported")
        flagged = self.statuses(claim_audit(self.plan(), self.CONSTRAINTS, facts, [{"venue_id": "s", "claim": "vegan"},
                                                                                    {"venue_id": "s", "claim": "price"}]))
        self.assertEqual(flagged[("price", 1)], "flagged")
        self.assertEqual(flagged[("diet", 1)], "flagged")

    def test_unverified_travel_leg_is_unsupported(self):
        from eval.audit import claim_audit
        audit = self.statuses(claim_audit(self.plan(verified=False), self.CONSTRAINTS, self.facts(price=15)))
        self.assertEqual(audit[("travel", 0)], "unsupported")

    def test_empty_plan_has_no_claims(self):
        from eval.audit import audit_summary, claim_audit
        self.assertEqual(claim_audit({"stops": []}, self.CONSTRAINTS, {}), [])
        self.assertIsNone(audit_summary([])["evidenced_or_flagged"])


class NullPriceTests(unittest.TestCase):
    def test_a_record_with_an_explicit_null_price_fails_budget_instead_of_crashing(self):
        base = {"lat": 33.4255, "lon": -111.94, "close_hour": 26}
        facts = {"d": {"id": "d", "category": "restaurant", "price_per_person": None, **base},
                 "s": {"id": "s", "category": "dessert", "price_per_person": 10, **base}}
        plan = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}]}
        report = verify(plan, {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40}, facts)
        self.assertFalse(report["checks"]["budget"])
        self.assertIsNone(report["details"]["total_pp"])
