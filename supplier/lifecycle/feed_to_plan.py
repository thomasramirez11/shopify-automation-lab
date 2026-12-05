"""V2.8D/1: supplier JSON -> mapped V1 snapshot -> safe dry-run plan.

This module deliberately does not contain any Shopify mutation or approval API.
The supplier is not treated as authoritative merely because its feed parses.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

from supplier.adapters.json_file_supplier import JsonFileSupplierAdapter
from supplier.comparison.engine import compare_supplier_to_shopify
from supplier.decision.models import InventorySyncPolicy
from supplier.decision.policy import evaluate_supplier_sync_decision
from supplier.mapping.json_loader import JsonSupplierMappingLoader
from supplier.plan.builder import build_dry_run_sync_plan
from supplier.plan.models import SupplierSyncPlan
from supplier.batch.builder import build_batch_safety_manifest
from supplier.batch.models import BatchSafetyManifest, BatchSafetyPolicy
from supplier.models import SupplierProduct


class FeedGateStatus(str, Enum):
    STALE_FEED = "STALE_FEED"
    FUTURE_TIMESTAMP = "FUTURE_TIMESTAMP"
    MISSING_MAPPED_SKU = "MISSING_MAPPED_SKU"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    NO_ACTIVE_MAPPINGS = "NO_ACTIVE_MAPPINGS"
    UNVERIFIED_OWNERSHIP = "UNVERIFIED_OWNERSHIP"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    NO_CHANGES = "NO_CHANGES"


class FeedPlanError(ValueError):
    """Input/feed/schema failure; planning must stop without side effects."""


@dataclass(frozen=True)
class FeedPlanReport:
    status: FeedGateStatus
    reason: str
    mapped_products: int
    feed_products: int
    feed_digest: str
    mapping_digest: str
    plan: SupplierSyncPlan | None
    manifest: BatchSafetyManifest | None
    # Explicit fail-closed invariant regardless of future code evolution.
    execution_authorized: bool = False
    live_shopify_writes: int = 0
    project_sqlite_writes: int = 0


def _digest_file(path: Path) -> str:
    # Exact bytes make subsequent changes detectable; the digest is not a signature.
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_supplier_feed_dry_run(
    *, feed_path: str | Path, mapping_path: str | Path, supplier_code: str,
    snapshot_reader: Callable[[str], object | None],
    now: datetime | None = None, max_age_hours: int = 24,
    max_inventory_delta: int = 20,
    batch_policy: BatchSafetyPolicy | None = None,
) -> FeedPlanReport:
    """Read an untrusted local JSON export; preserve its exact byte fingerprint."""
    source = Path(feed_path)
    digest_before = _digest_file(source)
    products = JsonFileSupplierAdapter(source).list_products()
    digest_after = _digest_file(source)
    if digest_before != digest_after:
        raise FeedPlanError("Supplier feed changed while being loaded.")
    return build_supplier_products_dry_run(
        products=products, feed_digest=digest_after, mapping_path=mapping_path,
        supplier_code=supplier_code, snapshot_reader=snapshot_reader,
        now=now, max_age_hours=max_age_hours,
        max_inventory_delta=max_inventory_delta, batch_policy=batch_policy,
    )


def build_supplier_products_dry_run(
    *, products: tuple[SupplierProduct, ...], feed_digest: str,
    mapping_path: str | Path, supplier_code: str,
    snapshot_reader: Callable[[str], object | None],
    now: datetime | None = None, max_age_hours: int = 24,
    max_inventory_delta: int = 20,
    batch_policy: BatchSafetyPolicy | None = None,
) -> FeedPlanReport:
    """Compose normalized supplier rows with V1 snapshots, without any writes."""
    if not supplier_code or supplier_code != supplier_code.strip().lower():
        raise FeedPlanError("supplier_code must be a normalized non-empty lower-case code.")
    if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, int) or max_age_hours <= 0:
        raise FeedPlanError("max_age_hours must be a positive integer.")
    if isinstance(max_inventory_delta, bool) or not isinstance(max_inventory_delta, int) or max_inventory_delta < 0:
        raise FeedPlanError("max_inventory_delta must be a nonnegative integer.")
    current = now if now is not None else datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise FeedPlanError("now must be timezone-aware.")
    current = current.astimezone(timezone.utc)
    mapping_path = Path(mapping_path)
    mapping_before = _digest_file(mapping_path)
    registry = JsonSupplierMappingLoader(mapping_path).load_registry()
    mapping_hash = _digest_file(mapping_path)
    if mapping_before != mapping_hash:
        raise FeedPlanError("Supplier mappings changed while being loaded.")
    if (len(feed_digest) != 64 or
            any(character not in "0123456789abcdef" for character in feed_digest)):
        raise FeedPlanError("feed_digest must be a SHA-256 hex digest.")
    products = tuple(products)
    if any(not isinstance(product, SupplierProduct) for product in products):
        raise FeedPlanError("products must contain normalized SupplierProduct values.")
    if len({product.supplier_sku for product in products}) != len(products):
        raise FeedPlanError("Supplier feed contains duplicate SKUs.")
    feed_hash = feed_digest
    mapped = tuple(m for m in registry.list_mappings(active_only=True) if m.supplier_code == supplier_code)
    by_sku = {p.supplier_sku: p for p in products}

    def blocked(status: FeedGateStatus, reason: str) -> FeedPlanReport:
        return FeedPlanReport(status=status, reason=reason, mapped_products=len(mapped),
                              feed_products=len(products), feed_digest=feed_hash,
                              mapping_digest=mapping_hash, plan=None, manifest=None)

    if not mapped:
        return blocked(FeedGateStatus.NO_ACTIVE_MAPPINGS, "No active mapping for this supplier")
    missing = sorted(m.supplier_sku for m in mapped if m.supplier_sku not in by_sku)
    if missing:
        return blocked(FeedGateStatus.MISSING_MAPPED_SKU, "Active mapped SKU absent from feed")
    for item in mapped:
        timestamp = by_sku[item.supplier_sku].source_updated_at
        if timestamp is None:
            return blocked(FeedGateStatus.STALE_FEED, "Missing supplier freshness timestamp")
        timestamp = timestamp.astimezone(timezone.utc)
        if timestamp > current + timedelta(minutes=5):
            return blocked(FeedGateStatus.FUTURE_TIMESTAMP, "Supplier timestamp exceeds clock tolerance")
        if timestamp < current - timedelta(hours=max_age_hours):
            return blocked(FeedGateStatus.STALE_FEED, "Mapped supplier row exceeds age limit")

    decisions = []
    for mapping in mapped:
        # Use the V1 snapshot adapter through a tiny injected read-only port.
        snapshot = snapshot_reader(mapping.shopify_variant_id)
        if (snapshot is not None and snapshot.stored_cost is not None
                and snapshot.cost_currency is not None
                and snapshot.cost_currency.upper() != by_sku[mapping.supplier_sku].currency):
            return blocked(FeedGateStatus.CURRENCY_MISMATCH,
                           "Supplier currency differs from the V1 cost currency")
        comparison = compare_supplier_to_shopify(
            mapping=mapping, supplier_product=by_sku[mapping.supplier_sku],
            shopify_variant=snapshot.shopify_variant if snapshot is not None else None,
            stored_cost=snapshot.stored_cost if snapshot is not None else None,
        )
        decisions.append(evaluate_supplier_sync_decision(
            comparison=comparison, policy=InventorySyncPolicy(max_inventory_delta=max_inventory_delta)
        ))
    plan = build_dry_run_sync_plan(decisions)
    manifest = build_batch_safety_manifest(
        plan=plan, policy=batch_policy or BatchSafetyPolicy(
            max_mutations_per_batch=5,
            max_total_absolute_inventory_delta=100,
            max_single_item_absolute_delta=50,
        )
    )
    if plan.blocked_items or plan.review_items or not manifest.is_ready and plan.planned_mutations:
        status = FeedGateStatus.REVIEW_REQUIRED
        reason = "Mapping, cost, inventory delta or batch policy needs review"
    elif plan.planned_mutations == 0:
        status = FeedGateStatus.NO_CHANGES
        reason = "No eligible changes in the current snapshot"
    else:
        status = FeedGateStatus.UNVERIFIED_OWNERSHIP
        reason = "Supplier feed parsed, but inventory ownership/authority is not attested"
    return FeedPlanReport(status=status, reason=reason, mapped_products=len(mapped),
                          feed_products=len(products), feed_digest=feed_hash,
                          mapping_digest=mapping_hash, plan=plan, manifest=manifest)
