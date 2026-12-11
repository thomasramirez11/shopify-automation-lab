"""Operational report summaries; no repository or provider access."""


def build_inventory_summary(*, variants: list, low_inventory_threshold: int) -> dict:
    """Count known, low and out-of-stock inventory independently."""
    low_inventory_count = 0
    out_of_stock_count = 0
    inventory_known_count = 0
    for variant in variants:
        inventory_quantity = variant.get('inventory_quantity')
        if inventory_quantity is None:
            continue
        inventory_known_count += 1
        if inventory_quantity <= 0:
            out_of_stock_count += 1
        if inventory_quantity <= low_inventory_threshold:
            low_inventory_count += 1
    return {
        'low_inventory_threshold': low_inventory_threshold,
        'inventory_known_variants': inventory_known_count,
        'low_inventory_variants': low_inventory_count,
        'out_of_stock_variants': out_of_stock_count,
    }


def build_recent_changes_summary(*, changes: list, recent_change_limit: int) -> dict:
    """Preserve repository ordering and describe the upstream query limit."""
    price_changes = 0
    inventory_changes = 0
    items = []
    for change in changes:
        field_name = change.get('field_name')
        if field_name == 'price':
            price_changes += 1
        if field_name == 'inventory_quantity':
            inventory_changes += 1
        items.append({
            'id': change['id'],
            'detected_at': change['detected_at'],
            'shopify_variant_id': change['shopify_variant_id'],
            'product_title': change['product_title'],
            'variant_title': change['variant_title'],
            'sku': change.get('sku'),
            'field_name': field_name,
            'old_value': change.get('old_value'),
            'new_value': change.get('new_value'),
        })
    return {
        'limit': recent_change_limit,
        'changes_returned': len(items),
        'price_changes': price_changes,
        'inventory_changes': inventory_changes,
        'items': items,
    }


def build_alert_summary(*, open_alerts: list) -> dict:
    """Count recognized categories while retaining all alerts in the total."""
    severity_counts = {'info': 0, 'warning': 0, 'error': 0, 'critical': 0}
    type_counts = {
        "new_order": 0, "missing_cost": 0,
        "low_inventory": 0, "sync_failure": 0,
    }
    for alert in open_alerts:
        severity = alert.get('severity')
        alert_type = alert.get('alert_type')
        if severity in severity_counts:
            severity_counts[severity] += 1
        if alert_type in type_counts:
            type_counts[alert_type] += 1
    return {
        'open_total': len(open_alerts),
        'by_severity': severity_counts,
        'by_type': type_counts,
    }


def build_sync_summary(*, recent_sync_runs: list) -> dict:
    """Summarize repository-ordered sync runs."""
    if not recent_sync_runs:
        return {
            'latest_run_id': None,
            'latest_status': None,
            'latest_started_at': None,
            'latest_completed_at': None,
            'recent_runs_checked': 0,
            'recent_failures': 0,
        }
    latest_run = recent_sync_runs[0]
    recent_failure_count = sum(
        1 for run in recent_sync_runs if run["status"] == "failed"
    )
    return {
        'latest_run_id': latest_run['id'],
        'latest_status': latest_run['status'],
        'latest_started_at': latest_run['started_at'],
        'latest_completed_at': latest_run['completed_at'],
        'recent_runs_checked': len(recent_sync_runs),
        'recent_failures': recent_failure_count,
    }
