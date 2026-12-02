import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.factcheck import evidence_rows, sample_claims, score_factcheck

CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40, "vegan_required": True}


def venue(vid, category, vegan=True, price=None, quote="Vegan menu available"):
    return {"id": vid, "name": vid.upper(), "category": category, "vegan": vegan, "vegan_quote": quote if vegan else None,
            "price_per_person": price, "lat": 33.4255, "lon": -111.94, "close_hour": 26,
            "evidence": {"url": f"https://{vid}.example/menu"}}


class EvidenceRowTests(unittest.TestCase):
    PLAN = {"stops": [{"venue_id": "d"}, {"venue_id": "s"}], "legs": [{"from_id": "d", "to_id": "s", "minutes": 5}]}

    def test_only_evidenced_claims_are_recorded_with_their_source(self):
        facts = {"d": venue("d", "restaurant", price=18), "s": venue("s", "dessert", vegan=None)}
        rows = evidence_rows(self.PLAN, CONSTRAINTS, facts, "x", "full")
        claims = {(row["venue_id"], row["claim"].split(" ")[0]) for row in rows}
        self.assertIn(("d", "serves"), claims)
        self.assertIn(("d", "costs"), claims)
        self.assertNotIn(("s", "serves"), claims)
        vegan = next(row for row in rows if row["claim"] == "serves vegan options")
        self.assertEqual(vegan["evidence"], "Vegan menu available")
        self.assertEqual(vegan["where"], "https://d.example/menu")

    def test_incomplete_plans_have_no_rows(self):
        self.assertEqual(evidence_rows({"stops": [{"venue_id": "zzz"}]}, CONSTRAINTS, {}, "x", "full"), [])
        self.assertEqual(evidence_rows({"stops": []}, CONSTRAINTS, {}, "x", "full"), [])


class SampleAndScoreTests(unittest.TestCase):
    ROWS = [{"scenario": "a", "system": "full", "venue_id": f"v{i}", "venue": f"V{i}", "claim": "serves vegan options",
             "evidence": "q", "where": "https://x.example"} for i in range(30)]

    def test_sample_is_reproducible_capped_and_unlabelled_by_system(self):
        first, again = sample_claims(self.ROWS, 10, seed=2), sample_claims(self.ROWS, 10, seed=2)
        self.assertEqual(first, again)
        self.assertEqual(len(first), 10)
        self.assertNotEqual(first, sample_claims(self.ROWS, 10, seed=3))
        self.assertEqual(len(sample_claims(self.ROWS[:3], 10)), 3)
        self.assertTrue(all("system" not in row for row in first))

    def score(self, verdicts):
        return score_factcheck([{"verdict_correct_incorrect_unclear": v} for v in verdicts])

    def test_accuracy_counts_only_judged_claims(self):
        result = self.score(["correct"] * 19 + ["incorrect", "unclear", ""])
        self.assertEqual(result["judged"], 20)
        self.assertEqual(result["factual_accuracy"], 0.95)
        self.assertTrue(result["meets_95"])
        self.assertEqual(result["unclear"], 1)
        self.assertEqual(result["unchecked"], 1)

    def test_below_threshold_and_empty(self):
        self.assertFalse(self.score(["correct"] * 9 + ["incorrect"])["meets_95"])
        self.assertIsNone(self.score([""])["factual_accuracy"])


if __name__ == "__main__":
    unittest.main()
