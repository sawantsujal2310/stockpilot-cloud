from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

MODEL_NAMES = (
    "30-day moving average",
    "Weighted moving average",
    "Trend-adjusted",
    "Weekday seasonal",
)

_SERVICE_LEVEL_Z = {90: 1.282, 95: 1.645, 98: 2.054}


def _as_daily_series(sales: pd.DataFrame, product_id: str, lookback_days: int = 90) -> pd.Series:
    """Return a calendar-complete daily demand series ending on the last recorded date.

    Missing product/date rows are interpreted as zero sales. This is appropriate for
    transaction exports where only dates with sales are stored, but users should not
    upload incomplete date ranges and interpret missing periods as confirmed zero demand.
    """
    if sales is None or sales.empty:
        return pd.Series(dtype=float, name="units_sold")
    required = {"date", "product_id", "units_sold"}
    if not required.issubset(sales.columns):
        return pd.Series(dtype=float, name="units_sold")

    frame = sales.loc[sales["product_id"].astype(str) == str(product_id), ["date", "units_sold"]].copy()
    if frame.empty:
        return pd.Series(dtype=float, name="units_sold")
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce", utc=True).dt.tz_convert(None).dt.normalize()
    frame["units_sold"] = pd.to_numeric(frame["units_sold"], errors="coerce")
    frame = frame.dropna(subset=["date", "units_sold"])
    frame = frame[frame["units_sold"] >= 0]
    if frame.empty:
        return pd.Series(dtype=float, name="units_sold")

    grouped = frame.groupby("date")["units_sold"].sum().sort_index()
    end = grouped.index.max()
    start = max(grouped.index.min(), end - pd.Timedelta(days=max(1, int(lookback_days)) - 1))
    index = pd.date_range(start=start, end=end, freq="D")
    result = grouped.reindex(index, fill_value=0.0).astype(float)
    result.name = "units_sold"
    return result


def _weighted_average(series: pd.Series) -> float:
    if series.empty:
        return 0.0
    values = [
        (series.tail(7).mean(), 0.50),
        (series.tail(30).mean(), 0.30),
        (series.tail(90).mean(), 0.20),
    ]
    # If the product has fewer than 90 days of history, renormalize the available windows.
    available = []
    n = len(series)
    for value, weight in values:
        if n >= 7 and weight == 0.50:
            available.append((value, weight))
        elif n >= 30 and weight == 0.30:
            available.append((value, weight))
        elif n >= 60 and weight == 0.20:
            available.append((value, weight))
    if not available:
        return float(series.mean())
    total_weight = sum(weight for _, weight in available)
    return float(sum(value * weight for value, weight in available) / total_weight)


def _predict_model(series: pd.Series, model_name: str, horizon_days: int) -> np.ndarray:
    horizon = max(1, int(horizon_days))
    if series.empty:
        return np.zeros(horizon, dtype=float)

    recent30 = series.tail(30)
    base30 = float(recent30.mean()) if not recent30.empty else float(series.mean())

    if model_name == "30-day moving average":
        return np.full(horizon, max(0.0, base30), dtype=float)

    if model_name == "Weighted moving average":
        level = _weighted_average(series)
        return np.full(horizon, max(0.0, level), dtype=float)

    if model_name == "Trend-adjusted":
        fit = series.tail(30).astype(float).to_numpy()
        if len(fit) < 3 or base30 <= 0:
            return np.full(horizon, max(0.0, base30), dtype=float)
        x = np.arange(len(fit), dtype=float)
        slope = float(np.polyfit(x, fit, 1)[0])
        # Dampen daily trend so short-lived spikes do not produce explosive forecasts.
        damped_slope = slope * 0.35
        steps = np.arange(1, horizon + 1, dtype=float)
        adjustment = np.clip(damped_slope * steps, -0.25 * base30, 0.25 * base30)
        return np.maximum(0.0, base30 + adjustment)

    if model_name == "Weekday seasonal":
        seasonal_window = series.tail(56)
        if len(seasonal_window) < 28:
            return np.full(horizon, max(0.0, base30), dtype=float)
        overall = float(seasonal_window.mean())
        if overall <= 0:
            return np.zeros(horizon, dtype=float)
        by_weekday = seasonal_window.groupby(seasonal_window.index.dayofweek).mean()
        start_date = series.index.max() + pd.Timedelta(days=1)
        values = []
        for step in range(horizon):
            future_date = start_date + pd.Timedelta(days=step)
            weekday_mean = float(by_weekday.get(future_date.dayofweek, overall))
            raw_factor = weekday_mean / overall if overall > 0 else 1.0
            # Shrink weekday multipliers towards 1 and cap extreme effects.
            factor = float(np.clip(0.5 + 0.5 * raw_factor, 0.65, 1.35))
            values.append(max(0.0, overall * factor))
        # Blend the seasonal profile with the recent 30-day level to adapt to trend changes.
        recent_blend = 0.65 * base30 + 0.35 * overall
        return np.maximum(0.0, np.asarray(values, dtype=float) * (recent_blend / overall))

    raise ValueError(f"Unknown forecast model: {model_name}")


def _score_predictions(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float | int]:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    errors = predicted - actual
    mae = float(np.mean(np.abs(errors))) if len(errors) else 0.0
    denominator = float(np.sum(np.abs(actual)))
    wape = float(np.sum(np.abs(errors)) / denominator * 100.0) if denominator > 0 else float("nan")
    bias = float(np.mean(errors)) if len(errors) else 0.0
    bias_pct = float(np.sum(errors) / denominator * 100.0) if denominator > 0 else float("nan")
    return {
        "test_days": int(len(actual)),
        "mae": round(mae, 3),
        "wape_pct": round(wape, 2) if math.isfinite(wape) else float("nan"),
        "bias_units_per_day": round(bias, 3),
        "bias_pct": round(bias_pct, 2) if math.isfinite(bias_pct) else float("nan"),
    }


def _backtest(series: pd.Series) -> tuple[dict[str, dict[str, float | int]], str, int]:
    """Hold out the latest 14 days (or 7 for short series) and compare candidates."""
    n = len(series)
    if n >= 35:
        test_days = 14
    elif n >= 21:
        test_days = 7
    else:
        return {}, "Weighted moving average", 0

    train = series.iloc[:-test_days]
    actual = series.iloc[-test_days:].to_numpy(dtype=float)
    models = ["30-day moving average", "Weighted moving average", "Trend-adjusted"]
    if len(train) >= 56:
        models.append("Weekday seasonal")

    metrics: dict[str, dict[str, float | int]] = {}
    for model in models:
        predictions = _predict_model(train, model, test_days)
        metrics[model] = _score_predictions(actual, predictions)

    def sort_key(item: tuple[str, dict[str, float | int]]):
        _, score = item
        wape = score["wape_pct"]
        return (float(wape) if math.isfinite(float(wape)) else float("inf"), float(score["mae"]))

    winner = min(metrics.items(), key=sort_key)[0]
    return metrics, winner, test_days


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def forecast_advanced_product(
    sales: pd.DataFrame,
    product_id: str,
    lead_time_days: int = 0,
    safety_stock: float = 0.0,
    current_stock: float = 0.0,
    on_order: float = 0.0,
    horizon_days: int = 90,
) -> dict[str, Any]:
    """Forecast using transparent candidate models, recent holdout backtesting and risk bands."""
    series = _as_daily_series(sales, product_id, lookback_days=90)
    horizon = max(1, min(180, int(horizon_days)))
    if series.empty:
        return {
            "product_id": str(product_id), "history_days": 0, "history_start": None,
            "history_end": None, "avg_daily_7d": 0.0, "avg_daily_30d": 0.0,
            "avg_daily_90d": 0.0, "avg_daily_demand": 0.0,
            "forecast_model": "NO HISTORY", "backtest_days": 0,
            "backtest_mae": float("nan"), "backtest_wape_pct": float("nan"),
            "backtest_bias_pct": float("nan"), "trend": "NO HISTORY",
            "forecast_7d": 0.0, "forecast_30d": 0.0, "forecast_60d": 0.0,
            "forecast_90d": 0.0, "forecast_horizon_demand": 0.0,
            "forecast_lower_horizon": 0.0, "forecast_upper_horizon": 0.0,
            "forecast_lead_time_demand": 0.0, "stockout_probability_pct": 0.0,
            "stockout_risk": "UNKNOWN", "residual_std_daily": 0.0,
            "model_metrics": {}, "forecast_points": [], "history_sales_90d": 0.0,
        }

    metrics, winning_model, backtest_days = _backtest(series)
    # For very short histories, weighted moving average remains the least fragile fallback.
    predictions = _predict_model(series, winning_model, max(90, horizon))
    dates = pd.date_range(series.index.max() + pd.Timedelta(days=1), periods=len(predictions), freq="D")
    forecast_points = [
        {"date": day.strftime("%Y-%m-%d"), "forecast_units": round(float(value), 3)}
        for day, value in zip(dates, predictions)
    ]

    avg7 = float(series.tail(7).mean())
    avg30 = float(series.tail(30).mean())
    avg90 = float(series.mean())
    if avg30 > 0 and avg7 > avg30 * 1.10:
        trend = "INCREASING"
    elif avg30 > 0 and avg7 < avg30 * 0.90:
        trend = "DECREASING"
    else:
        trend = "STABLE"

    residual_std = float(series.tail(60).std(ddof=1)) if len(series.tail(60)) > 1 else 0.0
    if not math.isfinite(residual_std):
        residual_std = 0.0

    def sum_forecast(days: int) -> float:
        return float(np.sum(predictions[:days]))

    lead_days = max(0, int(lead_time_days))
    lead_demand = sum_forecast(lead_days) if lead_days else 0.0
    inventory_position = max(0.0, float(current_stock)) + max(0.0, float(on_order))
    lead_sigma = residual_std * math.sqrt(max(1, lead_days)) if lead_days else 0.0
    if lead_days == 0:
        stockout_probability = 0.0
    elif lead_sigma <= 1e-9:
        stockout_probability = 100.0 if lead_demand > inventory_position else (50.0 if math.isclose(lead_demand, inventory_position) else 0.0)
    else:
        z = (inventory_position - lead_demand) / lead_sigma
        stockout_probability = (1.0 - _normal_cdf(z)) * 100.0
    stockout_probability = float(np.clip(stockout_probability, 0.0, 100.0))
    stockout_risk = "HIGH" if stockout_probability >= 70 else "MEDIUM" if stockout_probability >= 30 else "LOW"

    selected_horizon = min(horizon, len(predictions))
    horizon_demand = float(np.sum(predictions[:selected_horizon]))
    horizon_sigma = residual_std * math.sqrt(max(1, selected_horizon))
    lower = max(0.0, horizon_demand - 1.645 * horizon_sigma)
    upper = max(lower, horizon_demand + 1.645 * horizon_sigma)
    chosen_metrics = metrics.get(winning_model, {})
    return {
        "product_id": str(product_id),
        "history_days": int(len(series)),
        "history_start": series.index.min().date().isoformat(),
        "history_end": series.index.max().date().isoformat(),
        "avg_daily_7d": round(avg7, 3),
        "avg_daily_30d": round(avg30, 3),
        "avg_daily_90d": round(avg90, 3),
        "avg_daily_demand": round(float(np.mean(predictions[:30])), 3),
        "forecast_model": winning_model,
        "backtest_days": int(backtest_days),
        "backtest_mae": chosen_metrics.get("mae", float("nan")),
        "backtest_wape_pct": chosen_metrics.get("wape_pct", float("nan")),
        "backtest_bias_pct": chosen_metrics.get("bias_pct", float("nan")),
        "trend": trend,
        "forecast_7d": round(sum_forecast(7), 2),
        "forecast_30d": round(sum_forecast(30), 2),
        "forecast_60d": round(sum_forecast(60), 2),
        "forecast_90d": round(sum_forecast(90), 2),
        "forecast_horizon_demand": round(horizon_demand, 2),
        "forecast_lower_horizon": round(lower, 2),
        "forecast_upper_horizon": round(upper, 2),
        "forecast_lead_time_demand": round(lead_demand, 2),
        "stockout_probability_pct": round(stockout_probability, 1),
        "stockout_risk": stockout_risk,
        "residual_std_daily": round(residual_std, 3),
        "model_metrics": metrics,
        "forecast_points": forecast_points,
        "history_sales_90d": round(float(series.sum()), 2),
    }


def build_portfolio_analytics(
    inventory: pd.DataFrame,
    sales: pd.DataFrame,
    service_level: int = 95,
    ordering_cost: float = 500.0,
    annual_holding_rate: float = 0.20,
) -> tuple[pd.DataFrame, dict[str, dict[str, Any]]]:
    """Build forecast, ABC, turnover, EOQ and safety-stock metrics for each product.

    Ordering cost and annual holding-cost rate are planning assumptions, not supplier
    quotes or accounting facts. Inventory turnover uses current on-hand inventory as a
    proxy for average inventory because historical inventory snapshots are not available.
    """
    if int(service_level) not in _SERVICE_LEVEL_Z:
        raise ValueError("Service level must be one of 90, 95 or 98 percent.")
    if float(ordering_cost) < 0 or not 0 <= float(annual_holding_rate) <= 1:
        raise ValueError("Ordering cost must be non-negative and holding rate must be between 0 and 1.")

    z_value = _SERVICE_LEVEL_Z[int(service_level)]
    rows: list[dict[str, Any]] = []
    details: dict[str, dict[str, Any]] = {}

    for product in inventory.to_dict("records"):
        pid = str(product["product_id"])
        lead_time = int(float(product.get("lead_time_days", 0) or 0))
        stock = float(product.get("current_stock", 0) or 0)
        on_order = float(product.get("on_order", 0) or 0)
        unit_cost = float(product.get("unit_cost", 0) or 0)
        selling_price = float(product.get("selling_price", 0) or 0)
        forecast = forecast_advanced_product(
            sales, pid, lead_time_days=lead_time,
            safety_stock=float(product.get("safety_stock", 0) or 0),
            current_stock=stock, on_order=on_order, horizon_days=90,
        )
        details[pid] = forecast

        history = _as_daily_series(sales, pid, lookback_days=90)
        history_days = len(history)
        sold_90d = float(history.sum()) if history_days else 0.0
        forecast_daily = float(forecast["avg_daily_demand"])
        annual_demand = forecast_daily * 365.0
        annual_sales_value = annual_demand * selling_price
        inventory_value = stock * unit_cost
        cogs_90d = sold_90d * unit_cost
        revenue_90d = sold_90d * selling_price
        turnover_90d = cogs_90d / inventory_value if inventory_value > 0 else float("nan")
        turnover_annualized = turnover_90d * (365.0 / 90.0) if math.isfinite(turnover_90d) else float("nan")
        days_inventory = stock / forecast_daily if forecast_daily > 0 else float("nan")
        gross_margin_90d = revenue_90d - cogs_90d
        gross_margin_to_stock = gross_margin_90d / inventory_value if inventory_value > 0 else float("nan")

        holding_cost_per_unit = unit_cost * float(annual_holding_rate)
        if annual_demand > 0 and holding_cost_per_unit > 0 and ordering_cost > 0:
            eoq = math.sqrt((2.0 * annual_demand * float(ordering_cost)) / holding_cost_per_unit)
        else:
            eoq = 0.0
        daily_std = float(forecast["residual_std_daily"])
        optimized_safety_stock = z_value * daily_std * math.sqrt(max(0, lead_time))
        optimized_reorder_point = forecast_daily * lead_time + optimized_safety_stock
        inventory_position = stock + on_order
        if forecast["history_days"] == 0:
            replenishment_signal = "INSUFFICIENT SALES HISTORY"
        elif inventory_position <= optimized_reorder_point:
            replenishment_signal = "REORDER REVIEW"
        elif inventory_position <= optimized_reorder_point * 1.2:
            replenishment_signal = "MONITOR CLOSELY"
        else:
            replenishment_signal = "NO IMMEDIATE ACTION"
        optimized_order_qty = max(0, int(math.ceil(max(0.0, eoq) - inventory_position))) if replenishment_signal == "REORDER REVIEW" else 0

        rows.append({
            "product_id": pid,
            "product_name": str(product["product_name"]),
            "category": str(product.get("category", "")),
            "supplier_id": str(product.get("supplier_id", "")),
            "current_stock": stock,
            "on_order": on_order,
            "inventory_value": round(inventory_value, 2),
            "history_days": int(history_days),
            "sales_units_90d": round(sold_90d, 2),
            "sales_revenue_90d": round(revenue_90d, 2),
            "annualized_demand_units": round(annual_demand, 2),
            "forecast_model": forecast["forecast_model"],
            "forecast_7d": forecast["forecast_7d"],
            "forecast_30d": forecast["forecast_30d"],
            "forecast_60d": forecast["forecast_60d"],
            "forecast_90d": forecast["forecast_90d"],
            "backtest_wape_pct": forecast["backtest_wape_pct"],
            "backtest_mae": forecast["backtest_mae"],
            "trend": forecast["trend"],
            "stockout_probability_pct": forecast["stockout_probability_pct"],
            "stockout_risk": forecast["stockout_risk"],
            "days_of_inventory": round(days_inventory, 1) if math.isfinite(days_inventory) else float("nan"),
            "inventory_turnover_90d": round(turnover_90d, 3) if math.isfinite(turnover_90d) else float("nan"),
            "annualized_inventory_turnover": round(turnover_annualized, 3) if math.isfinite(turnover_annualized) else float("nan"),
            "gross_margin_90d": round(gross_margin_90d, 2),
            "gross_margin_to_stock_value": round(gross_margin_to_stock, 3) if math.isfinite(gross_margin_to_stock) else float("nan"),
            "eoq_units": int(math.ceil(eoq)) if eoq > 0 else 0,
            "optimized_safety_stock": int(math.ceil(optimized_safety_stock)),
            "current_safety_stock": int(math.ceil(float(product.get("safety_stock", 0) or 0))),
            "optimized_reorder_point": round(optimized_reorder_point, 1),
            "replenishment_signal": replenishment_signal,
            "optimized_order_qty": optimized_order_qty,
            "unit_cost": unit_cost,
            "selling_price": selling_price,
            "lead_time_days": lead_time,
        })

    portfolio = pd.DataFrame(rows)
    if portfolio.empty:
        return portfolio, details

    # ABC by trailing-90-day sales revenue. Compare cumulative *share* (0..1),
    # not cumulative currency value, with the 80% and 95% cut-offs. Zero-sales
    # items are always class C. The item that crosses a cut-off remains in the
    # class whose cumulative band it started in.
    portfolio = portfolio.sort_values(["sales_revenue_90d", "product_id"], ascending=[False, True]).reset_index(drop=True)
    total_sales_value = float(portfolio["sales_revenue_90d"].sum())
    cumulative_before_share = 0.0
    classifications = []
    for value in portfolio["sales_revenue_90d"].astype(float):
        if total_sales_value <= 0 or value <= 0:
            classifications.append("C")
        elif cumulative_before_share < 0.80:
            classifications.append("A")
        elif cumulative_before_share < 0.95:
            classifications.append("B")
        else:
            classifications.append("C")
        if total_sales_value > 0:
            cumulative_before_share += value / total_sales_value
    portfolio["abc_class"] = classifications
    if total_sales_value > 0:
        portfolio["sales_value_share_pct"] = (portfolio["sales_revenue_90d"] / total_sales_value * 100.0).round(2)
    else:
        portfolio["sales_value_share_pct"] = 0.0
    return portfolio, details


def forecast_points_frame(forecast: dict[str, Any]) -> pd.DataFrame:
    points = forecast.get("forecast_points", [])
    if not points:
        return pd.DataFrame(columns=["date", "forecast_units"])
    frame = pd.DataFrame(points)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    return frame
