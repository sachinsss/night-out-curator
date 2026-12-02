"""Remove comparison rows that measured the provider's quota instead of the system, so a re-run replaces them.

A full-system run is degraded when it made no successful model spend (cost 0) and presented no plan: its model calls
failed on a rate limit, and every baseline row for the same scenario and repeat was scored against that broken
reference. Those rows are dropped; the original file is kept as <name>.before-cleanup.

Usage: python3 scripts/drop_degraded_rows.py [artifacts/compare_live.jsonl]
"""
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def degraded_keys(rows):
    return {(row["scenario"], row["repeat"]) for row in rows
            if row["system"] == "full" and not row.get("presented") and not row.get("cost_usd")}


def clean(rows):
    """(kept rows, dropped rows): failed rows and anything built on a degraded full run."""
    bad = degraded_keys(rows)
    kept, dropped = [], []
    for row in rows:
        (dropped if (row["scenario"], row["repeat"]) in bad or "error" in row else kept).append(row)
    return kept, dropped


def main():
    path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "artifacts" / "compare_live.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    kept, dropped = clean(rows)
    shutil.copy(path, path.with_name(path.name + ".before-cleanup"))
    path.write_text("".join(json.dumps(row) + "\n" for row in kept), encoding="utf-8")
    runs = sorted({(row["scenario"], row["repeat"]) for row in dropped})
    print(f"kept {len(kept)} rows, dropped {len(dropped)} rows from {len(runs)} scenario runs:")
    for scenario, repeat in runs:
        print(f"  {scenario} #{repeat}")


if __name__ == "__main__":
    main()
