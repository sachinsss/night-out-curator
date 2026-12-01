"""Factual-accuracy audit: a human checks a random sample of the evidence behind presented claims.

Automatic checks only prove that a claim has evidence; whether the evidence is *right* needs a person to compare
the quoted text or value with the live page. This module records the evidence behind each evidenced claim, draws a
reproducible random sample, and scores the verdicts.
"""
import random

from eval.itinerary import arrival_hours, venue_open_at

SHEET_COLUMNS = ["claim_id", "venue", "claim", "evidence", "where_to_check", "verdict_correct_incorrect_unclear", "notes"]


def evidence_rows(plan, constraints, facts, scenario_name, system):
    """One row per evidenced claim in a presented plan, with what a checker needs to verify it."""
    stops = plan.get("stops", [])
    venues = [facts.get(stop.get("venue_id")) for stop in stops]
    if not stops or not all(venues):
        return []
    hours = arrival_hours(plan, constraints, venues)
    rows = []
    for venue, hour in zip(venues, hours):
        where = (venue.get("evidence") or {}).get("url") or venue.get("website") or ""
        base = {"scenario": scenario_name, "system": system, "venue_id": venue["id"], "venue": venue.get("name")}
        if constraints.get("vegan_required") and venue.get("vegan") is True:
            rows.append({**base, "claim": "serves vegan options", "evidence": venue.get("vegan_quote") or "", "where": where})
        if venue.get("price_per_person") is not None:
            rows.append({**base, "claim": f"costs about ${venue['price_per_person']:g} per person", "evidence": "", "where": where})
        if venue_open_at(venue, hour, constraints) is True:
            rows.append({**base, "claim": f"open when the group arrives (about {hour:.1f}h)", "evidence": "Google Maps listing hours",
                         "where": "Google Maps listing for this venue"})
    return rows


def sample_claims(rows, size, seed=1):
    """Reproducible random sample of evidenced claims, as rows for the checking sheet."""
    pool = sorted(rows, key=lambda row: (row["scenario"], row["system"], row["venue_id"], row["claim"]))
    random.Random(seed).shuffle(pool)
    sheet = []
    for number, row in enumerate(pool[:size], start=1):
        sheet.append({"claim_id": f"C{number:03d}", "venue": row["venue"], "claim": row["claim"], "evidence": row["evidence"],
                      "where_to_check": row["where"], "verdict_correct_incorrect_unclear": "", "notes": ""})
    return sheet


def score_factcheck(sheet):
    """Accuracy over the claims a person could judge; 'unclear' is reported but not counted either way."""
    verdicts = [str(row.get("verdict_correct_incorrect_unclear", "")).strip().lower() for row in sheet]
    correct, incorrect = verdicts.count("correct"), verdicts.count("incorrect")
    judged = correct + incorrect
    return {"sampled": len(sheet), "judged": judged, "correct": correct, "incorrect": incorrect,
            "unclear": verdicts.count("unclear"), "unchecked": sum(v not in {"correct", "incorrect", "unclear"} for v in verdicts),
            "factual_accuracy": correct / judged if judged else None, "meets_95": bool(judged and correct / judged >= 0.95)}
