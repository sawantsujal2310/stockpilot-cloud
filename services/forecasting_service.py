from __future__ import annotations

import math
from datetime import timedelta

import pandas as pd


def forecast_product(sales: pd.DataFrame, product_id: str, lead_time_days: int, safety_stock: float = 0) -> dict:
    """A transparent baseline forecast using recent daily sales with a simple trend adjustment."""
    today = pd.Timestamp.today().normalize()
    history = sales[sales["product_id"].astype(str) == str(product_id)].copy()
    if history.empty:
        return {
            "avg_daily_7d": 0.0, "avg_daily_30d": 0.0, "avg_daily_demand": 0.0,
            "forecast_lead_time_demand": 0.0, "reorder_point": float(safety_stock),
            "forecast_next_30d": 0.0, "trend": "NO HISTORY", "data_days": 0,
        }
    history["date"] = pd.to_datetime(history["date"]).dt.normalize()
    # Restrict averages to the most recent 7 and 30 days relative to the latest available date.
    anchor = min(today, history["date"].max())
    last_7 = history[(history["date"] > anchor - pd.Timedelta(days=7)) & (history["date"] <= anchor)]
    last_30 = history[(history["date"] > anchor - pd.Timedelta(days=30)) & (history["date"] <= anchor)]
    avg7 = float(last_7["units_sold"].sum() / 7.0)
    avg30 = float(last_30["units_sold"].sum() / 30.0)
    if avg30 == 0:
        avg_daily = avg7
    else:
        # Give the recent week more weight while retaining a 30-day baseline.
        avg_daily = 0.6 * avg7 + 0.4 * avg30
    if avg7 > avg30 * 1.15:
        trend = "INCREASING"
    elif avg7 < avg30 * 0.85:
        trend = "DECREASING"
    else:
        trend = "STABLE"
    lead_demand = avg_daily * max(0, int(lead_time_days))
    reorder_point = lead_demand + float(safety_stock)
    return {
        "avg_daily_7d": round(avg7, 2),
        "avg_daily_30d": round(avg30, 2),
        "avg_daily_demand": round(avg_daily, 2),
        "forecast_lead_time_demand": round(lead_demand, 2),
        "reorder_point": round(reorder_point, 2),
        "forecast_next_30d": round(avg_daily * 30, 2),
        "trend": trend,
        "data_days": int(last_30["date"].nunique()),
    }


def forecast_all(inventory: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
    records = []
    for row in inventory.to_dict("records"):
        result = forecast_product(sales, row["product_id"], int(row["lead_time_days"]), row["safety_stock"])
        records.append({"product_id": row["product_id"], "product_name": row["product_name"], **result})
    return pd.DataFrame(records)
