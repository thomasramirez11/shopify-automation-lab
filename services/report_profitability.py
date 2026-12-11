"""Currency-safe profitability summaries for ReportService.

No provider calls or persistence: the caller supplies stored rows and the
existing order lookup and money conversion policies.
"""
from decimal import Decimal, ROUND_HALF_UP


def _count_order_completeness(orders, snapshots, get_line_items):
    """Preserve the existing count-based financial completeness rule."""
    snapshots_by_order = {}
    for snapshot in snapshots:
        snapshots_by_order.setdefault(snapshot["shopify_order_id"], []).append(snapshot)

    complete = incomplete = 0
    for order in orders:
        order_id = order["shopify_order_id"]
        line_items = get_line_items(order_id)
        order_snapshots = snapshots_by_order.get(order_id, [])
        if line_items and len(order_snapshots) == len(line_items):
            complete += 1
        else:
            incomplete += 1
    return complete, incomplete


def _accumulate_currency_totals(snapshots, to_decimal):
    """Aggregate stored financial values without mixing currencies."""
    totals = {}
    for snapshot in snapshots:
        currency = snapshot["currency_code"].strip().upper()
        bucket = totals.setdefault(currency, {
            "merchandise_revenue": Decimal("0.00"),
            "product_cost": Decimal("0.00"),
            "estimated_gross_profit": Decimal("0.00"),
            "quantity": 0,
            "line_items": 0,
        })
        bucket["merchandise_revenue"] += to_decimal(
            snapshot["line_revenue"], field_name="line_revenue"
        )
        bucket["product_cost"] += to_decimal(
            snapshot["line_cost"], field_name="line_cost"
        )
        bucket["estimated_gross_profit"] += to_decimal(
            snapshot["estimated_gross_profit"], field_name="estimated_gross_profit"
        )
        bucket["quantity"] += int(snapshot["quantity"])
        bucket["line_items"] += 1
    return totals


def _format_currency_totals(totals, money_text, money_quantizer):
    """Return the existing currency-level report format and margin policy."""
    formatted = {}
    for currency, bucket in totals.items():
        revenue = bucket["merchandise_revenue"]
        gross_profit = bucket["estimated_gross_profit"]
        margin = None if revenue == 0 else (
            gross_profit / revenue * Decimal("100")
        ).quantize(money_quantizer, rounding=ROUND_HALF_UP)
        formatted[currency] = {
            "merchandise_revenue": money_text(revenue),
            "product_cost": money_text(bucket["product_cost"]),
            "estimated_gross_profit": money_text(gross_profit),
            "gross_margin_percent": money_text(margin) if margin is not None else None,
            "total_quantity": bucket["quantity"],
            "financial_line_items": bucket["line_items"],
        }
    return formatted


def build_profitability_summary(
    *, orders: list, snapshots: list, get_line_items, to_decimal,
    money_text, money_quantizer: Decimal,
) -> dict:
    """Compose the same public report dictionary as the original service."""
    complete, incomplete = _count_order_completeness(orders, snapshots, get_line_items)
    totals = _accumulate_currency_totals(snapshots, to_decimal)
    formatted = _format_currency_totals(totals, money_text, money_quantizer)
    currency_codes = sorted(formatted.keys())
    single_code = currency_codes[0] if len(currency_codes) == 1 else None
    single_summary = formatted.get(single_code) if single_code else None
    return {
        "orders_total": len(orders),
        "orders_financially_complete": complete,
        "orders_financially_incomplete": incomplete,
        "profit_snapshots": len(snapshots),
        "currency_count": len(currency_codes),
        "currency_codes": currency_codes,
        "single_currency_code": single_code,
        "merchandise_revenue": single_summary["merchandise_revenue"] if single_summary else None,
        "product_cost": single_summary["product_cost"] if single_summary else None,
        "estimated_gross_profit": single_summary["estimated_gross_profit"] if single_summary else None,
        "gross_margin_percent": single_summary["gross_margin_percent"] if single_summary else None,
        "by_currency": formatted,
    }
