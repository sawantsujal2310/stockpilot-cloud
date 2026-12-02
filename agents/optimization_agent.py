from __future__ import annotations

import pandas as pd


class InventoryOptimizationAgent:
    name = "Inventory Optimization Agent"

    def analyse(self, inspected: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
        results = []
        for row in inspected.to_dict("records"):
            pid = str(row["product_id"])
            history = sales[sales["product_id"].astype(str) == pid]
            recent = history[pd.to_datetime(history["date"]) >= (pd.Timestamp.today().normalize() - pd.Timedelta(days=30))]
            sold30 = float(recent["units_sold"].sum())
            stock = float(row["current_stock"])
            max_stock = float(row["max_stock"])
            avg = float(row["avg_daily_demand"])
            days_cover = row["days_of_cover"]
            # A stock quantity above the configured maximum is the more actionable
            # primary classification. It should not be hidden by a zero-sales flag;
            # a product can be both overstocked and have no recent sales.
            if stock > max_stock:
                recommendation = (
                    "Reduce or pause purchases until stock falls below the maximum level. "
                    "Also verify the sales history because no recent sales may indicate dead-stock risk."
                )
                classification = "OVERSTOCK"
            elif sold30 == 0 and stock > 0:
                recommendation = "Review as potential dead stock; pause replenishment and consider a promotion or transfer."
                classification = "DEAD STOCK RISK"
            elif days_cover is not None and days_cover > 90:
                recommendation = "Consider smaller order quantities and a promotion to improve stock turnover."
                classification = "EXCESS COVER"
            elif row["sales_trend"] == "INCREASING" and row["stock_status"] in {"LOW STOCK", "REORDER NOW"}:
                recommendation = "Review safety stock and replenishment frequency because demand is increasing."
                classification = "GROWING DEMAND RISK"
            elif row["sales_trend"] == "DECREASING":
                recommendation = "Use a cautious reorder quantity and review the forecast before purchasing."
                classification = "DECLINING DEMAND"
            else:
                recommendation = "No material optimization issue detected; continue monitoring."
                classification = "HEALTHY"
            results.append({
                "product_id": pid, "product_name": row["product_name"], "category": row["category"],
                "current_stock": int(stock), "units_sold_last_30d": int(sold30),
                "days_of_cover": days_cover, "classification": classification,
                "recommendation": recommendation,
            })
        return pd.DataFrame(results)
