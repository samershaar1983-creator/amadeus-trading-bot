"""Position sizing: how many lots so that hitting the stop loses exactly risk% of capital."""
import math

from .config import Instrument


def lot_size(capital: float, risk_pct: float, sl_dist: float, inst: Instrument) -> dict:
    risk_usd = capital * risk_pct / 100
    loss_per_lot = sl_dist * inst.contract_size  # USD lost per 1.0 lot if stop is hit
    raw = risk_usd / loss_per_lot if loss_per_lot > 0 else 0
    lots = math.floor(raw / inst.lot_step + 1e-9) * inst.lot_step
    lots = round(lots, 2)
    too_small = lots < inst.min_lot
    if too_small:
        lots = inst.min_lot
    actual_risk = lots * loss_per_lot
    return {
        "lots": lots,
        "risk_usd": round(risk_usd, 2),
        "actual_risk_usd": round(actual_risk, 2),
        "actual_risk_pct": round(100 * actual_risk / capital, 2) if capital else 0,
        "too_small": too_small,  # capital too small: even the minimum lot risks more than requested
        "loss_per_lot": round(loss_per_lot, 2),
    }
