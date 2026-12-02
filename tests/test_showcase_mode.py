from pathlib import Path

from services.database import create_purchase_order_draft, init_db, list_purchase_orders
from services.showcase import session_database_path, delete_session_database


def test_session_database_path_is_stable_within_one_browser_session(tmp_path, monkeypatch):
    import services.showcase as showcase

    monkeypatch.setattr(showcase, "gettempdir", lambda: str(tmp_path))
    session = {}
    first = session_database_path(session)
    second = session_database_path(session)
    assert first == second
    assert first.parent.parent == tmp_path / "stockpilot_showcase"
    assert session["stockpilot_showcase_session_id"]


def test_different_visitors_get_isolated_temporary_databases(tmp_path, monkeypatch):
    import services.showcase as showcase

    monkeypatch.setattr(showcase, "gettempdir", lambda: str(tmp_path))
    visitor_a = session_database_path({})
    visitor_b = session_database_path({})
    assert visitor_a != visitor_b

    init_db(visitor_a)
    init_db(visitor_b)
    product = {
        "product_id": "P-DEMO",
        "product_name": "Demo Product",
        "supplier_id": "S-DEMO",
        "unit_cost": 10,
    }
    create_purchase_order_draft(visitor_a, product, 2, "Session isolation test")

    assert len(list_purchase_orders(visitor_a)) == 1
    assert list_purchase_orders(visitor_b).empty

    delete_session_database(visitor_a)
    delete_session_database(visitor_b)
