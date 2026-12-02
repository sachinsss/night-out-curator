import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
import run_ui
from result_cache import ResultCache

PHX = timezone(timedelta(hours=-7))


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.cache = ResultCache(ttl_s=900, clock=self.clock)

    def test_hit_is_labelled_and_aged(self):
        self.cache.put("k", {"status": "valid", "plan": {"stops": []}})
        self.clock.now += 240
        hit = self.cache.get("k")
        self.assertEqual((hit["display_source"], hit["cache_age_s"]), ("Saved run", 240))

    def test_expires_at_the_window(self):
        self.cache.put("k", {"status": "valid"})
        self.clock.now += 899
        self.assertIsNotNone(self.cache.get("k"))
        self.clock.now += 1
        self.assertIsNone(self.cache.get("k"))

    def test_only_usable_results_are_stored(self):
        self.assertTrue(self.cache.put("a", {"status": "provisional"}))
        self.assertFalse(self.cache.put("b", {"status": "unresolved"}))
        self.assertFalse(self.cache.put("c", {"status": "valid", "failure_reason": "time_budget_exhausted"}))
        self.assertIsNone(self.cache.get("b"))
        self.assertIsNone(self.cache.get("c"))

    def test_callers_cannot_change_the_stored_plan(self):
        self.cache.put("k", {"status": "valid", "plan": {"stops": [1]}})
        self.cache.get("k")["plan"]["stops"].append(2)
        self.assertEqual(self.cache.get("k")["plan"]["stops"], [1])

    def test_oldest_entry_is_evicted(self):
        for index in range(25):
            self.clock.now += 1
            self.cache.put(f"k{index}", {"status": "valid"})
        self.assertEqual(len(self.cache.entries), 20)
        self.assertIsNone(self.cache.get("k0"))
        self.assertIsNotNone(self.cache.get("k24"))

    def test_key_changes_with_any_value_or_model(self):
        base = ResultCache.key({"budget_pp": 40, "text": "x"}, "g/m")
        self.assertNotEqual(base, ResultCache.key({"budget_pp": 41, "text": "x"}, "g/m"))
        self.assertNotEqual(base, ResultCache.key({"budget_pp": 40, "text": "y"}, "g/m"))
        self.assertNotEqual(base, ResultCache.key({"budget_pp": 40, "text": "x"}, "g/other"))
        self.assertEqual(base, ResultCache.key({"text": "x", "budget_pp": 40}, "g/m"))

    def test_outings_within_the_hour_are_not_cacheable(self):
        now = datetime(2026, 12, 1, 18, 0, tzinfo=PHX)
        self.assertTrue(ResultCache.outing_is_soon("2026-12-01", 18, now))
        self.assertTrue(ResultCache.outing_is_soon("2026-12-01", 18.5, now))
        self.assertTrue(ResultCache.outing_is_soon("2026-11-30", 19, now))
        self.assertFalse(ResultCache.outing_is_soon("2026-12-01", 19, now))
        self.assertFalse(ResultCache.outing_is_soon("2026-12-05", 19, now))


class RunRequestTests(unittest.TestCase):
    PAYLOAD = {"request": "Plan a night for four friends. Dinner then dessert, around 7pm.", "stop_types": ["dinner", "dessert"],
               "budget_pp": 40, "party_size": 4, "target_hour": 19, "max_walk_m": 1200, "data_mode": "live",
               "search_area": "tempe", "venue_provider": "google", "outing_date": "2099-01-01"}

    def setUp(self):
        self.runs = []
        outer = self

        class Stub:
            def __init__(self, **kwargs):
                outer.runs.append(kwargs)

            def run(self, scenario, on_progress=None, **_):
                return {"status": outer.status, "plan": {"stops": []}}

        self.status = "valid"
        run_ui.RESULT_CACHE.entries.clear()
        patcher = patch.object(run_ui, "MultiAgentRunner", Stub)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_identical_live_request_is_served_from_the_cache(self):
        first = run_ui.run_request(self.PAYLOAD)
        second = run_ui.run_request(dict(self.PAYLOAD))
        self.assertEqual((first["display_source"], second["display_source"], len(self.runs)), ("New run", "Saved run", 1))

    def test_a_changed_form_value_runs_again(self):
        run_ui.run_request(self.PAYLOAD)
        run_ui.run_request({**self.PAYLOAD, "budget_pp": 45})
        self.assertEqual(len(self.runs), 2)

    def test_plan_fresh_bypasses_and_refreshes(self):
        run_ui.run_request(self.PAYLOAD)
        fresh = run_ui.run_request({**self.PAYLOAD, "fresh": True})
        self.assertEqual((fresh["display_source"], len(self.runs)), ("New run", 2))

    def test_unresolved_runs_are_never_replayed(self):
        self.status = "unresolved"
        run_ui.run_request(self.PAYLOAD)
        run_ui.run_request(self.PAYLOAD)
        self.assertEqual(len(self.runs), 2)

    def test_fixture_and_mock_runs_are_not_cached(self):
        for change in ({"data_mode": "fixture"}, {"mock": True}):
            run_ui.run_request({**self.PAYLOAD, **change})
            run_ui.run_request({**self.PAYLOAD, **change})
        self.assertEqual(len(self.runs), 4)

    def test_imminent_outing_is_not_cached(self):
        today = datetime.now(run_ui.PHOENIX).date().isoformat()
        payload = {**self.PAYLOAD, "outing_date": today, "target_hour": 0}
        run_ui.run_request(payload)
        run_ui.run_request(payload)
        self.assertEqual(len(self.runs), 2)


if __name__ == "__main__":
    unittest.main()
