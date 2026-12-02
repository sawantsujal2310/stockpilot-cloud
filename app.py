from __future__ import annotations

import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from io import BytesIO

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.decision_agent import DecisionAgent
from agents.inventory_agent import inspect_inventory
from agents.local_assistant import answer_locally
from agents.optimization_agent import InventoryOptimizationAgent
from agents.reorder_agent import ReorderAgent
from agents.supplier_agent import SupplierAgent
from config.settings import APP_NAME, APP_VERSION, DB_PATH, DATA_DIR, SHARED_DATA_DIR, CLOUD_MODE, SHOWCASE_MODE
from services.data_service import (
    export_csv, load_default_data, normalize_inventory, normalize_sales,
    normalize_suppliers, read_tabular_upload,
)
from services.database import (
    init_db, ensure_v14_schema, list_action_log, list_purchase_orders, log_action,
    create_purchase_order_draft, update_purchase_order_status,
    list_monitor_runs, get_latest_monitor_run,
    seed_inventory_balances, replace_inventory_balances, apply_inventory_balances,
    mark_purchase_order_ordered, record_goods_receipt, close_purchase_order,
    list_purchase_order_receipts, get_supplier_delivery_performance,
)
from services.monitor_service import MonitorService
from services.shared_data import load_shared_data, save_shared_data, shared_data_fingerprint
from services.auth import require_access
from services.db_restore import restore_database, database_backup_bytes
from agents.forecasting_agent import ForecastingAgent
from services.showcase import session_database_path, delete_session_database

st.set_page_config(page_title=APP_NAME, page_icon="📦", layout="wide")
# In public showcase mode, every browser session gets its own temporary SQLite ledger.
# No visitor can overwrite another visitor's demo purchase orders or stock movements.
if SHOWCASE_MODE:
    DB_PATH = session_database_path(st.session_state)
require_access()
init_db(DB_PATH)
ensure_v14_schema(DB_PATH)


@st.cache_data(show_spinner=False)
def get_sample_data():
    return load_default_data(DATA_DIR)


@st.cache_resource(show_spinner=False)
def get_monitor_service():
    # One scheduler per Streamlit server process, shared across page reruns.
    return MonitorService(DB_PATH)


def load_data_state():
    if SHOWCASE_MODE:
        # The bundled CSV files in GitHub are the read-only source of truth for the
        # public demo. Visitor-specific movements are applied to their temporary DB.
        if "inventory_df" not in st.session_state:
            inv, sales, suppliers = get_sample_data()
            st.session_state.inventory_df = inv.copy(deep=True)
            st.session_state.sales_df = sales.copy(deep=True)
            st.session_state.suppliers_df = suppliers.copy(deep=True)
    else:
        # Persistent/managed deployment mode retains the shared dataset behaviour.
        current_fingerprint = shared_data_fingerprint(SHARED_DATA_DIR)
        if ("inventory_df" not in st.session_state or
                st.session_state.get("shared_data_fingerprint") != current_fingerprint):
            inv, sales, suppliers = load_shared_data(DATA_DIR, SHARED_DATA_DIR)
            st.session_state.inventory_df = inv
            st.session_state.sales_df = sales
            st.session_state.suppliers_df = suppliers
            st.session_state.shared_data_fingerprint = shared_data_fingerprint(SHARED_DATA_DIR)

    # Each showcase visitor has an isolated temporary stock-balance ledger.
    seed_inventory_balances(DB_PATH, st.session_state.inventory_df)
    st.session_state.inventory_df = apply_inventory_balances(DB_PATH, st.session_state.inventory_df)
    if "chat_history" not in st.session_state:
        st.session_state.chat_history = []


load_data_state()
# Streamlit Community Cloud may hibernate/restart; recurring in-process workers
# are deliberately disabled in the free public showcase. Manual scans remain available.
monitor_service = None if SHOWCASE_MODE else get_monitor_service()

def refresh_inventory_after_movement():
    st.session_state.inventory_df = apply_inventory_balances(DB_PATH, st.session_state.inventory_df)
    if monitor_service is not None and monitor_service.is_running():
        monitor_service.update_data_snapshot(
            st.session_state.inventory_df, st.session_state.sales_df, st.session_state.suppliers_df
        )


def fmt_inr(value: float) -> str:
    return f"₹{float(value):,.2f}"


def show_df(df: pd.DataFrame, height: int = 360, **kwargs):
    st.dataframe(df, use_container_width=True, height=height, hide_index=True, **kwargs)


def inventory_snapshot():
    return inspect_inventory(st.session_state.inventory_df, st.session_state.sales_df)


def scan_data():
    return DecisionAgent().run_scan(
        st.session_state.inventory_df,
        st.session_state.sales_df,
        st.session_state.suppliers_df,
        DB_PATH,
    )


# Sidebar
with st.sidebar:
    st.title("📦 StockPilot")
    st.caption(f"Agentic inventory management · v{APP_VERSION}")
    page = st.radio(
        "Workspace",
        ["Overview", "Inventory", "Demand & Analytics", "Agent Center", "Autonomous Monitoring", "Reorder & Purchase Orders", "Suppliers & Optimization", "Data & Settings", "Activity Log"],
        label_visibility="collapsed",
    )
    st.divider()
    st.subheader("Agent engine")
    st.success("Rule-based multi-agent engine active")
    st.caption("No Claude account, API key, paid credits or external AI service required.")
    st.divider()
    st.subheader("Quick actions")
    if st.button("Run inventory scan", use_container_width=True, type="primary"):
        st.session_state.scan_results = scan_data()
        st.session_state.last_scan_notice = "Inventory scan completed. Results are refreshed."
    if st.button("Reset my demo session" if SHOWCASE_MODE else "Reset to sample data", use_container_width=True):
        st.session_state.confirm_sample_reset = True
    if st.session_state.get("confirm_sample_reset"):
        if SHOWCASE_MODE:
            st.warning("This resets only your browser session's temporary demo transactions and stock movements. It does not change the sample CSV files in GitHub or other visitors' sessions.")
        else:
            st.warning("This replaces the shared inventory, sales and supplier datasets for every signed-in user and resets stock balances to the sample baseline.")
        confirm_col, cancel_col = st.columns(2)
        if confirm_col.button("Confirm reset", type="primary", key="confirm_sample_reset_button"):
            inv, sales, suppliers = get_sample_data()
            if SHOWCASE_MODE:
                delete_session_database(DB_PATH)
                init_db(DB_PATH)
                ensure_v14_schema(DB_PATH)
                st.session_state.inventory_df = inv.copy(deep=True)
                st.session_state.sales_df = sales.copy(deep=True)
                st.session_state.suppliers_df = suppliers.copy(deep=True)
                seed_inventory_balances(DB_PATH, st.session_state.inventory_df)
                st.session_state.inventory_df = apply_inventory_balances(DB_PATH, st.session_state.inventory_df)
            else:
                save_shared_data(inv, sales, suppliers, SHARED_DATA_DIR)
                st.session_state.shared_data_fingerprint = shared_data_fingerprint(SHARED_DATA_DIR)
                replace_inventory_balances(DB_PATH, inv)
                st.session_state.inventory_df = apply_inventory_balances(DB_PATH, inv)
                st.session_state.sales_df = sales
                st.session_state.suppliers_df = suppliers
                if monitor_service is not None and monitor_service.is_running():
                    monitor_service.update_data_snapshot(st.session_state.inventory_df, sales, suppliers)
            st.session_state.pop("scan_results", None)
            st.session_state.pop("confirm_sample_reset", None)
            st.session_state.chat_history = []
            st.session_state.last_scan_notice = "Your demo session has been reset to the original sample data."
            st.rerun()
        if cancel_col.button("Cancel", key="cancel_sample_reset_button"):
            st.session_state.pop("confirm_sample_reset", None)
            st.rerun()
    if SHOWCASE_MODE:
        st.caption("Public showcase · synthetic sample data · isolated temporary session · no permanent business records.")
    st.caption("Purchase orders are internal demo records. StockPilot does not contact suppliers, transmit orders or make payments.")


if SHOWCASE_MODE:
    st.info("🌐 **PUBLIC SHOWCASE MODE** — Sample inventory and sales data are bundled with the app. Each visitor has an isolated temporary demo session. Your test changes are not shared with other visitors and may reset when the app sleeps or restarts. Do not enter real business or confidential data.")

inventory = st.session_state.inventory_df
sales = st.session_state.sales_df
suppliers = st.session_state.suppliers_df
inspected = inventory_snapshot()
recommendations = ReorderAgent().recommend(inventory, sales)

if "scan_results" not in st.session_state:
    st.session_state.scan_results = scan_data()

if st.session_state.get("last_scan_notice"):
    st.toast(st.session_state.last_scan_notice)
    st.session_state.last_scan_notice = ""


# OVERVIEW
if page == "Overview":
    st.title("Inventory Command Center")
    if SHOWCASE_MODE:
        st.caption("A sample-data view of stock health, demand signals and system-generated replenishment decisions.")
    else:
        st.caption("A shared view of stock health, demand signals and system-generated replenishment decisions.")

    total_value = float(inspected["inventory_value"].sum())
    low_count = int(inspected["stock_status"].isin(["LOW STOCK", "REORDER NOW"]).sum())
    out_count = int((inspected["stock_status"] == "OUT OF STOCK").sum())
    over_count = int((inspected["stock_status"] == "OVERSTOCKED").sum())
    urgent_count = int((recommendations["urgency"] == "URGENT REORDER").sum())
    pending_count = len(list_purchase_orders(DB_PATH).query("status == 'PENDING_APPROVAL'")) if not list_purchase_orders(DB_PATH).empty else 0

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Products", f"{len(inventory):,}")
    k2.metric("Inventory value", fmt_inr(total_value))
    k3.metric("Low / reorder", low_count)
    k4.metric("Out of stock", out_count, delta=None if out_count == 0 else "Needs action", delta_color="inverse")
    k5.metric("Overstocked", over_count)
    k6.metric("POs awaiting review", pending_count)

    left, right = st.columns([1.25, 1])
    with left:
        st.subheader("Stock status")
        status_counts = inspected["stock_status"].value_counts().rename_axis("Status").reset_index(name="Products")
        st.bar_chart(status_counts.set_index("Status"), height=270)
    with right:
        st.subheader("Inventory value by category")
        category_value = inspected.groupby("category", as_index=False)["inventory_value"].sum().sort_values("inventory_value", ascending=False)
        st.bar_chart(category_value.set_index("category"), height=270)

    st.subheader("Products requiring attention")
    attention = recommendations[recommendations["urgency"].isin(["URGENT REORDER", "REORDER SOON"])].copy()
    if attention.empty:
        st.success("No products currently require an urgent or soon-to-reorder action.")
    else:
        show_df(attention[["product_id", "product_name", "urgency", "current_stock", "on_order", "reorder_point", "recommended_order_qty", "estimated_order_value", "reason"]], height=260)

    st.subheader("Latest agent alerts")
    alerts = st.session_state.scan_results.get("alerts", [])
    if not alerts:
        st.success("No alerts from the latest scan.")
    else:
        for alert in alerts[:10]:
            label = f"{alert['severity']} · {alert['product_name']} ({alert['product_id']})"
            if alert["severity"] == "CRITICAL":
                st.error(f"**{label}** — {alert['message']}")
            elif alert["severity"] == "WARNING":
                st.warning(f"**{label}** — {alert['message']}")
            else:
                st.info(f"**{label}** — {alert['message']}")


# INVENTORY
elif page == "Inventory":
    st.title("Inventory Explorer")
    st.caption("Filter the current product catalogue and inspect stock position against demand-based reorder points.")
    filters1, filters2, filters3 = st.columns(3)
    with filters1:
        category_options = ["All"] + sorted(inspected["category"].dropna().astype(str).unique().tolist())
        category = st.selectbox("Category", category_options)
    with filters2:
        status_options = ["All"] + sorted(inspected["stock_status"].dropna().astype(str).unique().tolist())
        status = st.selectbox("Stock status", status_options)
    with filters3:
        search = st.text_input("Search product", placeholder="Product name or ID")
    view = inspected.copy()
    if category != "All":
        view = view[view["category"] == category]
    if status != "All":
        view = view[view["stock_status"] == status]
    if search:
        view = view[view["product_name"].str.contains(search, case=False, na=False) | view["product_id"].str.contains(search, case=False, na=False)]
    columns = ["product_id", "product_name", "category", "supplier_id", "current_stock", "on_order", "calculated_reorder_point", "max_stock", "avg_daily_demand", "days_of_cover", "sales_trend", "stock_status", "unit_cost", "inventory_value"]
    show_df(view[columns], height=520)
    st.download_button("Download filtered inventory CSV", export_csv(view), file_name="inventory_filtered.csv", mime="text/csv")

    st.subheader("Product detail")
    selected = st.selectbox("Choose a product", inspected["product_id"].tolist(), format_func=lambda pid: f"{pid} — {inspected.loc[inspected['product_id'] == pid, 'product_name'].iloc[0]}")
    row = inspected[inspected["product_id"] == selected].iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("On-hand stock", int(row["current_stock"]))
    c2.metric("Inventory position", int(row["inventory_position"]))
    c3.metric("Reorder point", f"{row['calculated_reorder_point']:.1f}")
    c4.metric("Days of cover", "n/a" if pd.isna(row["days_of_cover"]) else f"{row['days_of_cover']:.1f} days")
    selected_sales = sales[sales["product_id"].astype(str) == str(selected)].copy()
    if not selected_sales.empty:
        daily = selected_sales.groupby("date", as_index=False)["units_sold"].sum().sort_values("date").tail(60)
        st.line_chart(daily.set_index("date"), height=220)


# DEMAND & ANALYTICS — v1.5
elif page == "Demand & Analytics":
    st.title("Demand Forecasting & Inventory Analytics")
    st.caption("Compare local forecast models, backtest their recent accuracy, quantify stockout risk and review inventory economics.")

    forecast_agent = ForecastingAgent()
    settings1, settings2, settings3 = st.columns(3)
    with settings1:
        service_level = st.selectbox("Target service level", [90, 95, 98], index=1, format_func=lambda x: f"{x}%")
    with settings2:
        ordering_cost = st.number_input("Assumed order cost per PO (₹)", min_value=0.0, max_value=100000.0, value=500.0, step=100.0)
    with settings3:
        holding_rate_pct = st.number_input("Annual holding-cost rate (%)", min_value=1.0, max_value=100.0, value=20.0, step=1.0)

    with st.spinner("Comparing forecast models and calculating portfolio analytics..."):
        portfolio, forecast_details = forecast_agent.portfolio_analytics(
            inventory, sales, service_level=int(service_level),
            ordering_cost=float(ordering_cost), annual_holding_rate=float(holding_rate_pct) / 100.0,
        )

    if portfolio.empty:
        st.warning("No products are available for analytics.")
    else:
        valid_wape = pd.to_numeric(portfolio["backtest_wape_pct"], errors="coerce").dropna()
        high_risk_count = int((portfolio["stockout_risk"] == "HIGH").sum())
        a_value = float(portfolio.loc[portfolio["abc_class"] == "A", "sales_revenue_90d"].sum())
        total_sales_value = float(portfolio["sales_revenue_90d"].sum())
        a_share = (a_value / total_sales_value * 100.0) if total_sales_value > 0 else 0.0
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Products analysed", f"{len(portfolio):,}")
        k2.metric("Median backtest WAPE", f"{valid_wape.median():.1f}%" if not valid_wape.empty else "N/A")
        k3.metric("High stockout risk", high_risk_count)
        k4.metric("A-class sales share", f"{a_share:.1f}%")
        k5.metric("Products with history", int((portfolio["history_days"] > 0).sum()))

        tab_forecast, tab_portfolio, tab_economics = st.tabs(["Forecast & Accuracy", "Portfolio Analytics", "Reorder Economics"])

        with tab_forecast:
            st.subheader("Product-level forecast")
            fc1, fc2 = st.columns([2, 1])
            with fc1:
                selected_pid = st.selectbox(
                    "Select product", inventory["product_id"].astype(str).tolist(),
                    format_func=lambda pid: f"{pid} — {inventory.loc[inventory['product_id'].astype(str) == pid, 'product_name'].iloc[0]}",
                    key="v15_forecast_product",
                )
            with fc2:
                selected_horizon = st.selectbox("Forecast horizon", [7, 30, 60, 90], index=1, format_func=lambda x: f"Next {x} days", key="v15_forecast_horizon")

            detail = forecast_details[selected_pid]
            product_row = inventory[inventory["product_id"].astype(str) == selected_pid].iloc[0]
            horizon_units = float(detail.get(f"forecast_{selected_horizon}d", 0.0))
            residual_std = float(detail.get("residual_std_daily", 0.0))
            horizon_uncertainty = 1.645 * residual_std * (max(1, selected_horizon) ** 0.5)
            lower_bound = max(0.0, horizon_units - horizon_uncertainty)
            upper_bound = horizon_units + horizon_uncertainty

            m1, m2, m3, m4 = st.columns(4)
            m1.metric(f"Forecast demand · {selected_horizon}d", f"{horizon_units:,.1f} units", help="Point forecast from the model selected by recent holdout backtesting.")
            m2.metric("Lead-time demand", f"{detail['forecast_lead_time_demand']:,.1f} units", help=f"Forecast demand over the supplier's {int(product_row['lead_time_days'])}-day lead time.")
            m3.metric("Stockout probability", f"{detail['stockout_probability_pct']:.1f}%", help="Indicative normal-approximation estimate using recent daily demand variability and on-hand plus on-order stock.")
            m4.metric("Selected model", detail["forecast_model"])
            st.caption(
                f"History: {detail['history_start'] or 'N/A'} to {detail['history_end'] or 'N/A'} · "
                f"{detail['history_days']} calendar days · demand trend: {detail['trend']} · "
                f"{selected_horizon}-day 90% planning band: {lower_bound:,.1f}–{upper_bound:,.1f} units."
            )

            history_product = sales[sales["product_id"].astype(str) == selected_pid].copy()
            chart_frame = pd.DataFrame(columns=["date", "Actual sales", "Forecast"])
            if not history_product.empty:
                history_product["date"] = pd.to_datetime(history_product["date"], errors="coerce", utc=True).dt.tz_convert(None).dt.normalize()
                daily_actual = history_product.groupby("date")["units_sold"].sum().sort_index()
                end_date = daily_actual.index.max()
                start_date = max(daily_actual.index.min(), end_date - pd.Timedelta(days=59))
                daily_actual = daily_actual.reindex(pd.date_range(start_date, end_date, freq="D"), fill_value=0.0)
                historical_chart = pd.DataFrame({"date": daily_actual.index, "Actual sales": daily_actual.values, "Forecast": float("nan")})
            else:
                historical_chart = pd.DataFrame(columns=["date", "Actual sales", "Forecast"])
            future_points = pd.DataFrame(detail.get("forecast_points", [])[:selected_horizon])
            if not future_points.empty:
                future_points["date"] = pd.to_datetime(future_points["date"], errors="coerce")
                future_chart = pd.DataFrame({"date": future_points["date"], "Actual sales": float("nan"), "Forecast": future_points["forecast_units"]})
            else:
                future_chart = pd.DataFrame(columns=["date", "Actual sales", "Forecast"])
            chart_frame = pd.concat([historical_chart, future_chart], ignore_index=True)
            if not chart_frame.empty:
                st.line_chart(chart_frame.set_index("date"), height=300)
            else:
                st.info("No dated sales or forecast points are available for this product.")

            st.subheader("Forecast model backtest")
            model_metrics = detail.get("model_metrics", {})
            if model_metrics:
                metrics_rows = []
                for model_name, score in model_metrics.items():
                    metrics_rows.append({
                        "Model": model_name,
                        "Test days": score.get("test_days", 0),
                        "MAE (units/day)": score.get("mae"),
                        "WAPE (%)": score.get("wape_pct"),
                        "Bias (units/day)": score.get("bias_units_per_day"),
                        "Bias (%)": score.get("bias_pct"),
                        "Selected": "YES" if model_name == detail["forecast_model"] else "",
                    })
                metrics_df = pd.DataFrame(metrics_rows).sort_values("WAPE (%)", na_position="last")
                show_df(metrics_df, height=220)
                st.caption("WAPE = sum of absolute forecast errors ÷ sum of actual demand. Lower is better. Positive bias means the model over-forecast the holdout period.")
            else:
                st.info("There is not enough history for a holdout backtest. The weighted moving-average fallback is used.")

            st.subheader("Portfolio forecast summary")
            summary_cols = ["product_id", "product_name", "forecast_model", "forecast_7d", "forecast_30d", "forecast_60d", "forecast_90d", "backtest_wape_pct", "stockout_probability_pct", "stockout_risk"]
            show_df(portfolio[summary_cols].sort_values("stockout_probability_pct", ascending=False), height=350)
            st.download_button("Download forecast portfolio CSV", export_csv(portfolio), "stockpilot_v15_forecast_portfolio.csv", "text/csv")

        with tab_portfolio:
            st.subheader("ABC inventory classification")
            st.write("Products are classified by trailing-90-day sales revenue using cumulative contribution: A = the first 80%, B = the next 15% (up to 95%), and C = the remainder plus zero-sales items. The product that crosses a threshold stays in the band it started in.")
            abc_summary = portfolio.groupby("abc_class", as_index=False).agg(
                Products=("product_id", "count"),
                Sales_Revenue_90d=("sales_revenue_90d", "sum"),
                Inventory_Value=("inventory_value", "sum"),
            )
            st.bar_chart(abc_summary.set_index("abc_class")[["Sales_Revenue_90d"]], height=230)
            pcols = ["product_id", "product_name", "abc_class", "sales_units_90d", "sales_revenue_90d", "sales_value_share_pct", "inventory_value"]
            show_df(portfolio[pcols].sort_values(["abc_class", "sales_revenue_90d"], ascending=[True, False]), height=400)

            st.subheader("Inventory efficiency")
            efficiency_cols = ["product_id", "product_name", "days_of_inventory", "inventory_turnover_90d", "annualized_inventory_turnover", "gross_margin_90d", "gross_margin_to_stock_value", "stockout_risk"]
            show_df(portfolio[efficiency_cols].sort_values("annualized_inventory_turnover", ascending=False, na_position="last"), height=380)
            st.caption("Turnover uses current on-hand inventory value as a proxy for average inventory because historical stock snapshots are not available. Annualized turnover extrapolates the trailing-90-day estimate.")
            st.download_button("Download ABC & efficiency CSV", export_csv(portfolio[pcols + efficiency_cols[2:]]), "stockpilot_v15_abc_efficiency.csv", "text/csv")

        with tab_economics:
            st.subheader("Economic order quantity and safety-stock planning")
            st.info(
                f"Planning assumptions: order cost ₹{ordering_cost:,.0f} per PO; annual holding cost {holding_rate_pct:.1f}% of unit cost; "
                f"target service level {service_level}%. These are editable assumptions, not supplier quotations or accounting inputs."
            )
            econ_cols = ["product_id", "product_name", "annualized_demand_units", "eoq_units", "current_safety_stock", "optimized_safety_stock", "lead_time_days", "optimized_reorder_point", "stockout_probability_pct", "replenishment_signal", "optimized_order_qty"]
            show_df(portfolio[econ_cols].sort_values(["stockout_probability_pct", "optimized_reorder_point"], ascending=[False, False]), height=440)
            st.download_button("Download reorder economics CSV", export_csv(portfolio[econ_cols]), "stockpilot_v15_reorder_economics.csv", "text/csv")

            st.subheader("Methodology and limitations")
            st.markdown("""
            - **Forecast candidates:** 30-day moving average, weighted moving average (7/30/90-day windows), trend-adjusted model and weekday-seasonal model.
            - **Model selection:** candidates are tested against the most recent 14 days (or 7 days for shorter histories); the lowest-WAPE model is selected. Weekday seasonality is only considered with sufficient history.
            - **Stockout probability:** indicative normal approximation from recent demand variability; it is a planning signal, not a guarantee.
            - **ABC:** based on trailing-90-day sales revenue, not profit.
            - **Inventory turnover:** estimated using current on-hand value as a proxy for average inventory.
            - **EOQ:** assumes steady annual demand, fixed order cost and annual holding cost; review assumptions before using in purchasing.
            - **Safety stock:** calculated from recent daily demand variability, supplier lead time and selected service-level z-score.
            """)

        # One-click management workbook for sharing/reviewing the analysis.
        workbook = BytesIO()
        with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
            portfolio.to_excel(writer, index=False, sheet_name="Forecast Portfolio")
            portfolio[["product_id", "product_name", "abc_class", "sales_units_90d", "sales_revenue_90d", "sales_value_share_pct", "inventory_value"]].to_excel(writer, index=False, sheet_name="ABC Analysis")
            portfolio[["product_id", "product_name", "eoq_units", "optimized_safety_stock", "optimized_reorder_point", "stockout_probability_pct", "replenishment_signal"]].to_excel(writer, index=False, sheet_name="Reorder Economics")
        st.download_button("Download complete management analytics workbook (Excel)", workbook.getvalue(), "stockpilot_v15_management_analytics.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")


# AGENT CENTER
elif page == "Agent Center":
    st.title("AI Agent Workspace")
    st.caption("The coordinator routes requests to specialist inventory agents. Analysis runs on the StockPilot server; no external AI API or paid model credits are required.")
    st.success("Local agent network online · Inventory · Forecasting · Reorder · Supplier · Optimization")
    st.info("This version uses explainable rules and Python data tools rather than a cloud LLM. It can monitor, analyse, recommend, create draft POs and log actions without external AI calls.")

    with st.expander("Example questions", expanded=True):
        st.markdown("- Which products need immediate reordering?\n- Which products may stock out before the supplier can deliver?\n- Compare forecast models and accuracy for P102.\n- Forecast demand for P102 and estimate stockout probability.\n- Which inventory items have the highest ABC priority?\n- Which supplier has the highest delivery risk?\n- Create a draft purchase order for 50 units of P102 because stock is below its reorder point.")

    for message in st.session_state.chat_history[-10:]:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message.get("agents"):
                st.caption("Agents activated: " + " · ".join(message["agents"]))
            if message.get("tools"):
                st.caption("Tools executed: " + ", ".join(message["tools"]))

    question = st.chat_input("Ask StockPilot about your inventory...")
    if question:
        st.session_state.chat_history.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            with st.spinner("Coordinating specialist agents and analysing your data..."):
                result = answer_locally(question, inventory, sales, suppliers, DB_PATH)
                answer = result.answer
                tools_used = result.tools_used
                agents_used = result.agents_used
            st.markdown(answer)
            if agents_used:
                st.caption("Agents activated: " + " · ".join(agents_used))
            if tools_used:
                st.caption("Tools executed: " + ", ".join(tools_used))
        st.session_state.chat_history.append({"role": "assistant", "content": answer, "tools": tools_used, "agents": agents_used})

    st.divider()
    st.subheader("Autonomous monitoring scan")
    st.write("The monitoring agents inspect every product, compare inventory position with calculated reorder points, flag excess/dead stock risks and rank supplier risk.")
    if st.button("Run full multi-agent scan", type="primary"):
        with st.spinner("Inventory, forecasting, supplier and decision agents are running..."):
            st.session_state.scan_results = scan_data()
        st.success("Scan completed. Findings have been written to the activity log.")
    alerts = st.session_state.scan_results.get("alerts", [])
    if alerts:
        for alert in alerts:
            text = f"**{alert['product_name']} ({alert['product_id']})** — {alert['message']}"
            if alert["severity"] == "CRITICAL": st.error(text)
            elif alert["severity"] == "WARNING": st.warning(text)
            else: st.info(text)


# AUTONOMOUS MONITORING
elif page == "Autonomous Monitoring":
    if SHOWCASE_MODE:
        st.title("Autonomous Inventory Monitoring")
        st.caption("Run on-demand multi-agent scans in this public showcase.")
        st.warning("Recurring background schedules are disabled in the free showcase. Streamlit Community Cloud can hibernate inactive apps, and a temporary demo session is not a reliable always-on worker. Use Run one demo scan now to explore the monitoring agents.")
        st.info("Optional auto-replenishment can create temporary internal purchase-order drafts for urgent items. Drafts remain in your browser session only and always require human approval. No supplier is contacted and no payment is made.")
        auto_enabled = st.checkbox(
            "Also create demo purchase-order drafts for eligible URGENT REORDER items",
            value=False,
            help="One-time demo only. Drafts are temporary and isolated to this browser session.",
        )
        b1, b2, b3 = st.columns(3)
        with b1:
            max_line_value = st.number_input("Maximum value per draft (₹)", min_value=500.0, max_value=1_000_000.0, value=10_000.0, step=500.0)
        with b2:
            max_cycle_value = st.number_input("Maximum total draft value per scan (₹)", min_value=500.0, max_value=2_000_000.0, value=25_000.0, step=1_000.0)
        with b3:
            max_drafts_per_cycle = st.number_input("Maximum drafts per scan", min_value=1, max_value=10, value=3, step=1)
        auto_config = {
            "enabled": bool(auto_enabled),
            "max_line_value": float(max_line_value),
            "max_cycle_value": float(max_cycle_value),
            "max_drafts_per_cycle": int(max_drafts_per_cycle),
            "max_open_drafts": 3,
            "max_open_value": 25_000.0,
            "rejected_cooldown_days": 7,
        }
        if st.button("Run one demo scan now", type="primary", use_container_width=True):
            try:
                demo_monitor = MonitorService(DB_PATH)
                with st.spinner("Running inventory, reorder, supplier and optimization agents..."):
                    st.session_state.scan_results = demo_monitor.scan_once(
                        inventory, sales, suppliers, auto_replenishment_config=auto_config
                    )
                st.success("Demo scan completed. Results and any eligible draft POs are saved temporarily in your session.")
                st.rerun()
            except Exception as exc:
                st.error(f"Demo scan failed: {type(exc).__name__}: {exc}")
        latest = get_latest_monitor_run(DB_PATH)
        if latest:
            st.subheader("Latest scan findings")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Products scanned", int(latest.get("products_scanned", 0)))
            m2.metric("Critical alerts", int(latest.get("critical_alerts", 0)))
            m3.metric("Warnings", int(latest.get("warning_alerts", 0)))
            m4.metric("Information alerts", int(latest.get("info_alerts", 0)))
            alert_rows = latest.get("alerts", [])
            if alert_rows:
                show_df(pd.DataFrame(alert_rows), height=270)
            auto_rows = latest.get("auto_replenishment", [])
            if auto_rows:
                st.subheader("Temporary autonomous draft decisions")
                show_df(pd.DataFrame(auto_rows), height=240)
        st.subheader("This session's monitoring history")
        run_history = list_monitor_runs(DB_PATH, limit=50)
        if run_history.empty:
            st.caption("No demo scans have been run in this browser session yet.")
        else:
            history_columns = ["run_id", "started_at", "completed_at", "status", "products_scanned", "critical_alerts", "warning_alerts", "info_alerts", "error_message"]
            show_df(run_history[history_columns], height=240)
    else:
        st.title("Autonomous Inventory Monitoring")
        st.caption("Schedule recurring scans while the StockPilot server process is running.")
        st.info(
            "The monitoring worker repeatedly runs the inventory, forecasting, reorder, supplier and "
            "optimization checks. Optional autonomous replenishment can create INTERNAL purchase-order "
            "drafts for urgent items only. Drafts always require human approval; this application never "
            "contacts suppliers, sends orders or spends money."
        )
        st.subheader("Autonomous replenishment")
        auto_enabled = st.checkbox(
            "Enable automatic purchase-order draft creation for URGENT REORDER items",
            value=False,
            help="Disabled by default. When enabled, each monitoring cycle may create limited internal drafts for urgent products only.",
        )
        budget_col1, budget_col2, budget_col3, budget_col4, budget_col5 = st.columns(5)
        with budget_col1:
            max_line_value = st.number_input(
                "Maximum value per draft (₹)", min_value=500.0, max_value=1_000_000.0,
                value=10_000.0, step=500.0,
            )
        with budget_col2:
            max_cycle_value = st.number_input(
                "Maximum total draft value per scan (₹)", min_value=500.0, max_value=2_000_000.0,
                value=25_000.0, step=1_000.0,
            )
        with budget_col3:
            max_drafts_per_cycle = st.number_input(
                "Maximum drafts per scan", min_value=1, max_value=10, value=3, step=1,
            )
        with budget_col4:
            max_open_drafts = st.number_input(
                "Maximum outstanding auto drafts", min_value=1, max_value=20, value=3, step=1,
            )
        with budget_col5:
            max_open_value = st.number_input(
                "Maximum outstanding auto value (₹)", min_value=500.0, max_value=2_000_000.0,
                value=25_000.0, step=1_000.0,
            )
        st.caption(
            "Safety rules: urgent items only; each quantity is capped at the product's maximum-stock level; "
            "per-order, per-scan, outstanding-draft count and outstanding-value limits apply; existing PENDING_APPROVAL/APPROVED POs block duplicates; "
            "recently rejected products have a 7-day cooldown. Approved drafts remain open until a receipt/closure workflow exists."
        )
        auto_config = {
            "enabled": bool(auto_enabled),
            "max_line_value": float(max_line_value),
            "max_cycle_value": float(max_cycle_value),
            "max_drafts_per_cycle": int(max_drafts_per_cycle),
            "max_open_drafts": int(max_open_drafts),
            "max_open_value": float(max_open_value),
            "rejected_cooldown_days": 7,
        }

        running = monitor_service.is_running()
        latest = get_latest_monitor_run(DB_PATH)
        status_col, interval_col, last_col, auto_status_col = st.columns(4)
        active_auto_config = monitor_service.auto_replenishment_config()
        status_col.metric("Monitoring status", "RUNNING" if running else "STOPPED")
        interval_col.metric(
            "Scan interval",
            f"{monitor_service.interval_seconds() // 60} min" if running else "Not scheduled",
        )
        last_col.metric(
            "Last scan",
            latest["completed_at"].split("T")[-1] if latest and latest.get("completed_at") else "Never",
        )
        auto_status_col.metric(
            "Auto draft engine",
            "ON" if running and active_auto_config.get("enabled", False) else "OFF",
        )

        st.subheader("Schedule")
        interval_minutes = st.selectbox(
            "Run a full scan every",
            [1, 5, 15, 30, 60, 120],
            index=4,
            format_func=lambda value: f"{value} minute" if value == 1 else f"{value} minutes",
            help="The first scan starts immediately. Later scans repeat at the selected interval.",
        )
        start_col, stop_col, scan_col = st.columns(3)
        with start_col:
            if st.button("Start / Update Monitoring", type="primary", use_container_width=True):
                try:
                    created = monitor_service.start(
                        inventory, sales, suppliers, interval_minutes,
                        auto_replenishment_config=auto_config,
                    )
                    st.success(
                        "Automatic monitoring started. The first scan runs immediately."
                        if created else
                        "Monitoring settings and the active dataset snapshot have been updated."
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not start monitoring: {exc}")
        with stop_col:
            if st.button("Stop Monitoring", disabled=not running, use_container_width=True):
                stopped = monitor_service.stop()
                st.success("Monitoring stopped." if stopped else "Stop requested; the current scan is finishing.")
                st.rerun()
        with scan_col:
            if st.button("Run One Scan Now", use_container_width=True):
                try:
                    with st.spinner("Running all monitoring agents..."):
                        st.session_state.scan_results = monitor_service.scan_once(
                            inventory, sales, suppliers, auto_replenishment_config=auto_config,
                        )
                    st.success("One-time scan completed and saved to monitoring history.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Scan failed: {exc}")

        if running:
            st.success(
                "Monitoring is active in the StockPilot server process. The worker continues while "
                "the hosted service instance is running. A service restart or redeploy stops the worker; "
                "start monitoring again after deployment maintenance."
            )
            st.caption(
                "The worker uses a copy of the dataset that was active when monitoring was started. "
                "After uploading new data, select Start / Update Monitoring again to refresh that copy."
            )
        else:
            st.warning(
                "Monitoring is stopped. Start it here to run recurring scans. Stopping or restarting "
                "the StockPilot server ends the in-process monitoring worker."
            )

        last_error = monitor_service.last_error()
        if last_error:
            st.error(f"Most recent monitoring error: {last_error}")

        st.subheader("Latest scan findings")
        if not latest:
            st.info("No scheduled monitoring runs have been recorded yet. Start monitoring or run a one-time scan.")
        elif latest.get("status") == "FAILED":
            st.error(f"Last scan failed: {latest.get('error_message', 'Unknown error')}")
        else:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Products scanned", int(latest.get("products_scanned", 0)))
            m2.metric("Critical alerts", int(latest.get("critical_alerts", 0)))
            m3.metric("Warnings", int(latest.get("warning_alerts", 0)))
            m4.metric("Information alerts", int(latest.get("info_alerts", 0)))
            alert_rows = latest.get("alerts", [])
            if alert_rows:
                show_df(pd.DataFrame(alert_rows), height=270)
            else:
                st.success("The latest scan found no alerts.")

            st.subheader("Autonomous replenishment decisions")
            auto_rows = latest.get("auto_replenishment", [])
            if auto_rows:
                auto_df = pd.DataFrame(auto_rows)
                created_rows = auto_df[auto_df["status"] == "DRAFT_CREATED"] if "status" in auto_df else pd.DataFrame()
                if not created_rows.empty:
                    total_auto_value = float(created_rows["estimated_value"].sum())
                    st.success(
                        f"Created {len(created_rows)} internal purchase-order draft(s) "
                        f"totalling {fmt_inr(total_auto_value)}. All are awaiting human approval."
                    )
                show_df(auto_df, height=260)
            else:
                st.caption("No automatic purchase-order drafts were created in this scan. Auto replenishment may be disabled, or no eligible urgent items passed the guardrails.")

        st.subheader("Monitoring history")
        run_history = list_monitor_runs(DB_PATH, limit=50)
        if run_history.empty:
            st.caption("No monitoring history yet.")
        else:
            history_columns = [
                "run_id", "started_at", "completed_at", "status", "products_scanned",
                "critical_alerts", "warning_alerts", "info_alerts", "error_message",
            ]
            show_df(run_history[history_columns], height=260)
            st.download_button(
                "Download monitoring history CSV",
                export_csv(run_history.drop(columns=["alerts_json", "auto_replenishment_json"], errors="ignore")),
                "stockpilot_monitoring_history.csv",
                "text/csv",
            )


# REORDER & PURCHASE ORDERS
elif page == "Reorder & Purchase Orders":
    st.title("Replenishment & Purchase Orders")
    st.caption("Manage the complete internal purchase-order lifecycle: approval, order placement record, partial/full goods receipt and closure.")
    counts = recommendations["urgency"].value_counts()
    a, b, c, d = st.columns(4)
    a.metric("Urgent reorder", int(counts.get("URGENT REORDER", 0)))
    b.metric("Reorder soon", int(counts.get("REORDER SOON", 0)))
    c.metric("Monitor", int(counts.get("MONITOR", 0)))
    d.metric("No action", int(counts.get("NO ACTION", 0)))
    st.subheader("Reorder decision queue")
    show_df(recommendations, height=330)
    st.caption("Suggested quantities are baseline recommendations. Check demand, supplier terms, available cash and business policy before approving any purchase.")

    st.subheader("Create a draft purchase order")
    options = recommendations[recommendations["recommended_order_qty"] > 0]
    if options.empty:
        st.info("No products currently have a positive recommended order quantity.")
    else:
        with st.form("draft_po_form"):
            selected_pid = st.selectbox("Product", options["product_id"].tolist(), format_func=lambda pid: f"{pid} — {options.loc[options['product_id'] == pid, 'product_name'].iloc[0]}")
            selected_rec = options[options["product_id"] == selected_pid].iloc[0]
            default_qty = int(selected_rec["recommended_order_qty"])
            qty = st.number_input("Quantity", min_value=1, max_value=100000, value=max(1, default_qty), step=1)
            reason = st.text_area("Reason for draft", value=str(selected_rec["reason"]))
            submitted = st.form_submit_button("Create draft PO", type="primary")
            if submitted:
                product = inventory[inventory["product_id"].astype(str) == str(selected_pid)].iloc[0].to_dict()
                created = create_purchase_order_draft(DB_PATH, product, int(qty), reason)
                st.success(f"Draft PO #{created['po_id']} created for {qty} units ({fmt_inr(created['estimated_value'])}). It is awaiting human review; nothing has been ordered.")
                st.rerun()

    pos = list_purchase_orders(DB_PATH)
    receipts = list_purchase_order_receipts(DB_PATH)
    st.subheader("Purchase orders")
    if pos.empty:
        st.info("No purchase orders have been created yet.")
    else:
        display_columns = ["po_id", "created_at", "product_id", "product_name", "supplier_id", "quantity",
                           "estimated_value", "status", "source", "fulfillment_status", "ordered_at",
                           "expected_delivery_date", "received_completed_at", "closed_at"]
        display_columns = [column for column in display_columns if column in pos.columns]
        show_df(pos[display_columns], height=260)

        st.subheader("Human approval queue")
        pending = pos[pos["status"] == "PENDING_APPROVAL"]
        if pending.empty:
            st.caption("There are no purchase orders awaiting approval.")
        for po in pending.to_dict("records"):
            with st.container(border=True):
                left, approve_col, reject_col = st.columns([5, 1, 1])
                left.markdown(
                    f"**PO #{po['po_id']} · {po['product_name']}**  \n"
                    f"{int(po['quantity'])} units · estimated {fmt_inr(po['estimated_value'])} · "
                    f"supplier {po['supplier_id']} · source {po.get('source', 'MANUAL')}"
                )
                if approve_col.button("Approve", key=f"approve_{po['po_id']}", type="primary"):
                    update_purchase_order_status(DB_PATH, int(po["po_id"]), "APPROVED")
                    st.success(f"PO #{po['po_id']} approved internally. It has not been sent to the supplier.")
                    st.rerun()
                if reject_col.button("Reject", key=f"reject_{po['po_id']}"):
                    update_purchase_order_status(DB_PATH, int(po["po_id"]), "REJECTED")
                    st.warning(f"PO #{po['po_id']} rejected.")
                    st.rerun()

        st.warning("Approval is an internal decision only. StockPilot does not email suppliers, call supplier APIs, transmit purchase orders or make payments.")

        st.subheader("Order placement and goods receipt")
        st.info("Only use 'Record order placed' after you have actually placed the approved order outside StockPilot. The button records the event and expected date; it does not send anything to a supplier.")
        for po in pos.to_dict("records"):
            po_id = int(po["po_id"])
            fulfillment = str(po.get("fulfillment_status", "NOT_ORDERED"))
            po_received = int(receipts.loc[receipts["po_id"] == po_id, "quantity_received"].sum()) if not receipts.empty else 0
            remaining = max(0, int(po["quantity"]) - po_received)
            with st.expander(
                f"PO #{po_id} · {po['product_name']} · Approval: {po['status']} · Fulfilment: {fulfillment}",
                expanded=fulfillment in {"ORDERED", "PARTIALLY_RECEIVED", "RECEIVED"},
            ):
                st.write(f"Ordered quantity: **{int(po['quantity'])}** · Received: **{po_received}** · Remaining: **{remaining}**")
                if po["status"] != "APPROVED":
                    st.caption("Approve this purchase order before recording supplier placement or goods receipt.")
                elif fulfillment == "NOT_ORDERED":
                    product_match = inventory[inventory["product_id"].astype(str) == str(po["product_id"])]
                    lead_days = int(product_match.iloc[0]["lead_time_days"]) if not product_match.empty else 7
                    with st.form(f"record_order_placed_{po_id}"):
                        order_date = st.date_input("Date order was actually placed", value=date.today(), key=f"ordered_date_{po_id}")
                        expected_date = st.date_input("Expected delivery date", value=date.today() + timedelta(days=max(1, lead_days)), key=f"expected_date_{po_id}")
                        order_ref = st.text_input("Supplier order/reference number (optional)", key=f"order_ref_{po_id}")
                        mark_placed = st.form_submit_button("Record order placed with supplier")
                        if mark_placed:
                            try:
                                mark_purchase_order_ordered(DB_PATH, po_id, order_date.isoformat(), expected_date.isoformat(), order_ref)
                                refresh_inventory_after_movement()
                                st.success(f"PO #{po_id} recorded as ordered. {int(po['quantity'])} units have been added to on-order inventory.")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Could not record order placement: {exc}")
                elif fulfillment in {"ORDERED", "PARTIALLY_RECEIVED"} and remaining > 0:
                    estimated_unit_cost = float(po["estimated_value"]) / max(1, int(po["quantity"]))
                    with st.form(f"record_receipt_{po_id}"):
                        received_qty = st.number_input("Quantity received in this delivery", min_value=1, max_value=remaining, value=remaining, step=1, key=f"received_qty_{po_id}")
                        received_date = st.date_input("Actual goods receipt date", value=date.today(), key=f"received_date_{po_id}")
                        actual_unit_cost = st.number_input("Unit cost (₹)", min_value=0.0, value=round(estimated_unit_cost, 2), step=1.0, key=f"receipt_unit_cost_{po_id}")
                        receipt_ref = st.text_input("Delivery challan / receipt reference (optional)", key=f"receipt_ref_{po_id}")
                        receipt_notes = st.text_area("Condition / discrepancy notes (optional)", key=f"receipt_notes_{po_id}")
                        save_receipt = st.form_submit_button("Record goods receipt", type="primary")
                        if save_receipt:
                            try:
                                outcome = record_goods_receipt(
                                    DB_PATH, po_id, int(received_qty), received_date.isoformat(),
                                    float(actual_unit_cost), receipt_ref, receipt_notes,
                                )
                                refresh_inventory_after_movement()
                                st.success(
                                    f"Receipt #{outcome['receipt_id']} saved: {outcome['quantity_received']} unit(s). "
                                    f"On-hand stock is now {outcome['current_stock']:g}; on-order is {outcome['on_order']:g}. "
                                    f"PO status: {outcome['fulfillment_status']}."
                                )
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Could not record goods receipt: {exc}")
                elif fulfillment == "RECEIVED":
                    st.success("The full ordered quantity has been received. Close the purchase order after checking all delivery paperwork.")
                    if st.button(f"Close completed PO #{po_id}", key=f"close_po_{po_id}", type="primary"):
                        try:
                            close_purchase_order(DB_PATH, po_id)
                            st.success(f"PO #{po_id} closed.")
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Could not close purchase order: {exc}")
                elif fulfillment == "CLOSED":
                    st.success("Purchase order is fully received and closed.")
                elif fulfillment == "CANCELLED":
                    st.warning("Purchase order is cancelled.")
                if not receipts.empty:
                    po_receipts = receipts[receipts["po_id"] == po_id]
                    if not po_receipts.empty:
                        st.caption("Goods receipt history for this PO")
                        show_df(po_receipts, height=150)

    st.subheader("All goods receipts")
    if receipts.empty:
        st.caption("No goods have been recorded as received yet.")
    else:
        show_df(receipts, height=220)
        st.download_button(
            "Download goods receipt history CSV", export_csv(receipts),
            "stockpilot_goods_receipts.csv", "text/csv",
        )


# SUPPLIERS & OPTIMIZATION
elif page == "Suppliers & Optimization":
    st.title("Supplier Intelligence & Inventory Optimization")
    st.caption("Identify supplier delivery risks and products that may be tying up working capital.")
    supplier_view = SupplierAgent().analyse(suppliers, inventory)
    opt_view = InventoryOptimizationAgent().analyse(inspected, sales)
    st.subheader("Supplier performance and risk")
    delivery_metrics = get_supplier_delivery_performance(DB_PATH)
    if not delivery_metrics.empty:
        supplier_view = supplier_view.merge(delivery_metrics, on="supplier_id", how="left")
    for column in ["completed_orders", "on_time_orders", "late_orders"]:
        if column in supplier_view.columns:
            supplier_view[column] = supplier_view[column].fillna(0).astype(int)
    supplier_columns = ["supplier_id", "supplier_name", "avg_lead_time_days", "on_time_rate",
                        "products_supplied", "inventory_units", "inventory_value", "risk_score", "risk_level"]
    supplier_columns += [c for c in ["completed_orders", "on_time_orders", "late_orders",
                                      "recorded_on_time_rate", "avg_actual_lead_time_days"]
                         if c in supplier_view.columns]
    show_df(supplier_view[supplier_columns], height=290)
    st.caption("The original on-time rate and average lead time come from the supplier dataset. Recorded delivery metrics are calculated from completed purchase orders with actual order and receipt dates; they remain blank until a supplier has at least one completed tracked order.")
    st.subheader("Inventory optimization opportunities")
    show_df(opt_view, height=380)
    issue_counts = opt_view["classification"].value_counts().rename_axis("Opportunity").reset_index(name="Products")
    st.subheader("Optimization flags")
    st.bar_chart(issue_counts.set_index("Opportunity"), height=220)


# DATA & SETTINGS
elif page == "Data & Settings":
    if SHOWCASE_MODE:
        st.title("Showcase Data & Settings")
        st.warning("This public showcase uses read-only synthetic sample datasets stored in the GitHub repository. Uploads and shared dataset editing are disabled so one visitor cannot change the experience for everyone else.")
        st.subheader("Sample dataset")
        d1, d2, d3 = st.columns(3)
        d1.metric("Products", len(inventory))
        d2.metric("Sales records", len(sales))
        d3.metric("Suppliers", len(suppliers))
        st.write(f"Sales history: {pd.to_datetime(sales['date']).min().date()} to {pd.to_datetime(sales['date']).max().date()}")
        st.download_button("Download sample inventory CSV", export_csv(inventory), "stockpilot_sample_inventory.csv", "text/csv")
        st.download_button("Download sample sales CSV", export_csv(sales), "stockpilot_sample_sales.csv", "text/csv")
        st.download_button("Download sample suppliers CSV", export_csv(suppliers), "stockpilot_sample_suppliers.csv", "text/csv")
        st.caption("Sample files are read from the repository. Demo transactions (purchase orders, receipts and stock movements) are isolated in a temporary per-session database and are not guaranteed to persist after a session ends or the app restarts.")
    else:
        st.title("Data Management & Settings")
        st.caption("Upload your inventory, sales and supplier data. CSV and Excel workbooks are supported.")
        if CLOUD_MODE:
            st.warning("Shared workspace: dataset uploads replace the active dataset for every signed-in user. Coordinate imports with other users before submitting.")
        st.info("Required inventory columns: product_id, product_name, category, supplier_id, current_stock, min_stock, max_stock, safety_stock, unit_cost, selling_price, lead_time_days. Optional: on_order, reorder_point. Sales columns: date, product_id, units_sold. Supplier columns: supplier_id, supplier_name, avg_lead_time_days, on_time_rate (0–1).")

        c1, c2, c3 = st.columns(3)
        with c1:
            st.download_button("Download inventory template", export_csv(inventory.head(0)), "inventory_template.csv", "text/csv", use_container_width=True)
        with c2:
            st.download_button("Download sales template", export_csv(sales.head(0)), "sales_template.csv", "text/csv", use_container_width=True)
        with c3:
            st.download_button("Download supplier template", export_csv(suppliers.head(0)), "suppliers_template.csv", "text/csv", use_container_width=True)

        with st.form("data_upload_form"):
            inv_file = st.file_uploader("Inventory file", type=["csv", "xlsx", "xls"], key="inventory_upload")
            sales_file = st.file_uploader("Sales history file", type=["csv", "xlsx", "xls"], key="sales_upload")
            supplier_file = st.file_uploader("Supplier file", type=["csv", "xlsx", "xls"], key="supplier_upload")
            apply_uploads = st.form_submit_button("Validate and load uploaded files", type="primary")
        if apply_uploads:
            try:
                new_inv = normalize_inventory(read_tabular_upload(inv_file, inv_file.name)) if inv_file else inventory.copy()
                new_sales = normalize_sales(read_tabular_upload(sales_file, sales_file.name)) if sales_file else sales.copy()
                new_suppliers = normalize_suppliers(read_tabular_upload(supplier_file, supplier_file.name)) if supplier_file else suppliers.copy()
                missing_suppliers = sorted(set(new_inv["supplier_id"]) - set(new_suppliers["supplier_id"]))
                if missing_suppliers:
                    st.warning("Some inventory supplier IDs are not present in the supplier file: " + ", ".join(missing_suppliers))
                unknown_products = sorted(set(new_sales["product_id"]) - set(new_inv["product_id"]))
                if unknown_products:
                    st.warning("Sales rows exist for product IDs not in inventory. They will be ignored by product-level forecasts: " + ", ".join(unknown_products[:10]))
                # In a hosted workspace, persist the active datasets so every signed-in
                # browser session sees the same inventory, sales and supplier inputs.
                save_shared_data(new_inv, new_sales, new_suppliers, SHARED_DATA_DIR)
                st.session_state.shared_data_fingerprint = shared_data_fingerprint(SHARED_DATA_DIR)
                # Importing a new inventory file is treated as a fresh stock-count baseline.
                replace_inventory_balances(DB_PATH, new_inv)
                new_inv = apply_inventory_balances(DB_PATH, new_inv)
                st.session_state.inventory_df = new_inv
                st.session_state.sales_df = new_sales
                st.session_state.suppliers_df = new_suppliers
                if monitor_service is not None and monitor_service.is_running():
                    monitor_service.update_data_snapshot(new_inv, new_sales, new_suppliers)
                st.session_state.pop("scan_results", None)
                log_action(DB_PATH, agent="Data Import", event_type="DATASET_UPDATED",
                           problem="User uploaded or refreshed inventory data.", recommendation="Run a new scan to refresh alerts and reorder recommendations.",
                           action=f"Loaded {len(new_inv)} products, {len(new_sales)} sales rows and {len(new_suppliers)} suppliers.",
                           approval_status="NOT_REQUIRED")
                st.success("Files validated and loaded successfully.")
                st.rerun()
            except Exception as exc:
                st.error(f"Upload failed: {exc}")

        st.subheader("Current dataset")
        d1, d2, d3 = st.columns(3)
        d1.metric("Products", len(inventory))
        d2.metric("Sales records", len(sales))
        d3.metric("Suppliers", len(suppliers))
        st.write(f"Sales history: {pd.to_datetime(sales['date']).min().date()} to {pd.to_datetime(sales['date']).max().date()}")
        st.caption("Inventory, sales and supplier datasets are shared through the server data folder. Stock balances, purchase orders, receipts, monitoring history and audit logs are stored in the persistent SQLite database.")

        if CLOUD_MODE:
            st.subheader("Cloud database backup")
            st.download_button(
                "Download a consistent database backup",
                data=database_backup_bytes(DB_PATH),
                file_name="stockpilot_inventory_ai_backup.db",
                mime="application/octet-stream",
                help="Downloads a consistent SQLite backup, including committed database journal data.",
            )
            with st.expander("Restore an existing StockPilot database (migration from your computer)"):
                st.warning("Use this once, before inviting other users. Restoring replaces the current cloud database. A backup of the current cloud database is created automatically. Stop local StockPilot first so its SQLite write-ahead log is fully checkpointed before selecting the file.")
                db_upload = st.file_uploader("Select your local inventory_ai.db", type=["db", "sqlite", "sqlite3"], key="cloud_db_restore_upload")
                confirm_restore = st.checkbox("I understand that the uploaded database will replace the current cloud database.", key="confirm_cloud_db_restore")
                if st.button("Validate and restore database", type="secondary", disabled=(db_upload is None or not confirm_restore)):
                    try:
                        if monitor_service is not None and monitor_service.is_running():
                            monitor_service.stop()
                        backup_path, restore_message = restore_database(DB_PATH, db_upload.getvalue())
                        if "restored successfully" not in restore_message.lower():
                            st.error(restore_message)
                        else:
                            init_db(DB_PATH)
                            ensure_v14_schema(DB_PATH)
                            for key in ["inventory_df", "sales_df", "suppliers_df", "shared_data_fingerprint", "scan_results"]:
                                st.session_state.pop(key, None)
                            st.success(restore_message)
                            if backup_path:
                                st.info(f"Previous cloud database backed up as: {backup_path.name}")
                            st.rerun()
                    except Exception as exc:
                        st.error(f"Database restore failed: {type(exc).__name__}: {exc}")


# ACTIVITY LOG
elif page == "Activity Log":
    st.title("Agent Activity & Audit Log")
    st.caption("A record of monitoring scans, tool calls, data imports, draft POs and human review decisions.")
    logs = list_action_log(DB_PATH, limit=500)
    if logs.empty:
        st.info("No actions logged yet.")
    else:
        filter_agent = st.selectbox("Agent", ["All"] + sorted(logs["agent"].dropna().unique().tolist()))
        filtered = logs if filter_agent == "All" else logs[logs["agent"] == filter_agent]
        show_df(filtered.drop(columns=["details_json"], errors="ignore"), height=520)
        st.download_button("Download audit log CSV", export_csv(filtered), "inventory_agent_audit_log.csv", "text/csv")

st.sidebar.caption("Built as a demonstrator. Forecasts, risk bands and inventory economics are estimates; review assumptions against actual business policy.")
