"""Rule-based store-health evaluation, independent of I/O and persistence."""


def _critical_reasons(latest_status, out_of_stock_count):
    reasons = []
    if latest_status == "failed":
        reasons.append({
            "code": "latest_sync_failed",
            "message": "The latest synchronization run failed.",
        })
    if out_of_stock_count > 0:
        reasons.append({
            "code": "out_of_stock",
            "message": f"{out_of_stock_count} variant(s) are out of stock.",
        })
    return reasons


def _attention_reasons(low_inventory_count, incomplete_orders,
                       missing_cost_alerts, recent_failures):
    reasons = []
    if low_inventory_count > 0:
        reasons.append({
            "code": "low_inventory",
            "message": f"{low_inventory_count} variant(s) are at or below the low-inventory threshold.",
        })
    if incomplete_orders > 0:
        reasons.append({
            "code": "incomplete_financial_data",
            "message": f"{incomplete_orders} order(s) have incomplete financial data.",
        })
    if missing_cost_alerts > 0:
        reasons.append({
            "code": "missing_cost",
            "message": f"{missing_cost_alerts} open missing-cost alert(s) require configuration.",
        })
    if recent_failures > 0:
        reasons.append({
            "code": "recent_sync_failures",
            "message": f"{recent_failures} failed synchronization run(s) were found in the recent history.",
        })
    return reasons


def _classify_health(critical_reasons, attention_reasons):
    if critical_reasons:
        return "critical", "Immediate store attention is required."
    if attention_reasons:
        return "attention", "The store is operating, but some items require attention."
    return "healthy", "No current health issues were detected."


def build_health_summary(*, inventory_summary: dict, profitability_summary: dict,
                         alert_summary: dict, sync_summary: dict, open_alerts: list) -> dict:
    """Preserve the V1 rule order, output contract and event-alert semantics."""
    latest_status = sync_summary.get("latest_status")
    out_of_stock_count = inventory_summary.get("out_of_stock_variants", 0)
    low_inventory_count = inventory_summary.get("low_inventory_variants", 0)
    incomplete_orders = profitability_summary.get("orders_financially_incomplete", 0)
    recent_failures = sync_summary.get("recent_failures", 0)
    missing_cost_alerts = sum(1 for alert in open_alerts if alert.get("alert_type") == "missing_cost")

    critical_reasons = _critical_reasons(latest_status, out_of_stock_count)
    attention_reasons = _attention_reasons(low_inventory_count, incomplete_orders,
                                           missing_cost_alerts, recent_failures)
    status, headline = _classify_health(critical_reasons, attention_reasons)
    reasons = critical_reasons + attention_reasons
    return {
        "status": status,
        "headline": headline,
        "reason_count": len(reasons),
        "critical_reason_count": len(critical_reasons),
        "attention_reason_count": len(attention_reasons),
        "reasons": reasons,
        "checks": {
            "latest_sync_successful": latest_status == "success",
            "no_out_of_stock_variants": out_of_stock_count == 0,
            "no_low_inventory_variants": low_inventory_count == 0,
            "financial_data_complete": incomplete_orders == 0,
            "no_open_missing_cost_alerts": missing_cost_alerts == 0,
            "no_recent_sync_failures": recent_failures == 0,
        },
        "context": {
            "open_alerts": alert_summary.get("open_total", 0),
            "recent_runs_checked": sync_summary.get("recent_runs_checked", 0),
        },
    }
