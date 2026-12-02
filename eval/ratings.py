"""Human mood/usefulness ratings: blinded sheet generation and scoring.

Raters see each distinct plan once, in random order, with no system label. A separate key file maps each item back
to the systems that produced it, so identical plans from different systems are rated once and credited to all.
"""
import csv
import random
import statistics

SHEET_COLUMNS = ["item_id", "request", "plan", "mood_fit_1to5", "usefulness_1to5", "would_follow_yes_no", "notes"]
SCALE = (1, 2, 3, 4, 5)


def plan_text(stops):
    return " -> ".join(f"{stop['name']} ({stop['category']})" for stop in stops)


def make_items(rows, seed=1):
    """Distinct presented plans per scenario, blinded and shuffled. Returns (items, key)."""
    grouped = {}
    for row in rows:
        stops = row.get("stops") or []
        if not stops or any(not stop.get("name") for stop in stops):
            continue
        slot = grouped.setdefault((row["scenario"], plan_text(stops)), {"request": row["request"], "systems": set()})
        slot["systems"].add(row["system"])
    entries = [{"scenario": scenario, "plan": text, **slot} for (scenario, text), slot in grouped.items()]
    random.Random(seed).shuffle(entries)
    items, key = [], []
    for number, entry in enumerate(entries, start=1):
        item_id = f"P{number:03d}"
        items.append({"item_id": item_id, "request": entry["request"], "plan": entry["plan"], "mood_fit_1to5": "",
                      "usefulness_1to5": "", "would_follow_yes_no": "", "notes": ""})
        key.append({"item_id": item_id, "scenario": entry["scenario"], "systems": ";".join(sorted(entry["systems"]))})
    return items, key


def write_csv(path, rows, columns):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def parse_score(value):
    try:
        number = int(str(value).strip())
    except ValueError:
        return None
    return number if number in SCALE else None


def score_ratings(filled_sheets, key):
    """Mean mood and usefulness per system across raters, plus how closely raters agree.

    `filled_sheets` is a list of row lists, one per rater. A system's score for an item is the mean of its raters'
    scores; an item credited to several systems counts for each. Incomplete or out-of-range cells are ignored."""
    systems_of = {entry["item_id"]: entry["systems"].split(";") for entry in key}
    per_system = {}
    pairs = []
    by_item = {}
    for sheet in filled_sheets:
        for row in sheet:
            mood, useful = parse_score(row.get("mood_fit_1to5")), parse_score(row.get("usefulness_1to5"))
            if mood is None or useful is None or row["item_id"] not in systems_of:
                continue
            by_item.setdefault(row["item_id"], []).append((mood, useful, str(row.get("would_follow_yes_no", "")).strip().lower() == "yes"))
    for item_id, ratings in by_item.items():
        mood = statistics.mean(r[0] for r in ratings)
        useful = statistics.mean(r[1] for r in ratings)
        follow = statistics.mean(r[2] for r in ratings)
        for system in systems_of[item_id]:
            bucket = per_system.setdefault(system, {"mood": [], "useful": [], "follow": []})
            bucket["mood"].append(mood)
            bucket["useful"].append(useful)
            bucket["follow"].append(follow)
        if len(ratings) > 1:
            pairs.extend(abs(a[0] - b[0]) for index, a in enumerate(ratings) for b in ratings[index + 1:])
    summary = {system: {"items": len(bucket["mood"]), "mood_mean": statistics.mean(bucket["mood"]),
                        "usefulness_mean": statistics.mean(bucket["useful"]), "would_follow_rate": statistics.mean(bucket["follow"]),
                        "meets_4_0": statistics.mean(bucket["mood"]) >= 4.0 and statistics.mean(bucket["useful"]) >= 4.0}
               for system, bucket in per_system.items()}
    agreement = {"rated_items": len(by_item), "multi_rater_items": sum(len(r) > 1 for r in by_item.values()),
                 "mean_abs_mood_difference": statistics.mean(pairs) if pairs else None,
                 "within_one_point_rate": statistics.mean(d <= 1 for d in pairs) if pairs else None}
    return {"systems": summary, "agreement": agreement}
