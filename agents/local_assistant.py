from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from agents.inventory_agent import inspect_inventory
from agents.optimization_agent import InventoryOptimizationAgent
from agents.reorder_agent import ReorderAgent
from agents.supplier_agent import SupplierAgent
from services.database import create_purchase_order_draft, log_action


@dataclass
class AgentResponse:
    answer: str
    tools_used: list[str]
    agents_used: list[str]


class LocalAgentOrchestrator:
    """A no-API, rule-driven agent orchestrator for inventory operations.

    It classifies user intent, calls the relevant specialist agent/tool, and logs
    the completed workflow. It is deliberately deterministic and explainable;
    it does not use an LLM or send data to an external service.
    """

    name = "Local Agent Orchestrator"

    def __init__(self, inventory: pd.DataFrame, sales: pd.DataFrame,
                 suppliers: pd.DataFrame, db_path=None):
        self.inventory = inventory
        self.sales = sales
        self.suppliers = suppliers
        self.db_path = db_path
        self.tools_used: list[str] = []
        self.agents_used: list[str] = []

    def _record_tool(self, tool: str, agent: str) -> None:
        self.tools_used.append(tool)
        if agent not in self.agents_used:
            self.agents_used.append(agent)

    def _product_row(self, identifier: str) -> dict[str, Any] | None:
        key = str(identifier).strip().lower()
        matches = self.inventory[
            (self.inventory["product_id"].astype(str).str.lower() == key)
            | (self.inventory["product_name"].astype(str).str.lower() == key)
        ]
        return None if matches.empty else matches.iloc[0].to_dict()

    def _find_product_in_question(self, question: str) -> dict[str, Any] | None:
        upper = question.upper()
        ids = re.findall(r"\b[A-Z]{1,5}\d{2,}\b", upper)
        for product_id in ids:
            row = self._product_row(product_id)
            if row:
                return row
        lower = question.lower()
        # Prefer longer product names to avoid partial-name collisions.
        for row in sorted(self.inventory.to_dict("records"),
                          key=lambda item: len(str(item["product_name"])), reverse=True):
            name = str(row["product_name"]).lower()
            if name in lower:
                return row
        return None

    def _summary(self) -> str:
        inspected = inspect_inventory(self.inventory, self.sales)
        low = int(inspected["stock_status"].isin(["LOW STOCK", "REORDER NOW"]).sum())
        out = int((inspected["stock_status"] == "OUT OF STOCK").sum())
        over = int((inspected["stock_status"] == "OVERSTOCKED").sum())
        total_value = float(inspected["inventory_value"].sum())
        self._record_tool("get_inventory_summary", "Inventory Monitoring Agent")
        return (
            "**Inventory snapshot**\n"
            f"- Products monitored: **{len(inspected)}**\n"
            f"- Inventory value at cost: **₹{total_value:,.2f}**\n"
            f"- Low stock / reorder now: **{low}**\n"
            f"- Out of stock: **{out}**\n"
            f"- Overstocked: **{over}**\n\n"
            "The counts are calculated from the currently loaded dataset."
        )

    def _reorder_report(self, urgent_only: bool = False) -> str:
        recs = ReorderAgent().recommend(self.inventory, self.sales)
        self._record_tool("generate_reorder_recommendations", "Reorder Decision Agent")
        if urgent_only:
            recs = recs[recs["urgency"] == "URGENT REORDER"]
        else:
            recs = recs[recs["urgency"].isin(["URGENT REORDER", "REORDER SOON"])]
        if recs.empty:
            return "No products currently meet the selected reorder criteria. Continue monitoring sales and supplier lead times."
        title = "**Products requiring urgent reorder review**" if urgent_only else "**Products requiring replenishment review**"
        lines = [title]
        for row in recs.head(12).to_dict("records"):
            lines.append(
                f"- **{row['product_name']} ({row['product_id']})** — {row['urgency']}; "
                f"stock {int(row['current_stock'])} + on-order {int(row['on_order'])}; "
                f"reorder point {row['reorder_point']:.1f}; suggested quantity "
                f"**{int(row['recommended_order_qty'])}**; estimated cost "
                f"₹{row['estimated_order_value']:,.2f}. {row['reason']}"
            )
        return "\n".join(lines)

    def _stockout_report(self) -> str:
        inspected = inspect_inventory(self.inventory, self.sales)
        risk = inspected.copy()
        risk["lead_time_days"] = pd.to_numeric(risk["lead_time_days"], errors="coerce").fillna(0)
        risk = risk[
            (risk["stock_status"].isin(["OUT OF STOCK", "REORDER NOW", "LOW STOCK"]))
            | (risk["days_of_cover"].notna() & (risk["days_of_cover"] <= risk["lead_time_days"]))
        ].sort_values("days_of_cover", na_position="first")
        self._record_tool("get_stockout_risks", "Inventory Monitoring Agent")
        if risk.empty:
            return "No likely stockout-before-delivery case was identified by the current baseline rules. This is an estimate, not a guarantee."
        lines = ["**Potential stockout risks**"]
        for row in risk.head(12).to_dict("records"):
            cover = "already out of stock" if row["stock_status"] == "OUT OF STOCK" else (
                f"about {row['days_of_cover']:.1f} days of cover" if pd.notna(row["days_of_cover"]) else "unknown stock cover"
            )
            lines.append(
                f"- **{row['product_name']} ({row['product_id']})** — {cover}; "
                f"supplier lead time {int(row['lead_time_days'])} days; status {row['stock_status']}."
            )
        return "\n".join(lines)

    def _capital_report(self) -> str:
        inspected = inspect_inventory(self.inventory, self.sales)
        top = inspected.sort_values("inventory_value", ascending=False).head(10)
        self._record_tool("rank_inventory_value_exposure", "Inventory Optimization Agent")
        if top.empty:
            return "There are no inventory rows in the currently loaded dataset."
        lines = ["**Products holding the most inventory value at cost**"]
        lines.extend(
            f"- **{row.product_name} ({row.product_id})** — {int(row.current_stock)} units × "
            f"₹{row.unit_cost:,.2f} = **₹{row.inventory_value:,.2f}**"
            for row in top.itertuples()
        )
        lines.append("\nThis ranks on-hand inventory at unit cost; it does not estimate lost sales or profit margin.")
        return "\n".join(lines)

    def _supplier_report(self) -> str:
        view = SupplierAgent().analyse(self.suppliers, self.inventory)
        self._record_tool("get_supplier_risks", "Supplier Analysis Agent")
        lines = ["**Supplier risk ranking** (higher score means greater estimated risk)"]
        for row in view.head(10).to_dict("records"):
            lines.append(
                f"- **{row['supplier_name']} ({row['supplier_id']})** — {row['risk_level']} risk; "
                f"on-time rate {row['on_time_rate']:.0%}; average lead time "
                f"{row['avg_lead_time_days']:.0f} days; risk score {row['risk_score']:.1f}/100."
            )
        return "\n".join(lines)

    def _optimization_report(self, question: str) -> str:
        inspected = inspect_inventory(self.inventory, self.sales)
        view = InventoryOptimizationAgent().analyse(inspected, self.sales)
        self._record_tool("get_optimization_opportunities", "Inventory Optimization Agent")
        q = question.lower()
        # Match the requested positive category before reading exclusion wording.
        # For example, "show overstocked products; exclude dead stock" must
        # return OVERSTOCK rows, not route to the dead-stock category.
        if any(term in q for term in ["overstock", "excess", "too much stock"]):
            view = view[view["classification"].isin(["OVERSTOCK", "EXCESS COVER"])]
        elif any(term in q for term in ["dead", "no sales", "not selling"]):
            view = view[view["classification"] == "DEAD STOCK RISK"]
        elif any(term in q for term in ["slow", "declining"]):
            view = view[view["classification"].isin(["DEAD STOCK RISK", "DECLINING DEMAND", "EXCESS COVER"])]
        elif any(term in q for term in ["fast", "best selling", "top selling"]):
            totals = self.sales.groupby("product_id", as_index=False)["units_sold"].sum()
            totals = totals.merge(self.inventory[["product_id", "product_name"]], on="product_id", how="left")
            totals = totals.sort_values("units_sold", ascending=False).head(10)
            lines = ["**Highest-selling products in the loaded sales history**"]
            lines.extend(f"- **{r.product_name} ({r.product_id})** — {r.units_sold:.0f} units sold" for r in totals.itertuples())
            return "\n".join(lines)
        if view.empty:
            return "No products matched that optimization category in the loaded dataset."
        lines = ["**Inventory optimization opportunities**"]
        for row in view.head(12).to_dict("records"):
            lines.append(f"- **{row['product_name']} ({row['product_id']})** — {row['classification']}: {row['recommendation']}")
        return "\n".join(lines)

    def _product_report(self, product: dict[str, Any]) -> str:
        inspected = inspect_inventory(self.inventory, self.sales)
        recs = ReorderAgent().recommend(self.inventory, self.sales)
        detail = inspected[inspected["product_id"].astype(str) == str(product["product_id"])].iloc[0]
        rec = recs[recs["product_id"].astype(str) == str(product["product_id"])].iloc[0]
        self._record_tool("get_product_details", "Inventory Monitoring Agent")
        self._record_tool("forecast_product_demand", "Demand Forecasting Agent")
        self._record_tool("calculate_reorder_recommendation", "Reorder Decision Agent")
        demand = float(detail["avg_daily_demand"])
        cover = detail["days_of_cover"]
        cover_text = f"{cover:.1f} days" if pd.notna(cover) else "not available (no recent demand)"
        return (
            f"**{product['product_name']} ({product['product_id']})**\n\n"
            f"- Current stock: **{int(product['current_stock'])}** units\n"
            f"- On order: **{int(product.get('on_order', 0))}** units\n"
            f"- Inventory status: **{detail['stock_status']}**\n"
            f"- Recent average demand: **{demand:.2f}** units/day\n"
            f"- Estimated stock cover: **{cover_text}**\n"
            f"- Supplier lead time: **{int(product['lead_time_days'])}** days\n"
            f"- Calculated reorder point: **{float(detail['calculated_reorder_point']):.1f}** units\n"
            f"- Decision: **{rec['urgency']}**\n"
            f"- Suggested order quantity: **{int(rec['recommended_order_qty'])}** units\n\n"
            f"**Decision rationale:** {rec['reason']} The suggestion is based on recent sales, current stock, on-order quantity, safety stock and supplier lead time."
        )

    def _forecast_report(self, product: dict[str, Any] | None = None) -> str:
        from agents.forecasting_agent import ForecastingAgent
        forecast_agent = ForecastingAgent()
        if product:
            forecast = forecast_agent.forecast_product_advanced(
                self.inventory, self.sales, str(product["product_id"])
            )
            self._record_tool("compare_forecast_models_and_backtest", "Demand Forecasting Agent")
            wape = forecast.get("backtest_wape_pct")
            wape_text = f"{wape:.1f}%" if pd.notna(wape) else "not available"
            return (
                f"**Advanced demand forecast: {product['product_name']} ({product['product_id']})**\n"
                f"- Selected model: **{forecast['forecast_model']}**\n"
                f"- Forecast demand next 7 days: **{forecast['forecast_7d']:.1f} units**\n"
                f"- Forecast demand next 30 days: **{forecast['forecast_30d']:.1f} units**\n"
                f"- Forecast demand next 90 days: **{forecast['forecast_90d']:.1f} units**\n"
                f"- Forecast demand over supplier lead time: **{forecast['forecast_lead_time_demand']:.1f} units**\n"
                f"- Backtest WAPE: **{wape_text}** across {forecast['backtest_days']} holdout days\n"
                f"- Demand trend: **{forecast['trend']}**\n"
                f"- Indicative stockout probability during lead time: **{forecast['stockout_probability_pct']:.1f}% ({forecast['stockout_risk']})**\n\n"
                "Model selection uses a recent holdout backtest. Stockout probability is an indicative statistical estimate, not a guarantee."
            )
        forecasts, _ = forecast_agent.portfolio_analytics(self.inventory, self.sales)
        self._record_tool("compare_forecast_models_for_portfolio", "Demand Forecasting Agent")
        forecasts = forecasts.sort_values("forecast_30d", ascending=False).head(10)
        lines = ["**Highest forecast demand over the next 30 days**"]
        lines.extend(
            f"- **{row.product_name} ({row.product_id})** — {row.forecast_30d:.1f} units; "
            f"model {row.forecast_model}; stockout risk {row.stockout_risk} ({row.stockout_probability_pct:.1f}%)"
            for row in forecasts.itertuples()
        )
        lines.append("\nForecasts are selected from candidate methods using recent holdout backtesting. Results are estimates, not guarantees.")
        return "\n".join(lines)

    def _create_draft_from_question(self, question: str, product: dict[str, Any] | None) -> str:
        self._record_tool("create_purchase_order_draft", "Reorder Decision Agent")
        upper = question.upper()
        qty_match = re.search(r"\b(\d+)\s*(?:units?|pcs?|pieces?)\b", question, flags=re.IGNORECASE)
        if not qty_match:
            qty_match = re.search(r"\b(?:for|of)\s+(\d+)\b", question, flags=re.IGNORECASE)
        if not product or not qty_match:
            return (
                "I can prepare a draft purchase order, but I need both a product ID and quantity. "
                "Use a clear instruction such as: **Create a draft purchase order for 50 units of P102.** "
                "No supplier order will be sent."
            )
        quantity = int(qty_match.group(1))
        if quantity <= 0:
            return "The draft quantity must be at least 1 unit. No purchase order was created."
        created = create_purchase_order_draft(
            self.db_path, product, quantity,
            f"User requested draft from Agent Center: {question.strip()}"
        ) if self.db_path else None
        if not created:
            return "Purchase-order drafts are unavailable because no database path was configured."
        return (
            f"**Draft purchase order created: PO #{created['po_id']}**\n"
            f"- Product: {product['product_name']} ({product['product_id']})\n"
            f"- Quantity: {created['quantity']} units\n"
            f"- Estimated value: ₹{created['estimated_value']:,.2f}\n"
            "- Status: **PENDING_APPROVAL**\n\n"
            "This is only an internal draft. A human must review it; nothing was sent to a supplier and no money was spent."
        )

    def ask(self, question: str) -> AgentResponse:
        q = question.strip().lower()
        product = self._find_product_in_question(question)
        explicit_draft = any(phrase in q for phrase in [
            "create a draft purchase order", "create draft purchase order",
            "prepare a draft purchase order", "make a draft po", "create draft po",
        ])

        if explicit_draft:
            answer = self._create_draft_from_question(question, product)
        elif any(term in q for term in ["stockout", "stock out", "run out", "before supplier", "stock-out"]):
            answer = self._stockout_report()
        elif any(term in q for term in ["supplier", "vendor", "delivery risk", "lead time risk"]):
            answer = self._supplier_report()
        elif any(term in q for term in ["tying up", "most money", "capital tied", "inventory value", "highest value"]):
            answer = self._capital_report()
        elif any(term in q for term in ["dead stock", "not selling", "no sales", "overstock", "excess stock", "too much stock", "slow moving", "slow-moving", "slow movers", "fast moving", "fast-moving", "fast movers", "best selling", "best sellers", "top selling"]):
            answer = self._optimization_report(question)
        elif any(term in q for term in ["forecast", "predict", "next 30", "future demand", "demand next", "demand for next"]):
            answer = self._forecast_report(product)
        elif any(term in q for term in ["urgent", "reorder", "re-order", "restock", "replenish", "which products need ordering"]):
            answer = self._product_report(product) if product else self._reorder_report(urgent_only=any(term in q for term in ["urgent", "immediate"]))
        elif product:
            answer = self._product_report(product)
        elif any(term in q for term in ["summary", "overview", "how many", "total", "stock value", "snapshot"]):
            answer = self._summary()
        else:
            answer = (
                "I am StockPilot's local multi-agent inventory assistant. I can inspect the loaded dataset and run "
                "inventory, forecasting, reorder, supplier and optimization tools.\n\n"
                "Try asking:\n"
                "- Which products need immediate reordering?\n"
                "- Which items may stock out before supplier delivery?\n"
                "- What inventory is tying up the most money?\n"
                "- Which suppliers have the highest delivery risk?\n"
                "- Forecast demand for P102.\n"
                "- Why does P102 need to be reordered?\n"
                "- Create a draft purchase order for 50 units of P102."
            )
            self._record_tool("show_capabilities", "Local Agent Orchestrator")

        if self.db_path:
            log_action(
                self.db_path, agent=self.name, event_type="LOCAL_AGENT_QUERY",
                problem=f"User query classified and processed locally: {question[:180]}",
                recommendation="Use relevant specialist tools and explain the decision from the loaded data.",
                action="Executed: " + ", ".join(self.tools_used or ["show_capabilities"]),
                approval_status="NOT_REQUIRED",
                product_id=str(product["product_id"]) if product else None,
                details={"tools_used": self.tools_used, "agents_used": self.agents_used},
            )
        return AgentResponse(answer, self.tools_used.copy(), self.agents_used.copy())


def answer_locally(question: str, inventory: pd.DataFrame, sales: pd.DataFrame,
                   suppliers: pd.DataFrame, db_path=None) -> AgentResponse:
    """Convenience wrapper used by the Streamlit app and unit tests."""
    return LocalAgentOrchestrator(inventory, sales, suppliers, db_path).ask(question)
