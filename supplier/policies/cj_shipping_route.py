"""V2.8D/6: CJ shipping-method *evidence*, not fulfillment or inventory permission.

The query-only CJ logistics endpoint is POST /getAvailableLogistics. Its output
lists methods for a particular SKU/origin/destination, but cannot establish
fulfillment commitment, current warehouse capacity, source timestamp, import
legality, price, tracking, or a matching Shopify product.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol

from supplier.adapters.cj_catalog import CJCatalogService, CJStockObservation
from supplier.policies.cj_stock_eligibility import (
    CJStockReviewPolicy, CJStockPolicyError, StockReviewStatus, review_cj_stock,
)

_ID = re.compile(r"^[A-Za-z0-9_-]{4,200}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class CJShippingReviewError(ValueError):
    """Sanitized input or returned-data rejection."""


class CJMethodsProvider(Protocol):
    def shipping_methods_lookup(self, *, sku: str, origin: str, destination: str) -> list: ...


class CJShippingStatus(str, Enum):
    NO_ORIGIN_WAREHOUSE = "NO_ORIGIN_WAREHOUSE"
    NO_METHODS_REPORTED = "NO_METHODS_REPORTED"
    FACTORY_ONLY_ROUTE_LISTED = "FACTORY_ONLY_ROUTE_LISTED"
    CJ_MANAGED_ROUTE_REVIEW = "CJ_MANAGED_ROUTE_REVIEW"
    ROUTE_LISTED_ORIGIN_NOT_APPROVED = "ROUTE_LISTED_ORIGIN_NOT_APPROVED"
    STALE_OBSERVATION = "STALE_OBSERVATION"


@dataclass(frozen=True)
class CJShippingReview:
    vid: str
    sku: str
    origin: str
    destination: str
    names: tuple[str, ...]
    status: CJShippingStatus
    cj_managed_units: int
    factory_reported_units: int
    source_timestamp_verified: bool = False
    fulfillment_guaranteed: bool = False
    inventory_ownership_verified: bool = False
    shopify_mapping_verified: bool = False
    shopify_target_quantity: None = None
    shopify_write_authorized: bool = False


def _name(value: object) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 200 or
            not value.strip() or value.strip() != value or not value.isprintable() or
            any(ord(ch) == 127 for ch in value)):
        raise CJShippingReviewError("CJ shipping method name is invalid.")
    return value


def normalize_shipping_methods(raw: object) -> tuple[str, ...]:
    """Accept only well-formed, bounded, non-duplicate method descriptions."""
    if not isinstance(raw, list) or len(raw) > 40:
        raise CJShippingReviewError("CJ shipping-method list is missing or too large.")
    names: list[str] = []
    seen: set[str] = set()
    for row in raw:
        if not isinstance(row, dict):
            raise CJShippingReviewError("CJ shipping method entry is invalid.")
        name = _name(row.get("logisticsName"))
        folded = name.casefold()
        if folded in seen:
            raise CJShippingReviewError("CJ shipping method was duplicated.")
        seen.add(folded)
        names.append(name)
    return tuple(names)


def evaluate_shipping(
    observation: CJStockObservation, *, sku: str, origin: str,
    destination: str, raw_methods: object,
    now_utc: datetime | None = None,
) -> CJShippingReview:
    """Correlate exact warehouse origin with shipping route. Never emit a target."""
    if (not isinstance(sku, str) or not _ID.fullmatch(sku) or
            not isinstance(origin, str) or not _COUNTRY.fullmatch(origin) or
            not isinstance(destination, str) or not _COUNTRY.fullmatch(destination)):
        raise CJShippingReviewError("CJ SKU or shipping country code is invalid.")
    if not isinstance(observation, CJStockObservation):
        raise CJShippingReviewError("CJ warehouse observation is missing.")
    try:
        # Reuse the existing bounded stock eligibility policy and freshness checks.
        stock = review_cj_stock(observation, CJStockReviewPolicy(
            destination_country=destination, review_origin_countries=(origin,)),
            now_utc=now_utc,
        )
    except CJStockPolicyError as exc:
        raise CJShippingReviewError(str(exc)) from None
    methods = normalize_shipping_methods(raw_methods)
    origin_rows = [r for r in stock.warehouses if r.origin_country == origin]
    if not origin_rows:
        status = CJShippingStatus.NO_ORIGIN_WAREHOUSE
    elif stock.status == StockReviewStatus.STALE_CAPTURE:
        status = CJShippingStatus.STALE_OBSERVATION
    elif not methods:
        status = CJShippingStatus.NO_METHODS_REPORTED
    elif all(r.cj_managed == 0 for r in origin_rows):
        status = CJShippingStatus.FACTORY_ONLY_ROUTE_LISTED
    else:
        status = CJShippingStatus.CJ_MANAGED_ROUTE_REVIEW
    return CJShippingReview(
        vid=observation.vid, sku=sku, origin=origin, destination=destination,
        names=methods, status=status,
        cj_managed_units=sum(r.cj_managed for r in origin_rows),
        factory_reported_units=sum(r.factory_reported for r in origin_rows),
    )


def inspect_cj_shipping_route(
    *, catalog: CJCatalogService, logistics: CJMethodsProvider,
    pid: str, vid: str, origin: str, destination: str,
) -> CJShippingReview:
    """Cross-check CJ PID↔VID↔SKU; read stock; look up routes for exact SKU.

    This service never contacts Shopify and cannot register mappings or write
    inventory. Route lookup is a CJ query-only POST, not an order creation.
    """
    if (not isinstance(pid, str) or not _ID.fullmatch(pid) or
            not isinstance(vid, str) or not _ID.fullmatch(vid) or
            not isinstance(origin, str) or not _COUNTRY.fullmatch(origin) or
            not isinstance(destination, str) or not _COUNTRY.fullmatch(destination)):
        raise CJShippingReviewError("CJ product, variant or country argument is invalid.")
    variants = catalog.variants(pid)
    matches = [variant for variant in variants if variant.vid == vid]
    if len(matches) != 1 or matches[0].pid != pid:
        raise CJShippingReviewError("CJ variant does not belong to the specified product.")
    observation = catalog.stock(vid)
    if not any(w.country == origin for w in observation.warehouses):
        # Fail closed: no freight lookup on a location we didn't observe in stock.
        return evaluate_shipping(observation, sku=matches[0].sku,
                                 origin=origin, destination=destination, raw_methods=[])
    methods = logistics.shipping_methods_lookup(
        sku=matches[0].sku, origin=origin, destination=destination)
    return evaluate_shipping(observation, sku=matches[0].sku,
                             origin=origin, destination=destination, raw_methods=methods)
