from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.advanced_analytics import (
    _as_daily_series,
    build_portfolio_analytics,
    forecast_advanced_product,
)
from services.data_service import load_default_data


def _synthetic_sales(days: int = 90, product_id: str = "X1") -> pd.DataFrame:
    dates = pd.date_range("2026-01-01", periods=days, freq="D")
    units = [10 + (i % 7) * 2 + (i // 30) for i in range(days)]
    return pd.DataFrame({"date": dates, "product_id": product_id, "units_sold": units})


def test_daily_series_fills_missing_dates_with_zero():
    sales = pd.DataFrame({
        "date": ["2026-01-01", "2026-01-03"],
        "product_id": ["X1", "X1"],
        "units_sold": [3, 5],
    })
    daily = _as_daily_series(sales, "X1")
    assert len(daily) == 3
    assert daily.iloc[1] == 0
    assert daily.sum() == 8


def test_advanced_forecast_returns_finite_nonnegative_horizons():
    sales = _synthetic_sales()
    result = forecast_advanced_product(
        sales, "X1", lead_time_days=8, current_stock=20, on_order=10, horizon_days=90
    )
    assert result["history_days"] == 90
    assert result["forecast_model"] in {
        "30-day moving average", "Weighted moving average", "Trend-adjusted", "Weekday seasonal"
    }
    for key in ["forecast_7d", "forecast_30d", "forecast_60d", "forecast_90d"]:
        assert result[key] >= 0 and np.isfinite(result[key])
    assert 0 <= result["stockout_probability_pct"] <= 100
    assert len(result["forecast_points"]) == 90


def test_advanced_forecast_no_history_is_safe():
    sales = pd.DataFrame(columns=["date", "product_id", "units_sold"])
    result = forecast_advanced_product(sales, "MISSING", lead_time_days=5)
    assert result["forecast_model"] == "NO HISTORY"
    assert result["forecast_30d"] == 0
    assert result["stockout_risk"] == "UNKNOWN"


def test_backtest_metrics_are_available_for_sufficient_history():
    result = forecast_advanced_product(_synthetic_sales(), "X1", lead_time_days=5)
    assert result["backtest_days"] == 14
    assert result["model_metrics"]
    for score in result["model_metrics"].values():
        assert score["mae"] >= 0


def test_portfolio_analytics_adds_abc_eoq_and_service_level_safety_stock():
    inventory, sales, _ = load_default_data(ROOT / "data")
    portfolio, details = build_portfolio_analytics(
        inventory, sales, service_level=95, ordering_cost=500, annual_holding_rate=0.20
    )
    assert len(portfolio) == len(inventory)
    assert set(portfolio["abc_class"]).issubset({"A", "B", "C"})
    assert (portfolio["eoq_units"] >= 0).all()
    assert (portfolio["optimized_safety_stock"] >= 0).all()
    assert (portfolio["stockout_probability_pct"].between(0, 100)).all()
    assert set(details) == set(inventory["product_id"].astype(str))


def test_higher_service_level_does_not_reduce_calculated_safety_stock():
    inventory, sales, _ = load_default_data(ROOT / "data")
    p90, _ = build_portfolio_analytics(inventory, sales, service_level=90)
    p98, _ = build_portfolio_analytics(inventory, sales, service_level=98)
    merged = p90[["product_id", "optimized_safety_stock"]].merge(
        p98[["product_id", "optimized_safety_stock"]], on="product_id", suffixes=("_90", "_98")
    )
    assert (merged["optimized_safety_stock_98"] >= merged["optimized_safety_stock_90"]).all()


def test_abc_zero_sales_products_are_class_c():
    inventory = pd.DataFrame([{
        "product_id": "Z0", "product_name": "No Sales", "category": "Test", "supplier_id": "S1",
        "current_stock": 10, "on_order": 0, "lead_time_days": 5, "safety_stock": 2,
        "unit_cost": 10, "selling_price": 20,
    }])
    sales = pd.DataFrame({"date": ["2026-01-01"], "product_id": ["Z0"], "units_sold": [0]})
    portfolio, _ = build_portfolio_analytics(inventory, sales)
    assert portfolio.iloc[0]["abc_class"] == "C"


def test_abc_classification_uses_cumulative_revenue_share_bands():
    inventory, sales, _ = load_default_data(ROOT / "data")
    portfolio, _ = build_portfolio_analytics(inventory, sales)
    ordered = portfolio.sort_values(
        ["sales_revenue_90d", "product_id"], ascending=[False, True]
    ).reset_index(drop=True)
    total = float(ordered["sales_revenue_90d"].sum())
    cumulative_before = 0.0
    expected = []
    for value in ordered["sales_revenue_90d"].astype(float):
        if total <= 0 or value <= 0:
            expected.append("C")
        elif cumulative_before < 0.80:
            expected.append("A")
        elif cumulative_before < 0.95:
            expected.append("B")
        else:
            expected.append("C")
        if total > 0:
            cumulative_before += value / total
    assert ordered["abc_class"].tolist() == expected
    assert set(ordered["abc_class"]) == {"A", "B", "C"}
