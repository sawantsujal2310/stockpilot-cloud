from __future__ import annotations

import math
import pandas as pd

from services.forecasting_service import forecast_product


class ReorderAgent:
    name = "Reorder Decision Agent"

    def recommend(self, inventory: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
        recommendations = []
        for row in inventory.to_dict("records"):
            forecast = forecast_product(sales, row["product_id"], int(row["lead_time_days"]), row["safety_stock"])
            inventory_position = float(row["current_stock"]) + float(row.get("on_order", 0))
            reorder_point = float(row["reorder_point"]) if pd.notna(row.get("reorder_point")) else forecast["reorder_point"]
            avg_daily = float(forecast["avg_daily_demand"])
            expected_stockout_days = None
            if avg_daily > 0:
                expected_stockout_days = max(0.0, (float(row["current_stock"]) - float(row["safety_stock"])) / avg_daily)
            if inventory_position <= reorder_point:
                urgency = "URGENT REORDER"
                reason = "Inventory position is at or below the calculated reorder point."
            elif inventory_position <= reorder_point * 1.2:
                urgency = "REORDER SOON"
                reason = "Inventory position is within 20% of the calculated reorder point."
            elif avg_daily > 0 and expected_stockout_days is not None and expected_stockout_days <= int(row["lead_time_days"]) + 3:
                urgency = "REORDER SOON"
                reason = "Estimated stock cover is close to supplier lead time."
            else:
                urgency = "MONITOR" if inventory_position <= float(row["max_stock"]) * 0.7 else "NO ACTION"
                reason = "Current inventory position does not indicate an immediate replenishment need."
            # Order up to a practical target: maximum stock, with at least 14 days of buffer beyond lead-time demand.
            target_stock = max(float(row["max_stock"]), forecast["reorder_point"] + avg_daily * 14)
            suggested = max(0, math.ceil(target_stock - inventory_position))
            if urgency in {"MONITOR", "NO ACTION"}:
                suggested = 0
            recommendations.append({
                "product_id": row["product_id"], "product_name": row["product_name"],
                "category": row["category"], "supplier_id": row["supplier_id"],
                "current_stock": int(row["current_stock"]), "on_order": int(row.get("on_order", 0)),
                "inventory_position": round(inventory_position, 1),
                "reorder_point": round(reorder_point, 1), "avg_daily_demand": avg_daily,
                "lead_time_days": int(row["lead_time_days"]),
                "expected_stockout_days": round(expected_stockout_days, 1) if expected_stockout_days is not None else None,
                "recommended_order_qty": int(suggested), "unit_cost": float(row["unit_cost"]),
                "estimated_order_value": round(suggested * float(row["unit_cost"]), 2),
                "urgency": urgency, "reason": reason,
            })
        order = {"URGENT REORDER": 0, "REORDER SOON": 1, "MONITOR": 2, "NO ACTION": 3}
        result = pd.DataFrame(recommendations)
        return result.sort_values("urgency", key=lambda s: s.map(order)).reset_index(drop=True)
