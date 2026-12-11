"""Characterize the existing store-health reporting contract before extraction."""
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
    )


HEADLINES = {
    "critical": "Immediate store attention is required.",
    "attention": "The store is operating, but some items require attention.",
    "healthy": "No current health issues were detected.",
}
REASONS = [
    ("latest_sync_failed", "The latest synchronization run failed."),
    ("out_of_stock", "2 variant(s) are out of stock."),
    ("low_inventory", "3 variant(s) are at or below the low-inventory threshold."),
    ("incomplete_financial_data", "4 order(s) have incomplete financial data."),
    ("missing_cost", "2 open missing-cost alert(s) require configuration."),
    ("recent_sync_failures", "1 failed synchronization run(s) were found in the recent history."),
]


def build(service, *, latest="success", stock=0, low=0, incomplete=0,
          missing=0, failures=0, alerts=None):
    return service._build_health_summary(
        inventory_summary={"out_of_stock_variants": stock, "low_inventory_variants": low},
        profitability_summary={"orders_financially_incomplete": incomplete},
        alert_summary={"open_total": 9},
        sync_summary={"latest_status": latest, "recent_failures": failures, "recent_runs_checked": 5},
        open_alerts=[{"alert_type": "missing_cost"}] * missing + (alerts or []),
    )


@pytest.mark.parametrize("kwargs,reason_indices,status", [
    ({}, [], "healthy"),
    ({"latest": "failed"}, [0], "critical"),
    ({"stock": 2}, [1], "critical"),
    ({"low": 3}, [2], "attention"),
    ({"incomplete": 4}, [3], "attention"),
    ({"missing": 2}, [4], "attention"),
    ({"failures": 1}, [5], "attention"),
    ({"latest": "failed", "stock": 2, "low": 3, "incomplete": 4, "missing": 2, "failures": 1}, list(range(6)), "critical"),
    ({"low": 3, "incomplete": 4, "missing": 2, "failures": 1}, [2, 3, 4, 5], "attention"),
    ({"stock": 2, "missing": 2}, [1, 4], "critical"),
    ({"latest": None}, [], "healthy"),
    ({"latest": "running"}, [], "healthy"),
    ({"alerts": [{"alert_type": "new_order"}, {"alert_type": "sync_failure"}, {}, {"alert_type": "low_inventory"}]}, [], "healthy"),
    ({"missing": 2, "alerts": [{"alert_type": "new_order"}, {"alert_type": "sync_failure"}]}, [4], "attention"),
])
def test_full_health_contract(service, kwargs, reason_indices, status):
    expected_reasons = [{"code": REASONS[i][0], "message": REASONS[i][1]} for i in reason_indices]
    critical_count = sum(i < 2 for i in reason_indices)
    assert build(service, **kwargs) == {
        "status": status, "headline": HEADLINES[status],
        "reason_count": len(reason_indices), "critical_reason_count": critical_count,
        "attention_reason_count": len(reason_indices) - critical_count,
        "reasons": expected_reasons,
        "checks": {
            "latest_sync_successful": kwargs.get("latest", "success") == "success",
            "no_out_of_stock_variants": 1 not in reason_indices,
            "no_low_inventory_variants": 2 not in reason_indices,
            "financial_data_complete": 3 not in reason_indices,
            "no_open_missing_cost_alerts": 4 not in reason_indices,
            "no_recent_sync_failures": 5 not in reason_indices,
        },
        "context": {"open_alerts": 9, "recent_runs_checked": 5},
    }


def test_missing_keys_preserve_defaults(service):
    result = service._build_health_summary(inventory_summary={}, profitability_summary={},
                                           alert_summary={}, sync_summary={}, open_alerts=[])
    assert result == {
        "status": "healthy", "headline": HEADLINES["healthy"],
        "reason_count": 0, "critical_reason_count": 0, "attention_reason_count": 0,
        "reasons": [],
        "checks": {"latest_sync_successful": False, "no_out_of_stock_variants": True,
                   "no_low_inventory_variants": True, "financial_data_complete": True,
                   "no_open_missing_cost_alerts": True, "no_recent_sync_failures": True},
        "context": {"open_alerts": 0, "recent_runs_checked": 0},
    }


@pytest.mark.parametrize("field", ["stock", "low", "incomplete", "failures"])
def test_negative_counts_preserve_existing_semantics(service, field):
    result = build(service, **{field: -1})
    assert result["status"] == "healthy"
    assert result["reasons"] == []
    check = {"stock": "no_out_of_stock_variants", "low": "no_low_inventory_variants",
             "incomplete": "financial_data_complete", "failures": "no_recent_sync_failures"}[field]
    assert result["checks"][check] is False


def test_inputs_not_modified_and_results_independent(service):
    inputs = dict(inventory_summary={"out_of_stock_variants": 2}, profitability_summary={},
                  alert_summary={"open_total": 1}, sync_summary={"latest_status": "success"},
                  open_alerts=[{"alert_type": "missing_cost"}])
    original = deepcopy(inputs)
    first = service._build_health_summary(**inputs)
    first["reasons"][0]["message"] = "changed"
    first["checks"]["latest_sync_successful"] = False
    second = service._build_health_summary(**inputs)
    assert second["reasons"][0]["message"] == REASONS[1][1]
    assert second["checks"]["latest_sync_successful"] is True
    assert inputs == original
