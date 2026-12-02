from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.inventory_agent import inspect_inventory
from agents.reorder_agent import ReorderAgent
from services.data_service import load_default_data


def test_sample_data_loads_and_recommendations_are_valid():
    inventory, sales, suppliers = load_default_data(ROOT / "data")
    assert len(inventory) >= 20
    assert len(sales) > 0
    assert len(suppliers) >= 3
    inspected = inspect_inventory(inventory, sales)
    recs = ReorderAgent().recommend(inventory, sales)
    assert len(inspected) == len(inventory)
    assert set(recs["urgency"]).issubset({"URGENT REORDER", "REORDER SOON", "MONITOR", "NO ACTION"})
    assert (recs["recommended_order_qty"] >= 0).all()


def test_intentional_out_of_stock_case_is_detected():
    inventory, sales, _ = load_default_data(ROOT / "data")
    inspected = inspect_inventory(inventory, sales)
    row = inspected[inspected["product_id"] == "P104"].iloc[0]
    assert row["stock_status"] == "OUT OF STOCK"
