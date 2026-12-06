"""V2.8D/14: bounded *hypothetical* inventory rehearsal from a fresh CJ link.

This is deliberately NOT an executable inventory plan, ownership attestation,
allocation, supplier feed, or write permission. No database or provider calls.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import re

from supplier.lifecycle.cj_linked_readonly import CJLinkedStatus, CJLinkedTestReport
from supplier.policies.cj_shipping_route import CJShippingStatus
from supplier.policies.cj_stock_eligibility import CJStockReviewPolicy, StockReviewStatus, WarehouseReviewStatus

MAX_LAB_UNITS = 5
MAX_RETRIEVAL_AGE = timedelta(minutes=2)


class TestPlanError(ValueError):
    """Fail-closed, sanitized rehearsal error."""


class RehearsalStatus(str, Enum):
    LAB_REHEARSAL_ONLY = 'LAB_REHEARSAL_ONLY'
    NO_REHEARSAL_QUANTITY = 'NO_REHEARSAL_QUANTITY'
    LINK_NOT_ELIGIBLE = 'LINK_NOT_ELIGIBLE'
    WAREHOUSE_NOT_UNAMBIGUOUS = 'WAREHOUSE_NOT_UNAMBIGUOUS'
    RETRIEVAL_NOT_FRESH = 'RETRIEVAL_NOT_FRESH'


@dataclass(frozen=True)
class LabInventoryRehearsal:
    status: RehearsalStatus
    source_status: CJLinkedStatus
    sku: str
    vid: str
    shopify_variant_id: str
    shopify_inventory_item_id: str
    evidence_sha256: str
    origin: str
    destination: str
    area_id: str
    max_lab_units: int
    cj_managed_observed: int | None = None
    review_quantity: int | None = None
    hypothetical_draft_quantity: int | None = None
    inventory_authority_verified: bool = False
    supplier_source_timestamp_verified: bool = False
    fulfillment_guaranteed: bool = False
    shopify_target_quantity: None = None
    shopify_write_authorized: bool = False


def validate_lab_options(*, area_id: str, max_lab_units: int) -> None:
    if not isinstance(area_id, str) or not re.fullmatch(r'[0-9]{1,12}', area_id):
        raise TestPlanError('Explicit numeric CJ warehouse area ID required')
    if type(max_lab_units) is not int or not 1 <= max_lab_units <= MAX_LAB_UNITS:
        raise TestPlanError('Lab unit cap must be an integer from 1 to 5')


def rehearse_inventory(report: CJLinkedTestReport, *, area_id: str,
                       max_lab_units: int, now_utc: datetime | None = None) -> LabInventoryRehearsal:
    """Derive a small scenario from the current verified zero-stock Draft link.

    The caller must use the authenticated link reader, not accept user-supplied
    report objects. The returned quantity has no execution semantics.
    """
    validate_lab_options(area_id=area_id, max_lab_units=max_lab_units)
    if not isinstance(report, CJLinkedTestReport):
        raise TestPlanError('Attested supplier link report required')
    stock, route = report.stock, report.shipping
    if (any(flag is not False for flag in (
        report.mapping_active, report.supplier_source_timestamp_verified,
        report.fulfillment_guaranteed, report.inventory_authority_verified,
        report.shopify_write_authorized, stock.supplier_as_of_verified,
        stock.shipping_route_verified, stock.inventory_ownership_verified,
        stock.shopify_write_authorized, route.source_timestamp_verified,
        route.fulfillment_guaranteed, route.inventory_ownership_verified,
        route.shopify_mapping_verified, route.shopify_write_authorized,
    )) or any(target is not None for target in (
        report.shopify_target_quantity, stock.shopify_target_quantity,
        route.shopify_target_quantity,
    ))):
        raise TestPlanError('Link must remain inactive, unverified and non-executable')
    if (stock.vid != report.cj_vid or route.vid != report.cj_vid
        or route.sku != report.sku or route.origin != report.origin
        or route.destination != report.destination or stock.destination_country != report.destination
        or not re.fullmatch(r'[0-9a-f]{64}', report.stored_evidence_sha256)):
        raise TestPlanError('Link identifiers or evidence disagree')
    def result(status, **values):
        return LabInventoryRehearsal(status=status, source_status=report.status,
            sku=report.sku, vid=report.cj_vid, shopify_variant_id=report.shopify_variant_id,
            shopify_inventory_item_id=report.shopify_inventory_item_id,
            evidence_sha256=report.stored_evidence_sha256, origin=report.origin,
            destination=report.destination, area_id=area_id, max_lab_units=max_lab_units, **values)
    now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    captured = stock.captured_at_utc
    if any(not isinstance(t, datetime) or t.tzinfo is None or t.utcoffset() is None for t in (now, captured)):
        raise TestPlanError('Timezone-aware retrieval and current times required')
    age = now - captured
    if age < -timedelta(seconds=30) or age > MAX_RETRIEVAL_AGE:
        return result(RehearsalStatus.RETRIEVAL_NOT_FRESH)
    if (report.status is not CJLinkedStatus.CJ_MANAGED_REVIEW_ONLY
        or stock.status is not StockReviewStatus.CJ_MANAGED_CANDIDATE_REVIEW
        or route.status is not CJShippingStatus.CJ_MANAGED_ROUTE_REVIEW or not route.names):
        return result(RehearsalStatus.LINK_NOT_ELIGIBLE)
    # CJ shipping results are country-level, not per warehouse. Do not sum or
    # assume that the route applies to an ambiguous set of warehouses.
    selected = [w for w in stock.warehouses if w.origin_country == report.origin]
    if len(selected) != 1 or selected[0].area_id != area_id:
        return result(RehearsalStatus.WAREHOUSE_NOT_UNAMBIGUOUS)
    row = selected[0]
    policy = CJStockReviewPolicy(destination_country=report.destination, review_origin_countries=(report.origin,))
    values = (row.cj_managed, row.factory_reported, row.total_reported, row.preview_cj_only)
    if (any(type(v) is not int or v < 0 for v in values)
        or row.cj_managed + row.factory_reported != row.total_reported
        or route.cj_managed_units != row.cj_managed or route.factory_reported_units != row.factory_reported
        or row.status is not WarehouseReviewStatus.CJ_MANAGED_REVIEW_ONLY
        or row.preview_cj_only != min(max(0, row.cj_managed - policy.buffer_units), policy.max_preview_units)):
        raise TestPlanError('Selected warehouse and review quantity disagree')
    quantity = min(row.preview_cj_only, max_lab_units)
    if quantity == 0:
        return result(RehearsalStatus.NO_REHEARSAL_QUANTITY,
                      cj_managed_observed=row.cj_managed, review_quantity=row.preview_cj_only)
    return result(RehearsalStatus.LAB_REHEARSAL_ONLY,
                  cj_managed_observed=row.cj_managed, review_quantity=row.preview_cj_only,
                  hypothetical_draft_quantity=quantity)
