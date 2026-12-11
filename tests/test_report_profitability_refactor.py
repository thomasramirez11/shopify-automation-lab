"""Characterization tests for the V2.9 reporting extraction."""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from services.report_service import ReportService


def make_service(line_items=None):
    calls = []
    def lookup(order_id):
        calls.append(order_id)
        return (line_items or {}).get(order_id, [])
    service = ReportService(
        product_repository=SimpleNamespace(),
        order_repository=SimpleNamespace(get_line_items_for_order=lookup),
        alert_repository=SimpleNamespace(),
        sync_run_repository=SimpleNamespace(),
        profit_snapshot_repository=SimpleNamespace(),
        low_inventory_threshold=5,
    )
    return service, calls


def order(order_id):
    return {"shopify_order_id": order_id}


def snapshot(order_id="a", currency="USD", revenue="10", cost="4", profit="6", quantity=1):
    return {"shopify_order_id": order_id, "currency_code": currency,
            "line_revenue": revenue, "line_cost": cost,
            "estimated_gross_profit": profit, "quantity": quantity}


def summary(service, orders=(), snapshots=()):
    return service._build_profitability_summary(orders=list(orders), snapshots=list(snapshots))


def test_empty_summary_contract():
    service, calls = make_service()
    assert summary(service) == {
        "orders_total": 0, "orders_financially_complete": 0,
        "orders_financially_incomplete": 0, "profit_snapshots": 0,
        "currency_count": 0, "currency_codes": [], "single_currency_code": None,
        "merchandise_revenue": None, "product_cost": None,
        "estimated_gross_profit": None, "gross_margin_percent": None,
        "by_currency": {},
    }
    assert calls == []


def test_single_currency_exact_output():
    service, calls = make_service({"a": [1, 2]})
    result = summary(service, [order("a")], [snapshot(), snapshot(revenue="5", cost="3", profit="2", quantity="2")])
    assert result == {
        "orders_total": 1, "orders_financially_complete": 1,
        "orders_financially_incomplete": 0, "profit_snapshots": 2,
        "currency_count": 1, "currency_codes": ["USD"], "single_currency_code": "USD",
        "merchandise_revenue": "15.00", "product_cost": "7.00",
        "estimated_gross_profit": "8.00", "gross_margin_percent": "53.33",
        "by_currency": {"USD": {"merchandise_revenue": "15.00", "product_cost": "7.00",
            "estimated_gross_profit": "8.00", "gross_margin_percent": "53.33",
            "total_quantity": 3, "financial_line_items": 2}},
    }
    assert calls == ["a"]


def test_currencies_never_combined_and_normalized():
    service, _ = make_service()
    result = summary(service, snapshots=[snapshot(currency=" usd "), snapshot(currency="USD"), snapshot(currency="cop", revenue="10000", cost="4000", profit="6000")])
    assert result["currency_codes"] == ["COP", "USD"]
    assert result["single_currency_code"] is None
    for key in ("merchandise_revenue", "product_cost", "estimated_gross_profit", "gross_margin_percent"):
        assert result[key] is None
    assert result["by_currency"]["USD"]["merchandise_revenue"] == "20.00"
    assert result["by_currency"]["COP"]["merchandise_revenue"] == "10000.00"


@pytest.mark.parametrize("line_items,snapshot_count,complete", [([],0,0),([],1,0),([1],0,0),([1],1,1),([1],2,0),([1,2],1,0)])
def test_preserve_order_completeness_rule(line_items, snapshot_count, complete):
    service, calls = make_service({"a": line_items})
    result = summary(service, [order("a")], [snapshot() for _ in range(snapshot_count)])
    assert result["orders_financially_complete"] == complete
    assert result["orders_financially_incomplete"] == 1-complete
    assert calls == ["a"]


@pytest.mark.parametrize("revenue,cost,profit,margin", [("0","3","-3",None),("3","2","1","33.33"),("8","9","-1","-12.50"),("32","31","1","3.13")])
def test_margin_and_rounding(revenue,cost,profit,margin):
    service, _ = make_service()
    assert summary(service, snapshots=[snapshot(revenue=revenue,cost=cost,profit=profit)])["gross_margin_percent"] == margin


@pytest.mark.parametrize("key", ["line_revenue", "line_cost", "estimated_gross_profit"])
def test_invalid_decimal_error_preserved(key):
    service, _ = make_service()
    row = snapshot()
    row[key] = "invalid"
    with pytest.raises(ValueError, match=rf"^{key} must be a valid decimal value\.$"):
        summary(service, snapshots=[row])


def test_daily_summary_uses_same_contract():
    service, _ = make_service({"a": [1]})
    result = service._build_daily_performance_summary(local_date=date(2026,12,6), orders=[order("a")], snapshots=[snapshot()])
    assert result["local_date"] == "2026-12-06"
    assert result["orders"] == 1
    assert result["orders_financially_complete"] == 1
    assert result["gross_margin_percent"] == "60.00"
    assert result["by_currency"]["USD"]["product_cost"] == "4.00"


def test_no_order_lookup_for_empty_orders():
    service, _ = make_service()
    service.order_repository = SimpleNamespace()
    assert summary(service)["orders_total"] == 0


def test_preserves_custom_money_conversion_hooks():
    service, _ = make_service()
    service.MONEY_QUANTIZER = Decimal("0.001")
    seen = []
    def money_text(value):
        seen.append(value)
        return str(value)
    service._money_text = money_text
    result = summary(service, snapshots=[snapshot(revenue="3",cost="2",profit="1")])
    assert result["gross_margin_percent"] == "33.333"
    assert seen[-1] == Decimal("33.333")


def test_full_report_daily_and_historical_data():
    service, calls = make_service({"a": [1], "b": [2]})
    service.product_repository = SimpleNamespace(get_all_products=lambda: [], get_all_variants=lambda: [], get_recent_variant_changes=lambda **kwargs: [])
    service.order_repository.get_all_orders = lambda: [
        dict(order("a"), order_name="#a", created_at="2026-12-06T05:00:00Z"),
        dict(order("b"), order_name="#b", created_at="2026-12-06T04:59:59Z"),
    ]
    service.order_repository.count_line_items = lambda: 2
    service.profit_snapshot_repository.get_all_snapshots = lambda: [snapshot("a"), snapshot("b")]
    service.alert_repository.get_open_alerts = lambda: []
    service.sync_run_repository.get_recent_runs = lambda **kwargs: []
    result = service.generate_store_health_snapshot(now_utc=datetime(2026,12,6,12,tzinfo=timezone.utc))
    assert result["report_context"]["local_date"] == "2026-12-06"
    assert result["profitability"]["merchandise_revenue"] == "20.00"
    assert result["today"]["merchandise_revenue"] == "10.00"
    assert result["today"]["orders"] == 1
    assert calls == ["a", "b", "a"]
