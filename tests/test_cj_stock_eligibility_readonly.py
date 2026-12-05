"""V2.8D/5: factory/CJ custody rules, fail-closed review, and offline CLI tests."""
from __future__ import annotations

import io
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from scripts.cj_stock_eligibility_readonly import main
from supplier.adapters.cj_catalog import CJStockObservation, CJWarehouseStock
from supplier.policies.cj_stock_eligibility import (
    CJStockPolicyError,
    CJStockReviewPolicy,
    StockReviewStatus,
    WarehouseReviewStatus,
    review_cj_stock,
)

NOW = datetime(2026, 11, 27, 21, 30, tzinfo=timezone.utc)
VID = "1414489310727639040"


def warehouse(*, country="CN", area="1", managed=0, factory=29390, vid=VID):
    return CJWarehouseStock(
        vid=vid, area_id=area, warehouse="China Warehouse" if country == "CN" else "US Warehouse",
        country=country, total_inventory=managed + factory,
        cj_managed_inventory=managed, factory_inventory=factory,
    )


def observation(*rows, when=NOW):
    return CJStockObservation(vid=VID, observed_at_utc=when, warehouses=tuple(rows))


def policy(**changes):
    options = dict(destination_country="CO", review_origin_countries=("CN",))
    options.update(changes)
    return CJStockReviewPolicy(**options)


def evaluate(*rows, p=None, when=NOW, now=NOW):
    return review_cj_stock(observation(*rows, when=when), p or policy(), now_utc=now)


def test_01_real_observation_factory_only_is_excluded():
    result = evaluate(warehouse())
    assert result.status == StockReviewStatus.FACTORY_ONLY_EXCLUDED
    assert result.warehouses[0].preview_cj_only == 0
    assert result.warehouses[0].factory_reported == 29390


def test_02_zero_reported_stock_is_not_a_candidate():
    report = evaluate(warehouse(managed=0, factory=0))
    assert report.status == StockReviewStatus.NO_REPORTED_STOCK
    assert report.warehouses[0].status == WarehouseReviewStatus.NO_REPORTED_STOCK


def test_03_nonapproved_origin_cannot_produce_preview():
    report = evaluate(warehouse(managed=48, factory=10), p=policy(review_origin_countries=()))
    assert report.status == StockReviewStatus.ORIGIN_REVIEW_REQUIRED
    assert report.warehouses[0].preview_cj_only == 0


def test_04_positive_managed_stock_only_review_not_publish():
    report = evaluate(warehouse(managed=48, factory=10))
    assert report.status == StockReviewStatus.CJ_MANAGED_CANDIDATE_REVIEW
    assert report.warehouses[0].preview_cj_only == 46
    assert report.shopify_target_quantity is None
    assert not report.shopify_write_authorized


def test_05_factory_stock_never_influences_preview():
    r1 = evaluate(warehouse(managed=48, factory=10))
    r2 = evaluate(warehouse(managed=48, factory=2_000_000))
    assert r1.warehouses[0].preview_cj_only == r2.warehouses[0].preview_cj_only


def test_06_buffer_can_reduce_review_preview_to_zero():
    report = evaluate(warehouse(managed=1, factory=50))
    assert report.warehouses[0].preview_cj_only == 0
    assert report.status == StockReviewStatus.CJ_MANAGED_CANDIDATE_REVIEW


def test_07_review_cap_bounds_large_warehouse():
    report = evaluate(warehouse(managed=10000, factory=0))
    assert report.warehouses[0].preview_cj_only == 50


def test_08_explicit_buffer_and_cap_work():
    report = evaluate(warehouse(managed=20, factory=0),
                      p=policy(buffer_units=5, max_preview_units=6))
    assert report.warehouses[0].preview_cj_only == 6


def test_09_multiple_warehouses_are_not_merged_into_shopify_stock():
    report = evaluate(warehouse(managed=20, factory=10),
                      warehouse(area="2", country="US", managed=40, factory=100),
                      p=policy(review_origin_countries=("CN", "US")))
    assert [x.preview_cj_only for x in report.warehouses] == [18, 38]
    assert report.shopify_target_quantity is None


def test_10_absent_origin_selection_requires_review():
    report = evaluate(warehouse(managed=20, factory=0), p=CJStockReviewPolicy("CO"))
    assert report.status == StockReviewStatus.ORIGIN_REVIEW_REQUIRED


def test_11_old_api_retrieval_cannot_be_used_for_preview():
    report = evaluate(warehouse(managed=20, factory=0), when=NOW-timedelta(hours=1))
    assert report.status == StockReviewStatus.STALE_CAPTURE
    assert report.warehouses[0].preview_cj_only == 0


def test_12_future_observation_time_fails_closed():
    with pytest.raises(CJStockPolicyError, match="future"):
        evaluate(warehouse(), when=NOW+timedelta(minutes=2))


def test_13_timestamps_must_be_timezone_aware():
    with pytest.raises(CJStockPolicyError, match="timezone-aware"):
        evaluate(warehouse(), when=datetime(2026, 11, 27, 21, 30))


def test_14_current_time_must_be_timezone_aware():
    with pytest.raises(CJStockPolicyError, match="timezone-aware"):
        evaluate(warehouse(), now=datetime(2026, 11, 27, 21, 30))


def test_15_review_time_is_utc_normalized():
    from datetime import timezone as tz
    stamped = datetime(2026, 11, 27, 16, 30, tzinfo=tz(timedelta(hours=-5)))
    report = evaluate(warehouse(), when=stamped)
    assert report.captured_at_utc == NOW


def test_16_empty_supplier_warehouse_list_remains_blocked():
    report = evaluate()
    assert report.status == StockReviewStatus.NO_WAREHOUSE_DATA
    assert report.warehouses == ()


def test_17_country_code_rejects_lowercase_and_noniso_length():
    for bad in ("co", "COL", "C", "1A", "C0"):
        with pytest.raises(CJStockPolicyError):
            policy(destination_country=bad)


def test_18_origin_list_must_be_unique_and_tuple():
    for bad in (("CN", "CN"), ["CN"], ("cn",)):
        with pytest.raises(CJStockPolicyError):
            policy(review_origin_countries=bad)


def test_19_buffer_invalid_type_or_range_rejected():
    for bad in (-1, True, 1.1, 100001):
        with pytest.raises(CJStockPolicyError):
            policy(buffer_units=bad)


def test_20_cap_invalid_type_or_range_rejected():
    for bad in (0, True, 1.1, -2, 100001):
        with pytest.raises(CJStockPolicyError):
            policy(max_preview_units=bad)


def test_21_max_age_must_be_strict_and_bounded():
    for bad in (0, -1, True, 1.1, 61):
        with pytest.raises(CJStockPolicyError):
            policy(max_capture_age_minutes=bad)


def test_22_duplicate_warehouse_area_rejected():
    with pytest.raises(CJStockPolicyError, match="Duplicate"):
        evaluate(warehouse(), warehouse())


def test_23_wrong_variant_warehouse_rejected():
    with pytest.raises(CJStockPolicyError, match="identity"):
        evaluate(warehouse(vid="SOME-OTHER-VID"))


def test_24_invalid_stock_breakdown_rejected():
    broken = CJWarehouseStock(VID, "1", "China Warehouse", "CN", 900, 1, 2)
    with pytest.raises(CJStockPolicyError, match="breakdown"):
        evaluate(broken)


def test_25_bool_as_quantity_rejected():
    broken = CJWarehouseStock(VID, "1", "China Warehouse", "CN", 2, True, 1)
    with pytest.raises(CJStockPolicyError, match="integers"):
        evaluate(broken)


def test_26_invariant_never_authorizes_shipping_source_or_writes():
    report = evaluate(warehouse(managed=60, factory=30))
    assert report.supplier_as_of_verified is False
    assert report.shipping_route_verified is False
    assert report.inventory_ownership_verified is False
    assert report.shopify_write_authorized is False
    assert report.shopify_target_quantity is None


def test_27_cli_without_read_does_not_touch_credentials(monkeypatch):
    monkeypatch.delenv("CJ_API_KEY", raising=False)
    output = io.StringIO()
    with redirect_stdout(output):
        assert main(["--vid", VID, "--destination", "CO"]) == 0
    assert "NOT RUN" in output.getvalue()


def test_28_cli_missing_destination_blocks_without_cj_call(monkeypatch):
    output = io.StringIO()
    with patch("scripts.cj_stock_eligibility_readonly.CJAuthClient") as client:
        with redirect_stdout(output):
            assert main(["--vid", VID, "--read"]) == 2
        client.assert_not_called()
    assert "BLOCKED" in output.getvalue()


class FakeClient:
    calls = []
    def __init__(self, *, api_key):
        assert api_key == "FAKE-KEY-NOT-SECRET"
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def catalog_get(self, path, params):
        self.calls.append((path, params))
        assert path == "/api2.0/v1/product/stock/queryByVid"
        assert params == {"vid": VID}
        return [{
            "vid": VID, "areaId": 1, "areaEn": "China Warehouse", "countryCode": "CN",
            "totalInventoryNum": 29390, "cjInventoryNum": 0, "factoryInventoryNum": 29390,
        }]


def test_29_cli_full_path_factory_only_no_shopify_target(monkeypatch):
    monkeypatch.setenv("CJ_API_KEY", "FAKE-KEY-NOT-SECRET")
    FakeClient.calls = []
    output = io.StringIO()
    with patch("scripts.cj_stock_eligibility_readonly.CJAuthClient", FakeClient):
        with redirect_stdout(output):
            assert main(["--vid", VID, "--destination", "CO", "--review-origin", "CN", "--read"]) == 0
    text = output.getvalue()
    assert len(FakeClient.calls) == 1
    assert "FACTORY_ONLY_EXCLUDED" in text
    assert "CJ-managed=0 factory=29390" in text
    assert "SHOPIFY TARGET GENERATED: False" in text
    assert "FAKE-KEY" not in text


def test_30_cli_rejects_malformed_market_without_network(monkeypatch):
    monkeypatch.setenv("CJ_API_KEY", "FAKE-KEY-NOT-SECRET")
    output = io.StringIO()
    with patch("scripts.cj_stock_eligibility_readonly.CJAuthClient") as client:
        with redirect_stdout(output):
            assert main(["--vid", VID, "--destination", "col", "--read"]) == 2
        client.assert_not_called()
    assert "BLOCKED" in output.getvalue()


def test_31_cli_provider_error_does_not_print_raw_response_or_secret(monkeypatch):
    monkeypatch.setenv("CJ_API_KEY", "FAKE-KEY-NOT-SECRET")
    class BadClient(FakeClient):
        def catalog_get(self, path, params):
            return [{"vid": VID, "areaId": 1, "areaEn": "China Warehouse",
                     "countryCode": "CN", "totalInventoryNum": "SECRET-VALUE",
                     "cjInventoryNum": 0, "factoryInventoryNum": 0}]
    out = io.StringIO()
    with patch("scripts.cj_stock_eligibility_readonly.CJAuthClient", BadClient):
        with redirect_stdout(out):
            assert main(["--vid", VID, "--destination", "CO", "--read"]) == 2
    assert "BLOCKED" in out.getvalue()
    assert "SECRET-VALUE" not in out.getvalue()
    assert "FAKE-KEY" not in out.getvalue()
