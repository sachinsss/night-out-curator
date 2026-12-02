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


def _clock(hour):
    hour = hour % 24
    whole = int(hour)
    minutes = round((hour - whole) * 60)
    if minutes == 60:
        whole, minutes = (whole + 1) % 24, 0
    return f"{whole % 12 or 12}:{minutes:02d} {'PM' if whole >= 12 else 'AM'}"


def _secure(url):
    return url if isinstance(url, str) and url.startswith("https://") else None


def claim_evidence(plan, constraints, facts, uncertain=()):
    """The audit with, for each claim, the words the person needs to check it: the quote, price, hours or route
    behind an evidenced claim, or the note explaining a flagged or unsupported one. Adds 'detail' and 'url'."""
    audit = claim_audit(plan, constraints, facts, uncertain)
    notes = {(item.get("venue_id"), {"vegan": "diet"}.get(item.get("claim"), item.get("claim"))): item.get("note")
             for item in uncertain or ()}
    stops = plan.get("stops", [])
    venues = [facts.get(stop.get("venue_id")) for stop in stops]
    hours = arrival_hours(plan, constraints, venues) if venues and all(venues) else [None] * len(venues)
    legs = plan.get("legs", [])
    rows = []
    for item in audit:
        row = {**item, "detail": None, "url": None}
        venue = facts.get(item["venue_id"]) or {}
        note = notes.get((item["venue_id"], item["claim"]))
        evidence_url = _secure((venue.get("evidence") or {}).get("url")) or _secure(venue.get("website"))
        evidenced = item["status"] == "evidenced"
        if item["claim"] == "diet":
            row["detail"] = (f"Page says: \"{venue.get('vegan_quote')}\"" if evidenced and venue.get("vegan_quote")
                             else "The page lists vegan options." if evidenced
                             else note or "No evidence of vegan options.")
            row["url"] = evidence_url if evidenced else None
        elif item["claim"] == "price":
            guidance = venue.get("price_range_pp")
            hint = f" Listing guidance: ${guidance.get('low', '?')}-${guidance.get('high', '?')} per person." if guidance else ""
            row["detail"] = (f"${venue['price_per_person']:g} per person, from the venue's page." if evidenced
                             else (note or "No price evidence.") + (hint if note and "guidance" not in note else ""))
            row["url"] = evidence_url if evidenced else None
        elif item["claim"] == "hours":
            index = item["stop"]
            arrival = _clock(hours[index]) if index is not None and hours[index] is not None else None
            row["detail"] = (f"Listed hours cover your arrival around {arrival}." if evidenced and arrival
                             else "Listed hours cover your arrival." if evidenced
                             else "Opening hours could not be confirmed for the planned arrival time.")
        elif item["claim"] == "travel":
            index = item["stop"]
            leg = legs[index] if index is not None and index < len(legs) else {}
            row["detail"] = (f"{str(leg.get('mode', 'route')).capitalize()}, {round(leg['minutes'])} min, measured by {leg.get('source', 'the routing service')}."
                             if evidenced and leg.get("minutes") is not None else "This route was not verified by a routing service.")
        elif item["claim"] == "budget":
            row["detail"] = next((entry.get("note") for entry in uncertain or () if entry.get("claim") == "budget"), None)
        rows.append(row)
    return rows
