"""Tiny JSON store for users and already-sent signals/news."""
import json
import threading
from pathlib import Path

from .config import RISK_LIMITS

STATE = Path(__file__).resolve().parent.parent / "state" / "state.json"
_lock = threading.Lock()


def _load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"users": {}, "sent_signals": [], "sent_news": []}


def _save(s: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    s["sent_signals"] = s["sent_signals"][-500:]
    s["sent_news"] = s["sent_news"][-500:]
    STATE.write_text(json.dumps(s, indent=2, ensure_ascii=False))


def get_user(chat_id: int) -> dict:
    with _lock:
        return _load()["users"].get(str(chat_id), {"capital": 1000.0, "risk_pct": RISK_LIMITS["default_pct"], "active": True})


def update_user(chat_id: int, **kw) -> dict:
    with _lock:
        s = _load()
        u = s["users"].get(str(chat_id), {"capital": 1000.0, "risk_pct": RISK_LIMITS["default_pct"], "active": True})
        u.update(kw)
        s["users"][str(chat_id)] = u
        _save(s)
        return u


def active_users() -> dict:
    with _lock:
        return {int(k): v for k, v in _load()["users"].items() if v.get("active")}


def mark_sent(kind: str, uid: str) -> bool:
    """Returns True if newly marked (i.e. not sent before)."""
    with _lock:
        s = _load()
        key = "sent_signals" if kind == "signal" else "sent_news"
        if uid in s[key]:
            return False
        s[key].append(uid)
        _save(s)
        return True
