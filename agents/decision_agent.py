from __future__ import annotations

import pandas as pd

from agents.inventory_agent import inspect_inventory, generate_alerts
from agents.reorder_agent import ReorderAgent
from agents.supplier_agent import SupplierAgent
from agents.optimization_agent import InventoryOptimizationAgent
from services.database import log_action


class DecisionAgent:
    """Coordinates specialist agents into a single observe-analyse-decide workflow."""

    name = "Central Decision Agent"

    def run_scan(self, inventory: pd.DataFrame, sales: pd.DataFrame, suppliers: pd.DataFrame, db_path) -> dict:
        inspected = inspect_inventory(inventory, sales)
        recommendations = ReorderAgent().recommend(inventory, sales)
        supplier_risks = SupplierAgent().analyse(suppliers, inventory)
        optimization = InventoryOptimizationAgent().analyse(inspected, sales)
        alerts = generate_alerts(inspected, sales)
        critical_count = sum(a["severity"] == "CRITICAL" for a in alerts)
        warning_count = sum(a["severity"] == "WARNING" for a in alerts)
        log_action(
            db_path, agent=self.name, event_type="INVENTORY_SCAN_COMPLETED",
            problem=f"Inventory scan completed: {critical_count} critical and {warning_count} warning alert(s).",
            recommendation="Review critical stock risks and the reorder queue.",
            action="Updated scan results and recorded the monitoring event. No purchase orders were sent.",
            approval_status="NOT_REQUIRED",
            details={"critical_alerts": critical_count, "warning_alerts": warning_count,
                     "products_scanned": int(len(inventory))},
        )
        return {
            "inspected": inspected,
            "recommendations": recommendations,
            "supplier_risks": supplier_risks,
            "optimization": optimization,
            "alerts": alerts,
        }
