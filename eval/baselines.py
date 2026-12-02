"""Baselines for the live comparison.

All of them use the same model, the same discovered venues and the same referee as the full system, so a
difference in the score comes from what the system adds, not from a different model or different data.

* listing_only  one model call over the Google listings alone: no page evidence, no tools, no checks.
* single_call   the full system's own planner prompt over the same verified evidence, one attempt: no Critic loop,
                no retries, no tentative handling.
* react         a tool-using agent (search listings, read a venue page, weather) in one free-form pass, without the
                system's evidence extraction, Critic or repairs.
"""
import json

from langchain_core.tools import tool

from eval.itinerary import requested_types
from multi_agent import Plan, planner_view, shortlist_view


def listing_only(runner, scenario, candidates, weather):
    """One structured model call over raw listings (name, category, price guidance, distance) and nothing else."""
    area = scenario["constraints"].get("area")
    views = [shortlist_view(venue, area) for venue in candidates]
    views.sort(key=lambda view: view["distance_m"] if view["distance_m"] is not None else 10**9)
    return runner.call_model(
        Plan, "Plan the requested stops in order using only the provided venue IDs. Respect the budget, any diet, "
              "the arrival time and walking limits. Return empty stops if you cannot.",
        {"scenario": scenario, "candidates": views[:40], "weather": weather})


def single_call(runner, scenario, facts, weather):
    """The full system's planner, once, over the same verified evidence: no Critic, no retries, no repairs."""
    state = {"scenario": scenario, "facts": facts, "weather": weather, "trace": [], "attempts": 0, "rejected": [],
             "uncertain": [], "improvable": False}
    return runner.planner(state)["plan"]


REACT_PROMPT = """You are a night-out planner. Use the tools to find venues and read their pages, then plan the
requested stops in order. Respect the budget per person, any diet, the arrival time and walking limits. Do not
invent prices or menu facts: only rely on what the tools return. End your reply with a fenced json block:
```json
{"stops": [{"venue_id": "<id from list_venues>"}], "reasoning": "one or two sentences"}
```
Return {"stops": []} when no plan can be supported."""


def react_tools(runner, scenario, candidates, weather):
    area = scenario["constraints"].get("area")
    by_id = {venue["id"]: venue for venue in candidates}
    categories = {"dinner": {"restaurant"}, "dessert": {"dessert"}, "cafe": {"cafe"}, "bar": {"bar"},
                  "after": {"bar", "dessert", "cafe"}}

    @tool
    def list_venues(category: str) -> str:
        """List up to 12 nearby venues for a stop type: dinner, dessert, cafe, bar or after."""
        wanted = categories.get(category, set())
        views = [shortlist_view(venue, area) for venue in candidates if venue.get("category") in wanted]
        views.sort(key=lambda view: (not view["has_website"], view["distance_m"] if view["distance_m"] is not None else 10**9))
        return json.dumps(views[:12])

    @tool
    def read_venue_page(venue_id: str) -> str:
        """Read the text of a venue's own website (menu pages included) to check diet, prices and hours."""
        venue = by_id.get(venue_id)
        if not venue or not venue.get("website"):
            return "No website for this venue."
        try:
            page = runner.store.fetch_webpage(venue["website"])
        except (OSError, ValueError) as error:
            return f"Page unavailable: {type(error).__name__}"
        return page["text"][:3000]

    @tool
    def get_weather() -> str:
        """Weather near the outing time."""
        return json.dumps(weather)

    return [list_venues, read_venue_page, get_weather]


RATE_LIMIT_BACKOFF_S = (5, 15, 30)


def invoke_with_backoff(runner, agent, payload, config, sleep=None):
    """Run the tool-using agent, waiting and retrying when the provider rate-limits it (it makes many quick calls)."""
    import random
    import time
    sleep = sleep or time.sleep
    for retries in range(len(RATE_LIMIT_BACKOFF_S) + 1):
        try:
            return agent.invoke(payload, config)
        except Exception as error:
            if not runner.is_rate_limit(error) or retries >= len(RATE_LIMIT_BACKOFF_S):
                raise
            sleep(RATE_LIMIT_BACKOFF_S[retries] + random.uniform(0, 1))


def react(runner, scenario, candidates, weather, extract_plan):
    from langgraph.prebuilt import create_react_agent

    runner.store.register_sources(candidates)
    agent = create_react_agent(runner.llm, react_tools(runner, scenario, candidates, weather), prompt=REACT_PROMPT)
    c = scenario["constraints"]
    request = (f"{scenario['request']}\n\nStops in order: {', '.join(requested_types(c))}. Budget ${c.get('budget_pp')} per "
               f"person, vegan required: {bool(c.get('vegan_required'))}, arrive about {c['target_hour']}:00, "
               f"walking limit {c.get('max_walk_m', 1200)} m.")
    result = invoke_with_backoff(runner, agent, {"messages": [("user", request)]}, {"recursion_limit": 25})
    calls = tokens_in = tokens_out = 0
    for message in result["messages"]:
        usage = getattr(message, "usage_metadata", None)
        if usage:
            calls += 1
            tokens_in += usage.get("input_tokens", 0)
            tokens_out += usage.get("output_tokens", 0)
    runner.usage["llm_calls"] += calls
    runner.usage["input_tokens"] += tokens_in
    runner.usage["output_tokens"] += tokens_out
    content = result["messages"][-1].content
    if isinstance(content, list):
        content = " ".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return extract_plan(content)
