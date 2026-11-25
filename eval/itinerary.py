"""Independent pilot evaluator for variable-length itineraries."""
from eval.evaluate import GT, _haversine


CATEGORIES = {"dinner": {"restaurant"}, "after": {"bar", "dessert", "cafe"},
              "bar": {"bar"}, "dessert": {"dessert"}, "cafe": {"cafe"}}


def requested_types(constraints):
    return constraints.get("stop_types", ["dinner", "after"])


def _price_floor(venue):
    """Lowest per-person price we have any evidence for (exact price first, then listing guidance)."""
    if venue.get("price_per_person") is not None:
        return venue["price_per_person"]
    return (venue.get("price_range_pp") or {}).get("low")


def _price_ceiling(venue):
    """Highest per-person price we have evidence for (exact price first, then the top of listing guidance)."""
    if venue.get("price_per_person") is not None:
        return venue["price_per_person"]
    return (venue.get("price_range_pp") or {}).get("high")


def tentative_assessment(plan, constraints, facts, report):
    """Decide whether an invalid plan is a usable *tentative* plan, and list exactly what is unverified.

    A plan is tentative only when nothing is contradicted: stops, hours and travel pass, no stop is known to
    lack vegan options, and the cheapest known prices do not already exceed the budget. Anything merely
    unknown, or only possibly over budget by listing guidance, is returned as an uncertain claim for the person
    to confirm. Returns {"uncertain": [...]} or {"blocker": code} when the plan is not tentative."""
    checks = report["checks"]
    if report["valid"]:
        return {"blocker": "already_valid"}
    if not all(passed for name, passed in checks.items() if name not in {"budget", "dietary"}):
        return {"blocker": "structure_hours_or_travel_failed"}
    venues = [facts.get(stop.get("venue_id")) for stop in plan.get("stops", [])]
    if not venues or not all(venues):
        return {"blocker": "incomplete_plan"}
    uncertain = []
    for index, venue in enumerate(venues):
        if constraints.get("vegan_required"):
            if venue.get("vegan") is False:
                return {"blocker": "known_non_vegan_stop"}
            if venue.get("vegan") is not True:
                uncertain.append({"stop": index, "venue_id": venue["id"], "claim": "vegan",
                                  "note": "Vegan options are not verified; confirm with the venue."})
    budget = constraints.get("budget_pp")
    if budget is not None:
        if sum(floor for floor in map(_price_floor, venues) if floor is not None) > budget:
            return {"blocker": "known_prices_exceed_budget"}
        for index, venue in enumerate(venues):
            if venue.get("price_per_person") is None:
                uncertain.append({"stop": index, "venue_id": venue["id"], "claim": "price",
                                  "note": "Exact price per person is not verified" +
                                          (" (listing guidance only)." if _price_ceiling(venue) is not None else " and no price guidance exists.")})
        ceilings = [_price_ceiling(venue) for venue in venues]
        if all(ceiling is not None for ceiling in ceilings) and sum(ceilings) > budget:
            uncertain.append({"stop": None, "venue_id": None, "claim": "budget",
                              "note": f"Price guidance tops out at ${sum(ceilings):g} per person, which could exceed the ${budget:g} budget."})
    return {"uncertain": uncertain}


def infeasible_reason(constraints, facts):
    """Return (code, detail) when no itinerary over these candidates can meet a hard constraint, else None.

    Only reasons a re-plan cannot fix are reported: a stop type with no candidate, no candidate with
    evidence of vegan options, or a cheapest-possible total above the budget. Unknown facts count as
    missing evidence, never as a pass."""
    types = requested_types(constraints)
    pool = list(facts.values())
    pools = [[venue for venue in pool if venue.get("category") in CATEGORIES.get(kind, {kind})] for kind in types]
    for kind, venues in zip(types, pools):
        if not venues:
            return ("no_candidates", f"No candidate venues were found for the '{kind}' stop.")
    if constraints.get("vegan_required"):
        pools = [[venue for venue in venues if venue.get("vegan") is True] for venues in pools]
        for kind, venues in zip(types, pools):
            if not venues:
                return ("vegan_unverified",
                        f"None of the candidate venues for the '{kind}' stop has evidence of vegan options.")
    floors = []
    for venues in pools:
        prices = [price for price in map(_price_floor, venues) if price is not None]
        floors.append(min(prices) if prices else None)
    budget = constraints.get("budget_pp")
    if budget is not None and all(floor is not None for floor in floors) and sum(floors) > budget:
        return ("budget_unattainable",
                f"Even the cheapest known options total about ${sum(floors):g} per person, above the ${budget:g} budget.")
    return None


def verify(plan, constraints, facts=None):
    facts = GT if facts is None else facts
    stops = plan.get("stops", [])
    types = requested_types(constraints)
    venues = [facts.get(stop.get("venue_id")) for stop in stops]
    complete = len(stops) == len(types) and bool(stops) and all(venues)
    categories = CATEGORIES
    structure = bool(complete and len({stop.get("venue_id") for stop in stops}) == len(stops)
                     and all(venue["category"] in categories.get(kind, {kind})
                             for venue, kind in zip(venues, types)))
    checks = {"structure": structure, "budget": False, "dietary": False,
              "hours": False, "travel": False}
    cuisine = constraints.get("cuisine", "")
    if cuisine:
        checks["cuisine"] = bool(complete and all(
            cuisine in venue.get("cuisine", "").lower().split(";")
            for venue, kind in zip(venues, types) if kind == "dinner"))
    details = {}
    if complete:
        total = sum(venue.get("price_per_person", float("inf")) for venue in venues)
        checks["budget"] = total <= constraints["budget_pp"]
        details["total_pp"] = total if total != float("inf") else None
        gaps = []
        for index, venue in enumerate(venues):
            missing = []
            if constraints.get("vegan_required") and venue.get("vegan") is not True:
                missing.append("vegan_false" if venue.get("vegan") is False else "vegan_unknown")
            if venue.get("price_per_person") is None:
                missing.append("price_unknown")
            if missing:
                gaps.append({"stop": index, "missing": missing})
        details["evidence_gaps"] = gaps
        checks["dietary"] = not constraints.get("vegan_required") or all(
            venue.get("vegan") is True for venue in venues)
        interval = constraints.get("stop_interval_hours", 2)
        hours = [constraints["target_hour"] + index * interval for index in range(len(stops))]
        hours_ok = []
        for venue, hour in zip(venues, hours):
            if venue.get("provider") == "google":
                from datetime import datetime, timedelta
                from google_maps import PHOENIX, google_open_at

                outing_date = constraints.get("outing_date") or datetime.now(PHOENIX).date().isoformat()
                moment = datetime.fromisoformat(outing_date).replace(tzinfo=PHOENIX) + timedelta(hours=hour)
                hours_ok.append(google_open_at(venue, moment) is True)
            else:
                hours_ok.append(venue.get("close_hour", -1) > hour)
        checks["hours"] = all(hours_ok)
        ranges = [venue.get("price_range_pp") for venue in venues]
        if all(price and price.get("low") is not None and price.get("high") is not None for price in ranges):
            details["estimated_range_pp"] = {"low": sum(price["low"] for price in ranges),
                                             "high": sum(price["high"] for price in ranges)}
            details["estimated_within_budget"] = details["estimated_range_pp"]["high"] <= constraints["budget_pp"]
        legs = plan.get("legs", [])
        travel = []
        for index, (origin, destination) in enumerate(zip(venues, venues[1:])):
            distance = _haversine((origin["lat"], origin["lon"]),
                                  (destination["lat"], destination["lon"]))
            walk_ok = distance <= constraints.get("max_walk_m", 1200)
            leg = legs[index] if index < len(legs) else {}
            if origin.get("provider") == "google" or destination.get("provider") == "google":
                walk_ok = bool(leg.get("mode") == "walk" and leg.get("verified") is True
                               and leg.get("from_id") == stops[index]["venue_id"]
                               and leg.get("to_id") == stops[index + 1]["venue_id"]
                               and 0 <= leg.get("distance_m", float("inf")) <= constraints.get("max_walk_m", 1200))
            transit_ok = (constraints.get("allow_transit", True)
                          and leg.get("mode") == "transit" and leg.get("verified") is True
                          and leg.get("from_id") == stops[index]["venue_id"]
                          and leg.get("to_id") == stops[index + 1]["venue_id"]
                          and 0 <= leg.get("minutes", float("inf"))
                          <= constraints.get("max_transit_min", 45))
            travel.append(bool(walk_ok or transit_ok))
        checks["travel"] = all(travel)
        details["arrival_hours"] = hours
    return {"checks": checks, "details": details,
            "score": sum(checks.values()) / len(checks), "valid": all(checks.values())}