"""Characterization tests captured from the original C/2 report formatter."""
from copy import deepcopy

import pytest

from services.report_formatter import TerminalReportFormatter


SECTION_CASES = [('single_currency',
  '_add_financial_lines',
  'financial_data',
  {'single_currency_code': 'USD',
   'merchandise_revenue': '25.00',
   'product_cost': '10.00',
   'estimated_gross_profit': '15.00',
   'gross_margin_percent': '60.00'},
  ['existing',
   'Merchandise revenue: 25.00 USD',
   'Product cost: 10.00 USD',
   'Estimated gross profit: 15.00 USD',
   'Gross margin: 60.00%'],
  None),
 ('single_currency_precedence',
  '_add_financial_lines',
  'financial_data',
  {'single_currency_code': 'USD',
   'merchandise_revenue': '25.00',
   'product_cost': '10.00',
   'estimated_gross_profit': '15.00',
   'gross_margin_percent': '60.00',
   'by_currency': {'COP': None}},
  ['existing',
   'Merchandise revenue: 25.00 USD',
   'Product cost: 10.00 USD',
   'Estimated gross profit: 15.00 USD',
   'Gross margin: 60.00%'],
  None),
 ('empty_financial',
  '_add_financial_lines',
  'financial_data',
  {},
  ['existing',
   'Merchandise revenue: N/A',
   'Product cost: N/A',
   'Estimated gross profit: N/A',
   'Gross margin: N/A'],
  None),
 ('zero_and_missing',
  '_add_financial_lines',
  'financial_data',
  {'single_currency_code': 'USD', 'merchandise_revenue': 0, 'gross_margin_percent': 0},
  ['existing',
   'Merchandise revenue: 0 USD',
   'Product cost: N/A',
   'Estimated gross profit: N/A',
   'Gross margin: 0%'],
  None),
 ('multi_currency',
  '_add_financial_lines',
  'financial_data',
  {'by_currency': {'USD': {'single_currency_code': 'USD',
                           'merchandise_revenue': '25.00',
                           'product_cost': '10.00',
                           'estimated_gross_profit': '15.00',
                           'gross_margin_percent': '60.00'},
                   'COP': {'merchandise_revenue': '10000', 'gross_margin_percent': None}}},
  ['existing',
   'Financial totals by currency:',
   '  COP',
   '    Revenue: 10000 COP',
   '    Cost: N/A',
   '    Gross profit: N/A',
   '    Margin: N/A',
   '  USD',
   '    Revenue: 25.00 USD',
   '    Cost: 10.00 USD',
   '    Gross profit: 15.00 USD',
   '    Margin: 60.00%'],
  None),
 ('empty_currency_code',
  '_add_financial_lines',
  'financial_data',
  {'single_currency_code': '', 'by_currency': {'USD': {}}},
  ['existing',
   'Financial totals by currency:',
   '  USD',
   '    Revenue: N/A',
   '    Cost: N/A',
   '    Gross profit: N/A',
   '    Margin: N/A'],
  None),
 ('recent_empty',
  '_add_recent_changes_section',
  'recent_changes',
  {},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: N/A',
   'No recent product changes recorded.',
   ''],
  None),
 ('recent_inventory',
  '_add_recent_changes_section',
  'recent_changes',
  {'changes_returned': 1,
   'items': [{'sku': 'TEST-01',
              'field_name': 'inventory_quantity',
              'old_value': 0,
              'new_value': 5,
              'detected_at': '2026-12-06T23:00:00Z'}]},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: 1',
   '  - TEST-01 | Inventory: 0 -> 5 | 2026-12-06T23:00:00Z',
   ''],
  None),
 ('recent_fallback',
  '_add_recent_changes_section',
  'recent_changes',
  {'changes_returned': 1,
   'items': [{'field_name': 'price', 'product_title': 'Cap', 'new_value': '20'}]},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: 1',
   '  - Cap / Unknown variant | Price: N/A -> 20 | N/A',
   ''],
  None),
 ('recent_unknown',
  '_add_recent_changes_section',
  'recent_changes',
  {'items': [{'field_name': 'other'}, {}]},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: N/A',
   '  - Unknown product / Unknown variant | other: N/A -> N/A | N/A',
   '  - Unknown product / Unknown variant | N/A: N/A -> N/A | N/A',
   ''],
  None),
 ('recent_limit',
  '_add_recent_changes_section',
  'recent_changes',
  {'changes_returned': 3,
   'items': [{'sku': 'TEST-01',
              'field_name': 'inventory_quantity',
              'old_value': 0,
              'new_value': 5,
              'detected_at': '2026-12-06T23:00:00Z'},
             {'sku': 'TEST-02',
              'field_name': 'inventory_quantity',
              'old_value': 0,
              'new_value': 5,
              'detected_at': '2026-12-06T23:00:00Z'},
             {'sku': 'HIDDEN',
              'field_name': 'inventory_quantity',
              'old_value': 0,
              'new_value': 5,
              'detected_at': '2026-12-06T23:00:00Z'}]},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: 3',
   '  - TEST-01 | Inventory: 0 -> 5 | 2026-12-06T23:00:00Z',
   '  - TEST-02 | Inventory: 0 -> 5 | 2026-12-06T23:00:00Z',
   '  ... 1 more change(s) available in report data.',
   ''],
  None),
 ('health_empty',
  '_add_health_section',
  'health',
  {},
  ['existing',
   'STORE HEALTH',
   '------------------------------------------------',
   'Status: UNKNOWN',
   'Summary: N/A',
   'Reasons: None',
   ''],
  None),
 ('health_reasons',
  '_add_health_section',
  'health',
  {'status': 'critical', 'headline': 'Attention', 'reasons': [{'message': 'A'}, {}]},
  ['existing',
   'STORE HEALTH',
   '------------------------------------------------',
   'Status: CRITICAL',
   'Summary: Attention',
   'Reasons:',
   '  - A',
   '  - N/A',
   ''],
  None),
 ('alerts_defaults',
  '_add_alert_section',
  'alerts',
  {},
  ['existing',
   'OPEN ALERTS',
   '------------------------------------------------',
   'Total: N/A',
   'Severity — Info: 0 | Warning: 0 | Error: 0 | Critical: 0',
   'Types — New order: 0 | Missing cost: 0 | Low inventory: 0 | Sync failure: 0',
   ''],
  None),
 ('inventory_zero',
  '_add_inventory_section',
  'inventory',
  {'out_of_stock_variants': 0},
  ['existing',
   'INVENTORY',
   '------------------------------------------------',
   'Configured low threshold: N/A',
   'Variants with known inventory: N/A',
   'Low inventory variants: N/A',
   'Out of stock variants: 0',
   ''],
  None),
 ('sync_missing',
  '_add_sync_section',
  'sync_health',
  {},
  ['existing',
   'SYNC HEALTH',
   '------------------------------------------------',
   'Latest run: N/A | N/A',
   'Started: N/A',
   'Completed: N/A',
   'Recent runs checked: N/A',
   'Recent failures: N/A',
   '',
   '================================================',
   'END OF REPORT'],
  None),
 ('sync_zero',
  '_add_sync_section',
  'sync_health',
  {'latest_run_id': 0, 'latest_status': 'failed'},
  ['existing',
   'SYNC HEALTH',
   '------------------------------------------------',
   'Latest run: #0 | FAILED',
   'Started: N/A',
   'Completed: N/A',
   'Recent runs checked: N/A',
   'Recent failures: N/A',
   '',
   '================================================',
   'END OF REPORT'],
  None),
 ('malformed_financial',
  '_add_financial_lines',
  'financial_data',
  {'by_currency': {'A': {}, 'B': None}},
  ['existing',
   'Financial totals by currency:',
   '  A',
   '    Revenue: N/A',
   '    Cost: N/A',
   '    Gross profit: N/A',
   '    Margin: N/A'],
  ('AttributeError', "'NoneType' object has no attribute 'get'")),
 ('malformed_recent',
  '_add_recent_changes_section',
  'recent_changes',
  {'items': [{'sku': 'TEST-01',
              'field_name': 'inventory_quantity',
              'old_value': 0,
              'new_value': 5,
              'detected_at': '2026-12-06T23:00:00Z'},
             None]},
  ['existing',
   'RECENT STORE CHANGES',
   '------------------------------------------------',
   'Recent changes available: N/A',
   '  - TEST-01 | Inventory: 0 -> 5 | 2026-12-06T23:00:00Z'],
  ('AttributeError', "'NoneType' object has no attribute 'get'")),
 ('malformed_alerts',
  '_add_alert_section',
  'alerts',
  {'by_type': None},
  ['existing'],
  ('AttributeError', "'NoneType' object has no attribute 'get'"))]

@pytest.mark.parametrize("name,method,arg,data,expected,error", SECTION_CASES,
                         ids=[case[0] for case in SECTION_CASES])
def test_section_output(name, method, arg, data, expected, error):
    formatter = TerminalReportFormatter(recent_changes_to_show=2)
    data = deepcopy(data)
    before = deepcopy(data)
    lines = ["existing"]
    if error is None:
        assert getattr(formatter, method)(lines=lines, **{arg: data}) is None
    else:
        with pytest.raises({"AttributeError": AttributeError}[error[0]]) as exc:
            getattr(formatter, method)(lines=lines, **{arg: data})
        assert str(exc.value) == error[1]
    assert lines == expected
    assert data == before


REPORT_CASES = [
    ('empty', {},
     (
         'SHOPIFY AUTOMATION LAB — DAILY REPORT\n'
         '================================================\n'
         'Business date: N/A\n'
         'Timezone: N/A\n'
         'Generated UTC: N/A\n'
         'Products / Variants monitored: N/A / N/A\n'
         '\n'
         'STORE HEALTH\n'
         '------------------------------------------------\n'
         'Status: UNKNOWN\n'
         'Summary: N/A\n'
         'Reasons: None\n'
         '\n'
         'TODAY\n'
         '------------------------------------------------\n'
         'Orders: N/A\n'
         'Financially complete: N/A\n'
         'Financially incomplete: N/A\n'
         'Merchandise revenue: N/A\n'
         'Product cost: N/A\n'
         'Estimated gross profit: N/A\n'
         'Gross margin: N/A\n'
         '\n'
         'HISTORICAL PERFORMANCE\n'
         '------------------------------------------------\n'
         'Orders: N/A\n'
         'Financially complete: N/A\n'
         'Financially incomplete: N/A\n'
         'Profit snapshots: N/A\n'
         'Merchandise revenue: N/A\n'
         'Product cost: N/A\n'
         'Estimated gross profit: N/A\n'
         'Gross margin: N/A\n'
         '\n'
         'INVENTORY\n'
         '------------------------------------------------\n'
         'Configured low threshold: N/A\n'
         'Variants with known inventory: N/A\n'
         'Low inventory variants: N/A\n'
         'Out of stock variants: N/A\n'
         '\n'
         'OPEN ALERTS\n'
         '------------------------------------------------\n'
         'Total: N/A\n'
         'Severity — Info: 0 | Warning: 0 | Error: 0 | Critical: 0\n'
         'Types — New order: 0 | Missing cost: 0 | Low inventory: 0 | Sync failure: 0\n'
         '\n'
         'RECENT STORE CHANGES\n'
         '------------------------------------------------\n'
         'Recent changes available: N/A\n'
         'No recent product changes recorded.\n'
         '\n'
         'SYNC HEALTH\n'
         '------------------------------------------------\n'
         'Latest run: N/A | N/A\n'
         'Started: N/A\n'
         'Completed: N/A\n'
         'Recent runs checked: N/A\n'
         'Recent failures: N/A\n'
         '\n'
         '================================================\n'
         'END OF REPORT'
     )),
    ('complete', {'report_context': {'local_date': '2026-12-06', 'timezone': 'America/Bogota'},
 'store': {'products_monitored': 1, 'variants_monitored': 2},
 'generated_at_utc': '2026-12-06T23:00:00Z',
 'health': {'status': 'attention',
            'headline': 'Review',
            'reasons': [{'message': 'Low stock'}]},
 'today': {'orders': 1,
           'orders_financially_complete': 1,
           'orders_financially_incomplete': 0,
           'single_currency_code': 'USD',
           'merchandise_revenue': '25.00',
           'product_cost': '10.00',
           'estimated_gross_profit': '15.00',
           'gross_margin_percent': '60.00'},
 'profitability': {'orders_total': 2,
                   'profit_snapshots': 2,
                   'by_currency': {'USD': {'single_currency_code': 'USD',
                                           'merchandise_revenue': '25.00',
                                           'product_cost': '10.00',
                                           'estimated_gross_profit': '15.00',
                                           'gross_margin_percent': '60.00'},
                                   'COP': {'merchandise_revenue': '10000'}}},
 'inventory': {'low_inventory_threshold': 5,
               'inventory_known_variants': 2,
               'low_inventory_variants': 1,
               'out_of_stock_variants': 0},
 'alerts': {'open_total': 1, 'by_type': {'low_inventory': 1}, 'by_severity': {'warning': 1}},
 'recent_changes': {'changes_returned': 1,
                    'items': [{'sku': 'TEST-01',
                               'field_name': 'inventory_quantity',
                               'old_value': 0,
                               'new_value': 5,
                               'detected_at': '2026-12-06T23:00:00Z'}]},
 'sync_health': {'latest_status': 'success', 'latest_run_id': 81, 'recent_failures': 0}},
     (
         'SHOPIFY AUTOMATION LAB — DAILY REPORT\n'
         '================================================\n'
         'Business date: 2026-12-06\n'
         'Timezone: America/Bogota\n'
         'Generated UTC: 2026-12-06T23:00:00Z\n'
         'Products / Variants monitored: 1 / 2\n'
         '\n'
         'STORE HEALTH\n'
         '------------------------------------------------\n'
         'Status: ATTENTION\n'
         'Summary: Review\n'
         'Reasons:\n'
         '  - Low stock\n'
         '\n'
         'TODAY\n'
         '------------------------------------------------\n'
         'Orders: 1\n'
         'Financially complete: 1\n'
         'Financially incomplete: 0\n'
         'Merchandise revenue: 25.00 USD\n'
         'Product cost: 10.00 USD\n'
         'Estimated gross profit: 15.00 USD\n'
         'Gross margin: 60.00%\n'
         '\n'
         'HISTORICAL PERFORMANCE\n'
         '------------------------------------------------\n'
         'Orders: 2\n'
         'Financially complete: N/A\n'
         'Financially incomplete: N/A\n'
         'Profit snapshots: 2\n'
         'Financial totals by currency:\n'
         '  COP\n'
         '    Revenue: 10000 COP\n'
         '    Cost: N/A\n'
         '    Gross profit: N/A\n'
         '    Margin: N/A\n'
         '  USD\n'
         '    Revenue: 25.00 USD\n'
         '    Cost: 10.00 USD\n'
         '    Gross profit: 15.00 USD\n'
         '    Margin: 60.00%\n'
         '\n'
         'INVENTORY\n'
         '------------------------------------------------\n'
         'Configured low threshold: 5\n'
         'Variants with known inventory: 2\n'
         'Low inventory variants: 1\n'
         'Out of stock variants: 0\n'
         '\n'
         'OPEN ALERTS\n'
         '------------------------------------------------\n'
         'Total: 1\n'
         'Severity — Info: 0 | Warning: 1 | Error: 0 | Critical: 0\n'
         'Types — New order: 0 | Missing cost: 0 | Low inventory: 1 | Sync failure: 0\n'
         '\n'
         'RECENT STORE CHANGES\n'
         '------------------------------------------------\n'
         'Recent changes available: 1\n'
         '  - TEST-01 | Inventory: 0 -> 5 | 2026-12-06T23:00:00Z\n'
         '\n'
         'SYNC HEALTH\n'
         '------------------------------------------------\n'
         'Latest run: #81 | SUCCESS\n'
         'Started: N/A\n'
         'Completed: N/A\n'
         'Recent runs checked: N/A\n'
         'Recent failures: 0\n'
         '\n'
         '================================================\n'
         'END OF REPORT'
     )),
]

@pytest.mark.parametrize("name,report,expected", REPORT_CASES,
                         ids=[case[0] for case in REPORT_CASES])
def test_complete_report(name, report, expected, capsys):
    report = deepcopy(report)
    before = deepcopy(report)
    assert TerminalReportFormatter(recent_changes_to_show=2).format_daily_report(report) == expected
    assert report == before
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


@pytest.mark.parametrize("value,message", [
    (True, "recent_changes_to_show must be an integer."),
    (2.5, "recent_changes_to_show must be an integer."),
    ("2", "recent_changes_to_show must be an integer."),
    (0, "recent_changes_to_show must be greater than zero."),
    (-1, "recent_changes_to_show must be greater than zero."),
])
def test_invalid_limit(value, message):
    with pytest.raises(ValueError) as exc:
        TerminalReportFormatter(recent_changes_to_show=value)
    assert str(exc.value) == message


def test_invalid_report():
    with pytest.raises(ValueError, match="report must be a dictionary"):
        TerminalReportFormatter().format_daily_report([])


def test_subclass_hooks_and_call_order():
    calls = []

    class CustomFormatter(TerminalReportFormatter):
        def _money_value(self, value, currency_code):
            calls.append(("money", value, currency_code))
            return "M"

        def _percent_value(self, value):
            calls.append(("percent", value))
            return "P"

        def _build_variant_label(self, change):
            calls.append(("variant", change))
            return "CUSTOM"

    formatter = CustomFormatter()
    lines = []
    formatter._add_financial_lines(lines=lines, financial_data={
        "single_currency_code": "USD", "merchandise_revenue": 1,
        "product_cost": 2, "estimated_gross_profit": 3, "gross_margin_percent": 4,
    })
    change = {"field_name": "price"}
    formatter._add_recent_changes_section(lines=lines, recent_changes={"items": [change]})
    assert calls == [("money", 1, "USD"), ("money", 2, "USD"),
                     ("money", 3, "USD"), ("percent", 4), ("variant", change)]
    assert lines[:4] == ["Merchandise revenue: M", "Product cost: M",
                         "Estimated gross profit: M", "Gross margin: P"]
    assert "  - CUSTOM | Price: N/A -> N/A | N/A" in lines
