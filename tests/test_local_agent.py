from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.local_assistant import LocalAgentOrchestrator
from services.data_service import load_default_data
from services.database import init_db, list_purchase_orders


def datasets():
    return load_default_data(ROOT / "data")


def test_reorder_query_routes_to_reorder_agent():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask("Which products need immediate reordering?")
    assert "reorder" in result.answer.lower()
    assert "generate_reorder_recommendations" in result.tools_used
    assert "Reorder Decision Agent" in result.agents_used


def test_supplier_query_routes_to_supplier_agent():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask("Which supplier has the highest delivery risk?")
    assert "supplier risk" in result.answer.lower()
    assert "get_supplier_risks" in result.tools_used


def test_product_query_returns_product_specific_explanation():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask("Why does P102 need to be reordered?")
    assert "P102" in result.answer
    assert "Decision rationale" in result.answer
    assert "Demand Forecasting Agent" in result.agents_used


def test_explicit_draft_po_creates_pending_approval(tmp_path):
    inventory, sales, suppliers = datasets()
    db_path = tmp_path / "test.db"
    init_db(db_path)
    result = LocalAgentOrchestrator(inventory, sales, suppliers, db_path).ask(
        "Create a draft purchase order for 50 units of P102."
    )
    assert "PENDING_APPROVAL" in result.answer
    pos = list_purchase_orders(db_path)
    assert len(pos) == 1
    assert int(pos.iloc[0]["quantity"]) == 50
    assert pos.iloc[0]["product_id"] == "P102"


def test_non_draft_purchase_language_does_not_create_po(tmp_path):
    inventory, sales, suppliers = datasets()
    db_path = tmp_path / "test.db"
    init_db(db_path)
    LocalAgentOrchestrator(inventory, sales, suppliers, db_path).ask("Should I order 50 units of P102?")
    assert list_purchase_orders(db_path).empty


def test_stockout_query_routes_to_inventory_monitoring_agent():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask(
        "Which products may stock out before the supplier can deliver?"
    )
    assert "stockout" in result.tools_used[0]
    assert "Inventory Monitoring Agent" in result.agents_used


def test_overstock_query_with_dead_stock_exclusion_returns_overstock_only():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask(
        "List all overstocked products and exclude dead-stock products."
    )
    assert "P122" in result.answer
    assert "OVERSTOCK" in result.answer
    assert "P121" not in result.answer
    assert "Inventory Optimization Agent" in result.agents_used


def test_dead_stock_query_does_not_include_overstocked_product():
    inventory, sales, suppliers = datasets()
    result = LocalAgentOrchestrator(inventory, sales, suppliers).ask(
        "Which products are dead stock?"
    )
    assert "P121" in result.answer
    assert "P122" not in result.answer

