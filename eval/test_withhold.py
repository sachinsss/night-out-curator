import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from explain import explain_result, mostly_failed, withhold_weak_plan


def run(status, **checks):
    return {"status": status, "report": {"checks": checks},
            "plan": {"stops": [{"venue_id": "a"}, {"venue_id": "b"}], "legs": [{}]}, "claims": [{"x": 1}], "claim_summary": {"total": 1}}


class WithholdTests(unittest.TestCase):
    def test_four_of_six_failed_is_withheld(self):
        result = withhold_weak_plan(run("unresolved", structure=True, budget=False, dietary=False, hours=False, travel=False, cuisine=True))
        self.assertEqual(result["plan"]["stops"], [])
        self.assertEqual(result["plan_withheld"], 2)
        self.assertEqual(result["claims"], [])

    def test_half_failed_is_withheld(self):
        self.assertTrue(mostly_failed(run("unresolved", structure=True, budget=False, dietary=False, hours=False, travel=True, cuisine=True)))

    def test_fewer_than_half_failed_is_shown(self):
        self.assertFalse(mostly_failed(run("unresolved", structure=True, budget=False, dietary=False, hours=True, travel=True, cuisine=True)))

    def test_budget_alone_failing_is_shown(self):
        result = withhold_weak_plan(run("unresolved", structure=True, budget=False, dietary=True, hours=True, travel=True, cuisine=True))
        self.assertEqual(len(result["plan"]["stops"]), 2)
        self.assertNotIn("plan_withheld", result)

    def test_valid_and_tentative_plans_are_never_withheld(self):
        for status in ("valid", "provisional"):
            self.assertFalse(mostly_failed(run(status, structure=False, budget=False, dietary=False)))

    def test_the_explanation_says_why(self):
        text = explain_result(run("unresolved", structure=True, budget=False, dietary=False, hours=False))
        self.assertIn("Too many checks failed", text["headline"])


if __name__ == "__main__":
    unittest.main()
