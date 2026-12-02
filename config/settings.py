from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = Path(os.getenv("INVENTORY_DB_PATH", str(PROJECT_ROOT / "inventory_ai.db")))

DEFAULT_INVENTORY_FILE = DATA_DIR / "inventory.csv"
DEFAULT_SALES_FILE = DATA_DIR / "sales.csv"
DEFAULT_SUPPLIERS_FILE = DATA_DIR / "suppliers.csv"

APP_NAME = "StockPilot — Local Agentic Inventory Management"
APP_VERSION = "1.5.0"
