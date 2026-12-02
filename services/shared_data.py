from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from services.data_service import (
    load_default_data,
    normalize_inventory,
    normalize_sales,
    normalize_suppliers,
)

_DATA_FILES = {
    "inventory": "inventory.csv",
    "sales": "sales.csv",
    "suppliers": "suppliers.csv",
}


def _atomic_write_csv(df: pd.DataFrame, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    df.to_csv(temporary, index=False)
    os.replace(temporary, destination)


def shared_data_fingerprint(shared_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Return a lightweight version token so active browser sessions notice shared uploads."""
    result: list[tuple[str, int, int]] = []
    for filename in _DATA_FILES.values():
        path = shared_dir / filename
        try:
            stat = path.stat()
            result.append((filename, stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            result.append((filename, -1, -1))
    return tuple(result)


def load_shared_data(sample_dir: Path, shared_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load the shared workspace dataset, seeding missing files from bundled demo data."""
    shared_dir.mkdir(parents=True, exist_ok=True)
    defaults = load_default_data(sample_dir)
    normalizers = (normalize_inventory, normalize_sales, normalize_suppliers)
    loaded: list[pd.DataFrame] = []

    for key, filename, default_df, normalizer in zip(
        ("inventory", "sales", "suppliers"),
        _DATA_FILES.values(),
        defaults,
        normalizers,
    ):
        path = shared_dir / filename
        if not path.exists():
            _atomic_write_csv(default_df, path)
            loaded.append(default_df.copy())
            continue
        try:
            current = pd.read_csv(path)
            loaded.append(normalizer(current))
        except Exception:
            # Do not silently overwrite a damaged shared file; fail visibly so an admin can restore it.
            raise ValueError(f"The shared {key} dataset ({path.name}) could not be loaded. Restore a valid CSV from Data & Settings.")

    return loaded[0], loaded[1], loaded[2]


def save_shared_data(
    inventory: pd.DataFrame,
    sales: pd.DataFrame,
    suppliers: pd.DataFrame,
    shared_dir: Path,
) -> None:
    """Persist all three datasets for every signed-in user of the shared workspace."""
    shared_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_csv(normalize_inventory(inventory), shared_dir / _DATA_FILES["inventory"])
    _atomic_write_csv(normalize_sales(sales), shared_dir / _DATA_FILES["sales"])
    _atomic_write_csv(normalize_suppliers(suppliers), shared_dir / _DATA_FILES["suppliers"])
