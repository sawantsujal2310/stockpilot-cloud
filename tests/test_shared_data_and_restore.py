from pathlib import Path

import pandas as pd

from services.data_service import load_default_data
from services.database import init_db, create_purchase_order_draft, list_purchase_orders
from services.db_restore import restore_database, validate_database_file
from services.shared_data import load_shared_data, save_shared_data, shared_data_fingerprint


def test_shared_data_is_seeded_and_reloaded_across_sessions(tmp_path):
    sample_dir = Path(__file__).resolve().parents[1] / "data"
    shared_dir = tmp_path / "shared"
    inv, sales, suppliers = load_shared_data(sample_dir, shared_dir)
    assert len(inv) == 25
    first_fingerprint = shared_data_fingerprint(shared_dir)

    inv = inv.copy()
    inv.loc[inv["product_id"] == "P100", "current_stock"] = 77
    save_shared_data(inv, sales, suppliers, shared_dir)

    inv_again, sales_again, suppliers_again = load_shared_data(sample_dir, shared_dir)
    assert int(inv_again.loc[inv_again["product_id"] == "P100", "current_stock"].iloc[0]) == 77
    assert len(sales_again) == len(sales)
    assert len(suppliers_again) == len(suppliers)
    assert shared_data_fingerprint(shared_dir) != first_fingerprint


def test_database_restore_validates_backs_up_and_restores(tmp_path):
    live_db = tmp_path / "live.db"
    uploaded_db = tmp_path / "uploaded.db"
    init_db(live_db)
    init_db(uploaded_db)
    product = {
        "product_id": "P100", "product_name": "Wireless Mouse", "supplier_id": "S01", "unit_cost": 350,
    }
    create_purchase_order_draft(uploaded_db, product, 3, "Restore test")
    # A file upload transfers the main .db file only, so checkpoint any SQLite WAL first.
    import sqlite3
    with sqlite3.connect(uploaded_db) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    uploaded_bytes = uploaded_db.read_bytes()

    backup_path, message = restore_database(live_db, uploaded_bytes)
    assert "restored successfully" in message.lower()
    assert backup_path is not None and backup_path.exists()
    restored = list_purchase_orders(live_db)
    assert len(restored) == 1
    assert int(restored.iloc[0]["quantity"]) == 3


def test_invalid_database_does_not_replace_live_database(tmp_path):
    live_db = tmp_path / "live.db"
    init_db(live_db)
    before = live_db.read_bytes()
    backup_path, message = restore_database(live_db, b"not a sqlite database")
    assert backup_path is None
    assert "could not read" in message.lower()
    assert live_db.read_bytes() == before


def test_shared_data_restore_does_not_modify_bundled_sample_files(tmp_path):
    sample_dir = Path(__file__).resolve().parents[1] / "data"
    original_inv, _, _ = load_default_data(sample_dir)
    shared_dir = tmp_path / "shared"
    inv, sales, suppliers = load_shared_data(sample_dir, shared_dir)
    inv.loc[inv["product_id"] == "P100", "current_stock"] = 88
    save_shared_data(inv, sales, suppliers, shared_dir)
    unchanged_sample, _, _ = load_default_data(sample_dir)
    assert int(unchanged_sample.loc[unchanged_sample["product_id"] == "P100", "current_stock"].iloc[0]) == int(
        original_inv.loc[original_inv["product_id"] == "P100", "current_stock"].iloc[0]
    )
