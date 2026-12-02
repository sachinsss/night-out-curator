"""Score filled rating sheets.

Usage: python3 scripts/score_ratings.py rater1.csv [rater2.csv ...]
Uses artifacts/private/rating_key.csv to credit each plan to the systems that produced it.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.ratings import read_csv, score_ratings

if len(sys.argv) < 2:
    sys.exit(__doc__)
key = read_csv(ROOT / "artifacts" / "private" / "rating_key.csv")
result = score_ratings([read_csv(path) for path in sys.argv[1:]], key)
print(json.dumps(result, indent=2))
(ROOT / "artifacts" / "rating_results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
