from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import pandas as pd

INVENTORY_REQUIRED = {
    "product_id", "product_name", "category", "supplier_id", "current_stock",
    "min_stock", "max_stock", "safety_stock", "unit_cost", "selling_price",
    "lead_time_days",
}
SALES_REQUIRED = {"date", "product_id", "units_sold"}
SUPPLIERS_REQUIRED = {"supplier_id", "supplier_name", "avg_lead_time_days", "on_time_rate"}


def read_tabular_upload(upload: BinaryIO, filename: str) -> pd.DataFrame:
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(upload)
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(upload)
    raise ValueError("Please upload a CSV or Excel (.xlsx/.xls) file.")


def _check_columns(df: pd.DataFrame, required: set[str], label: str) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"{label} is missing required columns: {', '.join(missing)}")
    return df


def normalize_inventory(df: pd.DataFrame) -> pd.DataFrame:
    df = _check_columns(df, INVENTORY_REQUIRED, "Inventory file")
    numeric = [
        "current_stock", "min_stock", "max_stock", "safety_stock", "unit_cost",
        "selling_price", "lead_time_days",
    ]
    for col in numeric:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "on_order" not in df.columns:
        df["on_order"] = 0
    df["on_order"] = pd.to_numeric(df["on_order"], errors="coerce").fillna(0)
    if "reorder_point" in df.columns:
        df["reorder_point"] = pd.to_numeric(df["reorder_point"], errors="coerce")
    else:
        df["reorder_point"] = pd.NA
    required_numeric = numeric + ["on_order"]
    if df[required_numeric].isna().any().any():
        bad = df.index[df[required_numeric].isna().any(axis=1)].tolist()[:5]
        raise ValueError(f"Inventory file contains blank/non-numeric required values near row(s): {bad}.")
    if (df[["current_stock", "min_stock", "max_stock", "safety_stock", "unit_cost", "selling_price", "lead_time_days", "on_order"]] < 0).any().any():
        raise ValueError("Inventory quantities, lead times, and prices cannot be negative.")
    df["product_id"] = df["product_id"].astype(str).str.strip()
    df["product_name"] = df["product_name"].astype(str).str.strip()
    df["category"] = df["category"].astype(str).str.strip()
    df["supplier_id"] = df["supplier_id"].astype(str).str.strip()
    if df["product_id"].duplicated().any():
        duplicates = df.loc[df["product_id"].duplicated(), "product_id"].tolist()
        raise ValueError(f"Duplicate product_id values found: {', '.join(duplicates[:5])}")
    return df.reset_index(drop=True)


def normalize_sales(df: pd.DataFrame) -> pd.DataFrame:
    df = _check_columns(df, SALES_REQUIRED, "Sales file")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["units_sold"] = pd.to_numeric(df["units_sold"], errors="coerce")
    df["product_id"] = df["product_id"].astype(str).str.strip()
    if df[["date", "units_sold"]].isna().any().any():
        raise ValueError("Sales file has invalid dates or non-numeric units_sold values.")
    if (df["units_sold"] < 0).any():
        raise ValueError("units_sold cannot be negative.")
    return df.sort_values("date").reset_index(drop=True)


def normalize_suppliers(df: pd.DataFrame) -> pd.DataFrame:
    df = _check_columns(df, SUPPLIERS_REQUIRED, "Suppliers file")
    df["avg_lead_time_days"] = pd.to_numeric(df["avg_lead_time_days"], errors="coerce")
    df["on_time_rate"] = pd.to_numeric(df["on_time_rate"], errors="coerce")
    if "supplier_name" not in df.columns:
        df["supplier_name"] = df["supplier_id"]
    if df[["avg_lead_time_days", "on_time_rate"]].isna().any().any():
        raise ValueError("Supplier lead time and on-time rate must be numeric.")
    if ((df["on_time_rate"] < 0) | (df["on_time_rate"] > 1)).any():
        raise ValueError("on_time_rate must be between 0 and 1 (for example, 0.94 for 94%).")
    df["supplier_id"] = df["supplier_id"].astype(str).str.strip()
    df["supplier_name"] = df["supplier_name"].astype(str).str.strip()
    return df.reset_index(drop=True)


def load_default_data(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    inventory = normalize_inventory(pd.read_csv(data_dir / "inventory.csv"))
    sales = normalize_sales(pd.read_csv(data_dir / "sales.csv"))
    suppliers = normalize_suppliers(pd.read_csv(data_dir / "suppliers.csv"))
    return inventory, sales, suppliers


def export_csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")
