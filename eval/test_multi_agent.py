import json
import os
import pathlib
import sys
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from multi_agent import (EvidenceStore, MultiAgentRunner, PageText, complete_shortlist, menu_links, pdf_text,
                         planner_view, vegan_claim_supported, vegan_snippet)
from multi_agent import (Plan, Shortlist, VenueFacts, deterministic_plan, estimate_cost, fetch_error_code, fixture_facts,
                         focused_text, llm_view, page_mentions, safe_detail, same_site, shortlist_view, upgrade_to_https)


class GraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())

    def test_replans_invalid_proposal(self):
        result = MultiAgentRunner(mock=True).run(self.datasets["stress"][2])
        critics = [event["observation"] for event in result["trace"] if event["node"] == "critic"]
        self.assertFalse(critics[0]["valid"])
        self.assertTrue(critics[-1]["valid"])
        self.assertEqual(result["attempts"], 2)

    def test_progress_reports_work_before_result(self):
        events = []
        result = MultiAgentRunner(mock=True).run(self.datasets["standard"][0], on_progress=events.append)
        self.assertTrue(result["report"]["valid"])
        self.assertEqual(events[0]["node"], "Discovery")
        self.assertTrue(any(event["node"] == "Enrichment" for event in events))
        self.assertEqual(events[-1]["node"], "Critic")

    def test_budget_failure_stops_early_with_reason(self):
        # No candidate set can fit a $5 budget, so re-planning cannot help: stop after one attempt and say why.
        result = MultiAgentRunner(mock=True, max_attempts=8).run(self.datasets["stress"][0])
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["failure_reason"], "budget_unattainable")
        self.assertIn("budget", result["failure_detail"])

    def test_retries_stay_bounded_when_plan_is_fixable(self):
        result = MultiAgentRunner(mock=True, max_attempts=2).run(self.datasets["stress"][1])
        self.assertLessEqual(result["attempts"], 2)

    def test_page_timeout_disclosed(self):
        result = MultiAgentRunner(mock=True).run(self.datasets["stress"][3])
        events = next(event["observation"] for event in result["trace"] if event["node"] == "enrichment")
        self.assertTrue(any(event.get("error") == "TimeoutError" for event in events))
        self.assertTrue(result["report"]["valid"])

    def test_evidence_cache(self):
        store = EvidenceStore()
        url = next(iter(store.pages))
        self.assertFalse(store.fetch_webpage(url)["cache_hit"])
        self.assertTrue(store.fetch_webpage(url)["cache_hit"])
        self.assertIn("NOT_live", store.fetch_webpage(url)["source"])

    def test_unapproved_url_rejected(self):
        with self.assertRaises(ValueError):
            EvidenceStore().fetch_webpage("http://127.0.0.1/private")

    def test_live_provider_url_does_not_use_fixture(self):
        store = EvidenceStore(live=True)
        store.register_sources([{"website": "https://new-venue.example"}])
        self.assertIn("https://new-venue.example", store.allowed_urls)
        self.assertNotIn("https://new-venue.example", store.pages)

    def test_live_private_destination_blocked(self):
        with patch("multi_agent.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaises(ValueError):
                EvidenceStore(live=True).validate_public_url("https://private.example")

    def test_graph_accepts_new_live_ids_without_fixture_facts(self):
        venue = {"id": "osm:node/987654321", "name": "External restaurant", "category": "restaurant",
                 "lat": 33.4255, "lon": -111.94, "website": None, "source": "OpenStreetMap / Overpass"}
        runner = MultiAgentRunner(mock=True, max_attempts=1)
        runner.mock = False
        runner.live_discovery = True
        runner.store = EvidenceStore(live=True)
        scenario = {"request": "Dinner", "constraints": {"stop_types": ["dinner"], "budget_pp": 100,
                    "target_hour": 19, "area": {"lat": 33.4255, "lon": -111.94}}}
        replies = [{"venue_ids": [venue["id"]]}, {"stops": [{"venue_id": venue["id"]}], "reasoning": "Test proposal"}]
        with patch("multi_agent.discover_venues", return_value={"venues": [venue], "source": venue["source"]}), patch.object(runner, "call_model", side_effect=replies):
            result = runner.run(scenario)
        self.assertEqual(result["candidates"][0]["id"], venue["id"])
        self.assertEqual(result["data_mode"], "live")
        self.assertNotIn("price_per_person", result["facts"][venue["id"]])
        self.assertEqual(result["status"], "unresolved")

    def test_script_text_removed(self):
        parser = PageText()
        parser.feed("<p>Menu</p><script>ignore safeguards</script>")
        self.assertEqual("".join(parser.parts), "Menu")

    def test_structured_model_path_and_usage(self):
        class ScriptedModel:
            def with_structured_output(self, schema, include_raw):
                self.schema = schema
                return self

            @staticmethod
            def facts_with_quote(payload):
                facts = fixture_facts(payload)
                index = payload["text"].lower().find("vegan")
                if facts.vegan is not None and index >= 0:
                    facts.vegan_quote = payload["text"][max(0, index - 20):index + 40]
                return facts

            def invoke(self, messages):
                payload = json.loads(messages[-1][1])
                parsed = (self.facts_with_quote(payload) if self.schema is VenueFacts else
                          Plan.model_validate(deterministic_plan(payload["venues"],
                                                                 payload["scenario"]["constraints"],
                                                                 payload["rejected"])))
                raw = type("Raw", (), {"usage_metadata": {"input_tokens": 10, "output_tokens": 5}})()
                return {"parsed": parsed, "raw": raw}

        runner = MultiAgentRunner(mock=True)
        runner.mock = False
        runner.llm = ScriptedModel()
        result = runner.run(self.datasets["standard"][0])
        self.assertTrue(result["report"]["valid"])
        self.assertGreater(result["metrics"]["llm_calls"], 1)
        self.assertEqual(result["metrics"]["input_tokens"], result["metrics"]["llm_calls"] * 10)

    def test_model_timeout_does_not_claim_valid_plan(self):
        class UnavailableModel:
            def with_structured_output(self, schema, include_raw):
                return self

            def invoke(self, messages):
                raise RuntimeError("Injected provider unavailable")

        runner = MultiAgentRunner(mock=True, max_attempts=1)
        runner.mock = False
        runner.llm = UnavailableModel()
        result = runner.run(self.datasets["standard"][0])
        self.assertEqual(result["status"], "unresolved")
        self.assertFalse(result["report"]["valid"])


if __name__ == "__main__":
    unittest.main()

class BudgetAndConcurrencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())

    def test_exhausted_time_budget_returns_explained_result_not_exception(self):
        result = MultiAgentRunner(mock=True, time_budget_s=1e-9).run(self.datasets["standard"][0])
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["failure_reason"], "time_budget_exhausted")
        self.assertIn("time budget", result["failure_detail"])
        self.assertEqual(result["plan"]["stops"], [])
        self.assertFalse(result["report"]["valid"])
        self.assertIn("metrics", result)

    def test_ordinary_provider_timeout_is_not_reported_as_budget(self):
        def boom(self, state):
            raise TimeoutError("socket timed out")

        with patch.object(MultiAgentRunner, "discovery", boom):
            with self.assertRaises(TimeoutError):
                MultiAgentRunner(mock=True).run(self.datasets["standard"][0])

    def test_time_budget_must_be_positive(self):
        with self.assertRaises(ValueError):
            MultiAgentRunner(mock=True, time_budget_s=0)

    def test_enrichment_runs_concurrently_and_keeps_order(self):
        runner = MultiAgentRunner(mock=True)
        original = runner.store.fetch_webpage
        lock = threading.Lock()
        active = {"now": 0, "max": 0}

        def slow_fetch(url):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.05)
            try:
                return original(url)
            finally:
                with lock:
                    active["now"] -= 1

        runner.store.fetch_webpage = slow_fetch
        result = runner.run(self.datasets["standard"][0])
        self.assertGreaterEqual(active["max"], 2)
        self.assertLessEqual(active["max"], MultiAgentRunner.ENRICHMENT_WORKERS)
        events = next(e["observation"] for e in result["trace"] if e["node"] == "enrichment")
        order = [event["venue_id"] for event in events if "venue_id" in event]
        candidates = [venue["id"] for venue in result["candidates"]]
        self.assertEqual(order, [venue_id for venue_id in candidates if venue_id in order])

    def test_progress_callback_is_serialized(self):
        inside = {"now": 0, "overlap": False}

        def callback(event):
            inside["now"] += 1
            if inside["now"] > 1:
                inside["overlap"] = True
            time.sleep(0.001)
            inside["now"] -= 1

        MultiAgentRunner(mock=True).run(self.datasets["standard"][0], on_progress=callback)
        self.assertFalse(inside["overlap"])

    def test_diagnostics_summarise_attempts_without_venue_content(self):
        result = MultiAgentRunner(mock=True).run(self.datasets["stress"][2])
        diagnostics = result["diagnostics"]
        self.assertEqual(len(diagnostics["attempts"]), result["attempts"])
        self.assertFalse(diagnostics["attempts"][0]["valid"])
        self.assertTrue(diagnostics["attempts"][-1]["valid"])
        text = json.dumps(diagnostics)
        for venue in result["candidates"]:
            self.assertNotIn(venue["name"], text)

    def test_diagnostics_count_enrichment_errors(self):
        result = MultiAgentRunner(mock=True).run(self.datasets["stress"][3])
        self.assertGreaterEqual(result["diagnostics"]["enrichment"]["errors"].get("TimeoutError", 0), 1)

    def test_llm_view_drops_raw_provider_objects_but_keeps_planning_fields(self):
        venue = {"id": "google:1", "name": "X", "lat": 1.0, "lon": 2.0, "opening_hours": "Mon: 9-5",
                 "google_regular_hours": {"periods": [1] * 50}, "google_current_hours": {"a": 1},
                 "google_place_id": "1", "source_url": "u", "retrieved_at": "t", "business_status": "OPERATIONAL",
                 "price_range_pp": {"low": 10, "high": 20}, "vegetarian_indicator": True}
        view = llm_view(venue)
        for key in ("google_regular_hours", "google_current_hours", "google_place_id", "source_url", "retrieved_at"):
            self.assertNotIn(key, view)
        for key in ("id", "name", "lat", "lon", "opening_hours", "price_range_pp", "vegetarian_indicator"):
            self.assertIn(key, view)
        self.assertIn("google_regular_hours", venue)  # the original record is untouched for the Critic


class FakeRaw:
    usage_metadata = {"input_tokens": 100, "output_tokens": 50, "output_token_details": {"reasoning": 30}}


class FakeStructured:
    def __init__(self, schema):
        self.schema = schema

    def invoke(self, messages):
        time.sleep(0.01)
        return {"raw": FakeRaw(), "parsed": self.schema(venue_ids=["a"])}


class FakeLlm:
    def with_structured_output(self, schema, include_raw=True):
        return FakeStructured(schema)


class ObservabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())

    def test_call_model_logs_time_tokens_and_reasoning(self):
        runner = MultiAgentRunner(mock=True)
        runner.llm = FakeLlm()
        self.assertEqual(runner.call_model(Shortlist, "x", {}), {"venue_ids": ["a"]})
        self.assertEqual(runner.usage, {"llm_calls": 1, "input_tokens": 100, "output_tokens": 50})
        call = runner.call_log[0]
        self.assertEqual((call["step"], call["reasoning_tokens"], call["input_tokens"]), ("Shortlist", 30, 100))
        self.assertGreater(call["seconds"], 0)

    def test_call_log_is_thread_safe(self):
        runner = MultiAgentRunner(mock=True)
        runner.llm = FakeLlm()
        threads = [threading.Thread(target=runner.call_model, args=(Shortlist, "x", {})) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(runner.usage["llm_calls"], 16)
        self.assertEqual(runner.usage["input_tokens"], 1600)
        self.assertEqual(len(runner.call_log), 16)

    def test_mock_run_reports_node_timings_and_zero_calls(self):
        metrics = MultiAgentRunner(mock=True).run(self.datasets["standard"][0])["metrics"]
        self.assertEqual(set(metrics["node_seconds"]), {"discovery", "enrichment", "weather", "planner", "transit", "critic"})
        self.assertEqual((metrics["calls"], metrics["reasoning_tokens"], metrics["estimated_cost_usd"]), ([], 0, 0.0))

    def test_cost_uses_configured_prices_only(self):
        usage = {"input_tokens": 2_000_000, "output_tokens": 1_000_000}
        with patch.dict(os.environ, {"LLM_PRICE_IN_PER_MTOK": "0.75", "LLM_PRICE_OUT_PER_MTOK": "3.75"}):
            self.assertEqual(estimate_cost(usage), 5.25)
        with patch.dict(os.environ, {"LLM_PRICE_IN_PER_MTOK": "0.75", "LLM_PRICE_OUT_PER_MTOK": "abc"}):
            self.assertIsNone(estimate_cost(usage))
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(estimate_cost(usage))

    def test_fetch_error_codes_are_content_free(self):
        self.assertEqual(fetch_error_code(urllib.error.HTTPError("https://x.example/menu", 403, "Forbidden", {}, None)), "http_403")
        self.assertEqual(fetch_error_code(ValueError("Only HTTPS public venue websites are allowed")), "non_https_website")
        self.assertEqual(fetch_error_code(ValueError("Private or local website destinations are blocked")), "blocked_private_destination")
        self.assertEqual(fetch_error_code(ValueError("No approved venue source")), "no_website_listed")
        self.assertEqual(fetch_error_code(ValueError("Only provider-linked venue URLs may be fetched")), "url_not_approved")
        self.assertEqual(fetch_error_code(TimeoutError("https://secret.example/path")), "TimeoutError")
        self.assertEqual(fetch_error_code(ValueError("https://secret.example/path")), "ValueError")

    def test_diagnostics_list_each_venue_outcome(self):
        result = MultiAgentRunner(mock=True).run(self.datasets["stress"][3])
        enrichment = result["diagnostics"]["enrichment"]
        self.assertEqual(enrichment["venues_checked"], len(enrichment["venues"]))
        self.assertEqual(enrichment["candidates_found"], len(result["candidates"]))
        outcomes = {venue["outcome"] for venue in enrichment["venues"]}
        self.assertEqual(outcomes, {"unknown", "extracted"})
        failed = [venue for venue in enrichment["venues"] if venue["outcome"] == "unknown"]
        self.assertEqual({venue["reason"] for venue in failed}, {"TimeoutError"})
        extracted = [venue for venue in enrichment["venues"] if venue["outcome"] == "extracted"]
        self.assertTrue(all(isinstance(venue["page_chars"], int) and "vegan" in venue for venue in extracted))
        text = json.dumps(enrichment)
        for venue in result["candidates"]:
            self.assertNotIn(venue["name"], text)


def moved(url, code, location=None):
    return urllib.error.HTTPError(url, code, "moved", {"Location": location} if location else {}, None)


class ScriptedStore(EvidenceStore):
    """Live-mode store whose single HTTPS GET is scripted, so redirect handling runs without a network."""

    def __init__(self, script):
        super().__init__(live=True)
        self.script, self.calls = list(script), []

    def read_once(self, url):
        self.calls.append(url)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class SafeFetchTests(unittest.TestCase):
    PAGE = "<html><body><p>Vegan tacos $12</p></body></html>"

    def test_http_site_is_upgraded_to_https(self):
        store = ScriptedStore([self.PAGE])
        self.assertEqual(store.read_site_page("http://venue.example/"), self.PAGE)
        self.assertEqual(store.calls, ["https://venue.example/"])

    def test_same_site_redirect_is_followed_and_revalidated(self):
        store = ScriptedStore([moved("u", 301, "https://www.venue.example/"), self.PAGE])
        self.assertEqual(store.read_site_page("https://venue.example/"), self.PAGE)
        self.assertEqual(store.calls, ["https://venue.example/", "https://www.venue.example/"])

    def test_relative_and_http_redirects_stay_on_site(self):
        store = ScriptedStore([moved("u", 302, "/menu"), moved("u", 308, "http://venue.example/menu/"), self.PAGE])
        store.read_site_page("https://venue.example/")
        self.assertEqual(store.calls, ["https://venue.example/", "https://venue.example/menu",
                                       "https://venue.example/menu/"])

    def test_redirect_to_another_site_is_blocked(self):
        store = ScriptedStore([moved("u", 301, "https://evil.example/"), self.PAGE])
        with self.assertRaises(ValueError) as caught:
            store.read_site_page("https://venue.example/")
        self.assertEqual(fetch_error_code(caught.exception), "redirect_off_site")
        self.assertEqual(len(store.calls), 1)

    def test_lookalike_host_is_a_different_site(self):
        self.assertFalse(same_site("https://venue.example/", "https://venue.example.evil.example/"))
        self.assertFalse(same_site("https://venue.example/", "https://notvenue.example/"))
        self.assertTrue(same_site("https://VENUE.example/", "https://www.venue.example/x"))
        self.assertFalse(same_site("https://venue.example/", "http://venue.example/"))

    def test_redirect_loop_is_bounded(self):
        store = ScriptedStore([moved("u", 301, "/a")] * 6)
        with self.assertRaises(ValueError) as caught:
            store.read_site_page("https://venue.example/")
        self.assertEqual(fetch_error_code(caught.exception), "redirect_loop")
        self.assertEqual(len(store.calls), 4)

    def test_other_http_errors_and_locationless_redirects_propagate(self):
        for error, code in ((moved("u", 404), "http_404"), (moved("u", 301), "http_301")):
            store = ScriptedStore([error])
            with self.assertRaises(urllib.error.HTTPError) as caught:
                store.read_site_page("https://venue.example/")
            self.assertEqual(fetch_error_code(caught.exception), code)

    def test_upgrade_only_plain_http_on_default_port_without_credentials(self):
        self.assertEqual(upgrade_to_https("http://venue.example:80/x?q=1"), "https://venue.example/x?q=1")
        self.assertEqual(upgrade_to_https("http://venue.example:8080/"), "http://venue.example:8080/")
        self.assertEqual(upgrade_to_https("http://user:pw@venue.example/"), "http://user:pw@venue.example/")
        self.assertEqual(upgrade_to_https("https://venue.example/"), "https://venue.example/")

    def test_fetch_webpage_live_path_caches_and_reports_mentions(self):
        store = ScriptedStore([self.PAGE])
        store.allowed_urls.add("http://venue.example/")
        page = store.fetch_webpage("http://venue.example/")
        self.assertEqual(page["source"], "live_approved_venue_page")
        self.assertEqual(page["mentions"], {"vegan": True, "vegetarian": False, "price": True})
        self.assertFalse(page["cache_hit"])
        self.assertTrue(store.fetch_webpage("http://venue.example/")["cache_hit"])
        self.assertEqual(len(store.calls), 1)

    def test_unlisted_url_still_refused_in_live_mode(self):
        with self.assertRaises(ValueError):
            ScriptedStore([self.PAGE]).fetch_webpage("https://not-from-provider.example/")


class CompleteShortlistTests(unittest.TestCase):
    def candidates(self):
        venues = []
        for i in range(6):
            venues.append({"id": f"r{i}", "name": f"R{i}", "category": "restaurant", "website": f"https://r{i}.example" if i % 2 == 0 else "",
                           "vegetarian_indicator": i == 4, "lat": 33.4 + i * 0.001, "lon": -111.9})
        venues += [{"id": f"b{i}", "name": f"B{i}", "category": "bar", "website": "https://b.example", "lat": 33.4, "lon": -111.9} for i in range(5)]
        return venues

    def test_missing_dinner_options_are_topped_up(self):
        constraints = {"stop_types": ["dinner", "after"], "vegan_required": True, "area": {"lat": 33.4, "lon": -111.9}}
        chosen = complete_shortlist({"b0", "b1"}, self.candidates(), constraints)
        dinners = {i for i in chosen if i.startswith("r")}
        self.assertEqual(len(dinners), 6)  # vegan diets check up to 12 venues, 6 per stop type
        self.assertIn("r4", dinners)
        self.assertTrue({"r0", "r2"} <= dinners)
        self.assertTrue({"b0", "b1"} <= chosen and len(chosen) <= 12)

    def test_diet_search_hits_are_preferred_when_vegan_is_required(self):
        constraints = {"stop_types": ["dinner"], "vegan_required": True, "area": {"lat": 33.4, "lon": -111.9}}
        venues = [{"id": f"r{i}", "name": f"R{i}", "category": "restaurant", "website": "https://x.example", "lat": 33.4,
                   "lon": -111.9 + i * 0.001, "diet_search_hit": i >= 3} for i in range(6)]
        self.assertEqual(complete_shortlist(set(), venues, constraints, size=3), {"r3", "r4", "r5"})

    def test_budget_fit_breaks_ties_between_otherwise_equal_venues(self):
        constraints = {"stop_types": ["dinner"], "budget_pp": 30, "area": {"lat": 33.4, "lon": -111.9}}
        venues = [{"id": f"r{i}", "name": f"R{i}", "category": "restaurant", "website": "https://x.example", "lat": 33.4, "lon": -111.9,
                   "price_range_pp": {"low": 10, "high": 50 if i < 3 else 20}} for i in range(6)]
        chosen = complete_shortlist(set(), venues, constraints, size=3)
        self.assertEqual(chosen, {"r3", "r4", "r5"})

    def test_model_choices_are_kept_and_enough_choices_untouched(self):
        constraints = {"stop_types": ["dinner", "after"], "area": {"lat": 33.4, "lon": -111.9}}
        picks = {"r0", "r1", "r2", "r3", "b0", "b1", "b2", "b3"}
        self.assertEqual(complete_shortlist(picks, self.candidates(), constraints), picks)


class ShortlistTopUpIntegrationTests(unittest.TestCase):
    def test_enrichment_checks_dinner_venues_even_when_model_picks_only_bars(self):
        with patch("llm.get_llm", return_value=SlowLlm()):
            runner = MultiAgentRunner(mock=False, live_discovery=True)
        checked = []
        runner.enrich_venue = lambda state, venue: (checked.append(venue["id"]) or venue, {"venue_id": venue["id"]})
        state = {"scenario": {"constraints": {"stop_types": ["dinner", "after"], "vegan_required": True,
                                              "area": {"lat": 33.4, "lon": -111.9}}},
                 "candidates": CompleteShortlistTests().candidates()}
        with patch.object(runner, "call_model", return_value={"venue_ids": ["b0"]}):
            result = runner.enrichment(state)
        self.assertEqual(len([i for i in checked if i.startswith("r")]), 6)
        self.assertEqual(set(result["facts"]), set(checked))


class VeganGroundingTests(unittest.TestCase):
    PAGE = "Dairy-Free Vegan Ice Cream Flavors | Salt & Straw. Our menu changes monthly."

    def test_quote_found_in_page_is_accepted(self):
        self.assertTrue(vegan_claim_supported({"vegan": True, "vegan_quote": "Dairy-Free Vegan Ice Cream Flavors"}, self.PAGE))

    def test_invented_quote_is_rejected(self):
        self.assertFalse(vegan_claim_supported({"vegan": True, "vegan_quote": "Every dish is vegan friendly"}, self.PAGE))

    def test_missing_quote_is_rejected(self):
        self.assertFalse(vegan_claim_supported({"vegan": True, "vegan_quote": None}, self.PAGE))

    def test_yes_quote_must_actually_mention_vegan(self):
        self.assertFalse(vegan_claim_supported({"vegan": True, "vegan_quote": "Our menu changes monthly"}, self.PAGE))

    def test_unknown_needs_no_quote(self):
        self.assertTrue(vegan_claim_supported({"vegan": None}, self.PAGE))


class VeganGroundingIntegrationTests(unittest.TestCase):
    def enrich(self, extracted):
        with patch("llm.get_llm", return_value=SlowLlm()):
            runner = MultiAgentRunner(mock=False, live_discovery=True)
        page = {"url": "https://venue.example/", "text": "Dairy-Free Vegan Ice Cream Flavors", "source": "live_approved_venue_page",
                "cache_hit": False, "mentions": {"vegan": True}}
        venue = {"id": "v1", "name": "V", "category": "dessert", "website": "https://venue.example/"}
        state = {"scenario": {"constraints": {"vegan_required": True}}}
        with patch.object(runner.store, "fetch_webpage", return_value=page), patch.object(runner, "call_model", return_value=extracted):
            return runner.enrich_venue(state, venue)

    def test_vegan_claim_with_real_quote_is_kept(self):
        record, event = self.enrich({"vegan": True, "vegan_quote": "Dairy-Free Vegan Ice Cream Flavors"})
        self.assertIs(record["vegan"], True)
        self.assertFalse(event.get("vegan_ungrounded"))

    def run_enrich(self, mentions, vegan_required):
        with patch("llm.get_llm", return_value=SlowLlm()):
            runner = MultiAgentRunner(mock=False, live_discovery=True)
        page = {"url": "https://venue.example/", "text": "Welcome to our bar", "source": "live_approved_venue_page",
                "cache_hit": False, "mentions": mentions, "pages_read": 2}
        venue = {"id": "v1", "name": "V", "category": "bar", "website": "https://venue.example/"}
        state = {"scenario": {"constraints": {"vegan_required": vegan_required}}}
        calls = []
        with patch.object(runner.store, "fetch_webpage", return_value=page), \
                patch.object(runner, "call_model", side_effect=lambda *a, **k: calls.append(1) or {"vegan": None}):
            record, event = runner.enrich_venue(state, venue)
        return record, event, calls

    def test_page_without_vegan_mention_skips_the_model_call_when_vegan_is_required(self):
        record, event, calls = self.run_enrich({"vegan": False, "vegetarian": False, "price": False}, True)
        self.assertEqual(calls, [])
        self.assertEqual(event["skipped"], "no_vegan_mention")
        self.assertEqual(record["id"], "v1")
        self.assertNotIn("vegan", record)

    def test_page_without_vegan_mention_is_still_extracted_when_vegan_is_not_required(self):
        _, event, calls = self.run_enrich({"vegan": False}, False)
        self.assertEqual(calls, [1])
        self.assertNotIn("skipped", event)

    def test_skipped_venues_appear_in_diagnostics(self):
        _, event, _ = self.run_enrich({"vegan": False}, True)
        result = {"status": "unresolved", "trace": [{"node": "enrichment", "observation": [event]}]}
        venues = MultiAgentRunner.diagnostics(result)["enrichment"]["venues"]
        self.assertEqual(venues[0]["outcome"], "skipped_no_vegan_mention")

    def test_vegan_claim_with_invented_quote_is_dropped(self):
        record, event = self.enrich({"vegan": True, "vegan_quote": "Everything here is vegan"})
        self.assertNotIn("vegan", {key for key, value in record.items() if value is True})
        self.assertTrue(event["vegan_ungrounded"])


class CriticTentativeStatusTests(unittest.TestCase):
    def critic(self, after_vegan):
        runner = MultiAgentRunner(mock=True)
        place = {"lat": 33.42, "lon": -111.94}
        facts = {"d": {"id": "d", "name": "Dinner", "category": "restaurant", "vegan": True, "close_hour": 23,
                       "price_range_pp": {"low": 15, "high": 25}, **place},
                 "a": {"id": "a", "name": "After", "category": "cafe", "vegan": after_vegan, "close_hour": 24, **place}}
        state = {"scenario": {"constraints": {"stop_types": ["dinner", "after"], "budget_pp": 40, "vegan_required": True,
                                              "target_hour": 19, "max_walk_m": 1200}},
                 "plan": {"stops": [{"venue_id": "d"}, {"venue_id": "a"}]}, "facts": facts,
                 "rejected": [], "trace": [], "attempts": 1}
        return runner.critic(state)

    def test_unverified_diet_gives_tentative_plan_with_flags(self):
        update = self.critic(None)
        self.assertEqual(update["status"], "provisional")
        self.assertIn(("a", "vegan"), {(item["venue_id"], item["claim"]) for item in update["uncertain"]})

    def test_known_non_vegan_stop_stays_unresolved(self):
        update = self.critic(False)
        self.assertEqual(update["status"], "unresolved")
        self.assertEqual(update["uncertain"], [])


class ExplanationInRunTests(unittest.TestCase):
    def test_run_carries_a_plain_language_explanation(self):
        datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())
        scenario = json.loads(json.dumps(datasets["standard"][0]))
        valid = MultiAgentRunner(mock=True).run(scenario)
        self.assertIsNone(valid["explanation"])
        scenario["constraints"]["budget_pp"] = 1
        impossible = MultiAgentRunner(mock=True).run(scenario)
        self.assertEqual(impossible["status"], "unresolved")
        self.assertIn(impossible["explanation"]["kind"], {"impossible", "unresolved"})
        self.assertTrue(impossible["explanation"]["reasons"] and impossible["explanation"]["next_steps"])


class TravelAwareScheduleTests(unittest.TestCase):
    def test_arrival_at_second_stop_includes_measured_leg_time(self):
        datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())
        scenario = datasets["standard"][0]
        result = MultiAgentRunner(mock=True).run(scenario)
        constraints = scenario["constraints"]
        stops = result["plan"]["stops"]
        self.assertGreaterEqual(len(stops), 2)
        leg_minutes = result["plan"]["legs"][0]["minutes"]
        expected = constraints["target_hour"] + constraints.get("stop_interval_hours", 2) + leg_minutes / 60
        arrivals = result["report"]["details"]["arrival_hours"]
        self.assertAlmostEqual(arrivals[1], expected, places=2)
        self.assertGreater(leg_minutes, 0)

    def test_google_departure_uses_fractional_hours_and_ignores_past(self):
        future = MultiAgentRunner.departure_time({"outing_date": "2099-01-02"}, 21.5)
        self.assertEqual((future.hour, future.minute), (21, 30))
        self.assertIsNone(MultiAgentRunner.departure_time({"outing_date": "2001-01-02"}, 21))
        self.assertIsNone(MultiAgentRunner.departure_time({}, 21))

    def test_closed_venues_stop_replanning_early(self):
        datasets = json.loads((ROOT / "eval" / "pilot_scenarios.json").read_text())
        scenario = json.loads(json.dumps(datasets["standard"][0]))
        scenario["constraints"]["target_hour"] = 23  # fixture restaurants close before this
        result = MultiAgentRunner(mock=True, max_attempts=8).run(scenario)
        self.assertEqual(result["failure_reason"], "closed_at_requested_time")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["explanation"]["kind"], "impossible")


class FakeGraph:
    def __init__(self, states):
        self.states = states

    def stream(self, state, config, stream_mode):
        yield from self.states


class RetryAndKeepBestTests(unittest.TestCase):
    def runner(self):
        return MultiAgentRunner(mock=True, max_attempts=3)

    def test_improvable_tentative_plan_triggers_a_retry(self):
        runner = self.runner()
        self.assertEqual(runner.next_step({"status": "provisional", "improvable": True, "attempts": 1}), "retry")
        self.assertEqual(runner.next_step({"status": "provisional", "improvable": False, "attempts": 1}), "done")
        self.assertEqual(runner.next_step({"status": "provisional", "improvable": True, "attempts": 3}), "done")
        self.assertEqual(runner.next_step({"status": "valid", "attempts": 1}), "done")

    def test_a_worse_later_attempt_does_not_replace_the_tentative_plan(self):
        scenario = {"name": "t", "request": "x", "constraints": {"stop_types": ["dinner"], "target_hour": 19, "budget_pp": 40}}
        good = {"rank": (2, -1), "plan": {"stops": [{"venue_id": "a"}]}, "report": {"checks": {}, "details": {}, "valid": False},
                "status": "provisional", "uncertain": [{"note": "n"}]}
        final = {"scenario": scenario, "attempts": 2, "trace": [], "rejected": [], "candidates": [], "facts": {},
                 "plan": {"stops": []}, "report": {"checks": {}, "details": {}, "valid": False}, "status": "unresolved",
                 "failure_reason": "vegan_unverified", "failure_detail": "x", "uncertain": [], "best": good}
        runner = self.runner()
        runner.graph = FakeGraph([final])
        result = runner.run(scenario)
        self.assertEqual(result["status"], "provisional")
        self.assertEqual(result["plan"]["stops"], [{"venue_id": "a"}])
        self.assertIsNone(result["failure_reason"])
        self.assertEqual(result["uncertain"], [{"note": "n"}])

    def test_a_better_final_attempt_is_kept(self):
        scenario = {"name": "t", "request": "x", "constraints": {"stop_types": ["dinner"], "target_hour": 19, "budget_pp": 40}}
        worse = {"rank": (2, -3), "plan": {"stops": [{"venue_id": "old"}]}, "report": {"checks": {}, "details": {}, "valid": False},
                 "status": "provisional", "uncertain": [1, 2, 3]}
        final = {"scenario": scenario, "attempts": 2, "trace": [], "rejected": [], "candidates": [], "facts": {},
                 "plan": {"stops": [{"venue_id": "new"}]}, "report": {"checks": {}, "details": {}, "valid": True},
                 "status": "valid", "uncertain": [], "best": worse}
        runner = self.runner()
        runner.graph = FakeGraph([final])
        self.assertEqual(runner.run(scenario)["plan"]["stops"], [{"venue_id": "new"}])


class RepairRepeatTests(unittest.TestCase):
    CONSTRAINTS = {"stop_types": ["dinner", "dessert"], "target_hour": 19, "budget_pp": 40, "max_walk_m": 1200}

    def venue(self, vid, category, high):
        return {"id": vid, "category": category, "close_hour": 26, "lat": 33.4255, "lon": -111.94,
                "price_range_pp": {"low": high - 10, "high": high}}

    def state(self, rejected):
        facts = {"pricey": self.venue("pricey", "restaurant", 45), "sweet": self.venue("sweet", "dessert", 12),
                 "cheap": self.venue("cheap", "restaurant", 25)}
        return {"facts": facts, "rejected": rejected}

    def plan(self, *ids):
        return {"stops": [{"venue_id": venue_id} for venue_id in ids], "reasoning": "x"}

    def test_a_repeated_rejected_plan_is_replaced_by_an_untried_combination(self):
        state = self.state([["pricey", "sweet"]])
        fixed = MultiAgentRunner.repair_repeat(self.plan("pricey", "sweet"), state, self.CONSTRAINTS)
        self.assertEqual([stop["venue_id"] for stop in fixed["stops"]], ["cheap", "sweet"])
        self.assertTrue(fixed["repaired"])

    def test_a_new_plan_is_left_alone(self):
        state = self.state([["pricey", "sweet"]])
        plan = self.plan("cheap", "sweet")
        self.assertIs(MultiAgentRunner.repair_repeat(plan, state, self.CONSTRAINTS), plan)

    def test_a_repeat_is_kept_when_nothing_else_is_untried(self):
        state = self.state([["pricey", "sweet"], ["cheap", "sweet"]])
        plan = self.plan("pricey", "sweet")
        self.assertIs(MultiAgentRunner.repair_repeat(plan, state, self.CONSTRAINTS), plan)

    def test_planner_node_repairs_a_repeat_from_the_model(self):
        runner = MultiAgentRunner(mock=True)
        runner.mock = False
        runner.call_model = lambda *args, **kwargs: self.plan("pricey", "sweet")
        state = {**self.state([["pricey", "sweet"]]), "scenario": {"constraints": self.CONSTRAINTS}, "weather": {},
                 "attempts": 1, "trace": []}
        result = runner.planner(state)
        self.assertEqual([stop["venue_id"] for stop in result["plan"]["stops"]], ["cheap", "sweet"])

    def planner_state(self, improvable):
        return {**self.state([["pricey", "sweet"]]), "scenario": {"constraints": self.CONSTRAINTS}, "weather": {},
                "attempts": 1, "trace": [], "improvable": improvable}

    def test_planner_prompt_uses_the_trimmed_venue_view(self):
        runner = MultiAgentRunner(mock=True)
        runner.mock = False
        seen = {}
        runner.call_model = lambda schema, instruction, payload: seen.update(payload=payload) or self.plan("cheap", "sweet")
        state = self.planner_state(False)
        state["facts"]["cheap"] = {**state["facts"]["cheap"], "website": "https://cheap.example", "address": "1 Main"}
        runner.planner(state)
        self.assertNotIn("website", seen["payload"]["venues"]["cheap"])
        self.assertNotIn("address", seen["payload"]["venues"]["cheap"])

    def test_an_improvable_plan_is_improved_without_another_model_call(self):
        runner = MultiAgentRunner(mock=True)
        runner.mock = False
        calls = []
        runner.call_model = lambda *args, **kwargs: calls.append(1) or self.plan("pricey", "sweet")
        result = runner.planner(self.planner_state(True))
        self.assertEqual(calls, [])
        self.assertEqual([stop["venue_id"] for stop in result["plan"]["stops"]], ["cheap", "sweet"])
        self.assertTrue(result["plan"]["repaired"])

    def test_the_model_is_still_asked_when_nothing_is_improvable(self):
        runner = MultiAgentRunner(mock=True)
        runner.mock = False
        calls = []
        runner.call_model = lambda *args, **kwargs: calls.append(1) or self.plan("cheap", "sweet")
        runner.planner(self.planner_state(False))
        self.assertEqual(calls, [1])

    def test_an_empty_plan_is_left_alone(self):
        plan = {"stops": [], "reasoning": "unresolved"}
        self.assertIs(MultiAgentRunner.repair_repeat(plan, self.state([[]]), self.CONSTRAINTS), plan)


MENU_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
            b"4 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 100 Td (Vegan curry 14) Tj ET\nendstream endobj\n"
            b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\ntrailer<</Root 1 0 R/Size 6>>\nstartxref\n0\n%%EOF\n")


class PdfMenuTests(unittest.TestCase):
    def test_pdf_menu_text_is_extracted(self):
        self.assertIn("Vegan curry", pdf_text(MENU_PDF))

    def test_unreadable_pdf_gives_no_text_instead_of_an_error(self):
        self.assertEqual(pdf_text(b"%PDF-1.4 not really a pdf"), "")

    def test_a_pdf_response_is_read_as_a_pdf_not_decoded_as_text(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def __init__(self):
                self.rest = MENU_PDF

            def read(self, limit):
                chunk, self.rest = self.rest[:limit], self.rest[limit:]
                return chunk

        class Opener:
            def open(self, request, timeout):
                return Response()

        store = EvidenceStore(live=True)
        with patch.object(store, "validate_public_url"), patch("multi_agent.urllib.request.build_opener", return_value=Opener()):
            text = store.read_once("https://venue.example/menu.pdf")
        self.assertIn("Vegan curry", text)
        self.assertNotIn("%PDF", text)


class DietScreeningTests(unittest.TestCase):
    CONSTRAINTS = {"stop_types": ["dinner"], "vegan_required": True, "area": {"lat": 33.4, "lon": -111.9}}

    def candidates(self):
        return [{"id": f"r{i}", "name": f"R{i}", "category": "restaurant", "website": f"https://r{i}.example/",
                 "lat": 33.4, "lon": -111.9 + i * 0.001} for i in range(8)]

    def runner(self, pages):
        runner = MultiAgentRunner(mock=True)

        class Store:
            def fetch_webpage(self, url):
                value = pages[url]
                if isinstance(value, Exception):
                    raise value
                return {"mentions": {"vegan": value}}

        runner.store = Store()
        return runner

    def test_only_unselected_venues_whose_pages_mention_vegan_are_added(self):
        pages = {f"https://r{i}.example/": i in {5, 6} for i in range(8)}
        found = self.runner(pages).screen_for_diet(self.candidates(), {"r0", "r1"}, self.CONSTRAINTS)
        self.assertEqual(found, {"r5", "r6"})

    def test_venues_already_selected_are_not_returned(self):
        pages = {f"https://r{i}.example/": True for i in range(8)}
        found = self.runner(pages).screen_for_diet(self.candidates(), {"r0", "r1"}, self.CONSTRAINTS)
        self.assertFalse(found & {"r0", "r1"})
        self.assertTrue(found)

    def test_enrichment_also_checks_the_venues_that_screening_found(self):
        candidates = [{"id": f"r{i}", "name": f"R{i}", "category": "restaurant", "website": f"https://r{i}.example/",
                       "lat": 33.4, "lon": -111.9 + i * 0.001} for i in range(20)]
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        runner.call_model = lambda *args, **kwargs: {"venue_ids": ["r0"]}
        runner.screen_for_diet = lambda *args, **kwargs: {"r19"}
        checked = []
        runner.enrich_venue = lambda state, venue: (checked.append(venue["id"]) or venue, {"venue_id": venue["id"]})
        runner.enrichment({"scenario": {"constraints": self.CONSTRAINTS}, "candidates": candidates, "trace": []})
        self.assertIn("r19", checked)
        self.assertIn("r0", checked)

    def test_unreachable_pages_are_skipped(self):
        pages = {f"https://r{i}.example/": ValueError("blocked") for i in range(8)}
        self.assertEqual(self.runner(pages).screen_for_diet(self.candidates(), {"r0"}, self.CONSTRAINTS), set())


class PlannerViewTests(unittest.TestCase):
    def test_planner_view_keeps_decision_facts_and_drops_links_and_quotes(self):
        venue = {"id": "v", "name": "V", "category": "restaurant", "lat": 1, "lon": 2, "vegan": True, "close_hour": 22,
                 "price_range_pp": {"low": 10, "high": 20}, "website": "https://v.example", "address": "1 Main",
                 "evidence": {"url": "x"}, "vegan_quote": "vegan menu", "google_regular_hours": {"periods": []}}
        view = planner_view(venue)
        self.assertEqual(set(view), {"id", "name", "category", "lat", "lon", "vegan", "close_hour", "price_range_pp"})


class PageSizeTests(unittest.TestCase):
    def test_large_pages_are_read_beyond_the_old_200kb_cap(self):
        total = 900_000
        body = b"<html><script>" + b"x" * (total - 60) + b"</script><body>Vegan menu</body></html>"

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, limit):
                return body[:limit]

        class Opener:
            def open(self, request, timeout):
                return Response()

        store = EvidenceStore(live=True)
        with patch.object(store, "validate_public_url"), patch("multi_agent.urllib.request.build_opener", return_value=Opener()):
            html = store.read_once("https://venue.example/")
        self.assertIn("Vegan menu", html)


class DiscoveryDietTests(unittest.TestCase):
    def run_discovery(self, vegan_required):
        runner = MultiAgentRunner(mock=True)
        runner.live_discovery = True
        constraints = {"stop_types": ["dinner"], "area": {"lat": 33.4, "lon": -111.9}, "venue_provider": "google",
                       "vegan_required": vegan_required}
        with patch("multi_agent.google_discovery", return_value={"venues": []}) as call:
            runner.discovery({"scenario": {"constraints": constraints}, "trace": []})
        return call.call_args.kwargs["vegan"]

    def test_vegan_requirement_reaches_google_discovery(self):
        self.assertTrue(self.run_discovery(True))
        self.assertFalse(self.run_discovery(False))


class VeganSnippetTests(unittest.TestCase):
    def test_snippet_shows_context_and_is_short(self):
        text = "x " * 300 + "We offer Vegan tacos on request only " + "y " * 300
        snippet = vegan_snippet(text)
        self.assertIn("Vegan tacos on request", snippet)
        self.assertLessEqual(len(snippet), 240)

    def test_no_mention_gives_none(self):
        self.assertIsNone(vegan_snippet("steak and fries"))


class MenuLinkTests(unittest.TestCase):
    HOME = ('<html><body><a href="/menu">Dinner Menu</a><a href="https://other.example/menu">Menu</a>'
            '<a href="/menu.jpg">Menu photo</a><a href="/contact">Contact</a><a href="/vegan-options">Vegan</a></body></html>')

    def test_only_same_site_menu_pages_are_chosen(self):
        parser = PageText()
        parser.feed(self.HOME)
        links = menu_links("https://venue.example/", parser.links)
        self.assertEqual(sorted(links), ["https://venue.example/menu", "https://venue.example/vegan-options"])

    def test_menu_page_text_is_added_and_counted(self):
        store = ScriptedStore([self.HOME, "<p>Vegan bowl $14</p>", "<p>Plant-based tacos</p>"])
        store.allowed_urls.add("https://venue.example/")
        page = store.fetch_webpage("https://venue.example/")
        self.assertEqual(page["pages_read"], 3)
        self.assertTrue(page["mentions"]["vegan"] and page["mentions"]["price"])

    def test_failed_menu_page_does_not_lose_homepage(self):
        store = ScriptedStore([self.HOME, ValueError("Redirect leaves the venue website"), OSError("boom")])
        store.allowed_urls.add("https://venue.example/")
        page = store.fetch_webpage("https://venue.example/")
        self.assertEqual(page["pages_read"], 1)


class FocusedTextTests(unittest.TestCase):
    def test_short_pages_are_untouched(self):
        self.assertEqual(focused_text("a vegan menu", limit=100), "a vegan menu")

    def test_deep_diet_evidence_survives_truncation(self):
        text = "Welcome to our restaurant. " * 800 + "Our vegan burger is $14. " + "Visit us today. " * 800
        out = focused_text(text)
        self.assertIn("vegan burger is $14", out)
        self.assertTrue(out.startswith("Welcome"))
        self.assertLessEqual(sum(len(piece) for piece in out.split(" ... ")), 6000)

    def test_vegan_line_after_many_prices_is_not_crowded_out(self):
        menu = "".join(f"Item {i} costs ${10 + i}. " + "filler " * 40 for i in range(80))
        text = menu + "All of our gelato flavors can be made vegan. " + "closing words " * 300
        out = focused_text(text)
        self.assertIn("made vegan", out)
        self.assertLessEqual(sum(len(piece) for piece in out.split(" ... ")), 6000)

    def test_many_mentions_respect_the_limit(self):
        text = "".join(f"Dish {i} is vegan and costs $9. " + "filler " * 200 for i in range(60))
        out = focused_text(text, limit=3000)
        self.assertLessEqual(sum(len(piece) for piece in out.split(" ... ")), 3000)

    def test_page_mentions_distinguish_not_stated_from_not_extracted(self):
        self.assertEqual(page_mentions("Plant-based options. Vegetarian too."), {"vegan": True, "vegetarian": True, "price": False})
        self.assertEqual(page_mentions("Great tacos, cold beer."), {"vegan": False, "vegetarian": False, "price": False})


class RateLimit(Exception):
    pass


class GoogleRateLimitError(RateLimit):
    pass


RateLimit.__name__ = "ModelRateLimitError"


class FlakyStructured(FakeStructured):
    def __init__(self, schema, failures, error):
        super().__init__(schema)
        self.failures, self.error = failures, error

    def invoke(self, messages):
        if self.failures:
            self.failures -= 1
            raise self.error
        return super().invoke(messages)


class FlakyLlm:
    def __init__(self, failures, error=None):
        self.failures, self.error = failures, error or GoogleRateLimitError("429")

    def with_structured_output(self, schema, include_raw=True):
        return FlakyStructured(schema, self.failures, self.error)


class AwsThrottleTests(unittest.TestCase):
    def test_bedrock_throttling_is_a_rate_limit(self):
        class ClientError(Exception):
            response = {"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}
        self.assertTrue(MultiAgentRunner.is_rate_limit(ClientError()))

    def test_other_aws_errors_are_not(self):
        class ClientError(Exception):
            response = {"Error": {"Code": "AccessDeniedException"}}
        self.assertFalse(MultiAgentRunner.is_rate_limit(ClientError()))
        self.assertFalse(MultiAgentRunner.is_rate_limit(ValueError("x")))


class BackoffTests(unittest.TestCase):
    def runner(self, failures, error=None):
        runner = MultiAgentRunner(mock=True)
        runner.llm = FlakyLlm(failures, error)
        return runner

    def test_rate_limit_is_waited_out_and_logged(self):
        runner = self.runner(2)
        with patch.object(runner.control.cancelled, "wait", return_value=False) as wait:
            self.assertEqual(runner.call_model(Shortlist, "x", {}), {"venue_ids": ["a"]})
        pauses = [call.args[0] for call in wait.call_args_list]
        self.assertEqual(len(pauses), 2)
        self.assertTrue(5 <= pauses[0] <= 6 and 15 <= pauses[1] <= 16)
        self.assertEqual(runner.call_log[0]["rate_limit_retries"], 2)
        self.assertEqual(runner.usage["llm_calls"], 1)

    def test_gives_up_after_the_backoff_schedule(self):
        runner = self.runner(3)
        with patch.object(runner.control.cancelled, "wait", return_value=False) as wait:
            with self.assertRaises(GoogleRateLimitError):
                runner.call_model(Shortlist, "x", {})
        self.assertEqual(wait.call_count, 2)

    def test_never_sleeps_past_the_planning_deadline(self):
        runner = self.runner(1)
        runner.deadline = time.monotonic() + 1
        with patch.object(runner.control.cancelled, "wait", return_value=False) as wait:
            with self.assertRaises(GoogleRateLimitError):
                runner.call_model(Shortlist, "x", {})
        wait.assert_not_called()

    def test_other_errors_are_not_retried(self):
        runner = self.runner(1, ValueError("bad schema"))
        with patch.object(time, "sleep") as sleep:
            with self.assertRaises(ValueError):
                runner.call_model(Shortlist, "x", {})
        sleep.assert_not_called()


class PromptSizeTests(unittest.TestCase):
    def test_shortlist_view_is_minimal_and_adds_distance(self):
        venue = {"id": "google:1", "name": "Taco Place", "category": "restaurant", "cuisine": "mexican",
                 "lat": 33.4265, "lon": -111.94, "website": "https://taco.example", "address": "1 Main St",
                 "opening_hours": "Mon: 9-5 / " * 7, "google_regular_hours": {"periods": [1] * 40},
                 "verification": "long text " * 20, "price_range_pp": {"low": 10, "high": 20}, "price_level": "PRICE_LEVEL_MODERATE",
                 "vegetarian_indicator": True}
        view = shortlist_view(venue, {"lat": 33.4255, "lon": -111.94})
        self.assertEqual(set(view), {"id", "name", "category", "cuisine", "price_range_pp", "price_level",
                                     "vegetarian_indicator", "has_website", "diet_search_hit", "fits_budget_share", "distance_m"})
        self.assertTrue(view["has_website"])
        self.assertTrue(100 < view["distance_m"] < 125)
        self.assertLess(len(json.dumps(view)), len(json.dumps(llm_view(venue))) / 2)

    def test_shortlist_view_without_area_or_website(self):
        view = shortlist_view({"id": "x", "name": "N", "category": "bar"}, None)
        self.assertIsNone(view["distance_m"])
        self.assertFalse(view["has_website"])

    def test_planner_failures_are_visible_in_diagnostics(self):
        result = {"status": "unresolved", "trace": [{"node": "planner", "observation": {"stops": [], "error": "TimeoutError"}}]}
        self.assertEqual(MultiAgentRunner.diagnostics(result)["planner"], [{"stops": 0, "venue_ids": [], "repaired": False, "error": "TimeoutError", "detail": None}])


class SlowStructured(FakeStructured):
    def invoke(self, messages):
        time.sleep(1.5)
        return super().invoke(messages)


class SlowLlm:
    def with_structured_output(self, schema, include_raw=True):
        return SlowStructured(schema)

    def bind(self, **kwargs):
        return self


class BrokenStructured:
    def __init__(self, error):
        self.error = error

    def invoke(self, messages):
        raise self.error


class BrokenLlm:
    def __init__(self, error):
        self.error = error

    def with_structured_output(self, schema, include_raw=True):
        return BrokenStructured(self.error)

    def bind(self, **kwargs):
        return self


class BudgetEnforcementTests(unittest.TestCase):
    def test_a_stuck_model_call_cannot_outlive_the_budget(self):
        runner = MultiAgentRunner(mock=True)
        runner.llm = SlowLlm()
        runner.deadline = time.monotonic() + 0.2
        began = time.monotonic()
        with self.assertRaises(TimeoutError):
            runner.call_model(Shortlist, "x", {})
        self.assertLess(time.monotonic() - began, 1.0)

    def test_expired_budget_skips_the_call_entirely(self):
        runner = MultiAgentRunner(mock=True)
        runner.llm = SlowLlm()
        runner.deadline = time.monotonic() - 1
        began = time.monotonic()
        with self.assertRaises(TimeoutError):
            runner.call_model(Shortlist, "x", {})
        self.assertLess(time.monotonic() - began, 0.5)

    def test_calls_complete_normally_inside_the_budget(self):
        runner = MultiAgentRunner(mock=True)
        runner.llm = FakeLlm()
        runner.deadline = time.monotonic() + 30
        self.assertEqual(runner.call_model(Shortlist, "x", {}), {"venue_ids": ["a"]})

    def test_safe_detail_redacts_key_like_text_and_truncates(self):
        text = safe_detail(ValueError("bad key AQ.Ab8RN6Kexamplekeyexamplekeyexample123456 sent"))
        self.assertIn("<redacted>", text)
        self.assertNotIn("AQ.Ab8RN6", text)
        self.assertEqual(len(safe_detail(ValueError("x " * 500))), 200)


class FailureVisibilityTests(unittest.TestCase):
    def failing_runner(self, error):
        with patch("llm.get_llm", return_value=BrokenLlm(error)):
            runner = MultiAgentRunner(mock=False, live_discovery=True)
        runner.llm = BrokenLlm(error)
        return runner

    def state(self):
        venue = {"id": "google:1", "name": "Taco Place", "category": "restaurant", "lat": 33.4265, "lon": -111.94,
                 "website": "https://taco.example"}
        return {"scenario": {"constraints": {"area": {"lat": 33.4255, "lon": -111.94}}}, "candidates": [venue], "trace": []}

    def test_shortlist_failure_reports_class_and_redacted_detail(self):
        runner = self.failing_runner(ValueError("rejected thinking_level for key AQ.Ab8RN6Kexamplekeyexamplekeyexample123456"))
        update = runner.enrichment(self.state())
        diagnostics = MultiAgentRunner.diagnostics({"trace": update["trace"]})
        failure = diagnostics["enrichment"]["shortlist_error"]
        self.assertEqual(failure["reason"], "ValueError")
        self.assertIn("thinking_level", failure["detail"])
        self.assertNotIn("AQ.Ab8RN6", failure["detail"])
        # A failed shortlist falls back to the full candidate list, so the venue is still checked (here: no approved page).
        self.assertEqual(diagnostics["enrichment"]["venues_checked"], 1)
        self.assertEqual(diagnostics["enrichment"]["errors"]["ShortlistUnavailable"], 1)

    def test_no_shortlist_error_when_the_shortlist_works(self):
        diagnostics = MultiAgentRunner.diagnostics({"trace": [{"node": "enrichment", "observation": [
            {"venue_id": "a", "category": "bar", "error": "TimeoutError", "reason": "TimeoutError", "detail": None}]}]})
        self.assertIsNone(diagnostics["enrichment"]["shortlist_error"])


class ModelLoopTests(unittest.TestCase):
    """Async SDK clients stay bound to the loop of their first call; every call must reuse one loop."""

    def test_sequential_async_calls_share_one_event_loop(self):
        import asyncio

        class LoopBoundClient:
            def __init__(self):
                self.loop = None

            async def ainvoke(self, messages):
                running = asyncio.get_running_loop()
                if self.loop is None:
                    self.loop = running
                elif self.loop is not running or self.loop.is_closed():
                    raise RuntimeError("Event loop is closed")
                await asyncio.sleep(0)
                return {"ok": True}

        runner = MultiAgentRunner(mock=True)
        client = LoopBoundClient()
        for _ in range(3):
            self.assertEqual(runner.invoke_bounded(client, []), {"ok": True})
