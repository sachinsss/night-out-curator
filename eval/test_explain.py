import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

from explain import explain_result, request_mismatches  # noqa: E402

DEFAULT_TEXT = "Plan a chill night near ASU Tempe for four friends. Vegan-friendly dinner, then dessert around 7pm."
CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "budget_pp": 40, "party_size": 4, "target_hour": 19,
               "vegan_required": True, "cuisine": ""}


def fields(text, **overrides):
    return sorted(item["field"] for item in request_mismatches(text, {**CONSTRAINTS, **overrides}))


class RequestMismatchTests(unittest.TestCase):
    def test_consistent_request_has_no_mismatches(self):
        self.assertEqual(fields(DEFAULT_TEXT), [])

    def test_dinner_and_after_spot_asked_but_one_stop_selected(self):
        text = "Dinner and then a spot afterwards for 4 friends."
        self.assertIn("stop_types", fields(text, stop_types=["dinner"], vegan_required=False))

    def test_dessert_requested_but_only_dinner_selected(self):
        self.assertIn("stop_types", fields(DEFAULT_TEXT, stop_types=["dinner"]))

    def test_after_stop_satisfies_dessert_and_drinks(self):
        self.assertEqual(fields("Dinner then dessert or drinks at 7pm", stop_types=["dinner", "after"], vegan_required=False, party_size=None), [])

    def test_vegan_in_text_but_switched_off(self):
        self.assertEqual(fields(DEFAULT_TEXT, vegan_required=False), ["vegan_required"])

    def test_budget_in_text_differs(self):
        self.assertEqual(fields(DEFAULT_TEXT + " Keep it under $25 each."), ["budget_pp"])
        self.assertEqual(fields(DEFAULT_TEXT + " Keep it under $40 each."), [])

    def test_party_size_differs(self):
        self.assertEqual(fields(DEFAULT_TEXT, party_size=8), ["party_size"])
        self.assertEqual(fields(DEFAULT_TEXT, party_size=5), [])  # "four friends" plus the writer

    def test_time_differs(self):
        self.assertEqual(fields(DEFAULT_TEXT, target_hour=21), ["target_hour"])
        self.assertEqual(fields("Dinner at 7:30 PM, then dessert", vegan_required=False, party_size=None), [])

    def test_cuisine_differs(self):
        self.assertEqual(fields("Thai dinner then dessert at 7pm for four friends, vegan", cuisine="italian"), ["cuisine"])

    def test_missing_values_do_not_crash_or_flag(self):
        self.assertEqual(request_mismatches("", {}), [])
        self.assertEqual(request_mismatches(None, {"stop_types": ["dinner"]}), [])


class ExplainResultTests(unittest.TestCase):
    def test_valid_run_needs_no_explanation(self):
        self.assertIsNone(explain_result({"status": "valid"}))

    def test_impossible_vegan_names_the_cause_and_fixes(self):
        info = explain_result({"status": "unresolved", "failure_reason": "vegan_unverified",
                               "failure_detail": "None of the candidate venues for the 'after' stop has evidence of vegan options."})
        self.assertEqual(info["kind"], "impossible")
        self.assertIn("after", info["reasons"][0])
        self.assertTrue(info["next_steps"])

    def test_every_impossible_reason_has_a_message(self):
        for reason in ["no_candidates", "vegan_unverified", "budget_unattainable", "time_budget_exhausted"]:
            self.assertEqual(explain_result({"status": "unresolved", "failure_reason": reason})["kind"], "impossible")

    def test_failed_checks_are_explained_in_plain_words(self):
        info = explain_result({"status": "unresolved", "report": {"checks": {"structure": True, "hours": False, "travel": False}}})
        self.assertEqual(info["kind"], "unresolved")
        self.assertEqual(len(info["reasons"]), 2)
        self.assertTrue(any("closed" in reason for reason in info["reasons"]))

    def test_tentative_lists_each_unverified_item(self):
        info = explain_result({"status": "provisional", "uncertain": [{"note": "A"}, {"note": "B"}]})
        self.assertEqual((info["kind"], info["reasons"]), ("tentative", ["A", "B"]))
