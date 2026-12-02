import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from eval import baselines
from eval.compare_live import done_keys, load_rows
from multi_agent import MultiAgentRunner


class FakeRateLimitError(Exception):
    pass


class FlakyAgent:
    def __init__(self, failures, error=None):
        self.failures, self.error, self.calls = failures, error or FakeRateLimitError("429"), 0

    def invoke(self, payload, config):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return {"messages": []}


class BackoffTests(unittest.TestCase):
    def run_agent(self, agent):
        pauses = []
        result = baselines.invoke_with_backoff(MultiAgentRunner, agent, {}, {}, sleep=pauses.append)
        return result, pauses

    def test_rate_limit_is_waited_out_and_retried(self):
        agent = FlakyAgent(2)
        result, pauses = self.run_agent(agent)
        self.assertEqual((result, agent.calls, len(pauses)), ({"messages": []}, 3, 2))
        self.assertTrue(5 <= pauses[0] < 6 and 15 <= pauses[1] < 16)

    def test_persistent_rate_limit_is_raised_after_the_last_retry(self):
        agent = FlakyAgent(99)
        with self.assertRaises(FakeRateLimitError):
            self.run_agent(agent)
        self.assertEqual(agent.calls, len(baselines.RATE_LIMIT_BACKOFF_S) + 1)

    def test_other_errors_are_not_retried(self):
        agent = FlakyAgent(99, ValueError("bad"))
        with self.assertRaises(ValueError):
            self.run_agent(agent)
        self.assertEqual(agent.calls, 1)


class ResumeTests(unittest.TestCase):
    def write(self, rows):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name) / "rows.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        return path

    def test_failed_runs_are_not_treated_as_finished(self):
        path = self.write([{"scenario": "a", "system": "full", "repeat": 0},
                           {"scenario": "a", "system": "react", "repeat": 0, "error": "GoogleRateLimitError"}])
        self.assertEqual(done_keys(path), {("a", "full", 0)})

    def test_a_retried_run_replaces_its_failed_row(self):
        path = self.write([{"scenario": "a", "system": "react", "repeat": 0, "error": "X"},
                           {"scenario": "a", "system": "react", "repeat": 0, "score": 1.0}])
        rows = load_rows(path)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("error", rows[0])


if __name__ == "__main__":
    unittest.main()
