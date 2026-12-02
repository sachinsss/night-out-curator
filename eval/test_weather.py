import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import tools
from eval.itinerary import apply_weather
from multi_agent import MultiAgentRunner

PHX_TODAY = datetime.now(timezone(timedelta(hours=-7))).date()


def forecast(feels=30.0, pop=10, code=1, temp=30.0, hour=19):
    times = [f"2099-01-01T{h:02d}:00" for h in range(24)]
    series = lambda value: [value] * 24
    return {"hourly": {"time": times, "temperature_2m": series(temp), "apparent_temperature": series(feels),
                       "precipitation_probability": series(pop), "wind_speed_10m": series(12.0), "weather_code": series(code)}}


class ConditionTests(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(tools.forecast_condition(30, 41), "rain")
        self.assertEqual(tools.forecast_condition(30, 40), "clear")
        self.assertEqual(tools.forecast_condition(30, 5, 95), "rain")
        self.assertEqual(tools.forecast_condition(38, 5), "hot")
        self.assertEqual(tools.forecast_condition(37.9, 5), "clear")
        self.assertEqual(tools.forecast_condition(2, 5), "cold")
        self.assertEqual(tools.forecast_condition(None, None), "unknown")

    def test_drizzle_code_alone_is_not_rain(self):
        self.assertEqual(tools.forecast_condition(30, 8, 51), "clear")


class LiveWeatherTests(unittest.TestCase):
    def test_parses_hour_and_asks_for_the_outing_date(self):
        day = PHX_TODAY + timedelta(days=3)
        with patch.object(tools, "_get", return_value=forecast(feels=40.5, pop=5, temp=38.0)) as get:
            result = tools.live_weather(day.isoformat(), 19, 33.42, -111.93)
        url = get.call_args[0][0]
        self.assertIn(f"start_date={day.isoformat()}", url)
        self.assertIn("latitude=33.42", url)
        self.assertEqual((result["condition"], result["live"], result["temp_c"], result["feels_c"]), ("hot", True, 38.0, 40.5))

    def test_dates_outside_the_forecast_window_are_refused(self):
        for offset in (-1, 16):
            with patch.object(tools, "_get") as get, self.assertRaises(ValueError):
                tools.live_weather((PHX_TODAY + timedelta(days=offset)).isoformat(), 19, 33.4, -111.9)
            get.assert_not_called()

    def test_bundled_sample_is_labelled_not_live(self):
        result = tools.weather.invoke({"hour": 19})
        self.assertFalse(result["live"])
        self.assertIn("not live", result["source"])


class PolicyTests(unittest.TestCase):
    def test_live_rain_caps_walking_and_keeps_the_choice(self):
        constraints, note = apply_weather({"max_walk_m": 1200}, {"condition": "rain", "live": True})
        self.assertEqual((constraints["max_walk_m"], constraints["user_max_walk_m"]), (400, 1200))
        self.assertTrue(note["adjusted"])
        self.assertIn("400 m", note["note"])

    def test_heat_and_cold_caps(self):
        self.assertEqual(apply_weather({"max_walk_m": 1200}, {"condition": "hot", "live": True})[0]["max_walk_m"], 500)
        self.assertEqual(apply_weather({"max_walk_m": 1200}, {"condition": "cold", "live": True})[0]["max_walk_m"], 600)

    def test_never_raises_the_users_limit(self):
        constraints, note = apply_weather({"max_walk_m": 300}, {"condition": "rain", "live": True})
        self.assertEqual(constraints["max_walk_m"], 300)
        self.assertFalse(note["adjusted"])

    def test_bundled_sample_never_changes_constraints(self):
        original = {"max_walk_m": 1200}
        constraints, note = apply_weather(original, {"condition": "rain", "live": False})
        self.assertIs(constraints, original)
        self.assertFalse(note["adjusted"])

    def test_clear_weather_changes_nothing(self):
        self.assertFalse(apply_weather({"max_walk_m": 1200}, {"condition": "clear", "live": True})[1]["adjusted"])


class NodeTests(unittest.TestCase):
    def state(self, **constraints):
        base = {"target_hour": 19, "max_walk_m": 1200, "outing_date": "2099-01-01"}
        return {"scenario": {"constraints": {**base, **constraints}}, "facts": {"a": {"lat": 33.0, "lon": -112.0}, "b": {"lat": 34.0, "lon": -111.0}},
                "candidates": [], "trace": []}

    def runner(self, live):
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = live
        return runner

    def test_live_run_uses_the_venue_centre_and_caps_walks_in_rain(self):
        live = {"temp_c": 20.0, "feels_c": 20.0, "precip_prob": 80, "condition": "rain", "live": True, "source": "Open-Meteo live forecast"}
        with patch("multi_agent.live_weather", return_value=live) as fetch:
            update = self.runner(True).weather(self.state())
        self.assertEqual(fetch.call_args[0], ("2099-01-01", 19, 33.5, -111.5))
        self.assertEqual(update["scenario"]["constraints"]["max_walk_m"], 400)
        self.assertTrue(update["weather"]["adjusted"])

    def test_forecast_failure_falls_back_without_changing_the_plan(self):
        with patch("multi_agent.live_weather", side_effect=OSError("offline")):
            update = self.runner(True).weather(self.state())
        self.assertEqual(update["scenario"]["constraints"]["max_walk_m"], 1200)
        self.assertEqual(update["weather"]["forecast_error"], "OSError")
        self.assertFalse(update["weather"]["live"])

    def test_fixture_run_never_calls_the_forecast(self):
        with patch("multi_agent.live_weather") as fetch:
            update = self.runner(False).weather(self.state())
        fetch.assert_not_called()
        self.assertEqual(update["scenario"]["constraints"]["max_walk_m"], 1200)


if __name__ == "__main__":
    unittest.main()


class MetroDiscoveryTests(unittest.TestCase):
    def test_metro_is_searched_around_both_centres(self):
        from discovery import AREAS
        self.assertEqual([c["name"] for c in AREAS["metro"]["centers"]], ["Tempe", "Downtown Phoenix"])

    def test_merge_keeps_nearest_distance_and_sums_requests(self):
        from multi_agent import merge_discoveries
        a = {"venues": [{"id": "x", "distance_m": 900}, {"id": "t", "distance_m": 100}], "request_count": 2, "truncated": False, "source": "Google Maps"}
        b = {"venues": [{"id": "x", "distance_m": 300}, {"id": "p", "distance_m": 50}], "request_count": 3, "truncated": True}
        merged = merge_discoveries([a, b])
        self.assertEqual([(v["id"], v["distance_m"]) for v in merged["venues"]], [("p", 50), ("t", 100), ("x", 300)])
        self.assertEqual((merged["request_count"], merged["truncated"], merged["returned_count"]), (5, True, 3))

    def test_discovery_node_searches_each_centre(self):
        from discovery import AREAS
        calls = []

        def fake(kinds, lat, lon, radius, limit, cuisine, area_name="", vegan=False):
            calls.append(area_name)
            return {"venues": [{"id": area_name, "distance_m": 1, "lat": lat, "lon": lon}], "request_count": 1, "truncated": False}

        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        state = {"scenario": {"constraints": {"area": AREAS["metro"], "venue_provider": "google", "stop_types": ["dinner", "bar"]}}, "trace": []}
        with patch("multi_agent.google_discovery", side_effect=fake):
            update = runner.discovery(state)
        self.assertEqual(calls, ["Tempe", "Downtown Phoenix"])
        self.assertEqual({v["id"] for v in update["candidates"]}, {"Tempe", "Downtown Phoenix"})


class ForecastSpeedTests(unittest.TestCase):
    def setUp(self):
        tools._FORECASTS.clear()
        self.day = (PHX_TODAY + timedelta(days=2)).isoformat()

    def test_forecast_request_uses_a_short_timeout(self):
        with patch.object(tools, "_get", return_value=forecast()) as get:
            tools.live_weather(self.day, 19, 33.4, -111.9)
        self.assertEqual(get.call_args[0][1], tools.WEATHER_TIMEOUT_S)
        self.assertLessEqual(tools.WEATHER_TIMEOUT_S, 5)

    def test_same_hour_and_place_is_served_from_memory(self):
        with patch.object(tools, "_get", return_value=forecast()) as get:
            first = tools.live_weather(self.day, 19, 33.41, -111.91)
            second = tools.live_weather(self.day, 19, 33.44, -111.94)
            tools.live_weather(self.day, 20, 33.41, -111.91)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(first, second)

    def test_failures_are_not_remembered(self):
        with patch.object(tools, "_get", side_effect=OSError("slow")):
            with self.assertRaises(OSError):
                tools.live_weather(self.day, 19, 33.4, -111.9)
        with patch.object(tools, "_get", return_value=forecast()) as get:
            tools.live_weather(self.day, 19, 33.4, -111.9)
        self.assertEqual(get.call_count, 1)

    def test_run_starts_the_forecast_before_the_graph_does_any_work(self):
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        seen = {}

        def stream(state, config, stream_mode):
            seen["job"] = runner.weather_job
            seen["result"] = runner.weather_job.result(timeout=2)
            raise RuntimeError("stop here")

        runner.graph = type("G", (), {"stream": staticmethod(stream)})()
        scenario = {"name": "t", "request": "x", "constraints": {"area": {"lat": 33.4, "lon": -111.9}, "outing_date": "2099-01-01",
                                                                    "target_hour": 19, "stop_types": ["dinner"]}}
        with patch("multi_agent.live_weather", return_value={"condition": "clear", "live": True}) as fetch:
            with self.assertRaises(RuntimeError):
                runner.run(scenario)
        fetch.assert_called_once_with("2099-01-01", 19, 33.4, -111.9)
        self.assertEqual(seen["result"]["condition"], "clear")

    def test_weather_step_collects_the_background_forecast_without_fetching_again(self):
        from concurrent.futures import Future
        job = Future()
        job.set_result({"temp_c": 40.0, "feels_c": 41.0, "precip_prob": 0, "condition": "hot", "live": True, "source": "Open-Meteo live forecast"})
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        runner.weather_job = job
        state = NodeTests().state()
        with patch("multi_agent.live_weather") as fetch:
            update = runner.weather(state)
        fetch.assert_not_called()
        self.assertEqual(update["scenario"]["constraints"]["max_walk_m"], 500)

    def test_a_failed_or_slow_forecast_never_blocks_the_plan(self):
        from concurrent.futures import Future
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        runner.WEATHER_WAIT_S = 0.01
        failed = Future()
        failed.set_exception(OSError("boom"))
        for job, label in ((failed, "OSError"), (Future(), "TimeoutError")):  # a Future never completed = a slow forecast
            runner.weather_job = job
            update = runner.weather(NodeTests().state())
            self.assertEqual(update["weather"]["forecast_error"], label)
            self.assertEqual(update["scenario"]["constraints"]["max_walk_m"], 1200)
