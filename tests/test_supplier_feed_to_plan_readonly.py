"""V2.8D/1 supplier-derived planning, all reads and no Shopify writes."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from supplier.comparison.models import ShopifyVariantState
from supplier.comparison.snapshot import ShopifyComparisonSnapshot
from supplier.adapters.json_file_supplier import SupplierFeedError
from supplier.lifecycle.feed_to_plan import (
    FeedGateStatus, FeedPlanError, build_supplier_feed_dry_run,
)
from supplier.mapping.json_loader import SupplierMappingFeedError
from supplier.plan.models import SyncPlanAction

NOW = datetime(2026, 11, 26, 16, 0, tzinfo=timezone.utc)


def feed_record(sku, qty, cost, updated=NOW):
    return {"sku": sku, "name": sku, "available": qty, "cost": str(cost),
            "currency": "USD", "updated_at": updated.isoformat()}


def map_record(sku, gid, shopify_sku):
    return {"supplier_code": "demo_supplier", "supplier_sku": sku,
            "shopify_variant_id": f"gid://shopify/ProductVariant/{gid}",
            "shopify_sku": shopify_sku, "active": True}


def data(tmp_path):
    feed = tmp_path / "feed.json"
    mappings = tmp_path / "mappings.json"
    feed.write_text(json.dumps([
        feed_record("SUP-CAP-001", 25, "4.25"),
        feed_record("SUP-SHIRT-L", 40, "3.00")
    ]), encoding="utf-8")
    mappings.write_text(json.dumps([
        map_record("SUP-CAP-001", 1001, "AUTO-Cap-001"),
        map_record("SUP-SHIRT-L", 1002, "AUTO-shirt-L")
    ]), encoding="utf-8")

    calls = []
    def reader(gid):
        calls.append(gid)
        vals = {
            "gid://shopify/ProductVariant/1001": ("AUTO-Cap-001", 26, Decimal("4.25")),
            "gid://shopify/ProductVariant/1002": ("AUTO-shirt-L", 42, Decimal("3.00")),
        }
        if gid not in vals:
            return None
        sku, qty, cost = vals[gid]
        return ShopifyComparisonSnapshot(
            shopify_variant=ShopifyVariantState(gid, sku, qty),
            stored_cost=cost, cost_currency="USD", cost_source="TEST",
        )
    return feed, mappings, reader, calls


def build(tmp_path, **kwargs):
    feed, mapping, reader, calls = data(tmp_path)
    report = build_supplier_feed_dry_run(
        feed_path=feed, mapping_path=mapping, supplier_code="demo_supplier",
        snapshot_reader=reader, now=NOW, **kwargs,
    )
    return report, feed, mapping, calls


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, rows):
    path.write_text(json.dumps(rows), encoding="utf-8")


def test_fresh_supplier_feed_becomes_real_mapped_dry_run(tmp_path):
    report, _, _, calls = build(tmp_path)
    assert report.status == FeedGateStatus.UNVERIFIED_OWNERSHIP
    assert report.plan.planned_mutations == 2
    assert [(x.shopify_sku, x.current_inventory_quantity,
             x.proposed_inventory_quantity) for x in report.plan.items] == [
        ("AUTO-Cap-001", 26, 25), ("AUTO-shirt-L", 42, 40),
    ]
    assert len(calls) == 2
    assert report.execution_authorized is False
    assert report.live_shopify_writes == report.project_sqlite_writes == 0


def test_fresh_report_is_deterministic(tmp_path):
    first, feed, mapping, calls = build(tmp_path)
    second = build_supplier_feed_dry_run(
        feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=lambda gid: None,
        now=NOW - timedelta(days=30),
    )
    assert second.status == FeedGateStatus.FUTURE_TIMESTAMP
    assert second.plan is None
    assert first.feed_digest == second.feed_digest
    assert first.mapping_digest == second.mapping_digest


def test_original_sample_is_stale_and_never_reads_snapshot(tmp_path):
    feed, mapping, reader, calls = data(tmp_path)
    rows = load(feed)
    rows[0]["updated_at"] = "2026-11-10T21:00:00Z"
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.STALE_FEED
    assert report.plan is report.manifest is None
    assert calls == []


def test_future_fails_closed(tmp_path):
    feed, mapping, reader, calls = data(tmp_path)
    rows = load(feed)
    rows[1]["updated_at"] = (NOW + timedelta(minutes=6)).isoformat()
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.FUTURE_TIMESTAMP
    assert calls == []


def test_future_tolerance_is_five_minutes(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    rows[0]["updated_at"] = (NOW + timedelta(minutes=5)).isoformat()
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.UNVERIFIED_OWNERSHIP


def test_age_boundary_is_inclusive(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    rows[0]["updated_at"] = (NOW - timedelta(hours=24)).isoformat()
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.plan is not None


def test_missing_mapped_sku_blocks_whole_feed(tmp_path):
    feed, mapping, reader, calls = data(tmp_path)
    save(feed, load(feed)[:1])
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.MISSING_MAPPED_SKU
    assert calls == []


def test_unmapped_supplier_product_does_not_become_mutation(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed) + [feed_record("NEW-SKU", 1, "1")]
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.feed_products == 3
    assert report.plan.planned_mutations == 2
    assert len(report.plan.items) == 2


def test_cost_change_demands_review(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    rows[0]["cost"] = "8.00"
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.REVIEW_REQUIRED
    assert report.plan.review_items == 1
    assert report.plan.planned_mutations == 1
    assert report.plan.items[0].action == SyncPlanAction.NONE


def test_inventory_delta_over_policy_demands_review(tmp_path):
    report, *_ = build(tmp_path, max_inventory_delta=0)
    assert report.status == FeedGateStatus.REVIEW_REQUIRED
    assert report.plan.review_items == 2
    assert report.plan.planned_mutations == 0


def test_no_changes(tmp_path):
    feed, mapping, _, _ = data(tmp_path)
    def exact_reader(gid):
        qty, sku, cost = ((25, "AUTO-Cap-001", "4.25") if gid.endswith("1001")
                          else (40, "AUTO-shirt-L", "3.00"))
        return ShopifyComparisonSnapshot(ShopifyVariantState(gid, sku, qty),
                                        Decimal(cost), "USD", "TEST")
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=exact_reader, now=NOW)
    assert report.status == FeedGateStatus.NO_CHANGES
    assert report.plan.planned_mutations == 0


def test_missing_v1_variant_is_blocked_in_plan(tmp_path):
    feed, mapping, _, _ = data(tmp_path)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=lambda gid: None, now=NOW)
    assert report.status == FeedGateStatus.REVIEW_REQUIRED
    assert report.plan.blocked_items == 2


def test_invalid_mapped_shopify_sku_raises(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(mapping)
    rows[0]["shopify_sku"] = "OTHER-SKU"
    save(mapping, rows)
    with pytest.raises(ValueError, match="SKU does not match"):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)


def test_empty_supplier_mapping_blocks(tmp_path):
    feed, mapping, reader, calls = data(tmp_path)
    save(mapping, [])
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status == FeedGateStatus.NO_ACTIVE_MAPPINGS
    assert calls == []


def test_duplicate_supplier_sku_rejected(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    save(feed, rows + [rows[0]])
    with pytest.raises(SupplierFeedError, match="Duplicate"):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)


def test_duplicate_shopify_mapping_rejected(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(mapping)
    rows[1]["shopify_variant_id"] = rows[0]["shopify_variant_id"]
    save(mapping, rows)
    with pytest.raises(SupplierMappingFeedError):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)


@pytest.mark.parametrize("invalid", [True, 2.5, -1, "25"])
def test_invalid_stock_in_feed_rejected(tmp_path, invalid):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    rows[0]["available"] = invalid
    save(feed, rows)
    with pytest.raises(SupplierFeedError):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)


@pytest.mark.parametrize("hours", [0, -1, True, 0.1])
def test_invalid_feed_max_age_rejected(tmp_path, hours):
    feed, mapping, reader, _ = data(tmp_path)
    with pytest.raises(FeedPlanError):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader,
            now=NOW, max_age_hours=hours)


def test_naive_datetime_rejected(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    with pytest.raises(FeedPlanError):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="demo_supplier", snapshot_reader=reader,
            now=datetime(2026, 11, 26))


def test_non_normalized_supplier_code_rejected(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    with pytest.raises(FeedPlanError):
        build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
            supplier_code="Demo Supplier", snapshot_reader=reader,
            now=NOW)


def test_feed_digest_changes_after_mutation(tmp_path):
    first, feed, mapping, _ = build(tmp_path)
    rows = load(feed)
    rows[0]["available"] = 26
    save(feed, rows)
    second = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=lambda gid: None, now=NOW)
    assert first.feed_digest != second.feed_digest


def test_partial_feed_not_processed_when_other_mapped_row_old(tmp_path):
    feed, mapping, reader, calls = data(tmp_path)
    rows = load(feed)
    rows[1]["updated_at"] = (NOW - timedelta(hours=48)).isoformat()
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.plan is None
    assert calls == []


def test_report_never_authorizes_execution_even_for_fresh_data(tmp_path):
    report, *_ = build(tmp_path)
    assert report.execution_authorized is False
    assert report.live_shopify_writes == 0
    assert report.project_sqlite_writes == 0


def test_currency_mismatch_cannot_propose_stock_change(tmp_path):
    feed, mapping, reader, _ = data(tmp_path)
    rows = load(feed)
    rows[0]["currency"] = "EUR"
    save(feed, rows)
    report = build_supplier_feed_dry_run(feed_path=feed, mapping_path=mapping,
        supplier_code="demo_supplier", snapshot_reader=reader, now=NOW)
    assert report.status is FeedGateStatus.CURRENCY_MISMATCH
    assert report.plan is None
