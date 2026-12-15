"""Characterization cases captured from the C/1 presenter before extraction.

Golden stdout includes all spaces, blank lines and partial output on exceptions.
No network or database access is needed.
"""
from copy import deepcopy

import pytest

from presentation import terminal_presenter


CASES = [
    ('show_low_inventory_processing_started',
     (5,),
     {},
     'Low-inventory alert processing\n------------------------------\nConfigured threshold: 5\n',
     None),
    ('show_active_low_inventory_alert',
     ({'title': 'Stock alert', 'id': 7, 'occurrence_count': 2},),
     {},
     'Active low-inventory alert: Stock alert (Alert ID: 7, Occurrences: 2)\n',
     None),
    ('show_resolved_low_inventory_alert',
     (),
     {'sku': None, 'inventory_quantity': 10},
     'Resolved low-inventory alert for SKU: NO-SKU (Inventory: 10)\n',
     None),
    ('show_resolved_low_inventory_alert',
     (),
     {'sku': 'ABC', 'inventory_quantity': 0},
     'Resolved low-inventory alert for SKU: ABC (Inventory: 0)\n',
     None),
    ('show_low_inventory_summary',
     (),
     {'inventory_variants_checked': 4,
      'untracked_variants_skipped': 1,
      'processed_count': 0,
      'resolved_count': 1},
     'No active low-inventory conditions detected.\n'
     'Inventory variants checked: 4\n'
     'Untracked variants skipped: 1\n'
     'Low-inventory alerts processed: 0\n'
     'Low-inventory alerts resolved: 1\n'
     '\n',
     None),
    ('show_low_inventory_summary',
     (),
     {'inventory_variants_checked': 4,
      'untracked_variants_skipped': 0,
      'processed_count': 2,
      'resolved_count': 0},
     'Inventory variants checked: 4\n'
     'Untracked variants skipped: 0\n'
     'Low-inventory alerts processed: 2\n'
     'Low-inventory alerts resolved: 0\n'
     '\n',
     None),
    ('show_new_order_detection',
     ([],),
     {},
     'New order detection\n-------------------\nNew orders detected: 0\nNo new orders detected.\n\n',
     None),
    ('show_new_order_detection',
     ([{'name': '#1004',
        'totalPriceSet': {'shopMoney': {'amount': '29.97', 'currencyCode': 'USD'}},
        'lineItems': {'edges': [{'node': {}}]}},
       {'name': '#1005', 'totalPriceSet': None}],),
     {},
     'New order detection\n'
     '-------------------\n'
     'New orders detected: 2\n'
     '\n'
     '*** NEW ORDER DETECTED ***\n'
     'Order: #1004\n'
     'Total: $29.97 USD\n'
     'Line items: 1\n'
     '\n'
     '*** NEW ORDER DETECTED ***\n'
     'Order: #1005\n'
     'Total: $0.00 N/A\n'
     'Line items: 0\n'
     '\n',
     None),
    ('show_new_order_alert_processing_started',
     (),
     {},
     'New-order alert processing\n--------------------------\n',
     None),
    ('show_new_order_alert_created',
     (),
     {'order_name': '#1004', 'alert_id': 6},
     'Alert created for order #1004 (Alert ID: 6)\n',
     None),
    ('show_new_order_alert_summary',
     (0,),
     {},
     'No new-order alerts created.\nNew-order alerts processed: 0\n\n',
     None),
    ('show_new_order_alert_summary', (2,), {}, 'New-order alerts processed: 2\n\n', None),
    ('show_financial_analysis_started', (), {}, 'Financial analysis\n------------------\n', None),
    ('show_financial_processing_count', (4,), {}, 'Orders financially processed: 4\n\n', None),
    ('show_missing_cost_alert_summary',
     (),
     {'processed_alerts': [], 'resolved_items': []},
     'Missing-cost alert processing\n'
     '-----------------------------\n'
     'No missing-cost alerts active.\n'
     'Missing-cost alerts processed: 0\n'
     'Missing-cost alerts resolved: 0\n'
     '\n',
     None),
    ('show_missing_cost_alert_summary',
     (),
     {'processed_alerts': [{'title': 'Stock alert', 'id': 7, 'occurrence_count': 2}],
      'resolved_items': [{'sku': 'ABC'}, {}]},
     'Missing-cost alert processing\n'
     '-----------------------------\n'
     'Active missing-cost alert: Stock alert (Alert ID: 7, Occurrences: 2)\n'
     'Resolved missing-cost alert for SKU: ABC\n'
     'Resolved missing-cost alert for SKU: NO-SKU\n'
     'Missing-cost alerts processed: 1\n'
     'Missing-cost alerts resolved: 2\n'
     '\n',
     None),
    ('show_financial_results',
     ([],),
     {},
     'No stored orders available for financial analysis.\n\n',
     None),
    ('show_financial_results',
     ([{'order_name': '#1004',
        'financial_status': 'complete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 0,
        'missing_cost_items': [],
        'summary': {'currency_code': 'USD',
                    'merchandise_revenue': '25.00',
                    'product_cost': '10.00',
                    'estimated_gross_profit': '15.00',
                    'gross_margin_percent': '60.00',
                    'total_quantity': 2,
                    'line_items_count': 1}},
       {'order_name': '#1004',
        'financial_status': 'incomplete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 2,
        'missing_cost_items': [{'sku': 'ABC', 'shopify_variant_id': 'variant-1'}, {'sku': None}],
        'summary': None},
       {'order_name': '#1004',
        'financial_status': 'complete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 0,
        'missing_cost_items': [],
        'summary': None}],),
     {},
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: COMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 0\n'
     '\n'
     'Financial summary\n'
     '-----------------\n'
     'Merchandise revenue: 25.00 USD\n'
     'Product cost: 10.00 USD\n'
     'Estimated gross profit: 15.00 USD\n'
     'Gross margin: 60.00%\n'
     'Total quantity: 2\n'
     'Financial line items: 1\n'
     '\n'
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: INCOMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 2\n'
     '\n'
     'Missing cost configuration\n'
     '--------------------------\n'
     'SKU: ABC\n'
     'Variant ID: variant-1\n'
     '\n'
     'SKU: NO-SKU\n'
     'Variant ID: N/A\n'
     '\n'
     'Profit summary unavailable until all product costs are configured.\n'
     '\n'
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: COMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 0\n'
     '\n'
     'No financial summary is currently available.\n'
     '\n',
     None),
    ('show_financial_results',
     ([{'order_name': '#1004',
        'financial_status': 'complete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 0,
        'missing_cost_items': [],
        'summary': {'currency_code': 'USD',
                    'merchandise_revenue': '25.00',
                    'product_cost': '10.00',
                    'estimated_gross_profit': '15.00',
                    'gross_margin_percent': None,
                    'total_quantity': 2,
                    'line_items_count': 1}},
       {'order_name': '#1004',
        'financial_status': 'complete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 0,
        'missing_cost_items': [],
        'summary': {'currency_code': 'COP',
                    'merchandise_revenue': '25.00',
                    'product_cost': '10.00',
                    'estimated_gross_profit': '15.00',
                    'gross_margin_percent': 0,
                    'total_quantity': 2,
                    'line_items_count': 1}}],),
     {},
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: COMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 0\n'
     '\n'
     'Financial summary\n'
     '-----------------\n'
     'Merchandise revenue: 25.00 USD\n'
     'Product cost: 10.00 USD\n'
     'Estimated gross profit: 15.00 USD\n'
     'Gross margin: N/A\n'
     'Total quantity: 2\n'
     'Financial line items: 1\n'
     '\n'
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: COMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 0\n'
     '\n'
     'Financial summary\n'
     '-----------------\n'
     'Merchandise revenue: 25.00 COP\n'
     'Product cost: 10.00 COP\n'
     'Estimated gross profit: 15.00 COP\n'
     'Gross margin: 0%\n'
     'Total quantity: 2\n'
     'Financial line items: 1\n'
     '\n',
     None),
    ('show_financial_snapshot_status',
     (4,),
     {},
     'Financial snapshot verification\n-------------------------------\nProfit snapshots stored: 4\n\n',
     None),
    ('show_alert_database_status',
     (),
     {'open_alert_count': 5, 'total_alert_count': 7},
     'Alert database verification\n'
     '---------------------------\n'
     'Open alerts: 5\n'
     'Total alert history: 7\n'
     '\n',
     None),
    ('show_active_low_inventory_alert', ({'title': 'bad'},), {}, '', ('KeyError', "'id'")),
    ('show_new_order_detection',
     ([{'name': '#bad', 'lineItems': None}],),
     {},
     'New order detection\n'
     '-------------------\n'
     'New orders detected: 1\n'
     '\n'
     '*** NEW ORDER DETECTED ***\n'
     'Order: #bad\n'
     'Total: $0.00 N/A\n',
     ('AttributeError', "'NoneType' object has no attribute 'get'")),
    ('show_financial_results',
     ([{'order_name': '#1004',
        'financial_status': 'complete',
        'line_items_seen': 1,
        'snapshots_created': 1,
        'existing_snapshots': 0,
        'missing_cost_count': 0,
        'missing_cost_items': [],
        'summary': {'currency_code': 'USD', 'merchandise_revenue': '1'}}],),
     {},
     '==================================================\n'
     'Order: #1004\n'
     'Financial status: COMPLETE\n'
     'Line items seen: 1\n'
     'Snapshots created: 1\n'
     'Existing snapshots: 0\n'
     'Missing costs: 0\n'
     '\n'
     'Financial summary\n'
     '-----------------\n'
     'Merchandise revenue: 1 USD\n',
     ('KeyError', "'product_cost'")),
    ('show_missing_cost_alert_summary',
     (),
     {'processed_alerts': [{'title': 'Stock alert', 'id': 7, 'occurrence_count': 2}, {'title': 'bad'}],
      'resolved_items': []},
     'Missing-cost alert processing\n'
     '-----------------------------\n'
     'Active missing-cost alert: Stock alert (Alert ID: 7, Occurrences: 2)\n',
     ('KeyError', "'id'")),
]


@pytest.mark.parametrize("name,args,kwargs,expected,error", CASES,
                         ids=[f"{row[0]}-{i}" for i, row in enumerate(CASES)])
def test_exact_presentation_contract(name, args, kwargs, expected, error, capsys):
    before = deepcopy((args, kwargs))
    function = getattr(terminal_presenter, name)
    if error is None:
        assert function(*args, **kwargs) is None
    else:
        with pytest.raises(Exception) as raised:
            function(*args, **kwargs)
        assert (type(raised.value).__name__, str(raised.value)) == error
    captured = capsys.readouterr()
    assert captured.out == expected
    assert captured.err == ""
    assert (args, kwargs) == before
