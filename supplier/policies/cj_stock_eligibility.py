"""V2.8D/5: Review-only CJ warehouse stock classification.

CJ's `cjInventoryNum` and `factoryInventoryNum` are *different custody
categories*. Factory-reported units must never be counted as CJ-managed stock.

Even positive CJ-managed stock is NOT automatically Shopify sellable stock:
shipping eligibility, reservation effects, authoritative ownership and
provider-side freshness have not been verified. This module intentionally
cannot produce a Shopify inventory target or dispatch a write.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from supplier.adapters.cj_catalog import CJStockObservation, CJWarehouseStock

_COUNTRY = re.compile(r"^[A-Z]{2}$")
_MAX_UNITS = 2_147_483_647


class CJStockPolicyError(ValueError):
    """Safe policy error: no provider payload or credential is included."""


class WarehouseReviewStatus(str, Enum):
    NO_REPORTED_STOCK = "NO_REPORTED_STOCK"
    FACTORY_ONLY_EXCLUDED = "FACTORY_ONLY_EXCLUDED"
    ORIGIN_NOT_SELECTED = "ORIGIN_NOT_SELECTED"
    CJ_MANAGED_REVIEW_ONLY = "CJ_MANAGED_REVIEW_ONLY"
    STALE_CAPTURE = "STALE_CAPTURE"


class StockReviewStatus(str, Enum):
    NO_WAREHOUSE_DATA = "NO_WAREHOUSE_DATA"
    STALE_CAPTURE = "STALE_CAPTURE"
    FACTORY_ONLY_EXCLUDED = "FACTORY_ONLY_EXCLUDED"
    NO_REPORTED_STOCK = "NO_REPORTED_STOCK"
    ORIGIN_REVIEW_REQUIRED = "ORIGIN_REVIEW_REQUIRED"
    CJ_MANAGED_CANDIDATE_REVIEW = "CJ_MANAGED_CANDIDATE_REVIEW"


def _country(value: object) -> bool:
    return isinstance(value, str) and _COUNTRY.fullmatch(value) is not None


def _whole(value: object, *, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum


@dataclass(frozen=True)
class CJStockReviewPolicy:
    destination_country: str
    review_origin_countries: tuple[str, ...] = ()
    buffer_units: int = 2
    max_preview_units: int = 50
    max_capture_age_minutes: int = 15

    def __post_init__(self) -> None:
        if not _country(self.destination_country):
            raise CJStockPolicyError("Destination must be an ISO alpha-2 country code.")
        if (not isinstance(self.review_origin_countries, tuple) or
                len(self.review_origin_countries) > 10 or
                any(not _country(code) for code in self.review_origin_countries) or
                len(set(self.review_origin_countries)) != len(self.review_origin_countries)):
            raise CJStockPolicyError("Review origins must be unique ISO alpha-2 codes.")
        if not _whole(self.buffer_units, minimum=0, maximum=100_000):
            raise CJStockPolicyError("Safety buffer must be a valid nonnegative integer.")
        if not _whole(self.max_preview_units, minimum=1, maximum=100_000):
            raise CJStockPolicyError("Preview cap must be a positive bounded integer.")
        if not _whole(self.max_capture_age_minutes, minimum=1, maximum=60):
            raise CJStockPolicyError("Maximum retrieval age must be between 1 and 60 minutes.")


@dataclass(frozen=True)
class CJWarehouseReview:
    area_id: str
    warehouse: str
    origin_country: str
    total_reported: int
    cj_managed: int
    factory_reported: int
    preview_cj_only: int
    status: WarehouseReviewStatus


@dataclass(frozen=True)
class CJStockReviewReport:
    vid: str
    destination_country: str
    captured_at_utc: datetime
    status: StockReviewStatus
    warehouses: tuple[CJWarehouseReview, ...]
    supplier_as_of_verified: bool = False
    shipping_route_verified: bool = False
    inventory_ownership_verified: bool = False
    shopify_write_authorized: bool = False
    shopify_target_quantity: None = None


def review_cj_stock(
    observation: CJStockObservation,
    policy: CJStockReviewPolicy,
    *,
    now_utc: datetime | None = None,
) -> CJStockReviewReport:
    """Classify CJ warehouse stock for *human inspection* only.

    `observed_at_utc` records our API retrieval time, NOT when CJ refreshed its
    underlying warehouse number. Consequently no result authorizes Shopify
    publication, regardless of stock counts or selected origin countries.
    """
    if not isinstance(policy, CJStockReviewPolicy) or not isinstance(observation, CJStockObservation):
        raise CJStockPolicyError("Valid CJ stock observation and review policy are required.")
    timestamp = observation.observed_at_utc
    current = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if any(not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None
           for value in (timestamp, current)):
        raise CJStockPolicyError("Observation and current times must be timezone-aware.")
    if not isinstance(observation.vid, str) or not 1 <= len(observation.vid) <= 200:
        raise CJStockPolicyError("CJ variant ID is missing or invalid.")
    if not isinstance(observation.warehouses, tuple) or len(observation.warehouses) > 100:
        raise CJStockPolicyError("CJ warehouse observation is invalid.")
    captured = timestamp.astimezone(timezone.utc)
    age = current.astimezone(timezone.utc) - captured
    # Future clock skew of >30 seconds is suspicious; fail instead of accepting it.
    if age < -timedelta(seconds=30):
        raise CJStockPolicyError("CJ observation retrieval time is unexpectedly in the future.")
    stale = age > timedelta(minutes=policy.max_capture_age_minutes)
    rows: list[CJWarehouseReview] = []
    seen: set[tuple[str, str]] = set()
    for warehouse in observation.warehouses:
        if not isinstance(warehouse, CJWarehouseStock):
            raise CJStockPolicyError("CJ warehouse entry has invalid structure.")
        if warehouse.vid != observation.vid or not _country(warehouse.country):
            raise CJStockPolicyError("CJ warehouse identity is inconsistent.")
        if not isinstance(warehouse.area_id, str) or not 1 <= len(warehouse.area_id) <= 40:
            raise CJStockPolicyError("CJ warehouse area identifier is invalid.")
        key = (warehouse.country, warehouse.area_id)
        if key in seen:
            raise CJStockPolicyError("Duplicate CJ warehouse area was rejected.")
        seen.add(key)
        values = (warehouse.total_inventory, warehouse.cj_managed_inventory, warehouse.factory_inventory)
        if any(not _whole(q, minimum=0, maximum=_MAX_UNITS) for q in values):
            raise CJStockPolicyError("CJ warehouse stock must contain valid nonnegative integers.")
        total, managed, factory = values
        if managed + factory != total:
            raise CJStockPolicyError("CJ warehouse stock breakdown does not match total.")
        if not isinstance(warehouse.warehouse, str) or not warehouse.warehouse or len(warehouse.warehouse) > 200:
            raise CJStockPolicyError("CJ warehouse description is invalid.")
        preview = 0
        if stale:
            status = WarehouseReviewStatus.STALE_CAPTURE
        elif total == 0:
            status = WarehouseReviewStatus.NO_REPORTED_STOCK
        elif managed == 0:
            status = WarehouseReviewStatus.FACTORY_ONLY_EXCLUDED
        elif warehouse.country not in policy.review_origin_countries:
            status = WarehouseReviewStatus.ORIGIN_NOT_SELECTED
        else:
            # Never include factory quantities. This is a *review estimate*,
            # not an authoritative, sellable, or Shopify target quantity.
            preview = min(max(0, managed - policy.buffer_units), policy.max_preview_units)
            status = WarehouseReviewStatus.CJ_MANAGED_REVIEW_ONLY
        rows.append(CJWarehouseReview(
            area_id=warehouse.area_id, warehouse=warehouse.warehouse,
            origin_country=warehouse.country, total_reported=total,
            cj_managed=managed, factory_reported=factory,
            preview_cj_only=preview, status=status,
        ))
    if not rows:
        summary = StockReviewStatus.NO_WAREHOUSE_DATA
    elif stale:
        summary = StockReviewStatus.STALE_CAPTURE
    elif any(r.status == WarehouseReviewStatus.CJ_MANAGED_REVIEW_ONLY for r in rows):
        summary = StockReviewStatus.CJ_MANAGED_CANDIDATE_REVIEW
    elif any(r.status == WarehouseReviewStatus.ORIGIN_NOT_SELECTED for r in rows):
        summary = StockReviewStatus.ORIGIN_REVIEW_REQUIRED
    elif any(r.status == WarehouseReviewStatus.FACTORY_ONLY_EXCLUDED for r in rows):
        summary = StockReviewStatus.FACTORY_ONLY_EXCLUDED
    else:
        summary = StockReviewStatus.NO_REPORTED_STOCK
    return CJStockReviewReport(
        vid=observation.vid,
        destination_country=policy.destination_country,
        captured_at_utc=captured,
        status=summary,
        warehouses=tuple(rows),
    )
