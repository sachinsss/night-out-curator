"""Write reports/results.md from measured numbers (no number in the report is typed by hand).

Usage: python3 scripts/make_report.py
Reads  artifacts/compare_live_summary.json  (from eval/compare_live.py)
       artifacts/rating_results.json, artifacts/factcheck_results.json  (optional, from the human steps)
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.compare_live import TARGETS, fmt, verdict


def load(name):
    path = ROOT / "artifacts" / name
    return json.loads(path.read_text()) if path.exists() else None


def main():
    summaries = load("compare_live_summary.json")
    if not summaries:
        sys.exit("Run eval/compare_live.py first (artifacts/compare_live_summary.json is missing).")
    ratings, factcheck = load("rating_results.json"), load("factcheck_results.json")
    detail = load("compare_live_detail.json") or {}
    full = summaries["full"]
    lines = ["# Night-Out Curator: measured results", "",
             "Every number below comes from `eval/compare_live.py` and the human-rating and fact-check scripts.", "",
             "## Targets (full system)", "", "| Target | Measured | Result |", "|---|---|---|"]
    names = {"hard_constraint_satisfaction": "Hard-constraint satisfaction >= 0.95",
             "valid_plan_rate": "Valid-plan rate >= 0.85",
             "dietary_unflagged_violation_rate": "Unflagged diet violations = 0",
             "claims_evidenced_or_flagged": "Claims evidenced or flagged >= 0.90",
             "median_seconds": "Median latency <= 45 s", "p95_seconds": "p95 latency <= 90 s",
             "mean_cost_usd": "Mean cost per request <= $0.10"}
    for key, label in names.items():
        lines.append(f"| {label} | {fmt(full.get(key))} | {verdict(key, full.get(key)) or 'n/a'} |")
    if factcheck:
        lines.append(f"| Factual accuracy >= 0.95 | {fmt(factcheck['factual_accuracy'])} ({factcheck['judged']} judged) | "
                     f"{'met' if factcheck['meets_95'] else 'NOT met'} |")
    else:
        lines.append("| Factual accuracy >= 0.95 | not measured | n/a |")
    if ratings and "full" in ratings["systems"]:
        mine = ratings["systems"]["full"]
        lines.append(f"| Mood and usefulness >= 4.0 | {fmt(mine['mood_mean'])} / {fmt(mine['usefulness_mean'])} "
                     f"({mine['items']} plans) | {'met' if mine['meets_4_0'] else 'NOT met'} |")
    else:
        lines.append("| Mood and usefulness >= 4.0 | not measured | n/a |")
    lines += ["", "## System comparison", "", "| System | Hard-constraint score | Valid-plan rate | Valid excluding price evidence | Evidenced or flagged claims | Median s | Mean cost |",
              "|---|---|---|---|---|---|---|"]
    for name, row in summaries.items():
        lines.append(f"| {name} | {fmt(row['hard_constraint_satisfaction'])} | {fmt(row['valid_plan_rate'])} | "
                     f"{fmt(row['valid_excluding_price_rate'])} | {fmt(row['claims_evidenced_or_flagged'])} | "
                     f"{fmt(row['median_seconds'])} | {fmt(row['mean_cost_usd'])} |")
    datasets = detail.get("datasets") or {}
    if datasets:
        lines += ["", "## Results by dataset", "",
                  "| Dataset | System | Runs | Feasible runs | Errors | Hard-constraint score | Valid-plan rate | Valid excluding price evidence | Abstained on impossible requests |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for dataset, systems in datasets.items():
            for name, row in systems.items():
                lines.append(f"| {dataset} | {name} | {row['runs']} | {row['feasible_runs']} | {row['errors']} | "
                             f"{fmt(row['hard_constraint_satisfaction'])} | {fmt(row['valid_plan_rate'])} | "
                             f"{fmt(row['valid_excluding_price_rate'])} | {fmt(row['infeasible_abstention_rate'])} |")
    differences = detail.get("differences") or {}
    if differences:
        lines += ["", "## Full system compared with each baseline", "",
                  "Full minus baseline, averaged over scenarios (repeats of a scenario are averaged first), with a 95% bootstrap "
                  "interval over scenarios. 'comparable' means the interval includes zero.", "",
                  "| Dataset | Baseline | Metric | Difference (95% interval) | Scenarios | Reading |", "|---|---|---|---|---|---|"]
        labels = {"score": "hard-constraint score", "valid": "valid-plan rate", "valid_excl_budget": "valid excluding price evidence"}
        for key, item in differences.items():
            dataset, baseline, metric = key.split("|")
            span = "n/a" if item["mean"] is None else f"{item['mean']:+.3f} ({item['low']:+.3f} to {item['high']:+.3f})"
            lines.append(f"| {dataset} | {baseline} | {labels[metric]} | {span} | {item['scenarios']} | {item['reading']} |")
    conditions = detail.get("conditions") or []
    if conditions:
        lines += ["", "## Run conditions", "", "| Started (UTC) | Model | Outing date | Scenarios | Repeats | Commit |", "|---|---|---|---|---|---|"]
        for item in conditions:
            lines.append(f"| {item['started_at']} | {item['provider']}/{item['model']} | {item['outing_date']} | {item['scenarios']} | "
                         f"{item['repeats']} | {item.get('commit') or 'n/a'}{' (uncommitted changes)' if item.get('uncommitted_changes') else ''} |")
    if ratings:
        lines += ["", "## Human ratings", "", "| System | Mood | Usefulness | Would follow | Plans |", "|---|---|---|---|---|"]
        for name, row in ratings["systems"].items():
            lines.append(f"| {name} | {fmt(row['mood_mean'])} | {fmt(row['usefulness_mean'])} | {fmt(row['would_follow_rate'])} | {row['items']} |")
        agreement = ratings["agreement"]
        lines.append(f"\nRaters agreed within one point on {fmt(agreement['within_one_point_rate'])} of paired ratings "
                     f"({agreement['multi_rater_items']} plans rated by more than one person).")
    lines += ["", "## How to read these numbers", "",
              "- All systems use the same model, the same discovered venues and the same referee (`verify`). Plans are scored "
              "against the evidence the full system collected, so a venue nobody checked cannot be verified.",
              "- The referee uses the same rules as the full system's Critic. The comparison therefore measures what the loop "
              "adds; it is not an independent audit of the rules." +
              (" Human ratings and the fact-check sample are the independent parts." if ratings or factcheck else ""),
              "- Unknown never counts as a pass. Exact per-person prices are rarely published, so the strict budget check "
              "often cannot pass on live data; `Valid excluding price evidence` shows the rate without that one check.",
              "- Live data changes between runs (listings, pages, model latency). Small scenario counts mean differences of a few "
              "points are not reliable.",
              "- Party capacity is not verified by any system. Current availability is not verified.",
              "- Latency and cost include discovery and evidence collection; model response time varies by provider."]
    out = ROOT / "reports" / "results.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
