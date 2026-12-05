"""V2.8D/10: one read-only report joining an attested test mapping to CJ stock.

This is NOT the production supplier mapping registry, an authoritative inventory
feed, a Shopify write proposal, or permission to publish/sell a product.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol

from supplier.adapters.cj_catalog import CJStockObservation
from supplier.mapping.cj_shopify_review import (
    CJShopifyCandidateReport, CJShopifyReviewError, MappingReviewStatus,
    V1VariantSnapshot, review_cj_shopify_candidate,
)
from supplier.mapping.cj_test_attestation import StoredDraftTestMapping
from supplier.mapping.models import SupplierVariantMapping
from supplier.policies.cj_stock_eligibility import (
    CJStockReviewPolicy, CJStockReviewReport, StockReviewStatus,
    WarehouseReviewStatus, review_cj_stock,
)
from supplier.policies.cj_shipping_route import (
    CJShippingReview, CJShippingStatus, evaluate_shipping,
)


class CJLinkedReadError(ValueError):
    """Sanitized, fail-closed cross-system read-only review error."""


class CJLinkedStatus(str, Enum):
    FACTORY_ONLY_NO_TARGET = "FACTORY_ONLY_NO_TARGET"
    CJ_MANAGED_REVIEW_ONLY = "CJ_MANAGED_REVIEW_ONLY"
    NO_ORIGIN_NO_TARGET = "NO_ORIGIN_NO_TARGET"
    NO_ROUTE_NO_TARGET = "NO_ROUTE_NO_TARGET"
    STALE_RETRIEVAL_NO_TARGET = "STALE_RETRIEVAL_NO_TARGET"
    NO_REPORTED_STOCK_NO_TARGET = "NO_REPORTED_STOCK_NO_TARGET"


class CatalogPort(Protocol):
    def variants(self, pid: str) -> tuple: ...
    def stock(self, vid: str) -> CJStockObservation: ...


class RoutePort(Protocol):
    def shipping_methods_lookup(self, *, sku: str, origin: str, destination: str) -> list: ...


@dataclass(frozen=True)
class CJLinkedTestReport:
    status: CJLinkedStatus
    stored_evidence_sha256: str
    v1_sync_run: int
    cj_pid: str
    cj_vid: str
    sku: str
    shop_id: str
    shopify_variant_id: str
    shopify_inventory_item_id: str
    origin: str
    destination: str
    stock: CJStockReviewReport
    shipping: CJShippingReview
    mapping_active: bool = False
    supplier_source_timestamp_verified: bool = False
    fulfillment_guaranteed: bool = False
    inventory_authority_verified: bool = False
    shopify_target_quantity: None = None
    shopify_write_authorized: bool = False


def _registered_test_mapping(
    rows: tuple[StoredDraftTestMapping, ...], *, vid: str,
    expected_shop_id: str, expected_domain: str,
) -> StoredDraftTestMapping:
    """A registered test identity is required; no SKU-based auto registration."""
    if type(vid) is not str or not vid.isdecimal() or not 4 <= len(vid) <= 30:
        raise CJLinkedReadError("CJ VID is invalid")
    if type(rows) is not tuple or not all(isinstance(r, StoredDraftTestMapping) for r in rows):
        raise CJLinkedReadError("Verified test registry records are required")
    # Detect cross-store, duplicate-VID, and same-Shopify-variant conflicts.
    matches = [r for r in rows if r.evidence.cj_vid == vid]
    if len(matches) != 1:
        raise CJLinkedReadError("Exactly one registered CJ test mapping is required")
    row = matches[0]
    e = row.evidence
    if (e.shop_id != expected_shop_id or e.shop_domain != expected_domain
            or e.supplier_code != 'cj'
            or e.shopify_product_status != 'DRAFT'
            or e.active_for_supplier_sync is not False
            or e.shopify_write_authorized is not False
            or e.inventory_authority != 'UNVERIFIED'):
        raise CJLinkedReadError("Test mapping is not an inactive pinned-store Draft")
    if any(r is not row and r.evidence.shopify_variant_id == e.shopify_variant_id for r in rows):
        raise CJLinkedReadError("Conflicting test mappings reference one Shopify variant")
    return row


def _check_fresh_identity(
    stored: StoredDraftTestMapping,
    fresh: CJShopifyCandidateReport,
    snapshot: V1VariantSnapshot,
) -> None:
    e = stored.evidence
    if (fresh.status != MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW
            or fresh.shopify_product_status != 'DRAFT'
            or fresh.mapping_verified or fresh.inventory_ownership_verified
            or fresh.shopify_write_authorized or fresh.shopify_target_quantity is not None
            or not fresh.sku_exact):
        raise CJLinkedReadError("Fresh Shopify Draft review is not eligible for inspection")
    if (fresh.shop_id != e.shop_id or fresh.cj_pid != e.cj_pid or fresh.cj_vid != e.cj_vid
            or fresh.cj_sku != e.cj_sku or fresh.cj_name != e.cj_name
            or fresh.shopify_variant_id != e.shopify_variant_id
            or fresh.shopify_sku != e.shopify_sku
            or fresh.shopify_product_title != e.shopify_product_title):
        raise CJLinkedReadError("Fresh supplier or Shopify identity changed since attestation")
    if type(snapshot.sync_run) is not int or snapshot.sync_run < e.v1_sync_run:
        raise CJLinkedReadError("V1 snapshot predates the attested mapping")
    candidates = [v for v in snapshot.variants if v.variant_id == e.shopify_variant_id]
    if (len(candidates) != 1 or candidates[0].sku != e.cj_sku
            or candidates[0].inventory_item_id != e.shopify_inventory_item_id
            or sum(v.sku == e.cj_sku for v in snapshot.variants) != 1):
        raise CJLinkedReadError("V1 snapshot no longer agrees with the attested Shopify identity")


def _summarize(stock: CJStockReviewReport, route: CJShippingReview, *, origin: str) -> CJLinkedStatus:
    if stock.status == StockReviewStatus.STALE_CAPTURE or route.status == CJShippingStatus.STALE_OBSERVATION:
        return CJLinkedStatus.STALE_RETRIEVAL_NO_TARGET
    selected = [w for w in stock.warehouses if w.origin_country == origin]
    if not selected or route.status == CJShippingStatus.NO_ORIGIN_WAREHOUSE:
        return CJLinkedStatus.NO_ORIGIN_NO_TARGET
    if route.status == CJShippingStatus.NO_METHODS_REPORTED:
        return CJLinkedStatus.NO_ROUTE_NO_TARGET
    if all(w.cj_managed == 0 for w in selected) and any(w.factory_reported > 0 for w in selected):
        return CJLinkedStatus.FACTORY_ONLY_NO_TARGET
    if any(w.status == WarehouseReviewStatus.CJ_MANAGED_REVIEW_ONLY for w in selected):
        return CJLinkedStatus.CJ_MANAGED_REVIEW_ONLY
    return CJLinkedStatus.NO_REPORTED_STOCK_NO_TARGET


def inspect_attested_cj_draft(
    *, rows: tuple[StoredDraftTestMapping, ...], snapshot: V1VariantSnapshot,
    catalog: CatalogPort, shopify_client: object, logistics: RoutePort,
    active_mappings: tuple[SupplierVariantMapping, ...],
    vid: str, origin: str, destination: str,
    expected_shop_id: str, expected_domain: str,
    now_utc: datetime | None = None,
) -> CJLinkedTestReport:
    """Read the three systems; never create inventory targets or change data.

    The same CJ stock observation is used for stock and route classification.
    The route lookup is a query-only CJ POST; no fulfillment is initiated.
    """
    # No provider call until the inactive, stored, integrity-checked mapping exists.
    stored = _registered_test_mapping(rows, vid=vid,
        expected_shop_id=expected_shop_id, expected_domain=expected_domain)
    e = stored.evidence
    if type(origin) is not str or type(destination) is not str:
        raise CJLinkedReadError("Origin or destination is invalid")
    try:
        # Reuse earlier identity verifier: pinned Shopify shop + live draft/zero stock.
        fresh = review_cj_shopify_candidate(
            catalog=catalog, client=shopify_client, snapshot=snapshot,
            cj_pid=e.cj_pid, cj_vid=e.cj_vid, shopify_variant_id=e.shopify_variant_id,
            expected_shop_id=expected_shop_id, expected_domain=expected_domain,
            active_mappings=active_mappings, allow_draft=True,
        )
        _check_fresh_identity(stored, fresh, snapshot)
        observation = catalog.stock(e.cj_vid)
        if observation.vid != e.cj_vid:
            raise CJLinkedReadError("CJ returned stock for another variant")
        policy = CJStockReviewPolicy(destination_country=destination, review_origin_countries=(origin,))
        stock = review_cj_stock(observation, policy, now_utc=now_utc)
        # Only read logistics when selected origin has observed warehouse inventory.
        has_origin = any(w.origin_country == origin for w in stock.warehouses)
        raw_methods = (logistics.shipping_methods_lookup(
            sku=e.cj_sku, origin=origin, destination=destination) if has_origin else [])
        route = evaluate_shipping(observation, sku=e.cj_sku, origin=origin,
                                  destination=destination, raw_methods=raw_methods, now_utc=now_utc)
        if (route.vid != e.cj_vid or route.sku != e.cj_sku
                or route.shopify_write_authorized
                or route.shopify_target_quantity is not None
                or stock.shopify_write_authorized or stock.shopify_target_quantity is not None):
            raise CJLinkedReadError("CJ eligibility policy returned inconsistent identifiers")
        status = _summarize(stock, route, origin=origin)
    except CJLinkedReadError:
        raise
    except CJShopifyReviewError as exc:
        raise CJLinkedReadError(str(exc)) from None
    except Exception:
        # Avoid leaking raw HTTP response data, bearer tokens or customer data.
        raise CJLinkedReadError("Read-only supplier or Shopify verification failed") from None
    return CJLinkedTestReport(
        status=status, stored_evidence_sha256=stored.evidence_sha256,
        v1_sync_run=snapshot.sync_run, cj_pid=e.cj_pid, cj_vid=e.cj_vid,
        sku=e.cj_sku, shop_id=e.shop_id,
        shopify_variant_id=e.shopify_variant_id,
        shopify_inventory_item_id=e.shopify_inventory_item_id,
        origin=origin, destination=destination, stock=stock, shipping=route,
    )
