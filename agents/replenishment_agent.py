from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import floor
from pathlib import Path
from typing import Any

import pandas as pd

from services.database import create_purchase_order_draft, list_action_log, list_purchase_orders, log_action


class AutonomousReplenishmentAgent:
    """Conservative agent that creates internal PO drafts for urgent items only.

    It has no supplier, payment, email or external purchasing integration. Every
    draft remains PENDING_APPROVAL until a human reviews it in StockPilot.
    """

    name = "Autonomous Replenishment Agent"

    DEFAULTS = {
        "enabled": False,
        "max_line_value": 10_000.0,
        "max_cycle_value": 25_000.0,
        "max_drafts_per_cycle": 3,
        "max_open_drafts": 3,
        "max_open_value": 25_000.0,
        "rejected_cooldown_days": 7,
    }

    def run(
        self,
        inventory: pd.DataFrame,
        recommendations: pd.DataFrame,
        db_path: Path,
        config: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        settings = {**self.DEFAULTS, **(config or {})}
        if not settings.get("enabled", False):
            return []

        max_line_value = max(0.0, float(settings["max_line_value"]))
        max_cycle_value = max(0.0, float(settings["max_cycle_value"]))
        max_drafts = max(0, int(settings["max_drafts_per_cycle"]))
        max_open_drafts = max(0, int(settings["max_open_drafts"]))
        max_open_value = max(0.0, float(settings["max_open_value"]))
        cooldown_days = max(0, int(settings["rejected_cooldown_days"]))
        now = datetime.now(timezone.utc).astimezone()
        pending_pos = list_purchase_orders(db_path)
        action_logs = list_action_log(db_path, limit=5000)
        lifecycle_open = (
            ~pending_pos["fulfillment_status"].astype(str).isin(["CLOSED", "CANCELLED"])
            if not pending_pos.empty and "fulfillment_status" in pending_pos
            else pd.Series(True, index=pending_pos.index)
        )
        autonomous_open = (
            pending_pos[
                pending_pos["source"].astype(str).eq("AUTONOMOUS")
                & pending_pos["status"].astype(str).isin(["PENDING_APPROVAL", "APPROVED"])
                & lifecycle_open
            ].copy()
            if not pending_pos.empty and "source" in pending_pos
            else pd.DataFrame()
        )
        open_auto_count = len(autonomous_open)
        open_auto_value = float(autonomous_open["estimated_value"].sum()) if not autonomous_open.empty else 0.0
        inv_by_id = {
            str(row["product_id"]): row
            for row in inventory.to_dict("records")
        }

        decisions: list[dict[str, Any]] = []
        cycle_value = 0.0
        created_count = 0

        urgent = recommendations[
            recommendations["urgency"].astype(str).eq("URGENT REORDER")
        ].copy()

        for rec in urgent.to_dict("records"):
            product_id = str(rec["product_id"])
            product = inv_by_id.get(product_id)
            if product is None:
                decisions.append(self._decision(product_id, rec.get("product_name", product_id), "SKIPPED", "PRODUCT_NOT_FOUND", "Product is not present in the active inventory dataset."))
                continue

            existing = pending_pos[pending_pos["product_id"].astype(str) == product_id] if not pending_pos.empty else pd.DataFrame()
            active = existing[existing["status"].astype(str).isin(["PENDING_APPROVAL", "APPROVED"])] if not existing.empty else pd.DataFrame()
            if not active.empty and "fulfillment_status" in active.columns:
                active = active[~active["fulfillment_status"].astype(str).isin(["CLOSED", "CANCELLED"])]
            if not active.empty:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "OPEN_PURCHASE_ORDER_EXISTS", "An existing pending or approved purchase order is still treated as an open commitment. Receive/close it before creating another draft."))
                continue

            rejected = existing[existing["status"].astype(str).eq("REJECTED")] if not existing.empty else pd.DataFrame()
            recent_rejection = False
            if not rejected.empty and cooldown_days > 0:
                # Use the human rejection event timestamp, not the PO creation date.
                rejection_logs = action_logs[
                    action_logs["product_id"].astype(str).eq(product_id)
                    & action_logs["event_type"].astype(str).eq("PO_REJECTED")
                ] if not action_logs.empty else pd.DataFrame()
                rejection_timestamps = rejection_logs["timestamp"].astype(str).tolist() if not rejection_logs.empty else rejected["created_at"].astype(str).tolist()
                for rejected_at in rejection_timestamps:
                    try:
                        timestamp = datetime.fromisoformat(rejected_at)
                        if timestamp.tzinfo is None:
                            timestamp = timestamp.replace(tzinfo=timezone.utc)
                        if now - timestamp.astimezone(timezone.utc) < timedelta(days=cooldown_days):
                            recent_rejection = True
                            break
                    except (TypeError, ValueError):
                        continue
            if recent_rejection:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "RECENT_REJECTION_COOLDOWN", f"A human rejected a draft within the last {cooldown_days} days. Re-check the inventory and policy before trying again."))
                continue

            unit_cost = float(product.get("unit_cost", 0) or 0)
            if unit_cost <= 0:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "INVALID_UNIT_COST", "Unit cost must be greater than zero to enforce purchasing limits."))
                continue

            inventory_position = float(product.get("current_stock", 0) or 0) + float(product.get("on_order", 0) or 0)
            max_stock = product.get("max_stock")
            if pd.isna(max_stock):
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "MAX_STOCK_MISSING", "A maximum-stock limit is required for automatic draft creation."))
                continue

            # Bound the recommendation by the product's maximum-stock ceiling.
            qty_to_max = max(0, floor(float(max_stock) - inventory_position))
            recommended_qty = max(0, int(rec.get("recommended_order_qty", 0) or 0))
            quantity = min(recommended_qty, qty_to_max)
            if quantity <= 0:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "NO_SAFE_QUANTITY", "The recommended quantity is zero or current inventory position is already at the maximum-stock ceiling."))
                continue

            # Enforce per-line, per-cycle and outstanding-auto-draft limits.
            if open_auto_count >= max_open_drafts:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "OPEN_AUTO_DRAFT_LIMIT_REACHED", f"The configured limit of {max_open_drafts} outstanding autonomous draft(s) has been reached."))
                continue
            line_qty_cap = floor(max_line_value / unit_cost) if max_line_value > 0 else 0
            cycle_remaining = max(0.0, max_cycle_value - cycle_value)
            cycle_qty_cap = floor(cycle_remaining / unit_cost) if cycle_remaining > 0 else 0
            open_auto_remaining = max(0.0, max_open_value - open_auto_value)
            open_auto_qty_cap = floor(open_auto_remaining / unit_cost) if open_auto_remaining > 0 else 0
            bounded_qty = min(quantity, line_qty_cap, cycle_qty_cap, open_auto_qty_cap)
            if bounded_qty <= 0:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "SPENDING_LIMIT_REACHED", "The next unit would exceed the configured per-order or per-cycle spending limit."))
                continue

            if created_count >= max_drafts:
                decisions.append(self._decision(product_id, product["product_name"], "SKIPPED", "CYCLE_DRAFT_LIMIT_REACHED", f"The configured limit of {max_drafts} draft purchase order(s) per scan has been reached."))
                continue

            estimated_value = round(bounded_qty * unit_cost, 2)
            caps = []
            if bounded_qty < recommended_qty:
                if bounded_qty == max(0, floor(float(max_stock) - inventory_position)):
                    caps.append("maximum-stock ceiling")
                if bounded_qty == line_qty_cap:
                    caps.append("per-order value limit")
                if bounded_qty == cycle_qty_cap:
                    caps.append("per-scan spending limit")
                if bounded_qty == open_auto_qty_cap:
                    caps.append("outstanding autonomous-draft value limit")
            reason = (
                "Automatically prepared from an URGENT REORDER recommendation. "
                f"Inventory position {inventory_position:.0f}, reorder point {float(rec.get('reorder_point', 0)):.1f}. "
                f"Draft quantity is bounded by maximum stock and purchasing guardrails."
            )
            if caps:
                reason += " Quantity was capped by: " + ", ".join(dict.fromkeys(caps)) + "."

            created = create_purchase_order_draft(
                db_path,
                product,
                int(bounded_qty),
                reason,
                source="AUTONOMOUS",
                agent_name=self.name,
                event_type="AUTO_PO_DRAFT_CREATED",
            )
            created_count += 1
            cycle_value += estimated_value
            open_auto_count += 1
            open_auto_value += estimated_value
            new_row = {
                "po_id": created["po_id"],
                "created_at": now.isoformat(timespec="seconds"),
                "product_id": product_id,
                "product_name": str(product["product_name"]),
                "supplier_id": str(product["supplier_id"]),
                "quantity": int(bounded_qty),
                "estimated_value": estimated_value,
                "status": "PENDING_APPROVAL",
                "fulfillment_status": "NOT_ORDERED",
                "reason": reason,
            }
            # Keep this in-memory view current so the same run cannot duplicate a product.
            pending_pos = pd.concat([pending_pos, pd.DataFrame([new_row])], ignore_index=True) if not pending_pos.empty else pd.DataFrame([new_row])
            decisions.append({
                "product_id": product_id,
                "product_name": str(product["product_name"]),
                "status": "DRAFT_CREATED",
                "reason_code": "URGENT_REORDER_WITHIN_GUARDRAILS",
                "message": "Internal purchase-order draft created and submitted for human approval.",
                "po_id": int(created["po_id"]),
                "quantity": int(bounded_qty),
                "estimated_value": estimated_value,
                "unit_cost": unit_cost,
            })

        created_decisions = [d for d in decisions if d["status"] == "DRAFT_CREATED"]
        log_action(
            db_path,
            agent=self.name,
            event_type="AUTO_REPLENISHMENT_EVALUATED",
            problem=f"Evaluated {len(urgent)} urgent reorder recommendation(s).",
            recommendation=(
                f"Created {len(created_decisions)} draft(s), total estimated value ₹{sum(d['estimated_value'] for d in created_decisions):,.2f}. "
                "Skipped items remain visible in the monitoring run details."
            ),
            action="Created internal draft purchase orders only; no supplier was contacted and no money was spent.",
            approval_status="PENDING_APPROVAL" if created_decisions else "NOT_REQUIRED",
            details={
                "created_count": len(created_decisions),
                "skipped_count": sum(d["status"] == "SKIPPED" for d in decisions),
                "cycle_value": round(sum(d["estimated_value"] for d in created_decisions), 2),
                "limits": {
                    "max_line_value": max_line_value,
                    "max_cycle_value": max_cycle_value,
                    "max_drafts_per_cycle": max_drafts,
                    "max_open_drafts": max_open_drafts,
                    "max_open_value": max_open_value,
                    "rejected_cooldown_days": cooldown_days,
                },
            },
        )
        return decisions

    @staticmethod
    def _decision(product_id: str, product_name: str, status: str, reason_code: str, message: str) -> dict[str, Any]:
        return {
            "product_id": str(product_id),
            "product_name": str(product_name),
            "status": status,
            "reason_code": reason_code,
            "message": message,
        }
