from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path) -> None:
    with _connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS purchase_orders (
                po_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                product_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                supplier_id TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                estimated_value REAL NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('PENDING_APPROVAL','APPROVED','REJECTED')),
                reason TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'MANUAL',
                fulfillment_status TEXT NOT NULL DEFAULT 'NOT_ORDERED',
                ordered_at TEXT NOT NULL DEFAULT '',
                expected_delivery_date TEXT NOT NULL DEFAULT '',
                order_reference TEXT NOT NULL DEFAULT '',
                received_completed_at TEXT NOT NULL DEFAULT '',
                closed_at TEXT NOT NULL DEFAULT ''
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS action_log (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                agent TEXT NOT NULL,
                product_id TEXT,
                event_type TEXT NOT NULL,
                problem TEXT NOT NULL,
                recommendation TEXT NOT NULL,
                action TEXT NOT NULL,
                approval_status TEXT NOT NULL,
                details_json TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS monitor_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                status TEXT NOT NULL,
                products_scanned INTEGER NOT NULL DEFAULT 0,
                critical_alerts INTEGER NOT NULL DEFAULT 0,
                warning_alerts INTEGER NOT NULL DEFAULT 0,
                info_alerts INTEGER NOT NULL DEFAULT 0,
                alerts_json TEXT NOT NULL DEFAULT '[]',
                error_message TEXT NOT NULL DEFAULT '',
                auto_replenishment_json TEXT NOT NULL DEFAULT '[]'
            )
        """)
        # Backward-compatible migrations for databases created by StockPilot v1.0-v1.2.
        po_columns = {row['name'] for row in conn.execute('PRAGMA table_info(purchase_orders)').fetchall()}
        if 'source' not in po_columns:
            conn.execute("ALTER TABLE purchase_orders ADD COLUMN source TEXT NOT NULL DEFAULT 'MANUAL'")
        monitor_columns = {row['name'] for row in conn.execute('PRAGMA table_info(monitor_runs)').fetchall()}
        if 'auto_replenishment_json' not in monitor_columns:
            conn.execute("ALTER TABLE monitor_runs ADD COLUMN auto_replenishment_json TEXT NOT NULL DEFAULT '[]'")
        conn.commit()


def log_action(
    db_path: Path,
    agent: str,
    event_type: str,
    problem: str,
    recommendation: str,
    action: str,
    approval_status: str = "NOT_REQUIRED",
    product_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    with _connect(db_path) as conn:
        conn.execute(
            """INSERT INTO action_log
            (timestamp, agent, product_id, event_type, problem, recommendation, action, approval_status, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (timestamp, agent, product_id, event_type, problem, recommendation, action,
             approval_status, json.dumps(details or {}, default=str)),
        )
        conn.commit()


def create_purchase_order_draft(
    db_path: Path,
    product: dict[str, Any],
    quantity: int,
    reason: str,
    source: str = "MANUAL",
    agent_name: str = "Reorder Agent",
    event_type: str = "PO_DRAFT_CREATED",
) -> dict[str, Any]:
    if quantity <= 0:
        raise ValueError("Draft purchase order quantity must be greater than zero.")
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    value = round(float(product["unit_cost"]) * quantity, 2)
    with _connect(db_path) as conn:
        cursor = conn.execute(
            """INSERT INTO purchase_orders
            (created_at, product_id, product_name, supplier_id, quantity, estimated_value, status, reason, source)
            VALUES (?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?)""",
            (now, str(product["product_id"]), str(product["product_name"]), str(product["supplier_id"]),
             int(quantity), value, reason, str(source)),
        )
        po_id = cursor.lastrowid
        conn.commit()
    log_action(
        db_path, agent=agent_name, event_type=event_type,
        problem=f"A draft purchase order was created for {product['product_name']}.",
        recommendation=f"Review purchase of {quantity} units (estimated value ₹{value:,.2f}).",
        action=f"Created draft PO #{po_id}; no order was placed and no money was spent.",
        approval_status="PENDING_APPROVAL", product_id=str(product["product_id"]),
        details={"po_id": po_id, "quantity": quantity, "estimated_value": value},
    )
    return {"po_id": po_id, "quantity": quantity, "estimated_value": value, "status": "PENDING_APPROVAL"}


def list_purchase_orders(db_path: Path) -> pd.DataFrame:
    with _connect(db_path) as conn:
        return pd.read_sql_query("SELECT * FROM purchase_orders ORDER BY po_id DESC", conn)


def update_purchase_order_status(db_path: Path, po_id: int, status: str) -> None:
    if status not in {"APPROVED", "REJECTED"}:
        raise ValueError("Status must be APPROVED or REJECTED.")
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,)).fetchone()
        if row is None:
            raise ValueError(f"Purchase order #{po_id} was not found.")
        if row["status"] != "PENDING_APPROVAL":
            raise ValueError(f"Purchase order #{po_id} is already {row['status']}.")
        conn.execute("UPDATE purchase_orders SET status = ? WHERE po_id = ?", (status, po_id))
        conn.commit()
    log_action(
        db_path, agent="Human Approval Workflow", event_type=f"PO_{status}",
        problem=f"Draft purchase order #{po_id} was reviewed.",
        recommendation="Human review required before progressing with any external purchasing action.",
        action=f"Purchase order #{po_id} marked {status}. This demo does not send the order to a supplier.",
        approval_status=status, product_id=row["product_id"],
        details={"po_id": po_id, "quantity": row["quantity"], "estimated_value": row["estimated_value"]},
    )


def list_action_log(db_path: Path, limit: int = 300) -> pd.DataFrame:
    with _connect(db_path) as conn:
        return pd.read_sql_query(
            "SELECT * FROM action_log ORDER BY log_id DESC LIMIT ?", conn, params=(limit,)
        )


def record_monitor_run(
    db_path: Path,
    started_at: str,
    status: str,
    products_scanned: int = 0,
    critical_alerts: int = 0,
    warning_alerts: int = 0,
    info_alerts: int = 0,
    alerts: list[dict[str, Any]] | None = None,
    error_message: str = "",
    auto_replenishment: list[dict[str, Any]] | None = None,
) -> None:
    completed_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    with _connect(db_path) as conn:
        conn.execute(
            """INSERT INTO monitor_runs
            (started_at, completed_at, status, products_scanned, critical_alerts,
             warning_alerts, info_alerts, alerts_json, error_message, auto_replenishment_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (started_at, completed_at, status, int(products_scanned), int(critical_alerts),
             int(warning_alerts), int(info_alerts), json.dumps(alerts or [], default=str),
             str(error_message), json.dumps(auto_replenishment or [], default=str)),
        )
        conn.commit()


def list_monitor_runs(db_path: Path, limit: int = 100) -> pd.DataFrame:
    with _connect(db_path) as conn:
        return pd.read_sql_query(
            "SELECT * FROM monitor_runs ORDER BY run_id DESC LIMIT ?",
            conn, params=(int(limit),),
        )


def get_latest_monitor_run(db_path: Path) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM monitor_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    try:
        result["alerts"] = json.loads(result.pop("alerts_json", "[]"))
    except (TypeError, json.JSONDecodeError):
        result["alerts"] = []
    try:
        result["auto_replenishment"] = json.loads(result.pop("auto_replenishment_json", "[]"))
    except (TypeError, json.JSONDecodeError):
        result["auto_replenishment"] = []
    return result

# ---------------------------------------------------------------------------
# StockPilot v1.4 — purchase-order lifecycle and goods-receipt ledger
# ---------------------------------------------------------------------------

def _utc_local_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def ensure_v14_schema(db_path: Path) -> None:
    """Add v1.4 lifecycle tables/columns without disturbing v1.0-v1.3 data."""
    init_db(db_path)
    with _connect(db_path) as conn:
        po_columns = {row["name"] for row in conn.execute("PRAGMA table_info(purchase_orders)").fetchall()}
        additions = {
            "fulfillment_status": "TEXT NOT NULL DEFAULT 'NOT_ORDERED'",
            "ordered_at": "TEXT NOT NULL DEFAULT ''",
            "expected_delivery_date": "TEXT NOT NULL DEFAULT ''",
            "order_reference": "TEXT NOT NULL DEFAULT ''",
            "received_completed_at": "TEXT NOT NULL DEFAULT ''",
            "closed_at": "TEXT NOT NULL DEFAULT ''",
        }
        for column, definition in additions.items():
            if column not in po_columns:
                conn.execute(f"ALTER TABLE purchase_orders ADD COLUMN {column} {definition}")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS purchase_order_receipts (
                receipt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                po_id INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                quantity_received INTEGER NOT NULL CHECK(quantity_received > 0),
                received_at TEXT NOT NULL,
                unit_cost REAL NOT NULL CHECK(unit_cost >= 0),
                reference TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(po_id) REFERENCES purchase_orders(po_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS inventory_balances (
                product_id TEXT PRIMARY KEY,
                current_stock REAL NOT NULL DEFAULT 0,
                on_order REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_receipts_po_id ON purchase_order_receipts(po_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_po_fulfillment ON purchase_orders(fulfillment_status)")
        conn.commit()


def seed_inventory_balances(db_path: Path, inventory: pd.DataFrame) -> None:
    """Seed balances for new product IDs, preserving balances already in SQLite."""
    ensure_v14_schema(db_path)
    now = _utc_local_iso()
    with _connect(db_path) as conn:
        for row in inventory.to_dict("records"):
            conn.execute(
                """INSERT OR IGNORE INTO inventory_balances
                   (product_id, current_stock, on_order, updated_at) VALUES (?, ?, ?, ?)""",
                (str(row["product_id"]), float(row.get("current_stock", 0) or 0),
                 float(row.get("on_order", 0) or 0), now),
            )
        conn.commit()


def replace_inventory_balances(db_path: Path, inventory: pd.DataFrame) -> None:
    """Treat a newly imported stock file as a fresh physical stock-count baseline."""
    ensure_v14_schema(db_path)
    now = _utc_local_iso()
    with _connect(db_path) as conn:
        conn.executemany(
            """INSERT INTO inventory_balances
               (product_id, current_stock, on_order, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(product_id) DO UPDATE SET
                   current_stock = excluded.current_stock,
                   on_order = excluded.on_order,
                   updated_at = excluded.updated_at""",
            [
                (str(row["product_id"]), float(row.get("current_stock", 0) or 0),
                 float(row.get("on_order", 0) or 0), now)
                for row in inventory.to_dict("records")
            ],
        )
        conn.commit()


def apply_inventory_balances(db_path: Path, inventory: pd.DataFrame) -> pd.DataFrame:
    """Overlay the persistent SQLite stock balances on the active product dataset."""
    ensure_v14_schema(db_path)
    result = inventory.copy(deep=True)
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT product_id, current_stock, on_order FROM inventory_balances").fetchall()
    balances = {str(row["product_id"]): row for row in rows}
    for idx, row in result.iterrows():
        balance = balances.get(str(row["product_id"]))
        if balance is not None:
            result.at[idx, "current_stock"] = float(balance["current_stock"])
            result.at[idx, "on_order"] = float(balance["on_order"])
    return result


def _update_balance(db_path: Path, product_id: str, stock_delta: float = 0, on_order_delta: float = 0) -> None:
    now = _utc_local_iso()
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM inventory_balances WHERE product_id = ?", (str(product_id),)).fetchone()
        if row is None:
            raise ValueError(f"No saved inventory balance exists for product {product_id}. Reload or import the inventory dataset first.")
        new_stock = float(row["current_stock"]) + float(stock_delta)
        new_on_order = float(row["on_order"]) + float(on_order_delta)
        if new_stock < -1e-9 or new_on_order < -1e-9:
            raise ValueError("The stock movement would make an inventory balance negative.")
        conn.execute(
            "UPDATE inventory_balances SET current_stock = ?, on_order = ?, updated_at = ? WHERE product_id = ?",
            (max(0.0, new_stock), max(0.0, new_on_order), now, str(product_id)),
        )
        conn.commit()


def mark_purchase_order_ordered(
    db_path: Path,
    po_id: int,
    ordered_date: str,
    expected_delivery_date: str,
    order_reference: str = "",
) -> None:
    """Record that an approved draft was actually sent/placed outside StockPilot.

    This function only records the user's statement; it does not contact a supplier.
    """
    ensure_v14_schema(db_path)
    ordered_date = str(ordered_date)
    expected_delivery_date = str(expected_delivery_date)
    try:
        placed = datetime.fromisoformat(ordered_date).date()
        expected = datetime.fromisoformat(expected_delivery_date).date()
    except ValueError as exc:
        raise ValueError("Order date and expected delivery date must be valid dates.") from exc
    if expected < placed:
        raise ValueError("Expected delivery date cannot be earlier than the order date.")

    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        po = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (int(po_id),)).fetchone()
        if po is None:
            raise ValueError(f"Purchase order #{po_id} was not found.")
        if po["status"] != "APPROVED":
            raise ValueError("Only an APPROVED purchase order can be marked as ordered.")
        if po["fulfillment_status"] != "NOT_ORDERED":
            raise ValueError(f"Purchase order #{po_id} is already {po['fulfillment_status']}.")
        balance = conn.execute("SELECT * FROM inventory_balances WHERE product_id = ?", (po["product_id"],)).fetchone()
        if balance is None:
            raise ValueError(f"No saved inventory balance exists for product {po['product_id']}.")
        conn.execute(
            "UPDATE purchase_orders SET fulfillment_status = 'ORDERED', ordered_at = ?, expected_delivery_date = ?, order_reference = ? WHERE po_id = ?",
            (ordered_date, expected_delivery_date, str(order_reference).strip(), int(po_id)),
        )
        conn.execute(
            "UPDATE inventory_balances SET on_order = on_order + ?, updated_at = ? WHERE product_id = ?",
            (float(po["quantity"]), _utc_local_iso(), po["product_id"]),
        )
        conn.commit()

    log_action(
        db_path, agent="Purchase Order Lifecycle", event_type="PO_ORDER_PLACED",
        problem=f"Approved purchase order #{po_id} was recorded as placed with the supplier.",
        recommendation="Track the expected delivery and record each goods receipt against this purchase order.",
        action="Order placement recorded internally. StockPilot did not send an email, API request or purchase order to the supplier.",
        approval_status="APPROVED", product_id=str(po["product_id"]),
        details={"po_id": int(po_id), "ordered_at": ordered_date, "expected_delivery_date": expected_delivery_date,
                 "order_reference": str(order_reference).strip(), "on_order_added": int(po["quantity"])},
    )


def record_goods_receipt(
    db_path: Path,
    po_id: int,
    quantity_received: int,
    received_date: str,
    unit_cost: float,
    reference: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a full or partial delivery and atomically update on-hand/on-order balances."""
    ensure_v14_schema(db_path)
    quantity_received = int(quantity_received)
    unit_cost = float(unit_cost)
    if quantity_received <= 0:
        raise ValueError("Received quantity must be greater than zero.")
    if unit_cost < 0:
        raise ValueError("Unit cost cannot be negative.")
    try:
        received_day = datetime.fromisoformat(str(received_date)).date()
    except ValueError as exc:
        raise ValueError("Receipt date must be a valid date.") from exc

    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        po = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (int(po_id),)).fetchone()
        if po is None:
            raise ValueError(f"Purchase order #{po_id} was not found.")
        if po["status"] != "APPROVED":
            raise ValueError("Goods can only be received against an APPROVED purchase order.")
        if po["fulfillment_status"] not in {"ORDERED", "PARTIALLY_RECEIVED"}:
            raise ValueError("Record the approved purchase order as placed before receiving goods.")
        if received_day < datetime.fromisoformat(po["ordered_at"]).date():
            raise ValueError("Receipt date cannot be earlier than the order date.")
        previously_received = conn.execute(
            "SELECT COALESCE(SUM(quantity_received), 0) AS qty FROM purchase_order_receipts WHERE po_id = ?",
            (int(po_id),),
        ).fetchone()["qty"]
        remaining = int(po["quantity"]) - int(previously_received)
        if quantity_received > remaining:
            raise ValueError(f"Cannot receive {quantity_received} units; only {remaining} unit(s) remain outstanding.")
        balance = conn.execute("SELECT * FROM inventory_balances WHERE product_id = ?", (po["product_id"],)).fetchone()
        if balance is None:
            raise ValueError(f"No saved inventory balance exists for product {po['product_id']}.")

        receipt_cursor = conn.execute(
            """INSERT INTO purchase_order_receipts
               (po_id, product_id, quantity_received, received_at, unit_cost, reference, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (int(po_id), str(po["product_id"]), quantity_received, received_day.isoformat(), unit_cost,
             str(reference).strip(), str(notes).strip()),
        )
        receipt_id = int(receipt_cursor.lastrowid)
        total_received = int(previously_received) + quantity_received
        complete = total_received == int(po["quantity"])
        new_fulfillment = "RECEIVED" if complete else "PARTIALLY_RECEIVED"
        conn.execute(
            "UPDATE purchase_orders SET fulfillment_status = ?, received_completed_at = ? WHERE po_id = ?",
            (new_fulfillment, received_day.isoformat() if complete else "", int(po_id)),
        )
        conn.execute(
            "UPDATE inventory_balances SET current_stock = current_stock + ?, on_order = MAX(0, on_order - ?), updated_at = ? WHERE product_id = ?",
            (quantity_received, quantity_received, _utc_local_iso(), po["product_id"]),
        )
        new_balance = conn.execute("SELECT current_stock, on_order FROM inventory_balances WHERE product_id = ?", (po["product_id"],)).fetchone()
        conn.commit()

    log_action(
        db_path, agent="Goods Receipt Agent",
        event_type="GOODS_RECEIVED_COMPLETE" if complete else "GOODS_RECEIVED_PARTIAL",
        problem=f"Supplier delivery received for PO #{po_id} ({po['product_name']}).",
        recommendation="Verify the received quantity and condition against the supplier's delivery note.",
        action=f"Recorded receipt of {quantity_received} unit(s). Total received: {total_received}/{int(po['quantity'])}. On-hand stock is now {float(new_balance['current_stock']):g}.",
        approval_status="RECEIVED" if complete else "PARTIALLY_RECEIVED",
        product_id=str(po["product_id"]),
        details={"po_id": int(po_id), "receipt_id": receipt_id, "quantity_received": quantity_received,
                 "total_received": total_received, "ordered_quantity": int(po["quantity"]),
                 "unit_cost": unit_cost, "receipt_value": round(quantity_received * unit_cost, 2),
                 "received_date": received_day.isoformat(), "current_stock": float(new_balance["current_stock"]),
                 "on_order": float(new_balance["on_order"])},
    )
    return {"receipt_id": receipt_id, "po_id": int(po_id), "quantity_received": quantity_received,
            "total_received": total_received, "ordered_quantity": int(po["quantity"]),
            "fulfillment_status": new_fulfillment, "current_stock": float(new_balance["current_stock"]),
            "on_order": float(new_balance["on_order"]), "receipt_value": round(quantity_received * unit_cost, 2)}


def close_purchase_order(db_path: Path, po_id: int) -> None:
    ensure_v14_schema(db_path)
    with _connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        po = conn.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (int(po_id),)).fetchone()
        if po is None:
            raise ValueError(f"Purchase order #{po_id} was not found.")
        received = conn.execute(
            "SELECT COALESCE(SUM(quantity_received), 0) AS qty FROM purchase_order_receipts WHERE po_id = ?",
            (int(po_id),),
        ).fetchone()["qty"]
        if po["fulfillment_status"] != "RECEIVED" or int(received) != int(po["quantity"]):
            raise ValueError("A purchase order can only be closed after its full quantity has been received.")
        closed_at = _utc_local_iso()
        conn.execute(
            "UPDATE purchase_orders SET fulfillment_status = 'CLOSED', closed_at = ? WHERE po_id = ?",
            (closed_at, int(po_id)),
        )
        conn.commit()
    log_action(
        db_path, agent="Purchase Order Lifecycle", event_type="PO_CLOSED",
        problem=f"Purchase order #{po_id} has been fully received.",
        recommendation="Retain the receipt and delivery references for audit purposes.",
        action=f"Purchase order #{po_id} closed after receiving {int(received)} unit(s).",
        approval_status="CLOSED", product_id=str(po["product_id"]),
        details={"po_id": int(po_id), "quantity_received": int(received), "closed_at": closed_at},
    )


def list_purchase_order_receipts(db_path: Path, po_id: int | None = None) -> pd.DataFrame:
    ensure_v14_schema(db_path)
    query = """SELECT r.receipt_id, r.po_id, r.product_id, p.product_name, r.quantity_received,
                      r.received_at, r.unit_cost, (r.quantity_received * r.unit_cost) AS receipt_value,
                      r.reference, r.notes
               FROM purchase_order_receipts r
               LEFT JOIN purchase_orders p ON p.po_id = r.po_id"""
    params: tuple[Any, ...] = ()
    if po_id is not None:
        query += " WHERE r.po_id = ?"
        params = (int(po_id),)
    query += " ORDER BY r.receipt_id DESC"
    with _connect(db_path) as conn:
        return pd.read_sql_query(query, conn, params=params)


def get_supplier_delivery_performance(db_path: Path) -> pd.DataFrame:
    """Return empirical delivery metrics from fully received POs with expected dates."""
    ensure_v14_schema(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """SELECT po_id, supplier_id, ordered_at, expected_delivery_date, received_completed_at, quantity
               FROM purchase_orders
               WHERE status = 'APPROVED'
                 AND fulfillment_status IN ('RECEIVED', 'CLOSED')
                 AND ordered_at <> '' AND expected_delivery_date <> '' AND received_completed_at <> ''"""
        ).fetchall()
    metrics: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        try:
            placed = datetime.fromisoformat(row["ordered_at"]).date()
            expected = datetime.fromisoformat(row["expected_delivery_date"]).date()
            received = datetime.fromisoformat(row["received_completed_at"]).date()
        except (TypeError, ValueError):
            continue
        metrics.setdefault(str(row["supplier_id"]), []).append({
            "po_id": int(row["po_id"]),
            "actual_lead_time_days": max(0, (received - placed).days),
            "on_time": received <= expected,
        })
    output = []
    for supplier_id, orders in metrics.items():
        total = len(orders)
        on_time = sum(1 for order in orders if order["on_time"])
        output.append({
            "supplier_id": supplier_id,
            "completed_orders": total,
            "on_time_orders": on_time,
            "late_orders": total - on_time,
            "recorded_on_time_rate": round(on_time / total, 4),
            "avg_actual_lead_time_days": round(sum(o["actual_lead_time_days"] for o in orders) / total, 1),
        })
    return pd.DataFrame(output, columns=[
        "supplier_id", "completed_orders", "on_time_orders", "late_orders",
        "recorded_on_time_rate", "avg_actual_lead_time_days",
    ])
