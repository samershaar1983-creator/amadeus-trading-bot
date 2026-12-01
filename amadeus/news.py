"""Economic calendar (ForexFactory public weekly feed, no API key).

Gold, Nasdaq and Bitcoin all react strongly to US data (CPI, NFP, FOMC, ...),
so we track high/medium impact USD events.
"""
import logging
from datetime import datetime, timedelta, timezone

import requests

log = logging.getLogger(__name__)
FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

_cache = {"t": None, "events": []}


def fetch_events(force: bool = False) -> list[dict]:
    now = datetime.now(timezone.utc)
    if not force and _cache["t"] and now - _cache["t"] < timedelta(minutes=30):
        return _cache["events"]
    try:
        r = requests.get(FEED, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        events = []
        for e in r.json():
            if e.get("country") != "USD" or e.get("impact") not in ("High", "Medium"):
                continue
            try:
                t = datetime.fromisoformat(e["date"]).astimezone(timezone.utc)
            except Exception:
                continue
            events.append({"title": e.get("title", ""), "time": t, "impact": e["impact"],
                           "forecast": e.get("forecast") or "-", "previous": e.get("previous") or "-"})
        events.sort(key=lambda x: x["time"])
        _cache.update(t=now, events=events)
    except Exception as exc:  # keep the last good copy
        log.warning("news feed failed: %s", exc)
    return _cache["events"]


def upcoming(hours: float = 24, impact=("High",)) -> list[dict]:
    now = datetime.now(timezone.utc)
    return [e for e in fetch_events() if e["impact"] in impact and now - timedelta(minutes=5) <= e["time"] <= now + timedelta(hours=hours)]


def in_blackout(minutes: int, now: datetime | None = None) -> dict | None:
    """Return the high-impact event if we are within +-minutes of it."""
    now = now or datetime.now(timezone.utc)
    for e in fetch_events():
        if e["impact"] == "High" and abs((e["time"] - now).total_seconds()) <= minutes * 60:
            return e
    return None
