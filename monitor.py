from __future__ import annotations

import argparse
import time
from pathlib import Path

from agents.decision_agent import DecisionAgent
from config.settings import DB_PATH, DEFAULT_INVENTORY_FILE, DEFAULT_SALES_FILE, DEFAULT_SUPPLIERS_FILE
from services.data_service import normalize_inventory, normalize_sales, normalize_suppliers
from services.database import init_db
import pandas as pd


def load_inputs(inventory_path: Path, sales_path: Path, suppliers_path: Path):
    inventory = normalize_inventory(pd.read_csv(inventory_path))
    sales = normalize_sales(pd.read_csv(sales_path))
    suppliers = normalize_suppliers(pd.read_csv(suppliers_path))
    return inventory, sales, suppliers


def main():
    parser = argparse.ArgumentParser(description="Run StockPilot's scheduled inventory monitoring agents.")
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY_FILE)
    parser.add_argument("--sales", type=Path, default=DEFAULT_SALES_FILE)
    parser.add_argument("--suppliers", type=Path, default=DEFAULT_SUPPLIERS_FILE)
    parser.add_argument("--interval-minutes", type=int, default=60, help="Repeat interval; default: 60 minutes.")
    parser.add_argument("--once", action="store_true", help="Run one monitoring scan and exit.")
    args = parser.parse_args()
    if args.interval_minutes < 1:
        parser.error("--interval-minutes must be at least 1.")
    for path in (args.inventory, args.sales, args.suppliers):
        if not path.exists():
            parser.error(f"Input file does not exist: {path}")

    init_db(DB_PATH)
    print("StockPilot monitor started. Press Ctrl+C to stop.")
    while True:
        inventory, sales, suppliers = load_inputs(args.inventory, args.sales, args.suppliers)
        result = DecisionAgent().run_scan(inventory, sales, suppliers, DB_PATH)
        alerts = result["alerts"]
        critical = sum(x["severity"] == "CRITICAL" for x in alerts)
        warning = sum(x["severity"] == "WARNING" for x in alerts)
        print(f"Scan complete: {len(inventory)} products | {critical} critical | {warning} warnings | {len(alerts)} total alerts")
        for alert in alerts:
            print(f"[{alert['severity']}] {alert['product_id']} {alert['product_name']}: {alert['message']}")
        if args.once:
            break
        print(f"Next scan in {args.interval_minutes} minute(s).")
        time.sleep(args.interval_minutes * 60)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStockPilot monitor stopped.")
