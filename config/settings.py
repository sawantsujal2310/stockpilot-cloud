from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = Path(os.getenv("STOCKPILOT_DB_PATH") or os.getenv("INVENTORY_DB_PATH") or str(PROJECT_ROOT / "inventory_ai.db"))
SHARED_DATA_DIR = Path(os.getenv("STOCKPILOT_SHARED_DATA_DIR", str(PROJECT_ROOT / "shared_data")))
CLOUD_MODE = os.getenv("STOCKPILOT_CLOUD_MODE", "false").strip().lower() == "true"
# Public showcase mode is the safe default for Streamlit Community Cloud.
# Set STOCKPILOT_SHOWCASE_MODE=false only for a separately managed persistent deployment.
SHOWCASE_MODE = os.getenv("STOCKPILOT_SHOWCASE_MODE", "true").strip().lower() == "true"

DEFAULT_INVENTORY_FILE = DATA_DIR / "inventory.csv"
DEFAULT_SALES_FILE = DATA_DIR / "sales.csv"
DEFAULT_SUPPLIERS_FILE = DATA_DIR / "suppliers.csv"

APP_NAME = "StockPilot — Agentic Inventory Management"
APP_VERSION = "1.5.3-showcase-abcfix"
