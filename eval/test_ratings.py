import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.ratings import make_items, parse_score, read_csv, score_ratings, write_csv, SHEET_COLUMNS


def plan(system, scenario, *names):
    return {"system": system, "scenario": scenario, "request": f"request {scenario}",
            "stops": [{"name": name, "category": "restaurant"} for name in names]}


class RatingSheetTests(unittest.TestCase):
    ROWS = [plan("full", "a", "Alpha", "Bravo"), plan("single_call", "a", "Alpha", "Bravo"),
            plan("react", "a", "Charlie", "Delta"), plan("full", "b", "Echo"),
            {"system": "listing_only", "scenario": "b", "request": "r", "stops": []}]

    def test_identical_plans_are_rated_once_and_credited_to_every_system(self):
        items, key = make_items(self.ROWS)
        self.assertEqual(len(items), 3)
        shared = next(entry for entry in key if entry["scenario"] == "a" and "full" in entry["systems"])
        self.assertEqual(shared["systems"], "full;single_call")

    def test_sheet_is_blinded_and_empty_plans_are_skipped(self):
        items, key = make_items(self.ROWS)
        text = " ".join(str(value) for item in items for value in item.values())
        for system in ("full", "single_call", "react", "listing_only"):
            self.assertNotIn(system, text)
        self.assertTrue(all(item["mood_fit_1to5"] == "" for item in items))

    def test_order_is_shuffled_but_reproducible(self):
        first, _ = make_items(self.ROWS, seed=3)
        again, _ = make_items(self.ROWS, seed=3)
        self.assertEqual(first, again)
        orders = {tuple(item["plan"] for item in make_items(self.ROWS, seed=s)[0]) for s in range(1, 8)}
        self.assertGreater(len(orders), 1)

    def test_sheet_round_trips_through_csv(self):
        items, _ = make_items(self.ROWS)
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "sheet.csv"
            write_csv(path, items, SHEET_COLUMNS)
            self.assertEqual(read_csv(path), items)


class ScoringTests(unittest.TestCase):
    KEY = [{"item_id": "P001", "scenario": "a", "systems": "full;single_call"}, {"item_id": "P002", "scenario": "a", "systems": "react"}]

    def sheet(self, p1, p2):
        row = lambda item, mood, useful, follow="yes": {"item_id": item, "mood_fit_1to5": mood, "usefulness_1to5": useful,
                                                       "would_follow_yes_no": follow}
        return [row("P001", *p1), row("P002", *p2)]

    def test_means_are_averaged_across_raters_and_credited_to_every_system(self):
        result = score_ratings([self.sheet(("5", "4"), ("2", "2", "no")), self.sheet(("4", "4"), ("3", "2", "no"))], self.KEY)
        full, react = result["systems"]["full"], result["systems"]["react"]
        self.assertEqual(full["mood_mean"], 4.5)
        self.assertTrue(full["meets_4_0"])
        self.assertEqual(result["systems"]["single_call"]["mood_mean"], 4.5)
        self.assertEqual(react["mood_mean"], 2.5)
        self.assertFalse(react["meets_4_0"])
        self.assertEqual(react["would_follow_rate"], 0.0)

    def test_agreement_reports_how_close_raters_are(self):
        result = score_ratings([self.sheet(("5", "5"), ("1", "1")), self.sheet(("4", "5"), ("4", "1"))], self.KEY)
        self.assertEqual(result["agreement"]["multi_rater_items"], 2)
        self.assertAlmostEqual(result["agreement"]["mean_abs_mood_difference"], 2.0)
        self.assertEqual(result["agreement"]["within_one_point_rate"], 0.5)

    def test_blank_and_out_of_range_cells_are_ignored(self):
        result = score_ratings([self.sheet(("", "4"), ("9", "x"))], self.KEY)
        self.assertEqual(result["systems"], {})
        self.assertIsNone(parse_score("0"))
        self.assertEqual(parse_score(" 5 "), 5)


if __name__ == "__main__":
    unittest.main()
