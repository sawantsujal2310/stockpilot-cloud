from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

_REQUIRED_TABLES = {"purchase_orders", "action_log", "monitor_runs"}


def validate_database_file(path: Path) -> tuple[bool, str]:
    try:
        with sqlite3.connect(path, timeout=10) as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                return False, f"SQLite integrity check failed: {integrity}"
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            missing = sorted(_REQUIRED_TABLES - tables)
            if missing:
                return False, "This file does not appear to be a StockPilot database. Missing: " + ", ".join(missing)
        return True, "Database passed SQLite integrity and StockPilot table checks."
    except sqlite3.Error as exc:
        return False, f"Could not read SQLite database: {exc}"


def restore_database(db_path: Path, uploaded_bytes: bytes) -> tuple[Path | None, str]:
    """Back up the current database, validate upload, then atomically replace the live file."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = db_path.with_name(db_path.name + ".restore.tmp")
    temp_path.write_bytes(uploaded_bytes)
    valid, message = validate_database_file(temp_path)
    if not valid:
        temp_path.unlink(missing_ok=True)
        return None, message

    backup_path: Path | None = None
    if db_path.exists():
        # Flush/checkpoint the live WAL before backing up or replacing the main file.
        try:
            with sqlite3.connect(db_path, timeout=30) as live_conn:
                live_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            temp_path.unlink(missing_ok=True)
            return None, "Could not checkpoint the existing cloud database. No restore was performed."
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = db_path.with_name(f"{db_path.stem}_before_restore_{stamp}{db_path.suffix}")
        shutil.copy2(db_path, backup_path)

    # Old WAL sidecars belong to the database being replaced and must not be replayed
    # against the uploaded database with the same filename.
    Path(str(db_path) + "-wal").unlink(missing_ok=True)
    Path(str(db_path) + "-shm").unlink(missing_ok=True)
    temp_path.replace(db_path)
    return backup_path, "Database restored successfully. The application will refresh its database schema on the next run."


def database_backup_bytes(db_path: Path) -> bytes:
    """Create a transactionally consistent SQLite backup, including committed WAL data."""
    temp_path = db_path.with_name(db_path.name + ".download-backup.tmp")
    try:
        with sqlite3.connect(db_path, timeout=30) as source:
            with sqlite3.connect(temp_path, timeout=30) as destination:
                source.backup(destination)
        return temp_path.read_bytes()
    finally:
        temp_path.unlink(missing_ok=True)
