"""Plain-language explanations and request checks. Rule based, so they behave the same with any model."""
import re

from discovery import CUISINES

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}

# What each kind of stop the request text can mention is satisfied by, among the selected stop types.
MENTIONS = {
    "dinner": (r"\b(dinner|restaurant|meal)\b", {"dinner"}, "dinner"),
    "dessert": (r"\b(dessert|ice cream|gelato)\b", {"dessert", "after"}, "dessert or an after-dinner stop"),
    "drinks": (r"\b(drinks?|cocktails?|beer|pub|bar)\b", {"bar", "after"}, "a bar or an after-dinner stop"),
    "coffee": (r"\b(coffee|cafe|café)\b", {"cafe", "after"}, "a cafe or an after-dinner stop"),
}
OTHER_STOP_WORDS = r"\b(after(?:wards)?|then|nightcap)\b"


def _number(token):
    token = token.lower()
    return int(token) if token.isdigit() else NUMBER_WORDS.get(token)


def request_mismatches(text, constraints):
    """Compare the free-text request with the structured inputs; return [{"field", "message"}].

    Only clear disagreements are reported (something the text names that the inputs contradict or lack),
    never guesses, so a consistent request produces an empty list."""
    lowered = (text or "").lower()
    found = []
    stops = set(constraints.get("stop_types") or [])

    for label, (pattern, satisfied_by, wording) in MENTIONS.items():
        if re.search(pattern, lowered) and not stops & satisfied_by:
            found.append({"field": "stop_types", "message": f"Your request mentions {label}, but no stop for {wording} is selected."})
    if re.search(OTHER_STOP_WORDS, lowered) and len(constraints.get("stop_types") or []) < 2:
        found.append({"field": "stop_types", "message": "Your request asks for a spot afterwards, but only one stop is selected."})

    if re.search(r"\bvegan\b", lowered) and not re.search(r"\b(no|not|non)[- ]vegan\b", lowered) and not constraints.get("vegan_required"):
        found.append({"field": "vegan_required", "message": "Your request mentions vegan food, but the vegan requirement is switched off."})

    budget = constraints.get("budget_pp")
    amounts = [float(m) for m in re.findall(r"\$\s?(\d+(?:\.\d+)?)", lowered)]
    amounts += [float(m) for m in re.findall(r"(\d+(?:\.\d+)?)\s*(?:dollars|bucks)\b", lowered)]
    if amounts and budget is not None and all(abs(amount - float(budget)) > 0.5 for amount in amounts):
        shown = ", ".join(f"${amount:g}" for amount in amounts)
        found.append({"field": "budget_pp", "message": f"Your request says {shown}, but the budget is set to ${float(budget):g} per person."})

    party = constraints.get("party_size")
    counts = []
    for number, noun in re.findall(r"\b(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")\s+(friends|people|guests|adults|of us)\b", lowered):
        counts.append((_number(number), noun))
    for number in re.findall(r"\b(?:party|group|table) (?:of|for) (\d{1,2}|" + "|".join(NUMBER_WORDS) + r")\b", lowered):
        counts.append((_number(number), "exact"))
    if counts and party is not None:
        # "four friends" can mean four people or four plus the writer, so accept both.
        if not any(count == party or (noun == "friends" and count + 1 == party) for count, noun in counts):
            found.append({"field": "party_size", "message": f"Your request names a party of {counts[0][0]}, but party size is set to {party}."})

    hour = constraints.get("target_hour")
    times = []
    for h, _minutes, meridiem in re.findall(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lowered):
        times.append(int(h) % 12 + (12 if meridiem == "pm" else 0))
    if times and hour is not None and hour not in times:
        found.append({"field": "target_hour", "message": f"Your request says {times[0] % 12 or 12}{'pm' if times[0] >= 12 else 'am'}, but the start time is set to {hour % 12 or 12}{'pm' if hour >= 12 else 'am'}."})

    chosen = constraints.get("cuisine") or ""
    named = [cuisine for cuisine in sorted(CUISINES) if re.search(r"\b" + cuisine + r"\b", lowered)]
    if chosen and named and chosen not in named:
        found.append({"field": "cuisine", "message": f"Your request mentions {named[0]} food, but the dinner cuisine is set to {chosen}."})
    return found


CHECK_REASONS = {
    "structure": "a complete set of different stops of the requested types could not be formed",
    "budget": "the total could not be confirmed within your budget",
    "dietary": "vegan options could not be confirmed at every stop",
    "hours": "a venue may be closed at the planned arrival time",
    "travel": "travel could not be confirmed within your walking or transit limits",
    "cuisine": "the dinner cuisine could not be confirmed as requested",
}

IMPOSSIBLE = {
    "no_candidates": ("No itinerary is possible with the venues found.",
                      ["Search a larger radius or a different area.", "Remove or change the stop that has no venues."]),
    "closed_at_requested_time": ("No itinerary is possible at this time: every candidate venue for a stop is closed.",
                                 ["Choose a different start time or date.", "Remove or change the stop that is closed."]),
    "vegan_unverified": ("No itinerary can be verified as vegan-friendly with the venues found.",
                         ["Widen the search area or radius.", "Try a different cuisine or stop type.",
                          "Turn vegan off to see options that cannot be verified, then confirm with the venue."]),
    "budget_unattainable": ("No itinerary fits the budget with the venues found.",
                            ["Raise the budget.", "Remove a stop."]),
    "time_budget_exhausted": ("Planning ran out of time before reaching an answer.",
                              ["Try again, use fewer stops, or search a smaller area."]),
}


def rate_limit_failures(result):
    """Number of model calls in a run that failed on the provider's rate limit or quota after the app's own retries."""
    count = 0
    for event in result.get("trace", []):
        observation = event["observation"]
        if event["node"] == "planner" and "RateLimit" in str(observation.get("error", "")):
            count += 1
        if event["node"] == "enrichment":
            count += sum("RateLimit" in str(item.get("error", "")) for item in observation if isinstance(item, dict))
    return count


QUOTA_DETAIL = ("The AI model refused the requests because its rate limit or quota was reached, so no plan could be built. "
                "This is not a problem with your request.")


def mostly_failed(result):
    """True when the run ended unresolved and more than half of its checks failed: such a plan is not worth showing."""
    if result.get("status") != "unresolved":
        return False
    checks = (result.get("report") or {}).get("checks", {})
    return bool(checks) and sum(not passed for passed in checks.values()) * 2 > len(checks)


def withhold_weak_plan(result):
    """UI-side only: drop the stops of a mostly failed plan so the page shows the reasons and no itinerary."""
    if mostly_failed(result) and (result.get("plan") or {}).get("stops"):
        result["plan_withheld"] = len(result["plan"]["stops"])
        result["plan"] = {**result["plan"], "stops": [], "legs": []}
        result["claims"], result["claim_summary"] = [], None
    return result


def explain_result(result):
    """Short plain-language account of a run: {"kind", "headline", "reasons", "next_steps"} or None when valid."""
    status = result.get("status")
    if status == "valid":
        return None
    if status == "provisional":
        return {"kind": "tentative", "headline": "A tentative plan: some details could not be verified.",
                "reasons": [item["note"] for item in result.get("uncertain", [])],
                "next_steps": ["Confirm the flagged items with the venues before you go."]}
    plan = result.get("plan") or {}
    if plan.get("error") and not plan.get("repaired") and result.get("failure_reason") != "time_budget_exhausted":
        error = plan["error"]
        detail = plan.get("detail")
        return {"kind": "unresolved", "headline": "The planning model could not return an itinerary.",
                "reasons": [f"Model request failed ({error})." + (f" {detail}" if detail else "")],
                "next_steps": ["Check the selected model's access, credentials and quota, then try again. Your outing limits were not assessed."]}
    reason = result.get("failure_reason")
    if reason == "model_rate_limited":
        return {"kind": "unavailable", "headline": "The AI model's rate limit or quota was reached, so no plan could be built.",
                "reasons": [result.get("failure_detail") or QUOTA_DETAIL],
                "next_steps": ["Wait a few minutes and try again.",
                               "If it keeps happening, check the quota and billing of the model's API key."]}
    if reason in IMPOSSIBLE:
        headline, steps = IMPOSSIBLE[reason]
        detail = result.get("failure_detail")
        return {"kind": "impossible", "headline": headline, "reasons": [detail] if detail else [], "next_steps": steps}
    checks = (result.get("report") or {}).get("checks", {})
    if "plan" in result and (not plan.get("stops") or checks.get("structure") is False):
        count = len(plan.get("stops", []))
        expected = len(((result.get("scenario") or {}).get("constraints") or {}).get("stop_types", []))
        detail = (f"The planner returned {count} stops for {expected} requested stops." if expected and count != expected else
                  "The planner did not return a complete set of different venues matching the selected stop types.")
        return {"kind": "unresolved", "headline": "No complete itinerary could be formed.",
                "reasons": [detail + " Budget, diet, hours, travel and cuisine could not all be assessed."],
                "next_steps": ["Check the Places and Activity tabs for missing stop categories or venue evidence, then try again."]}
    failed = [CHECK_REASONS.get(name, name) for name, passed in checks.items() if not passed]
    headline = "Too many checks failed to show a plan." if mostly_failed(result) else "No plan passed every check."
    return {"kind": "unresolved", "headline": headline,
            "reasons": [f"Not met: {item}." for item in failed] or ["The planner did not return a complete plan."],
            "next_steps": ["Relax a limit (budget, walking distance, start time) or change the area, then try again."]}
