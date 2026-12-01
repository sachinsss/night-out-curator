"""Build the blinded rating sheet from a comparison run.

Usage: python3 scripts/make_rating_sheet.py [--seed N]
Reads  artifacts/private/plans.jsonl   (written by eval/compare_live.py; contains venue names, keep it local)
Writes artifacts/private/rating_sheet.csv   give this to raters (no system names)
       artifacts/private/rating_key.csv     keep this away from raters
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.ratings import SHEET_COLUMNS, make_items, write_csv

parser = argparse.ArgumentParser()
parser.add_argument("--seed", type=int, default=1)
args = parser.parse_args()
folder = ROOT / "artifacts" / "private"
rows = [json.loads(line) for line in (folder / "plans.jsonl").read_text().splitlines() if line.strip()]
items, key = make_items(rows, args.seed)
write_csv(folder / "rating_sheet.csv", items, SHEET_COLUMNS)
write_csv(folder / "rating_key.csv", key, ["item_id", "scenario", "systems"])
print(f"{len(items)} distinct plans to rate -> {folder / 'rating_sheet.csv'}")
