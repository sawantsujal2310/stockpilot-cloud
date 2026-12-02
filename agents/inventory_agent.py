from __future__ import annotations

import pandas as pd

from services.forecasting_service import forecast_product


def inspect_inventory(inventory: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for product in inventory.to_dict("records"):
        forecast = forecast_product(
            sales, product["product_id"], int(product["lead_time_days"]), product["safety_stock"]
        )
        stock = float(product["current_stock"])
        on_order = float(product.get("on_order", 0))
        position = stock + on_order
        reorder_point = float(product["reorder_point"]) if pd.notna(product.get("reorder_point")) else forecast["reorder_point"]
        if stock <= 0:
            status = "OUT OF STOCK"
        elif position <= reorder_point:
            status = "REORDER NOW"
        elif position <= reorder_point * 1.2:
            status = "LOW STOCK"
        elif stock > float(product["max_stock"]):
            status = "OVERSTOCKED"
        else:
            status = "NORMAL"
        avg_daily = forecast["avg_daily_demand"]
        days_cover = round(stock / avg_daily, 1) if avg_daily > 0 else None
        rows.append({
            **product,
            "inventory_position": position,
            "calculated_reorder_point": round(reorder_point, 2),
            "avg_daily_demand": avg_daily,
            "days_of_cover": days_cover,
            "sales_trend": forecast["trend"],
            "stock_status": status,
            "inventory_value": round(stock * float(product["unit_cost"]), 2),
        })
    return pd.DataFrame(rows)


def generate_alerts(inspected: pd.DataFrame, sales: pd.DataFrame) -> list[dict]:
    alerts: list[dict] = []
    for row in inspected.to_dict("records"):
        status = row["stock_status"]
        avg = float(row["avg_daily_demand"])
        days = row["days_of_cover"]
        severity = None
        message = ""
        if status == "OUT OF STOCK":
            severity, message = "CRITICAL", f"{row['product_name']} is out of stock."
        elif status == "REORDER NOW":
            severity, message = "CRITICAL", f"{row['product_name']} is at/below its reorder point."
        elif status == "LOW STOCK":
            severity, message = "WARNING", f"{row['product_name']} is approaching its reorder point."
        elif status == "OVERSTOCKED":
            severity, message = "WARNING", f"{row['product_name']} exceeds its maximum stock level."
        if severity:
            if avg > 0 and days is not None:
                message += f" Estimated cover: {days} days at recent demand."
            alerts.append({"severity": severity, "product_id": row["product_id"], "product_name": row["product_name"], "message": message})
        history = sales[sales["product_id"].astype(str) == str(row["product_id"])]
        recent = history[pd.to_datetime(history["date"]) >= (pd.Timestamp.today().normalize() - pd.Timedelta(days=30))]
        recent_units = float(recent["units_sold"].sum())
        if avg > 0 and days is not None and days <= int(row["lead_time_days"]):
            alerts.append({
                "severity": "CRITICAL", "product_id": row["product_id"], "product_name": row["product_name"],
                "message": f"{row['product_name']} may run out in about {days} days, before its {int(row['lead_time_days'])}-day supplier lead time ends.",
            })
        if recent_units == 0:
            alerts.append({
                "severity": "INFO", "product_id": row["product_id"], "product_name": row["product_name"],
                "message": f"No sales recorded for {row['product_name']} in the last 30 days. Review for dead-stock risk.",
            })
    order = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    return sorted(alerts, key=lambda a: (order.get(a["severity"], 3), a["product_name"]))
