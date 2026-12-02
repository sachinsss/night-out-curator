"""Independent pilot evaluator for variable-length itineraries."""
import itertools
from runtime import check_active

from catalog import GT, _haversine


CATEGORIES = {"dinner": {"restaurant"}, "after": {"bar", "dessert", "cafe"},
              "bar": {"bar"}, "dessert": {"dessert"}, "cafe": {"cafe"}}


def requested_types(constraints):
    return constraints.get("stop_types", ["dinner", "after"])


WALK_M_PER_MIN = 80  # about 4.8 km/h, used only when a leg has no measured duration


def dwell_hours(constraints):
    """Time spent at each stop before leaving for the next (legacy name: stop_interval_hours)."""
    return constraints.get("dwell_hours", constraints.get("stop_interval_hours", 2))


def _leg_minutes(plan, index, stops, venues):
    """Minutes to travel from stop `index` to the next: the measured leg if present, else a walking estimate."""
    legs = plan.get("legs", [])
    leg = legs[index] if index < len(legs) else {}
    if (leg.get("minutes") is not None and leg.get("from_id") == stops[index].get("venue_id")
            and leg.get("to_id") == stops[index + 1].get("venue_id")):
        return float(leg["minutes"])
    origin, destination = venues[index], venues[index + 1]
    return _haversine((origin["lat"], origin["lon"]), (destination["lat"], destination["lon"])) / WALK_M_PER_MIN


def arrival_hours(plan, constraints, venues):
    """Arrival hour at each stop: the start time, then time spent at the previous stop plus travel to the next."""
    stops = plan.get("stops", [])
    arrival = constraints["target_hour"]
    hours = [arrival]
    for index in range(len(venues) - 1):
        arrival += dwell_hours(constraints) + _leg_minutes(plan, index, stops, venues) / 60
        hours.append(round(arrival, 3))
    return hours


def venue_open_at(venue, hour, constraints):
    """True or False when the venue's hours say so at this hour of the outing day, None when its hours are unknown."""
    if venue.get("provider") == "google":
        from datetime import datetime, timedelta
        from google_maps import PHOENIX, google_open_at

        outing_date = constraints.get("outing_date") or datetime.now(PHOENIX).date().isoformat()
        moment = datetime.fromisoformat(str(outing_date)).replace(tzinfo=PHOENIX) + timedelta(hours=hour)
        return google_open_at(venue, moment)
    if venue.get("source") in {"Geoapify", "OpenStreetMap / Overpass"} or (venue.get("evidence") or {}).get("source") == "live_approved_venue_page":
        return None
    close = venue.get("close_hour")
    return None if close is None else close > hour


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


MIN_MENU_PRICES = 3
MENU_BASIS = {"restaurant": ("entree_prices", 1, "entrée"), "dessert": ("dessert_prices", 1, "dessert"),
              "bar": ("drink_prices", 2, "drink"), "cafe": ("drink_prices", 2, "drink")}


def estimate_price(venue):
    """A labelled per-person estimate from menu prices printed on the venue's page, or None.

    One entrée at a restaurant, one dessert at a dessert shop, two drinks at a bar or cafe, each at the median
    listed price. It is an estimate for the person to weigh, never a verified price, and it excludes tax and tip."""
    key, count, label = MENU_BASIS.get(venue.get("category"), (None, 0, ""))
    prices = sorted(float(price) for price in (venue.get(key) or []) if isinstance(price, (int, float)) and price > 0) if key else []
    if len(prices) < MIN_MENU_PRICES:
        return None
    middle = len(prices) // 2
    median = prices[middle] if len(prices) % 2 else (prices[middle - 1] + prices[middle]) / 2
    basis = (f"{count} x the median of {len(prices)} {label} prices on the venue's page (${prices[0]:g}-${prices[-1]:g})"
             if count > 1 else f"the median of {len(prices)} {label} prices on the venue's page (${prices[0]:g}-${prices[-1]:g})")
    return {"amount": round(median * count, 2), "basis": basis}


def price_fit(venue, share):
    """Does this venue's price evidence fit a per-stop share of the budget? True/False, or None when unknown."""
    ceiling = _price_ceiling(venue)
    return None if ceiling is None or share is None else ceiling <= share


def uncertainty_cost(uncertain):
    """How much unverified evidence a tentative plan carries; a vegan diet is a hard constraint, so it weighs most."""
    def weight(item):
        if item.get("claim") == "vegan":
            return 4
        if item.get("claim") == "price" and item.get("estimate") is not None:
            return 0.5  # a menu-based estimate is weaker than nothing is verified, but better than no price at all
        if item.get("claim") == "budget" and item.get("estimated"):
            return 3    # the menu-based estimate says the plan probably costs too much
        return 1
    return sum(weight(item) for item in uncertain)


def plan_rank(status, uncertain_count):
    """Higher is better: verified, then tentative with fewer unverified claims, then unresolved."""
    return (3, 0) if status == "valid" else (2, -uncertain_count) if status == "provisional" else (1, 0)


def best_alternative(facts, constraints, rejected, allow_unverified=False):
    """The best untried combination of the venues already checked, as (rank, venue ids), or None.

    Travel is judged optimistically here (real legs are fetched only for the plan actually chosen), so this only
    decides which combination is worth another attempt; the Critic still verifies whatever is proposed.
    allow_unverified permits a recovery proposal with unknown hours/cuisine; never a verified result."""
    types = requested_types(constraints)
    pools = [[venue for venue in facts.values() if venue.get("category") in CATEGORIES.get(kind, {kind})] for kind in types]
    tried = [list(ids) for ids in rejected]
    best = None
    # Bound worst-case work; the critic still verifies any selected alternative.
    for combination in itertools.islice(itertools.product(*pools), 10000):
        check_active()
        ids = [venue["id"] for venue in combination]
        if len(set(ids)) != len(ids) or ids in tried:
            continue
        candidate = {"stops": [{"venue_id": venue_id} for venue_id in ids]}
        report = verify(candidate, constraints, facts)
        missing_evidence = 0
        if allow_unverified:
            # Recovery can propose unknown facts, but cannot override known contradictions.
            hours = [venue_open_at(venue, hour, constraints) for venue, hour in
                     zip(combination, report["details"].get("arrival_hours", []))]
            cuisine = constraints.get("cuisine", "")
            if (not report["checks"]["structure"] or any(value is False for value in hours)
                    or (constraints.get("vegan_required") and any(venue.get("vegan") is False for venue in combination))
                    or any(kind == "dinner" and cuisine and venue.get("cuisine")
                           and cuisine not in venue["cuisine"].lower().split(";")
                           for venue, kind in zip(combination, types))
                    or sum(value for venue in combination if (value := _price_floor(venue)) is not None) > constraints["budget_pp"]):
                continue
            missing_evidence = sum(value is None for value in hours) + int(not report["checks"].get("cuisine", True))
            # These optimistic checks rank proposals only. The caller must run the real critic.
            report["checks"]["hours"] = True
            if "cuisine" in report["checks"]:
                report["checks"]["cuisine"] = True
        elif any(not report["checks"].get(name, True) for name in ("hours", "cuisine", "structure")):
            continue
        max_walk = constraints.get("max_walk_m", 1200)
        if not constraints.get("allow_transit", True) and any(
                _haversine((a["lat"], a["lon"]), (b["lat"], b["lon"])) > max_walk
                for a, b in zip(combination, combination[1:])):
            continue
        report["checks"]["travel"] = True
        report["valid"] = all(report["checks"].values()) and not missing_evidence
        if report["valid"]:
            rank = plan_rank("valid", 0)
        else:
            assessment = tentative_assessment(candidate, constraints, facts, {**report, "valid": False})
            rank = plan_rank("provisional", uncertainty_cost(assessment["uncertain"]) + missing_evidence) if "uncertain" in assessment else plan_rank("unresolved", 0)
        if best is None or rank > best[0]:
            best = (rank, ids)
    return best


def better_alternative_exists(plan, facts, constraints, rejected, current_rank):
    """Is there an untried combination of the venues already checked that would rank higher than the current plan?"""
    found = best_alternative(facts, constraints, rejected)
    return bool(found and found[0] > current_rank)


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
    result_total = None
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
        estimates = {}
        for index, venue in enumerate(venues):
            if venue.get("price_per_person") is None:
                estimate = estimate_price(venue)
                if estimate:
                    estimates[index] = estimate["amount"]
                    uncertain.append({"stop": index, "venue_id": venue["id"], "claim": "price", "estimate": estimate["amount"],
                                      "note": f"Estimated ${estimate['amount']:g} per person from {estimate['basis']}; not a verified price, before tax and tip."})
                else:
                    uncertain.append({"stop": index, "venue_id": venue["id"], "claim": "price",
                                      "note": "Exact price per person is not verified" +
                                              (" (listing guidance only)." if _price_ceiling(venue) is not None else " and no price guidance exists.")})
        figures = [venue["price_per_person"] if venue.get("price_per_person") is not None else estimates.get(index)
                   for index, venue in enumerate(venues)]
        if all(figure is not None for figure in figures):
            total = round(sum(figures), 2)
            if any(index in estimates for index in range(len(venues))):
                result_total = total
                if total > budget:
                    uncertain.append({"stop": None, "venue_id": None, "claim": "budget", "estimated": True,
                                      "note": f"Menu-price estimates add up to about ${total:g} per person, above the ${budget:g} budget."})
        else:
            ceilings = [_price_ceiling(venue) for venue in venues]
            if all(ceiling is not None for ceiling in ceilings) and sum(ceilings) > budget:
                uncertain.append({"stop": None, "venue_id": None, "claim": "budget",
                                  "note": f"Price guidance tops out at ${sum(ceilings):g} per person, which could exceed the ${budget:g} budget."})
    out = {"uncertain": uncertain}
    if result_total is not None:
        out["estimated_total_pp"] = result_total
    return out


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
    cap_hours = max(constraints.get("max_transit_min", 45), constraints.get("max_walk_m", 1200) / WALK_M_PER_MIN) / 60
    for index, (kind, venues) in enumerate(zip(types, pools)):
        earliest = constraints.get("target_hour", 19) + index * dwell_hours(constraints)
        window = [earliest + step * 0.25 for step in range(int(index * cap_hours / 0.25) + 2)]
        if all(venue_open_at(venue, hour, constraints) is False for venue in venues for hour in window):
            return ("closed_at_requested_time",
                    f"Every candidate venue for the '{kind}' stop is closed around {earliest % 24:g}:00 on the outing day.")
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
        total = sum(float("inf") if venue.get("price_per_person") is None else venue["price_per_person"] for venue in venues)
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
        hours = arrival_hours(plan, constraints, venues)
        hours_ok = [venue_open_at(venue, hour, constraints) is True for venue, hour in zip(venues, hours)]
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

WEATHER_WALK_CAPS_M = {"rain": 400, "hot": 500, "cold": 600}
WEATHER_REASONS = {"rain": "Rain is likely", "hot": "It will feel very hot", "cold": "It will feel cold"}


def apply_weather(constraints, weather):
    """Tighten the walking limit for bad weather. Only live forecasts act; the user's own limit is never raised.

    Returns (constraints, weather) where weather gains walk_cap_m, adjusted and note."""
    weather = dict(weather or {})
    cap = WEATHER_WALK_CAPS_M.get(weather.get("condition")) if weather.get("live") else None
    chosen = constraints.get("max_walk_m", 1200)
    if cap is None or cap >= chosen:
        weather.update(walk_cap_m=None, adjusted=False, note=None)
        return constraints, weather
    weather.update(walk_cap_m=cap, adjusted=True,
                   note=f"{WEATHER_REASONS[weather['condition']]}, so walking is limited to {cap} m per hop (you chose {chosen} m); longer hops need transit.")
    return {**constraints, "max_walk_m": cap, "user_max_walk_m": chosen}, weather
