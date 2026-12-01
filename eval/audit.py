"""Claim audit: which claims a presented plan makes, and which of them rest on evidence.

A plan implicitly claims, for every stop, that it meets the diet, fits the budget and is open when the group
arrives, and, for every hop, that the group can get there. A claim is

* evidenced   when a verified fact supports it (a quoted vegan page, an exact price, opening hours that cover the
              arrival, a measured route leg);
* flagged     when the plan lists it as uncertain (the user is told it is unverified);
* unsupported otherwise (presented as fine with nothing behind it).

Systems that never flag anything (the baselines) are scored on evidence alone, which is the point of the metric.
"""
from eval.itinerary import arrival_hours, requested_types, venue_open_at

CLAIMS = ("diet", "price", "hours", "travel")


def claim_audit(plan, constraints, facts, uncertain=()):
    """Return a list of {claim, stop, status} for a presented plan; empty when the plan has no stops."""
    stops = plan.get("stops", [])
    venues = [facts.get(stop.get("venue_id")) for stop in stops]
    names = {"vegan": "diet"}  # the pipeline words the diet gap as 'vegan'
    flagged = {(item.get("venue_id"), names.get(item.get("claim"), item.get("claim"))) for item in uncertain or ()}
    budget_flagged = any(item.get("claim") == "budget" for item in uncertain or ())
    if not stops:
        return []
    known = [venue for venue in venues if venue]
    hours = arrival_hours(plan, constraints, venues) if len(known) == len(venues) else [None] * len(venues)
    audit = []

    def add(claim, index, venue_id, evidenced):
        key = (venue_id, claim)
        status = "evidenced" if evidenced else "flagged" if key in flagged else "unsupported"
        audit.append({"claim": claim, "stop": index, "venue_id": venue_id, "status": status})

    for index, (stop, venue) in enumerate(zip(stops, venues)):
        venue_id = stop.get("venue_id")
        if constraints.get("vegan_required"):
            add("diet", index, venue_id, bool(venue and venue.get("vegan") is True))
        if constraints.get("budget_pp") is not None:
            add("price", index, venue_id, bool(venue and venue.get("price_per_person") is not None))
        add("hours", index, venue_id, bool(venue and hours[index] is not None and venue_open_at(venue, hours[index], constraints) is True))
    legs = plan.get("legs", [])
    for index in range(len(stops) - 1):
        leg = legs[index] if index < len(legs) else {}
        verified = bool(leg.get("verified") is True and leg.get("from_id") == stops[index].get("venue_id")
                        and leg.get("to_id") == stops[index + 1].get("venue_id"))
        add("travel", index, stops[index].get("venue_id"), verified)
    if budget_flagged and audit:
        audit.append({"claim": "budget", "stop": None, "venue_id": None, "status": "flagged"})
    return audit


def audit_summary(audit):
    """Counts and the share of claims that are evidenced or flagged (None for an empty audit)."""
    counts = {"evidenced": 0, "flagged": 0, "unsupported": 0}
    for item in audit:
        counts[item["status"]] += 1
    total = sum(counts.values())
    return {**counts, "total": total, "evidenced_or_flagged": (counts["evidenced"] + counts["flagged"]) / total if total else None}
