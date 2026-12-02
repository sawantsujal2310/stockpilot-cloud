from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.data_service import load_default_data
from services.database import get_latest_monitor_run, init_db, list_action_log
from services.monitor_service import MonitorService


def test_one_time_monitor_scan_is_persisted(tmp_path):
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    db_path = tmp_path / "stockpilot_test.db"
    init_db(db_path)
    service = MonitorService(db_path)

    result = service.scan_once(inventory, sales, suppliers)

    latest = get_latest_monitor_run(db_path)
    assert latest is not None
    assert latest["status"] == "COMPLETED"
    assert latest["products_scanned"] == len(inventory)
    assert latest["critical_alerts"] + latest["warning_alerts"] + latest["info_alerts"] == len(result["alerts"])
    assert not list_action_log(db_path).empty


def test_scheduler_starts_runs_and_stops(tmp_path):
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    db_path = tmp_path / "stockpilot_scheduler_test.db"
    service = MonitorService(db_path)

    started = service.start(inventory, sales, suppliers, interval_minutes=1)
    assert started is True

    deadline = time.time() + 10
    latest = None
    while time.time() < deadline:
        latest = get_latest_monitor_run(db_path)
        if latest is not None:
            break
        time.sleep(0.1)

    assert latest is not None
    assert latest["status"] == "COMPLETED"
    assert service.is_running() is True
    assert service.stop() is True
    assert service.is_running() is False


def test_monitor_scan_can_run_auto_replenishment_and_persist_decisions(tmp_path):
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    from services.database import list_purchase_orders

    db_path = tmp_path / "stockpilot_auto_monitor_test.db"
    service = MonitorService(db_path)
    config = {
        "enabled": True,
        "max_line_value": 10_000,
        "max_cycle_value": 25_000,
        "max_drafts_per_cycle": 2,
        "max_open_drafts": 2,
        "max_open_value": 20_000,
        "rejected_cooldown_days": 7,
    }

    result = service.scan_once(inventory, sales, suppliers, auto_replenishment_config=config)
    latest = get_latest_monitor_run(db_path)
    pos = list_purchase_orders(db_path)

    assert latest is not None
    assert latest["status"] == "COMPLETED"
    assert len(latest["auto_replenishment"]) > 0
    assert len(pos) == 2
    assert result["auto_replenishment"] == latest["auto_replenishment"]
