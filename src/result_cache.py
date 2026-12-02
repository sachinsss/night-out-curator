"""Short-lived cache of finished plans, so an identical request is answered at once.

The window is deliberately small: prices, menus and opening hours change, and a stored plan must never pass as fresh."""
import copy
import json
import threading
import time
from datetime import datetime, timedelta

TTL_S = 900             # 15 minutes
MAX_ENTRIES = 20
MIN_LEAD_S = 3600       # an outing starting within the hour is never cached: open/closed and weather move quickly
CACHEABLE = {"valid", "provisional"}


class ResultCache:
    def __init__(self, ttl_s=TTL_S, clock=time.monotonic):
        self.ttl_s, self.clock = ttl_s, clock
        self.entries = {}
        self.lock = threading.Lock()

    @staticmethod
    def key(values, model):
        return json.dumps({"values": values, "model": model}, sort_keys=True, default=str)

    @staticmethod
    def outing_is_soon(outing_date, hour, now):
        """True when the outing is in the past or less than an hour away (now is timezone-aware, Phoenix)."""
        start = datetime.fromisoformat(str(outing_date)).replace(tzinfo=now.tzinfo) + timedelta(hours=hour)
        return (start - now).total_seconds() < MIN_LEAD_S

    def get(self, key):
        with self.lock:
            entry = self.entries.get(key)
            if not entry:
                return None
            age = self.clock() - entry[0]
            if age >= self.ttl_s:
                del self.entries[key]
                return None
            return {**copy.deepcopy(entry[1]), "display_source": "Saved run", "cache_age_s": round(age)}

    def put(self, key, result):
        if result.get("status") not in CACHEABLE or result.get("failure_reason"):
            return False
        with self.lock:
            self.entries[key] = (self.clock(), copy.deepcopy(result))
            while len(self.entries) > MAX_ENTRIES:
                del self.entries[min(self.entries, key=lambda k: self.entries[k][0])]
        return True
