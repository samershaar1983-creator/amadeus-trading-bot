"""Run the 5-year study for all instruments and styles, save results/ and print a report."""
import json
import logging

from amadeus import engine

logging.basicConfig(level=logging.INFO, format="%(message)s")
res = engine.full_backtest()
print(json.dumps(res, indent=2, ensure_ascii=False))
print()
print(engine.format_stats(res).replace("*", ""))
