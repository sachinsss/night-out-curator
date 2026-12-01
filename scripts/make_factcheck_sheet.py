"""Draw a random sample of evidenced claims for a person to verify against the live pages.

Usage: python3 scripts/make_factcheck_sheet.py [--size 40] [--seed 1]
Reads  artifacts/private/evidence.jsonl   (written by eval/compare_live.py; names and URLs, keep it local)
Writes artifacts/private/factcheck_sheet.csv   open each 'where_to_check', compare, and fill the verdict column
        with: correct, incorrect or unclear
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.factcheck import SHEET_COLUMNS, sample_claims
from eval.ratings import write_csv

parser = argparse.ArgumentParser()
parser.add_argument("--size", type=int, default=40)
parser.add_argument("--seed", type=int, default=1)
args = parser.parse_args()
folder = ROOT / "artifacts" / "private"
rows = [json.loads(line) for line in (folder / "evidence.jsonl").read_text().splitlines() if line.strip()]
sheet = sample_claims(rows, args.size, args.seed)
write_csv(folder / "factcheck_sheet.csv", sheet, SHEET_COLUMNS)
print(f"{len(sheet)} of {len(rows)} evidenced claims sampled -> {folder / 'factcheck_sheet.csv'}")
