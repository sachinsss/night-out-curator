"""Score a filled fact-check sheet: python3 scripts/score_factcheck.py artifacts/private/factcheck_sheet.csv"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.factcheck import score_factcheck
from eval.ratings import read_csv

if len(sys.argv) != 2:
    sys.exit(__doc__)
result = score_factcheck(read_csv(sys.argv[1]))
print(json.dumps(result, indent=2))
(ROOT / "artifacts" / "factcheck_results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
