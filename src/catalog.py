"""Shared fixture catalog and geographical distance, independent of evaluators."""
import json, math, pathlib

DATA = pathlib.Path(__file__).resolve().parent.parent / "data"
GT = {v["id"]: v for v in json.loads((DATA / "venues.json").read_text())["venues"]}


def _haversine(a, b):
    R = 6371000
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = math.radians(b[0] - a[0]), math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))
