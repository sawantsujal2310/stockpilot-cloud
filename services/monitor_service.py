from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from agents.decision_agent import DecisionAgent
from agents.replenishment_agent import AutonomousReplenishmentAgent
from services.database import init_db, record_monitor_run


class MonitorService:
    """Local scheduler for repeated monitoring and optional safe PO drafting.

    The worker never sends supplier communications, approves orders, initiates
    payments or performs external purchasing. Auto replenishment only creates
    internal PENDING_APPROVAL drafts within explicit guardrails.
    """

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        init_db(self.db_path)
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._interval_seconds = 60 * 60
        self._data: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame] | None = None
        self._auto_config: dict[str, Any] = {"enabled": False}
        self._last_error = ""

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def interval_seconds(self) -> int:
        with self._lock:
            return int(self._interval_seconds)

    def auto_replenishment_config(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._auto_config)

    def update_data_snapshot(
        self, inventory: pd.DataFrame, sales: pd.DataFrame, suppliers: pd.DataFrame
    ) -> None:
        """Refresh the data used by the next scheduled scan without resetting its timer."""
        with self._lock:
            self._data = (
                inventory.copy(deep=True),
                sales.copy(deep=True),
                suppliers.copy(deep=True),
            )

    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def start(
        self,
        inventory: pd.DataFrame,
        sales: pd.DataFrame,
        suppliers: pd.DataFrame,
        interval_minutes: int = 60,
        auto_replenishment_config: dict[str, Any] | None = None,
    ) -> bool:
        if interval_minutes < 1:
            raise ValueError("Monitoring interval must be at least one minute.")
        if inventory.empty:
            raise ValueError("Cannot start monitoring with an empty inventory dataset.")

        with self._lock:
            self._data = (
                inventory.copy(deep=True),
                sales.copy(deep=True),
                suppliers.copy(deep=True),
            )
            self._interval_seconds = int(interval_minutes) * 60
            self._auto_config = dict(auto_replenishment_config or {"enabled": False})
            self._last_error = ""
            if self._thread is not None and self._thread.is_alive():
                self._wake_event.set()
                return False
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="StockPilotMonitor",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout_seconds: float = 5.0) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                return True
            self._stop_event.set()
            self._wake_event.set()
        thread.join(timeout=timeout_seconds)
        return not thread.is_alive()

    def scan_once(
        self,
        inventory: pd.DataFrame,
        sales: pd.DataFrame,
        suppliers: pd.DataFrame,
        auto_replenishment_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one foreground scan and persist a scan-history entry."""
        return self._perform_scan(inventory, sales, suppliers, auto_replenishment_config)

    def _perform_scan(
        self,
        inventory: pd.DataFrame,
        sales: pd.DataFrame,
        suppliers: pd.DataFrame,
        auto_replenishment_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        started_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        try:
            result = DecisionAgent().run_scan(inventory, sales, suppliers, self.db_path)
            auto_decisions: list[dict[str, Any]] = []
            config = dict(auto_replenishment_config or {"enabled": False})
            if config.get("enabled", False):
                auto_decisions = AutonomousReplenishmentAgent().run(
                    inventory, result["recommendations"], self.db_path, config
                )
            alerts = result.get("alerts", [])
            counts = {
                severity.lower(): sum(1 for alert in alerts if alert.get("severity") == severity)
                for severity in ("CRITICAL", "WARNING", "INFO")
            }
            record_monitor_run(
                self.db_path,
                started_at=started_at,
                status="COMPLETED",
                products_scanned=len(inventory),
                critical_alerts=counts["critical"],
                warning_alerts=counts["warning"],
                info_alerts=counts["info"],
                alerts=alerts,
                auto_replenishment=auto_decisions,
            )
            result["auto_replenishment"] = auto_decisions
            with self._lock:
                self._last_error = ""
            return result
        except Exception as exc:
            record_monitor_run(
                self.db_path,
                started_at=started_at,
                status="FAILED",
                products_scanned=len(inventory),
                error_message=f"{type(exc).__name__}: {exc}",
            )
            with self._lock:
                self._last_error = f"{type(exc).__name__}: {exc}"
            raise

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                data = self._data
                interval = self._interval_seconds
                auto_config = dict(self._auto_config)
            if data is None:
                break
            try:
                self._perform_scan(*data, auto_config)
            except Exception:
                # Keep the scheduler alive after a failed cycle; latest error is visible in UI.
                pass
            self._wake_event.wait(timeout=interval)
            self._wake_event.clear()
