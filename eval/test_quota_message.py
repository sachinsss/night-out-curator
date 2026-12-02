import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from explain import QUOTA_DETAIL, explain_result, rate_limit_failures
from multi_agent import MultiAgentRunner

QUOTA_TRACE = [{"node": "planner", "observation": {"stops": [], "error": "GoogleRateLimitError"}}]


class QuotaMessageTests(unittest.TestCase):
    def test_unresolved_run_with_quota_errors_gets_a_reason(self):
        result = MultiAgentRunner.mark_quota_failure({"status": "unresolved", "trace": QUOTA_TRACE})
        self.assertEqual((result["failure_reason"], result["failure_detail"]), ("model_rate_limited", QUOTA_DETAIL))

    def test_a_time_budget_overrun_caused_by_quota_waits_is_named_correctly(self):
        result = MultiAgentRunner.mark_quota_failure({"status": "unresolved", "failure_reason": "time_budget_exhausted", "trace": QUOTA_TRACE})
        self.assertEqual(result["failure_reason"], "model_rate_limited")

    def test_other_failure_reasons_are_kept(self):
        for reason in ("budget_unattainable", "closed_at_requested_time"):
            result = MultiAgentRunner.mark_quota_failure({"status": "unresolved", "failure_reason": reason, "trace": QUOTA_TRACE})
            self.assertEqual(result["failure_reason"], reason)

    def test_usable_plans_and_clean_runs_are_untouched(self):
        for result in ({"status": "provisional", "trace": QUOTA_TRACE}, {"status": "unresolved", "trace": []},
                       {"status": "unresolved", "trace": [{"node": "planner", "observation": {"error": "ValueError"}}]}):
            self.assertNotIn("failure_reason", MultiAgentRunner.mark_quota_failure(dict(result)))

    def test_enrichment_quota_errors_count(self):
        trace = [{"node": "enrichment", "observation": [{"venue_id": "a", "error": "GoogleRateLimitError", "reason": "extraction_GoogleRateLimitError"}]}]
        self.assertEqual(rate_limit_failures({"trace": trace}), 1)

    def test_the_page_explanation_says_quota_and_what_to_do(self):
        text = explain_result({"status": "unresolved", "failure_reason": "model_rate_limited"})
        self.assertEqual(text["kind"], "unavailable")
        self.assertIn("quota", text["headline"])
        self.assertTrue(any("billing" in step for step in text["next_steps"]))
        self.assertNotIn("Not met", " ".join(text["reasons"]))


if __name__ == "__main__":
    unittest.main()
