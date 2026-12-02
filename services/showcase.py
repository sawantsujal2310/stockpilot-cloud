from __future__ import annotations

import uuid
from pathlib import Path
from tempfile import gettempdir
from typing import MutableMapping, Any


def session_database_path(session_state: MutableMapping[str, Any]) -> Path:
    """Return an isolated, temporary SQLite path for one Streamlit browser session.

    This is intentionally non-durable: the public showcase is for exploration with
    synthetic data, not shared business operations or permanent transaction storage.
    """
    session_id = session_state.get("stockpilot_showcase_session_id")
    if not session_id:
        session_id = uuid.uuid4().hex
        session_state["stockpilot_showcase_session_id"] = session_id
    path = Path(gettempdir()) / "stockpilot_showcase" / str(session_id) / "inventory_ai.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def delete_session_database(db_path: Path) -> None:
    """Remove the current session database and SQLite sidecar files."""
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
