"""Terminal-only rendering of alert and financial workflow results."""
from __future__ import annotations


def show_low_inventory_processing_started(threshold: int) -> None:
    """Display low-inventory alert processing start state."""
    print('Low-inventory alert processing')
    print('------------------------------')
    print(f'Configured threshold: {threshold}')


def show_active_low_inventory_alert(alert: dict) -> None:
    """Display one active low-inventory alert."""
    print(
        f"Active low-inventory alert: {alert['title']} "
        f"(Alert ID: {alert['id']}, Occurrences: {alert['occurrence_count']})"
    )


def show_resolved_low_inventory_alert(*, sku: str | None, inventory_quantity: int) -> None:
    """Display one resolved low-inventory alert."""
    print(f"Resolved low-inventory alert for SKU: {sku or 'NO-SKU'} (Inventory: {inventory_quantity})")


def show_low_inventory_summary(
    *, inventory_variants_checked: int, untracked_variants_skipped: int,
    processed_count: int, resolved_count: int,
) -> None:
    """Display the low-inventory processing summary."""
    if processed_count == 0:
        print('No active low-inventory conditions detected.')
    print(f'Inventory variants checked: {inventory_variants_checked}')
    print(f'Untracked variants skipped: {untracked_variants_skipped}')
    print(f'Low-inventory alerts processed: {processed_count}')
    print(f'Low-inventory alerts resolved: {resolved_count}')
    print()


def show_new_order_detection(new_orders: list[dict]) -> None:
    """Display newly detected Shopify orders."""
    print('New order detection')
    print('-------------------')
    print(f'New orders detected: {len(new_orders)}')
    if not new_orders:
        print('No new orders detected.')
    for order in new_orders:
        total_price_set = order.get('totalPriceSet') or {}
        shop_money = total_price_set.get('shopMoney') or {}
        total_amount = shop_money.get('amount') or '0.00'
        currency_code = shop_money.get('currencyCode') or 'N/A'
        print()
        print('*** NEW ORDER DETECTED ***')
        print(f"Order: {order['name']}")
        print(f'Total: ${total_amount} {currency_code}')
        line_item_edges = order.get('lineItems', {}).get('edges', [])
        print(f'Line items: {len(line_item_edges)}')
    print()


def show_new_order_alert_processing_started() -> None:
    """Display the start of new-order alert processing."""
    print('New-order alert processing')
    print('--------------------------')


def show_new_order_alert_created(*, order_name: str, alert_id: int) -> None:
    """Display one newly created order alert."""
    print(f'Alert created for order {order_name} (Alert ID: {alert_id})')


def show_new_order_alert_summary(processed_count: int) -> None:
    """Display new-order alert processing totals."""
    if processed_count == 0:
        print('No new-order alerts created.')
    print(f'New-order alerts processed: {processed_count}')
    print()


def show_financial_analysis_started() -> None:
    """Display the start of automated financial analysis."""
    print('Financial analysis')
    print('------------------')


def show_financial_processing_count(processed_count: int) -> None:
    """Display the number of stored orders processed financially."""
    print(f'Orders financially processed: {processed_count}')
    print()


def show_missing_cost_alert_summary(*, processed_alerts: list[dict], resolved_items: list[dict]) -> None:
    """Display the missing-cost alert lifecycle summary."""
    print('Missing-cost alert processing')
    print('-----------------------------')
    if processed_alerts:
        for alert in processed_alerts:
            print(
                f"Active missing-cost alert: {alert['title']} "
                f"(Alert ID: {alert['id']}, Occurrences: {alert['occurrence_count']})"
            )
    else:
        print('No missing-cost alerts active.')
    for resolved_item in resolved_items:
        print(f"Resolved missing-cost alert for SKU: {resolved_item.get('sku') or 'NO-SKU'}")
    print(f'Missing-cost alerts processed: {len(processed_alerts)}')
    print(f'Missing-cost alerts resolved: {len(resolved_items)}')
    print()


def show_financial_results(financial_results: list[dict]) -> None:
    """Display already-computed financial data without calculating profit."""
    if not financial_results:
        print("No stored orders available for financial analysis.")
        print()
    for result in financial_results:
        _show_financial_result(result)


def _show_financial_result(result: dict) -> None:
    print("=" * 50)
    print(f"Order: {result['order_name']}")
    print(f"Financial status: {result['financial_status'].upper()}")
    print(f"Line items seen: {result['line_items_seen']}")
    print(f"Snapshots created: {result['snapshots_created']}")
    print(f"Existing snapshots: {result['existing_snapshots']}")
    print(f"Missing costs: {result['missing_cost_count']}")
    summary = result["summary"]
    if summary is not None:
        _show_financial_summary(summary)
    elif result["missing_cost_count"] > 0:
        _show_missing_cost_details(result)
    else:
        print()
        print("No financial summary is currently available.")
    print()


def _show_financial_summary(summary: dict) -> None:
    currency_code = summary["currency_code"]
    print()
    print("Financial summary")
    print("-----------------")
    print(f"Merchandise revenue: {summary['merchandise_revenue']} {currency_code}")
    print(f"Product cost: {summary['product_cost']} {currency_code}")
    print(f"Estimated gross profit: {summary['estimated_gross_profit']} {currency_code}")
    margin = summary["gross_margin_percent"]
    if margin is not None:
        print(f"Gross margin: {margin}%")
    else:
        print("Gross margin: N/A")
    print(f"Total quantity: {summary['total_quantity']}")
    print(f"Financial line items: {summary['line_items_count']}")


def _show_missing_cost_details(result: dict) -> None:
    print()
    print("Missing cost configuration")
    print("--------------------------")
    for missing_item in result["missing_cost_items"]:
        print(f"SKU: {missing_item.get('sku') or 'NO-SKU'}")
        print(f"Variant ID: {missing_item.get('shopify_variant_id') or 'N/A'}")
        print()
    print("Profit summary unavailable until all product costs are configured.")


def show_financial_snapshot_status(stored_snapshot_count: int) -> None:
    """Display historical profit snapshot count."""
    print('Financial snapshot verification')
    print('-------------------------------')
    print(f'Profit snapshots stored: {stored_snapshot_count}')
    print()


def show_alert_database_status(*, open_alert_count: int, total_alert_count: int) -> None:
    """Display alert database counts."""
    print('Alert database verification')
    print('---------------------------')
    print(f'Open alerts: {open_alert_count}')
    print(f'Total alert history: {total_alert_count}')
    print()
