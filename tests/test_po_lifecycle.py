from pathlib import Path
import sqlite3
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.data_service import load_default_data
from services.database import (
    apply_inventory_balances,
    close_purchase_order,
    create_purchase_order_draft,
    ensure_v14_schema,
    get_supplier_delivery_performance,
    init_db,
    list_action_log,
    list_purchase_orders,
    list_purchase_order_receipts,
    mark_purchase_order_ordered,
    record_goods_receipt,
    seed_inventory_balances,
    update_purchase_order_status,
)


def _db_and_product(tmp_path):
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    db_path = tmp_path / "lifecycle.db"
    init_db(db_path)
    ensure_v14_schema(db_path)
    seed_inventory_balances(db_path, inventory)
    product = inventory[inventory["product_id"].eq("P100")].iloc[0].to_dict()
    return db_path, inventory, product


def test_v13_database_migrates_without_losing_purchase_orders_or_monitor_history(tmp_path):
    db_path = tmp_path / "legacy_v13.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE purchase_orders (
            po_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
            product_id TEXT NOT NULL, product_name TEXT NOT NULL, supplier_id TEXT NOT NULL,
            quantity INTEGER NOT NULL, estimated_value REAL NOT NULL,
            status TEXT NOT NULL, reason TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'MANUAL'
        )""")
        conn.execute("""CREATE TABLE action_log (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
            agent TEXT NOT NULL, product_id TEXT, event_type TEXT NOT NULL,
            problem TEXT NOT NULL, recommendation TEXT NOT NULL, action TEXT NOT NULL,
            approval_status TEXT NOT NULL, details_json TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE monitor_runs (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
            completed_at TEXT NOT NULL, status TEXT NOT NULL,
            products_scanned INTEGER NOT NULL DEFAULT 0, critical_alerts INTEGER NOT NULL DEFAULT 0,
            warning_alerts INTEGER NOT NULL DEFAULT 0, info_alerts INTEGER NOT NULL DEFAULT 0,
            alerts_json TEXT NOT NULL DEFAULT '[]', error_message TEXT NOT NULL DEFAULT '',
            auto_replenishment_json TEXT NOT NULL DEFAULT '[]'
        )""")
        conn.execute("INSERT INTO purchase_orders VALUES (1,'2026-12-01','P102','USB-C Charging Cable','S01',5,600,'APPROVED','legacy PO','MANUAL')")
        conn.execute("INSERT INTO monitor_runs (run_id,started_at,completed_at,status,products_scanned) VALUES (14,'2026-12-02','2026-12-02','COMPLETED',25)")
        conn.commit()

    ensure_v14_schema(db_path)
    pos = list_purchase_orders(db_path)
    with sqlite3.connect(db_path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(purchase_orders)")}
        run = conn.execute("SELECT run_id, products_scanned FROM monitor_runs WHERE run_id=14").fetchone()

    assert len(pos) == 1
    assert pos.loc[0, "po_id"] == 1
    assert pos.loc[0, "fulfillment_status"] == "NOT_ORDERED"
    assert {"ordered_at", "expected_delivery_date", "closed_at"}.issubset(columns)
    assert run == (14, 25)
    assert list_purchase_order_receipts(db_path).empty


def test_partial_and_complete_receipts_update_persistent_inventory_and_close_po(tmp_path):
    db_path, inventory, product = _db_and_product(tmp_path)
    starting_stock = float(product["current_stock"])
    po = create_purchase_order_draft(db_path, product, 10, "Lifecycle test")
    update_purchase_order_status(db_path, po["po_id"], "APPROVED")
    mark_purchase_order_ordered(db_path, po["po_id"], "2026-01-01", "2026-01-05", "SUP-REF-1")

    after_order = apply_inventory_balances(db_path, inventory)
    row = after_order[after_order["product_id"].eq("P100")].iloc[0]
    assert float(row["on_order"]) == 10
    assert float(row["current_stock"]) == starting_stock

    first = record_goods_receipt(db_path, po["po_id"], 4, "2026-01-04", 350.0, "DN-1", "First partial delivery")
    assert first["fulfillment_status"] == "PARTIALLY_RECEIVED"
    assert first["current_stock"] == starting_stock + 4
    assert first["on_order"] == 6
    with pytest.raises(ValueError, match="only 6"):
        record_goods_receipt(db_path, po["po_id"], 7, "2026-01-05", 350.0)
    with pytest.raises(ValueError, match="full quantity"):
        close_purchase_order(db_path, po["po_id"])

    second = record_goods_receipt(db_path, po["po_id"], 6, "2026-01-06", 355.0, "DN-2")
    assert second["fulfillment_status"] == "RECEIVED"
    assert second["current_stock"] == starting_stock + 10
    assert second["on_order"] == 0
    close_purchase_order(db_path, po["po_id"])

    saved_po = list_purchase_orders(db_path).query("po_id == @po_id", local_dict={"po_id": po["po_id"]}).iloc[0]
    receipt_rows = list_purchase_order_receipts(db_path, po["po_id"])
    assert saved_po["fulfillment_status"] == "CLOSED"
    assert receipt_rows["quantity_received"].sum() == 10
    assert len(receipt_rows) == 2

    audit = list_action_log(db_path)
    event_types = set(audit["event_type"])
    assert {"PO_ORDER_PLACED", "GOODS_RECEIVED_PARTIAL", "GOODS_RECEIVED_COMPLETE", "PO_CLOSED"}.issubset(event_types)


def test_receipt_requires_approved_and_ordered_purchase_order(tmp_path):
    db_path, _, product = _db_and_product(tmp_path)
    po = create_purchase_order_draft(db_path, product, 3, "Approval guard test")
    with pytest.raises(ValueError, match="APPROVED"):
        mark_purchase_order_ordered(db_path, po["po_id"], "2026-01-01", "2026-01-05")
    update_purchase_order_status(db_path, po["po_id"], "APPROVED")
    with pytest.raises(ValueError, match="before receiving"):
        record_goods_receipt(db_path, po["po_id"], 1, "2026-01-02", 10.0)


def test_supplier_metrics_use_completed_receipt_timing(tmp_path):
    db_path, _, product = _db_and_product(tmp_path)
    po = create_purchase_order_draft(db_path, product, 2, "Supplier performance test")
    update_purchase_order_status(db_path, po["po_id"], "APPROVED")
    mark_purchase_order_ordered(db_path, po["po_id"], "2026-02-01", "2026-02-05")
    record_goods_receipt(db_path, po["po_id"], 2, "2026-02-07", 350.0)
    close_purchase_order(db_path, po["po_id"])

    metrics = get_supplier_delivery_performance(db_path)
    row = metrics[metrics["supplier_id"].eq(product["supplier_id"])].iloc[0]
    assert row["completed_orders"] == 1
    assert row["late_orders"] == 1
    assert row["recorded_on_time_rate"] == 0
    assert row["avg_actual_lead_time_days"] == 6


def test_inventory_balance_seed_preserves_existing_receipt_adjustments(tmp_path):
    db_path, inventory, product = _db_and_product(tmp_path)
    original = float(product["current_stock"])
    po = create_purchase_order_draft(db_path, product, 2, "Stock persistence")
    update_purchase_order_status(db_path, po["po_id"], "APPROVED")
    mark_purchase_order_ordered(db_path, po["po_id"], "2026-03-01", "2026-03-03")
    record_goods_receipt(db_path, po["po_id"], 2, "2026-03-02", 350.0)

    # A normal app rerun seeds only missing product IDs and overlays the saved balance.
    seed_inventory_balances(db_path, inventory)
    reloaded = apply_inventory_balances(db_path, inventory)
    row = reloaded[reloaded["product_id"].eq("P100")].iloc[0]
    assert float(row["current_stock"]) == original + 2
    assert float(row["on_order"]) == 0
