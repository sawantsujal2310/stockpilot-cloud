from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.reorder_agent import ReorderAgent
from agents.replenishment_agent import AutonomousReplenishmentAgent
from services.data_service import load_default_data
from services.database import (
    create_purchase_order_draft,
    init_db,
    list_purchase_orders,
    update_purchase_order_status,
)


def _inputs():
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    recommendations = ReorderAgent().recommend(inventory, sales)
    return inventory, sales, suppliers, recommendations


def _enabled_config(**overrides):
    config = {
        "enabled": True,
        "max_line_value": 10_000,
        "max_cycle_value": 25_000,
        "max_drafts_per_cycle": 3,
        "max_open_drafts": 3,
        "max_open_value": 25_000,
        "rejected_cooldown_days": 7,
    }
    config.update(overrides)
    return config


def test_auto_replenishment_creates_bounded_internal_drafts(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "auto_replenishment.db"
    init_db(db_path)

    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path, _enabled_config()
    )
    created = [row for row in decisions if row["status"] == "DRAFT_CREATED"]
    pos = list_purchase_orders(db_path)

    assert len(created) == 3
    assert len(pos) == 3
    assert set(pos["source"]) == {"AUTONOMOUS"}
    assert set(pos["status"]) == {"PENDING_APPROVAL"}
    assert (pos["estimated_value"] <= 10_000).all()
    assert pos["estimated_value"].sum() <= 25_000
    for po in pos.to_dict("records"):
        product = inventory[inventory["product_id"] == po["product_id"]].iloc[0]
        assert po["quantity"] + int(product["current_stock"]) + int(product.get("on_order", 0)) <= int(product["max_stock"])


def test_auto_replenishment_does_not_create_more_than_outstanding_limit(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "auto_open_limit.db"
    init_db(db_path)
    agent = AutonomousReplenishmentAgent()

    first = agent.run(inventory, recommendations, db_path, _enabled_config())
    second = agent.run(inventory, recommendations, db_path, _enabled_config())

    assert sum(row["status"] == "DRAFT_CREATED" for row in first) == 3
    assert sum(row["status"] == "DRAFT_CREATED" for row in second) == 0
    assert len(list_purchase_orders(db_path)) == 3


def test_manual_pending_or_approved_po_blocks_auto_duplicate(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "manual_duplicate.db"
    init_db(db_path)
    product = inventory[inventory["product_id"] == "P100"].iloc[0].to_dict()
    create_purchase_order_draft(db_path, product, 2, "Manual draft")

    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path,
        _enabled_config(max_open_drafts=10, max_open_value=100_000),
    )

    p100 = [row for row in decisions if row["product_id"] == "P100"]
    assert p100 and p100[0]["reason_code"] == "OPEN_PURCHASE_ORDER_EXISTS"
    pos = list_purchase_orders(db_path)
    assert len(pos[pos["product_id"] == "P100"]) == 1


def test_recently_rejected_po_gets_cooldown(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "rejected_cooldown.db"
    init_db(db_path)
    product = inventory[inventory["product_id"] == "P100"].iloc[0].to_dict()
    po = create_purchase_order_draft(db_path, product, 2, "Test rejection")
    update_purchase_order_status(db_path, po["po_id"], "REJECTED")

    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path,
        _enabled_config(max_open_drafts=10, max_open_value=100_000),
    )

    p100 = [row for row in decisions if row["product_id"] == "P100"]
    assert p100 and p100[0]["reason_code"] == "RECENT_REJECTION_COOLDOWN"


def test_disabled_auto_replenishment_creates_nothing(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "disabled.db"
    init_db(db_path)

    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path, {"enabled": False}
    )

    assert decisions == []
    assert list_purchase_orders(db_path).empty


def test_rejection_cooldown_uses_rejection_timestamp_not_po_creation(tmp_path):
    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "old_po_recently_rejected.db"
    init_db(db_path)
    product = inventory[inventory["product_id"] == "P100"].iloc[0].to_dict()
    po = create_purchase_order_draft(db_path, product, 2, "Old draft")
    old_created = (datetime.now(timezone.utc) - timedelta(days=10)).astimezone().isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE purchase_orders SET created_at = ? WHERE po_id = ?", (old_created, po["po_id"]))
        conn.commit()
    update_purchase_order_status(db_path, po["po_id"], "REJECTED")

    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path,
        _enabled_config(max_open_drafts=10, max_open_value=100_000),
    )

    p100 = [row for row in decisions if row["product_id"] == "P100"]
    assert p100 and p100[0]["reason_code"] == "RECENT_REJECTION_COOLDOWN"


def test_closed_purchase_order_no_longer_blocks_a_future_auto_recommendation(tmp_path):
    from services.database import (
        close_purchase_order,
        mark_purchase_order_ordered,
        record_goods_receipt,
        seed_inventory_balances,
    )

    inventory, _, _, recommendations = _inputs()
    db_path = tmp_path / "closed_po_reorder.db"
    init_db(db_path)
    seed_inventory_balances(db_path, inventory)
    product = inventory[inventory["product_id"] == "P100"].iloc[0].to_dict()
    po = create_purchase_order_draft(db_path, product, 1, "Completed prior order")
    update_purchase_order_status(db_path, po["po_id"], "APPROVED")
    mark_purchase_order_ordered(db_path, po["po_id"], "2026-01-01", "2026-01-05")
    record_goods_receipt(db_path, po["po_id"], 1, "2026-01-03", float(product["unit_cost"]))
    close_purchase_order(db_path, po["po_id"])

    # Pass the original recommendation snapshot deliberately: the assertion is
    # that a CLOSED PO does not remain a duplicate/open-commitment blocker.
    decisions = AutonomousReplenishmentAgent().run(
        inventory, recommendations, db_path,
        _enabled_config(max_line_value=100_000, max_cycle_value=500_000,
                        max_drafts_per_cycle=10, max_open_drafts=10, max_open_value=500_000),
    )
    p100 = [row for row in decisions if row["product_id"] == "P100"]
    assert p100 and p100[0]["status"] == "DRAFT_CREATED"
