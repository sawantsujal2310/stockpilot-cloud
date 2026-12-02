from __future__ import annotations

import pandas as pd


class SupplierAgent:
    name = "Supplier Analysis Agent"

    def analyse(self, suppliers: pd.DataFrame, inventory: pd.DataFrame) -> pd.DataFrame:
        inv = inventory.copy()
        inv["inventory_value"] = inv["current_stock"] * inv["unit_cost"]
        exposure = inv.groupby("supplier_id", as_index=False).agg(
            products_supplied=("product_id", "count"),
            inventory_units=("current_stock", "sum"),
            inventory_value=("inventory_value", "sum"),
        )
        result = suppliers.merge(exposure, on="supplier_id", how="left").fillna({
            "products_supplied": 0, "inventory_units": 0, "inventory_value": 0,
        })
        result["risk_score"] = (
            (1 - result["on_time_rate"].clip(0, 1)) * 70
            + (result["avg_lead_time_days"].clip(lower=0) / max(1, result["avg_lead_time_days"].max())) * 30
        ).round(1)
        result["risk_level"] = result["risk_score"].apply(lambda x: "HIGH" if x >= 45 else ("MEDIUM" if x >= 25 else "LOW"))
        return result.sort_values("risk_score", ascending=False).reset_index(drop=True)
