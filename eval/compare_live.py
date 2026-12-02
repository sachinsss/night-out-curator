"""Compare the full system with layered baselines on live scenarios.

Every system sees the same venues, uses the same model and is scored by the same referee (`verify`), so score
differences come from what the system adds. Plans are scored against the evidence the full system collected; a
baseline that picks a venue nobody checked cannot be verified, which counts against it (unknown never passes).

    python3 eval/compare_live.py --systems full,single_call,react,listing_only --repeats 3
    python3 eval/compare_live.py --summarize-only            # rebuild the tables from a finished run

Output is resumable JSONL (one row per scenario, system and repeat), so an interrupted run continues where it
stopped. Raw Google Maps content is never saved here; plan venues appear as place ids only. A names-only file for
human raters goes to artifacts/private/ (not for sharing or committing).
"""
import argparse
import copy
import json
import pathlib
import random
import statistics
import subprocess
import sys
import time
from datetime import date, timedelta

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

SYSTEMS = ("full", "single_call", "react", "listing_only")
TARGETS = {"hard_constraint_satisfaction": (">=", 0.95), "valid_plan_rate": (">=", 0.85),
           "dietary_unflagged_violation_rate": ("<=", 0.0), "claims_evidenced_or_flagged": (">=", 0.90),
           "median_seconds": ("<=", 45), "p95_seconds": ("<=", 90), "mean_cost_usd": ("<=", 0.10)}


def next_friday(today=None):
    today = today or date.today()
    return today + timedelta(days=(4 - today.weekday()) % 7 or 7)


def prepare(scenario, outing_date):
    scenario = copy.deepcopy(scenario)
    scenario["constraints"].setdefault("outing_date", outing_date)
    return scenario


def score_plan(plan, scenario, facts, uncertain=()):
    """Referee: constraint checks plus the claim audit for one presented plan."""
    from eval.audit import audit_summary, claim_audit
    from eval.itinerary import verify
    constraints = scenario["constraints"]
    report = verify(plan, constraints, facts)
    checks = report["checks"]
    others = [ok for name, ok in checks.items() if name != "budget"]
    audit = claim_audit(plan, constraints, facts, uncertain)
    return {"checks": checks, "score": report["score"], "valid": report["valid"],
            "score_excl_budget": sum(others) / len(others), "valid_excl_budget": all(others),
            "audit": audit_summary(audit),
            "diet_unsupported": any(item["claim"] == "diet" and item["status"] == "unsupported" for item in audit)}


def empty_score():
    return {"checks": {}, "score": 0.0, "valid": False, "score_excl_budget": 0.0, "valid_excl_budget": False,
            "audit": {"evidenced": 0, "flagged": 0, "unsupported": 0, "total": 0, "evidenced_or_flagged": None},
            "diet_unsupported": False}


def base_row(scenario, system, repeat):
    return {"scenario": scenario["name"], "dataset": scenario.get("dataset", "all"), "system": system, "repeat": repeat,
            "expected_infeasible": bool(scenario.get("expected_infeasible")),
            "vegan_required": bool(scenario["constraints"].get("vegan_required"))}


def dollars(usage):
    from multi_agent import estimate_cost
    return estimate_cost(usage) or 0.0


HARNESS_RATE_LIMIT_BACKOFF_S = (5, 15, 30, 60)   # longer than the app's own, because a comparison makes many calls in a row


class ProviderRateLimit(RuntimeError):
    """A model call kept failing on the provider's rate limit, so the run measures the quota, not the system."""


def rate_limit_failures(result):
    """Number of model calls in a finished full run that failed on the provider's rate limit after the app's own retries."""
    count = 0
    for event in result.get("trace", []):
        observation = event["observation"]
        if event["node"] == "planner" and "RateLimit" in str(observation.get("error", "")):
            count += 1
        if event["node"] == "enrichment":
            count += sum("RateLimit" in str(item.get("error", "")) for item in observation if isinstance(item, dict))
    return count


def run_full(scenario, row, max_attempts, time_budget):
    from multi_agent import MultiAgentRunner
    runner = MultiAgentRunner(False, True, max_attempts, True, time_budget_s=time_budget)
    runner.RATE_LIMIT_BACKOFF_S = HARNESS_RATE_LIMIT_BACKOFF_S
    result = runner.run(scenario)
    failures = rate_limit_failures(result)
    if failures:
        raise ProviderRateLimit(f"{failures} model call(s) failed on the provider rate limit; this run is not a measurement. Re-run later.")
    metrics = result["metrics"]
    plan = result["plan"]
    presented = bool(plan.get("stops")) and result["status"] != "unresolved"
    shown = plan if presented else {"stops": []}
    row.update(status=result["status"], failure_reason=result.get("failure_reason"), presented=presented,
               plan_ids=[stop["venue_id"] for stop in shown.get("stops", [])],
               uncertain=result.get("uncertain", []), latency_seconds=metrics["latency_seconds"],
               cost_usd=metrics["estimated_cost_usd"] or 0.0, llm_calls=metrics["llm_calls"],
               input_tokens=metrics["input_tokens"], attempts=result.get("attempts"),
               **(score_plan(shown, scenario, result["facts"], result.get("uncertain", [])) if presented else empty_score()))
    return result, shown


def run_baseline(system, scenario, row, reference):
    """One baseline over the full run's candidates and evidence; returns the plan it presents."""
    from multi_agent import MultiAgentRunner
    from run_baseline import extract_plan
    from eval import baselines
    candidates, facts = reference["candidates"], reference["facts"]
    weather = reference.get("weather", {})
    scoring_facts = {**{venue["id"]: venue for venue in candidates}, **facts}
    runner = MultiAgentRunner(False, True, 1, True)
    runner.RATE_LIMIT_BACKOFF_S = HARNESS_RATE_LIMIT_BACKOFF_S
    began = time.perf_counter()
    if system == "listing_only":
        plan = baselines.listing_only(runner, scenario, candidates, weather)
    elif system == "single_call":
        plan = baselines.single_call(runner, scenario, facts, weather)
    else:
        plan = baselines.react(runner, scenario, candidates, weather, extract_plan)
    plan = {"stops": [{"venue_id": stop["venue_id"]} for stop in plan.get("stops", []) if stop.get("venue_id")]}
    if plan["stops"]:
        plan = runner.transit({"plan": plan, "facts": scoring_facts, "scenario": scenario, "trace": []})["plan"]
    own = time.perf_counter() - began
    node = reference["metrics"]["node_seconds"]
    shared_seconds = node.get("discovery", 0) + (node.get("enrichment", 0) if system == "single_call" else 0)
    usage = dict(runner.usage)
    if system == "single_call":  # it consumes the evidence the full system paid to collect
        for call in reference["metrics"]["calls"]:
            if call["step"] in {"Shortlist", "VenueFacts"}:
                usage["input_tokens"] += call["input_tokens"]
                usage["output_tokens"] += call["output_tokens"]
                usage["llm_calls"] += 1
    presented = bool(plan["stops"])
    row.update(status="candidate" if presented else "abstained", failure_reason=None, presented=presented,
               plan_ids=[stop["venue_id"] for stop in plan["stops"]], uncertain=[],
               latency_seconds=own + shared_seconds, cost_usd=dollars(usage), llm_calls=usage["llm_calls"],
               input_tokens=usage["input_tokens"], attempts=1,
               **(score_plan(plan, scenario, scoring_facts) if presented else empty_score()))
    return plan, scoring_facts


def private_view(plan, facts, scenario):
    """Names for human raters. Google content: keep local, do not share or commit."""
    return {"scenario": scenario["name"], "request": scenario["request"],
            "stops": [{"name": facts.get(stop["venue_id"], {}).get("name"),
                       "category": facts.get(stop["venue_id"], {}).get("category")} for stop in plan.get("stops", [])]}


def evidence_rows(*args):
    from eval.factcheck import evidence_rows as rows
    return rows(*args)


def done_keys(path):
    if not path.exists():
        return set()
    keys = set()
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            if "error" not in row:  # a failed run is tried again when the run is resumed
                keys.add((row["scenario"], row["system"], row["repeat"]))
    return keys


def append(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def run_all(args):
    scenarios = json.loads((ROOT / args.scenarios).read_text())
    if args.only:
        scenarios = [item for item in scenarios if item["name"] in args.only.split(",")]
    if args.limit:
        scenarios = scenarios[:args.limit]
    systems = [name for name in args.systems.split(",") if name]
    output = ROOT / args.output
    private = ROOT / "artifacts" / "private" / "plans.jsonl"
    evidence_file = ROOT / "artifacts" / "private" / "evidence.jsonl"
    finished = done_keys(output)
    outing_date = args.date or next_friday().isoformat()
    record_conditions(output.with_suffix(".conditions.json"), conditions(args, outing_date, len(scenarios)))
    for original in scenarios:
        scenario = prepare(original, outing_date)
        for repeat in range(args.repeats):
            if all((scenario["name"], system, repeat) in finished for system in systems):
                continue
            print(f"[{scenario['name']} #{repeat}] full system ...", flush=True)
            full_row = base_row(scenario, "full", repeat)
            try:
                reference, shown = run_full(scenario, full_row, args.max_attempts, args.time_budget)
            except Exception as error:
                full_row.update(error=type(error).__name__, status="error", detail=str(error)[:300], presented=False, latency_seconds=0.0, cost_usd=0.0, **empty_score())
                reference, shown = None, {"stops": []}
            if "full" in systems and (scenario["name"], "full", repeat) not in finished:
                append(output, full_row)
                if reference:
                    append(private, {"system": "full", "repeat": repeat, **private_view(shown, reference["facts"], scenario)})
                    for item in evidence_rows(shown, scenario["constraints"], reference["facts"], scenario["name"], "full"):
                        append(evidence_file, item)
            for system in systems:
                if system == "full" or (scenario["name"], system, repeat) in finished:
                    continue
                if getattr(args, "pause", 0):
                    time.sleep(args.pause)
                print(f"[{scenario['name']} #{repeat}] {system} ...", flush=True)
                row = base_row(scenario, system, repeat)
                if reference is None:
                    row.update(error="ReferenceRunFailed", status="error", presented=False, latency_seconds=0.0, cost_usd=0.0, **empty_score())
                    append(output, row)
                    continue
                try:
                    plan, scoring_facts = run_baseline(system, scenario, row, reference)
                    append(private, {"system": system, "repeat": repeat, **private_view(plan, scoring_facts, scenario)})
                    for item in evidence_rows(plan, scenario["constraints"], scoring_facts, scenario["name"], system):
                        append(evidence_file, item)
                except Exception as error:
                    row.update(error=type(error).__name__, status="error", detail=str(error)[:300], presented=False, latency_seconds=0.0, cost_usd=0.0, **empty_score())
                append(output, row)


def percentile(values, share):
    ordered = sorted(values)
    return ordered[max(0, int(len(ordered) * share + .999) - 1)] if ordered else None


def mean(values):
    values = list(values)
    return statistics.mean(values) if values else None


def summarize(rows):
    """Per-system metrics from result rows; see the README for each definition."""
    summaries = {}
    for system in SYSTEMS:
        group = [row for row in rows if row["system"] == system]
        if not group:
            continue
        feasible = [row for row in group if not row["expected_infeasible"]]
        infeasible = [row for row in group if row["expected_infeasible"]]
        presented = [row for row in group if row.get("presented")]
        vegan = [row for row in presented if row["vegan_required"] and not row["expected_infeasible"]]
        timed = [row["latency_seconds"] for row in group if row.get("latency_seconds")]
        claims = sum(row["audit"]["total"] for row in presented)
        backed = sum(row["audit"]["evidenced"] + row["audit"]["flagged"] for row in presented)
        checks = {}
        for name in ("structure", "budget", "dietary", "hours", "travel"):
            checks[name] = mean(bool(row["checks"].get(name)) for row in feasible)
        summaries[system] = {
            "runs": len(group), "feasible_runs": len(feasible), "errors": sum("error" in row for row in group),
            "hard_constraint_satisfaction": mean(row["score"] for row in feasible),
            "score_excluding_budget": mean(row["score_excl_budget"] for row in feasible),
            "valid_plan_rate": mean(row["valid"] for row in feasible),
            "valid_excluding_price_rate": mean(row["valid_excl_budget"] for row in feasible),
            "per_check_pass_rate": checks,
            "tentative_rate": mean(row.get("status") == "provisional" for row in feasible),
            "no_plan_rate": mean(not row.get("presented") for row in feasible),
            "infeasible_abstention_rate": mean(not row.get("presented") for row in infeasible),
            "dietary_check_pass_rate": mean(bool(row["checks"].get("dietary")) for row in vegan),
            "dietary_unflagged_violation_rate": mean(row["diet_unsupported"] for row in vegan),
            "claims_evidenced_or_flagged": backed / claims if claims else None,
            "claims_total": claims,
            "median_seconds": statistics.median(timed) if timed else None, "p95_seconds": percentile(timed, .95),
            "mean_cost_usd": mean(row["cost_usd"] for row in group)}
    return summaries


def delta(summaries, metric, baseline):
    full, other = summaries.get("full", {}).get(metric), summaries.get(baseline, {}).get(metric)
    return None if full is None or other is None else full - other


def verdict(name, value):
    if value is None or name not in TARGETS:
        return ""
    sign, target = TARGETS[name]
    return "met" if (value >= target if sign == ">=" else value <= target) else "NOT met"


def fmt(value):
    return "n/a" if value is None else f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def markdown(summaries, rows):
    systems = list(summaries)
    lines = ["| Metric | " + " | ".join(systems) + " | Target (full) |", "|---|" + "---|" * (len(systems) + 1)]
    metrics = ["hard_constraint_satisfaction", "score_excluding_budget", "valid_plan_rate", "valid_excluding_price_rate",
               "tentative_rate", "no_plan_rate", "infeasible_abstention_rate", "dietary_check_pass_rate",
               "dietary_unflagged_violation_rate", "claims_evidenced_or_flagged", "median_seconds", "p95_seconds",
               "mean_cost_usd"]
    for name in metrics:
        target = TARGETS.get(name)
        goal = f"{target[0]} {target[1]} ({verdict(name, summaries.get('full', {}).get(name))})" if target else ""
        lines.append(f"| {name} | " + " | ".join(fmt(summaries[s][name]) for s in systems) + f" | {goal} |")
    lines += ["", "Per-check pass rate (feasible scenarios):", "",
              "| Check | " + " | ".join(systems) + " |", "|---|" + "---|" * len(systems)]
    for name in ("structure", "budget", "dietary", "hours", "travel"):
        lines.append(f"| {name} | " + " | ".join(fmt(summaries[s]["per_check_pass_rate"][name]) for s in systems) + " |")
    lines += ["", "Improvement of the full system over each baseline:", "", "| Baseline | hard-constraint score | valid-plan rate |",
              "|---|---|---|"]
    for baseline in systems:
        if baseline != "full":
            lines.append(f"| {baseline} | {fmt(delta(summaries, 'hard_constraint_satisfaction', baseline))} | "
                         f"{fmt(delta(summaries, 'valid_plan_rate', baseline))} |")
    runs = {s: summaries[s]["runs"] for s in systems}
    lines += ["", f"Runs per system: {runs}. Errors: " + str({s: summaries[s]['errors'] for s in systems}) + "."]
    return "\n".join(lines)


BOOTSTRAP_DRAWS = 2000
DIFFERENCE_METRICS = {"score": "hard-constraint score", "valid": "valid-plan rate", "valid_excl_budget": "valid excluding price evidence"}


def paired_difference(rows, baseline, key, draws=BOOTSTRAP_DRAWS, seed=0):
    """Full minus baseline on feasible scenarios, with a 95% bootstrap interval over scenarios.

    Each scenario contributes the mean over its repeats, so repeats of one scenario are not counted as independent.
    Returns {"mean", "low", "high", "scenarios", "reading"}; the reading is 'better', 'worse' or 'comparable' (the
    interval includes zero), or 'too few scenarios' below three."""
    per = {}
    for row in rows:
        if row["system"] in {"full", baseline} and not row["expected_infeasible"]:
            per.setdefault(row["scenario"], {"full": [], baseline: []})[row["system"]].append(float(row[key]))
    diffs = [mean(v["full"]) - mean(v[baseline]) for v in per.values() if v["full"] and v[baseline]]
    if not diffs:
        return {"mean": None, "low": None, "high": None, "scenarios": 0, "reading": "no data"}
    rng = random.Random(seed)
    means = sorted(mean(rng.choice(diffs) for _ in diffs) for _ in range(draws))
    low, high = means[int(draws * .025)], means[int(draws * .975) - 1]
    reading = ("too few scenarios" if len(diffs) < 3 else "better" if low > 0 else "worse" if high < 0 else "comparable")
    return {"mean": mean(diffs), "low": low, "high": high, "scenarios": len(diffs), "reading": reading}


def split_by_dataset(rows):
    names = sorted({row.get("dataset", "all") for row in rows})
    return {name: [row for row in rows if row.get("dataset", "all") == name] for name in names}


def dataset_table(rows):
    """Size of each dataset and how many runs each system actually completed on it."""
    lines = ["| Dataset | Scenarios | Feasible / impossible | Runs per system | Errors |", "|---|---|---|---|---|"]
    for name, group in split_by_dataset(rows).items():
        scenarios = {row["scenario"]: row["expected_infeasible"] for row in group}
        runs = {system: sum(1 for row in group if row["system"] == system) for system in SYSTEMS if any(r["system"] == system for r in group)}
        errors = sum("error" in row for row in group)
        lines.append(f"| {name} | {len(scenarios)} | {sum(not v for v in scenarios.values())} / {sum(scenarios.values())} | "
                     f"{', '.join(f'{k} {v}' for k, v in runs.items())} | {errors} |")
    return "\n".join(lines)


def difference_table(rows):
    lines = ["| Dataset | Baseline | Metric | Full minus baseline (95% interval) | Scenarios | Reading |", "|---|---|---|---|---|---|"]
    for name, group in {**split_by_dataset(rows), "all": rows}.items():
        for baseline in SYSTEMS:
            if baseline == "full" or not any(row["system"] == baseline for row in group):
                continue
            for key, label in DIFFERENCE_METRICS.items():
                result = paired_difference(group, baseline, key)
                span = "n/a" if result["mean"] is None else f"{result['mean']:+.3f} ({result['low']:+.3f} to {result['high']:+.3f})"
                lines.append(f"| {name} | {baseline} | {label} | {span} | {result['scenarios']} | {result['reading']} |")
    return "\n".join(lines)


def git_state():
    def run(*cmd):
        try:
            return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            return ""
    return {"commit": run("rev-parse", "--short", "HEAD") or None, "uncommitted_changes": bool(run("status", "--porcelain", "--", "src", "eval", "scripts"))}


def conditions(args, outing_date, scenario_count):
    import os
    from datetime import datetime, timezone
    return {"started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "outing_date": outing_date,
            "provider": os.getenv("LLM_PROVIDER", ""), "model": os.getenv("LLM_MODEL", ""),
            "scenario_file": args.scenarios, "scenarios": scenario_count, "systems": args.systems.split(","),
            "repeats": args.repeats, "max_attempts": args.max_attempts, "time_budget_s": args.time_budget, **git_state()}


def record_conditions(path, entry):
    log = json.loads(path.read_text()) if path.exists() else []
    path.write_text(json.dumps(log + [entry], indent=2), encoding="utf-8")


def conditions_table(log):
    lines = ["| Started (UTC) | Model | Outing date | Scenarios | Repeats | Commit |", "|---|---|---|---|---|---|"]
    for item in log:
        lines.append(f"| {item['started_at']} | {item['provider']}/{item['model']} | {item['outing_date']} | {item['scenarios']} | "
                     f"{item['repeats']} | {item.get('commit') or 'n/a'}{' (uncommitted changes)' if item.get('uncommitted_changes') else ''} |")
    return "\n".join(lines)


def full_report(rows, log=None):
    parts = []
    if log:
        parts += ["## Conditions", "", conditions_table(log), ""]
    parts += ["## Datasets and sample counts", "", dataset_table(rows), ""]
    for name, group in split_by_dataset(rows).items():
        parts += [f"## Dataset: {name}", "", markdown(summarize(group), group), ""]
    parts += ["## All scenarios", "", markdown(summarize(rows), rows), "",
              "## Full system compared with each baseline", "",
              "Scenario-level paired differences (feasible scenarios only; each scenario's repeats are averaged first). "
              "'comparable' means the interval includes zero, so the data do not show a difference.", "", difference_table(rows)]
    return "\n".join(parts)


def load_rows(path):
    """All result rows; when a run was retried, only its latest row counts."""
    latest = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            latest[(row["scenario"], row["system"], row["repeat"])] = row
    return list(latest.values())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenarios", default="eval/live_scenarios.json")
    parser.add_argument("--systems", default=",".join(SYSTEMS))
    parser.add_argument("--only", default="", help="comma-separated scenario names")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--repeats", type=int, default=3, help="runs per scenario and system (LLM output varies between runs)")
    parser.add_argument("--date", default="", help="outing date YYYY-MM-DD (default: next Friday)")
    parser.add_argument("--pause", type=float, default=0, help="seconds to wait before each baseline run, to stay under a provider rate limit")
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--time-budget", type=float, default=120)
    parser.add_argument("--output", default="artifacts/compare_live.jsonl")
    parser.add_argument("--summary", default="artifacts/compare_live_summary.md")
    parser.add_argument("--summarize-only", action="store_true")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if not args.summarize_only:
        run_all(args)
    rows = load_rows(ROOT / args.output)
    summaries = summarize(rows)
    conditions_path = (ROOT / args.output).with_suffix(".conditions.json")
    log = json.loads(conditions_path.read_text()) if conditions_path.exists() else None
    text = full_report(rows, log)
    (ROOT / args.summary).write_text(text + "\n", encoding="utf-8")
    (ROOT / args.summary).with_suffix(".json").write_text(json.dumps(summaries, indent=2), encoding="utf-8")
    detail = {"datasets": {name: summarize(group) for name, group in split_by_dataset(rows).items()},
              "differences": {f"{name}|{baseline}|{key}": paired_difference(group, baseline, key)
                              for name, group in {**split_by_dataset(rows), "all": rows}.items()
                              for baseline in SYSTEMS if baseline != "full" and any(r["system"] == baseline for r in group)
                              for key in DIFFERENCE_METRICS},
              "conditions": log}
    (ROOT / args.summary).with_name("compare_live_detail.json").write_text(json.dumps(detail, indent=2), encoding="utf-8")
    print("\n" + text)


if __name__ == "__main__":
    main()
