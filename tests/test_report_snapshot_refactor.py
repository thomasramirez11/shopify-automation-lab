"""Characterize the full report contract and read ordering before refactoring."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from services.report_service import ReportService

NOW = datetime(2026, 12, 11, 2, 30, 59, 123456, tzinfo=timezone.utc)
KEYS = ['generated_at_utc', 'report_context', 'health', 'store', 'orders',
        'profitability', 'today', 'inventory', 'recent_changes', 'alerts', 'sync_health']
READS = ['products', 'variants', ('changes', 3), 'orders', 'snapshots',
         'alerts', ('runs', 5), 'count', ('items', 'today'), ('items', 'old'), ('items', 'today')]


def fixture(*, empty=False, fail=None, bad_date=False, report_timezone='America/Bogota'):
    calls = []
    orders = [] if empty else [
        {'shopify_order_id': 'today', 'order_name': '#2', 'created_at': '2026-12-11T01:00:00Z'},
        {'shopify_order_id': 'old', 'order_name': '#1', 'created_at': '2026-12-10T04:59:59Z'},
    ]
    if bad_date:
        orders[0]['created_at'] = 'invalid'
    rows = {
        'products': [] if empty else [{}],
        'variants': [] if empty else [{'inventory_quantity': 0}, {'inventory_quantity': None}],
        ('changes', 3): [], 'orders': orders,
        'snapshots': [] if empty else [
            {'shopify_order_id': 'today', 'currency_code': 'USD', 'line_revenue': '10',
             'line_cost': '4', 'estimated_gross_profit': '6', 'quantity': 1,
             'calculated_at': '2026-12-01T00:00:00Z'},
            {'shopify_order_id': 'old', 'currency_code': 'COP', 'line_revenue': '10000',
             'line_cost': '4000', 'estimated_gross_profit': '6000', 'quantity': 1},
        ],
        'alerts': [] if empty else [{'severity': 'warning', 'alert_type': 'missing_cost'}],
        ('runs', 5): [] if empty else [{'id': 81, 'status': 'success', 'started_at': 's', 'completed_at': 'e'}],
        'count': 0 if empty else 2, ('items', 'today'): [1], ('items', 'old'): [1],
    }

    def read(key):
        calls.append(key)
        if key == fail:
            raise RuntimeError('repository failed')
        return rows[key]

    service = ReportService(
        product_repository=SimpleNamespace(get_all_products=lambda: read('products'),
            get_all_variants=lambda: read('variants'), get_recent_variant_changes=lambda *, limit: read(('changes', limit))),
        order_repository=SimpleNamespace(get_all_orders=lambda: read('orders'), count_line_items=lambda: read('count'),
            get_line_items_for_order=lambda key: read(('items', key))),
        profit_snapshot_repository=SimpleNamespace(get_all_snapshots=lambda: read('snapshots')),
        alert_repository=SimpleNamespace(get_open_alerts=lambda: read('alerts')),
        sync_run_repository=SimpleNamespace(get_recent_runs=lambda *, limit: read(('runs', limit))),
        low_inventory_threshold=5, recent_change_limit=3, report_timezone=report_timezone,
    )
    return service, calls, rows


def test_full_report_contract_and_read_order():
    service, calls, rows = fixture()
    before = deepcopy(rows)
    result = service.generate_store_health_snapshot(now_utc=NOW)
    assert list(result) == KEYS
    assert result['generated_at_utc'] == '2026-12-11T02:30:59+00:00'
    assert result['report_context'] == {'timezone': 'America/Bogota', 'local_date': '2026-12-10'}
    assert result['store'] == {'products_monitored': 1, 'variants_monitored': 2}
    assert result['orders'] == {'total_orders': 2, 'total_line_items': 2, 'orders_today': 1,
        'latest_order_name': '#2', 'latest_order_created_at': '2026-12-11T01:00:00Z'}
    assert result['profitability']['currency_codes'] == ['COP', 'USD']
    assert result['profitability']['merchandise_revenue'] is None
    assert result['profitability']['orders_financially_complete'] == 2
    assert result['today'] == {'local_date': '2026-12-10', 'orders': 1,
        'orders_financially_complete': 1, 'orders_financially_incomplete': 0, 'profit_snapshots': 1,
        'currency_count': 1, 'currency_codes': ['USD'], 'single_currency_code': 'USD',
        'merchandise_revenue': '10.00', 'product_cost': '4.00', 'estimated_gross_profit': '6.00',
        'gross_margin_percent': '60.00', 'by_currency': {'USD': {'merchandise_revenue': '10.00',
        'product_cost': '4.00', 'estimated_gross_profit': '6.00', 'gross_margin_percent': '60.00',
        'total_quantity': 1, 'financial_line_items': 1}}}
    assert result['inventory'] == {'low_inventory_threshold': 5, 'inventory_known_variants': 1,
        'low_inventory_variants': 1, 'out_of_stock_variants': 1}
    assert result['recent_changes'] == {'limit': 3, 'changes_returned': 0, 'price_changes': 0,
        'inventory_changes': 0, 'items': []}
    assert result['alerts']['by_type']['missing_cost'] == 1
    assert result['sync_health']['latest_run_id'] == 81
    assert result['health']['status'] == 'critical'
    assert [r['code'] for r in result['health']['reasons']] == ['out_of_stock', 'low_inventory', 'missing_cost']
    assert calls == READS
    assert rows == before


def test_empty_report():
    service, calls, _ = fixture(empty=True)
    result = service.generate_store_health_snapshot(now_utc=NOW)
    assert list(result) == KEYS
    assert result['health']['status'] == 'healthy'
    assert result['today']['orders'] == result['profitability']['orders_total'] == 0
    assert result['today']['gross_margin_percent'] is None
    assert calls == READS[:8]


@pytest.mark.parametrize('failed_key', READS[:8])
def test_repository_failures_do_not_trigger_later_reads(failed_key):
    service, calls, _ = fixture(fail=failed_key)
    with pytest.raises(RuntimeError, match='repository failed'):
        service.generate_store_health_snapshot(now_utc=NOW)
    assert calls == READS[:READS.index(failed_key)+1]


def test_invalid_order_timestamp_fails_before_snapshot_read():
    service, calls, _ = fixture(bad_date=True)
    with pytest.raises(ValueError):
        service.generate_store_health_snapshot(now_utc=NOW)
    assert calls == READS[:4]


def test_naive_now_rejected_before_repository_reads():
    service, calls, _ = fixture()
    with pytest.raises(ValueError, match='timezone information'):
        service.generate_store_health_snapshot(now_utc=NOW.replace(tzinfo=None))
    assert calls == []


def test_utc_business_date():
    service, _, _ = fixture(report_timezone='UTC')
    result = service.generate_store_health_snapshot(now_utc=NOW)
    assert result['report_context'] == {'timezone': 'UTC', 'local_date': '2026-12-11'}
    assert result['today']['orders'] == 1
    assert result['today']['merchandise_revenue'] == '10.00'


def test_repeat_snapshot_does_not_reuse_previous_report():
    service, calls, rows = fixture()
    first = service.generate_store_health_snapshot(now_utc=NOW)
    rows['variants'][0]['inventory_quantity'] = 20
    second = service.generate_store_health_snapshot(now_utc=NOW)
    assert first['inventory']['out_of_stock_variants'] == 1
    assert second['inventory']['out_of_stock_variants'] == 0
    assert calls == READS * 2
