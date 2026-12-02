from __future__ import annotations

import pandas as pd

from services.advanced_analytics import build_portfolio_analytics, forecast_advanced_product
from services.forecasting_service import forecast_all, forecast_product


class ForecastingAgent:
    name = "Demand Forecasting Agent"

    def forecast_product(self, inventory: pd.DataFrame, sales: pd.DataFrame, product_id: str) -> dict:
        """Legacy 7/30-day blend retained for backward-compatible reorder workflows."""
        match = inventory[inventory["product_id"].astype(str) == str(product_id)]
        if match.empty:
            raise ValueError(f"Unknown product_id: {product_id}")
        row = match.iloc[0]
        return forecast_product(sales, product_id, int(row["lead_time_days"]), float(row["safety_stock"]))

    def forecast_all(self, inventory: pd.DataFrame, sales: pd.DataFrame) -> pd.DataFrame:
        return forecast_all(inventory, sales)

    def forecast_product_advanced(self, inventory: pd.DataFrame, sales: pd.DataFrame, product_id: str) -> dict:
        """Model-compared forecast with backtest accuracy and stockout risk."""
        match = inventory[inventory["product_id"].astype(str) == str(product_id)]
        if match.empty:
            raise ValueError(f"Unknown product_id: {product_id}")
        row = match.iloc[0]
        return forecast_advanced_product(
            sales,
            product_id,
            lead_time_days=int(row["lead_time_days"]),
            safety_stock=float(row["safety_stock"]),
            current_stock=float(row["current_stock"]),
            on_order=float(row.get("on_order", 0)),
            horizon_days=90,
        )

    def portfolio_analytics(
        self,
        inventory: pd.DataFrame,
        sales: pd.DataFrame,
        service_level: int = 95,
        ordering_cost: float = 500.0,
        annual_holding_rate: float = 0.20,
    ):
        return build_portfolio_analytics(
            inventory, sales,
            service_level=service_level,
            ordering_cost=ordering_cost,
            annual_holding_rate=annual_holding_rate,
        )
