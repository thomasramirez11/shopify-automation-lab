"""Characterize operational reporting before moving its pure summaries."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from services.report_service import ReportService


@pytest.fixture
def service():
    return ReportService(
        product_repository=SimpleNamespace(),
        order_repository=SimpleNamespace(),
        alert_repository=SimpleNamespace(),
        sync_run_repository=SimpleNamespace(),
        profit_snapshot_repository=SimpleNamespace(),
        low_inventory_threshold=5,
        recent_change_limit=2,
    )


@pytest.mark.parametrize("quantities,expected", [
    ([], (0, 0, 0)),
    ([None, None], (0, 0, 0)),
    ([0, -2, 5, 6, None], (4, 3, 2)),
    ([5, 5, 1, 100], (4, 3, 0)),
    ([0], (1, 1, 1)),
])
def test_inventory_counts(service, quantities, expected):
    variants = [{"inventory_quantity": q} for q in quantities]
    variants.append({})  # absent quantity is unknown, not zero
    known, low, out = expected
    assert service._build_inventory_summary(variants=variants) == {
        "low_inventory_threshold": 5, "inventory_known_variants": known,
        "low_inventory_variants": low, "out_of_stock_variants": out,
    }


def test_zero_threshold_and_draft_behavior(service):
    service.low_inventory_threshold = 0
    assert service._build_inventory_summary(variants=[
        {"inventory_quantity": 0, "status": "DRAFT"},
        {"inventory_quantity": 1, "status": "ACTIVE"},
    ]) == {"low_inventory_threshold": 0, "inventory_known_variants": 2,
           "low_inventory_variants": 1, "out_of_stock_variants": 1}


def change(id=1, field="price", **kwargs):
    return {"id": id, "detected_at": "2026-01-01", "shopify_variant_id": "v1",
            "product_title": "Shirt", "variant_title": "L", "sku": "s1",
            "field_name": field, "old_value": "5", "new_value": "6", **kwargs}


def test_empty_changes(service):
    assert service._build_recent_changes_summary(changes=[]) == {
        "limit": 2, "changes_returned": 0, "price_changes": 0,
        "inventory_changes": 0, "items": [],
    }


def test_mixed_changes_preserve_order_and_do_not_truncate(service):
    changes = [change(3, "inventory_quantity"), change(2), change(1, "other")]
    assert service._build_recent_changes_summary(changes=changes) == {
        "limit": 2, "changes_returned": 3, "price_changes": 1,
        "inventory_changes": 1, "items": changes,
    }


def test_changes_optional_fields(service):
    row = change()
    for key in ("field_name", "sku", "old_value", "new_value"):
        del row[key]
    expected = dict(row, field_name=None, sku=None, old_value=None, new_value=None)
    result = service._build_recent_changes_summary(changes=[row])
    assert result["items"] == [expected]
    assert result["price_changes"] == result["inventory_changes"] == 0


@pytest.mark.parametrize("missing", ["id", "detected_at", "shopify_variant_id", "product_title", "variant_title"])
def test_changes_missing_required_keys(service, missing):
    row = change()
    del row[missing]
    with pytest.raises(KeyError) as exc:
        service._build_recent_changes_summary(changes=[row])
    assert exc.value.args == (missing,)


@pytest.mark.parametrize("alerts,sev,types", [
    ([], (0, 0, 0, 0), (0, 0, 0, 0)),
    ([{"severity": "info", "alert_type": "new_order"}], (1, 0, 0, 0), (1, 0, 0, 0)),
    ([{"severity": "critical", "alert_type": "missing_cost"},
      {"severity": "warning", "alert_type": "low_inventory"},
      {"severity": "error", "alert_type": "sync_failure"}], (0, 1, 1, 1), (0, 1, 1, 1)),
    ([{"severity": "unknown", "alert_type": "new_order"},
      {"severity": "warning", "alert_type": "unknown"}, {}], (0, 1, 0, 0), (1, 0, 0, 0)),
    ([{"severity": "info", "alert_type": "new_order"}] * 3, (3, 0, 0, 0), (3, 0, 0, 0)),
])
def test_alert_counts(service, alerts, sev, types):
    assert service._build_alert_summary(open_alerts=alerts) == {
        "open_total": len(alerts),
        "by_severity": dict(zip(("info", "warning", "error", "critical"), sev)),
        "by_type": dict(zip(("new_order", "missing_cost", "low_inventory", "sync_failure"), types)),
    }


def run(id, status):
    return {"id": id, "status": status, "started_at": "start", "completed_at": None}


def test_no_sync_runs(service):
    assert service._build_sync_summary(recent_sync_runs=[]) == {
        "latest_run_id": None, "latest_status": None, "latest_started_at": None,
        "latest_completed_at": None, "recent_runs_checked": 0, "recent_failures": 0,
    }


@pytest.mark.parametrize("runs,failures", [
    ([run(2, "success"), run(1, "failed")], 1),
    ([run(3, "failed"), run(4, "running"), run(1, "failed")], 2),
    ([run(1, "FAILED"), run(2, None)], 0),
])
def test_sync_preserves_input_order_and_exact_status(service, runs, failures):
    latest = runs[0]
    assert service._build_sync_summary(recent_sync_runs=runs) == {
        "latest_run_id": latest["id"], "latest_status": latest["status"],
        "latest_started_at": latest["started_at"], "latest_completed_at": None,
        "recent_runs_checked": len(runs), "recent_failures": failures,
    }


def test_sync_missing_status_rejected(service):
    with pytest.raises(KeyError, match="status"):
        service._build_sync_summary(recent_sync_runs=[run(1, "success"), {}])


def test_input_unchanged_and_result_containers_independent(service):
    variants = [{"inventory_quantity": 1}]
    changes = [change()]
    alerts = [{"severity": "info", "alert_type": "new_order"}]
    runs = [run(1, "success")]
    original = deepcopy((variants, changes, alerts, runs))
    service._build_inventory_summary(variants=variants)["low_inventory_variants"] = 100
    service._build_recent_changes_summary(changes=changes)["items"][0]["id"] = 100
    service._build_alert_summary(open_alerts=alerts)["by_type"]["new_order"] = 100
    service._build_sync_summary(recent_sync_runs=runs)["latest_status"] = "changed"
    assert (variants, changes, alerts, runs) == original
    assert service._build_alert_summary(open_alerts=alerts)["by_type"]["new_order"] == 1
    assert service._build_recent_changes_summary(changes=changes)["items"][0]["id"] == 1
