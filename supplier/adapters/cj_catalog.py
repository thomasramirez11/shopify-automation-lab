"""V2.8D/4 — CJdropshipping catalog and warehouse stock *read only* adapter.

Product search is not stock availability. All inventory numbers are CJ-reported
at request time; they MUST NOT become Shopify writes without mapping, shipping
eligibility, inventory-ownership policy, fresh preflight, and operator approval.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from supplier.adapters.cj_auth import CJAuthClient, CJAuthError

_SEARCH = "/api2.0/v1/product/listV2"
_VARIANTS = "/api2.0/v1/product/variant/query"
_STOCK = "/api2.0/v1/product/stock/queryByVid"
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{4,200}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


class CJCatalogError(ValueError):
    """Only fixed, safe diagnostics — never raw provider payloads."""


def _id(value: str, label: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise CJCatalogError(f"CJ {label} is missing or invalid.")
    return value


def _safe_text(value: object, label: str, *, max_length: int = 200) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= max_length:
        raise CJCatalogError(f"CJ {label} is missing or invalid.")
    # Strip control chars and terminal escape sequences from untrusted catalog text.
    clean = "".join(ch if ch.isprintable() else " " for ch in value).strip()
    if not clean:
        raise CJCatalogError(f"CJ {label} is missing or invalid.")
    return clean


def _quantity(value: object, label: str) -> int:
    if type(value) is not int or not 0 <= value <= 2_147_483_647:
        raise CJCatalogError(f"CJ {label} is missing or invalid.")
    return value


@dataclass(frozen=True)
class CJProduct:
    pid: str
    spu: str
    name: str


@dataclass(frozen=True)
class CJVariant:
    pid: str
    vid: str
    sku: str
    name: str


@dataclass(frozen=True)
class CJDiscoveryVariants:
    variants: tuple[CJVariant, ...]
    invalid_sku_rows: int


@dataclass(frozen=True)
class CJWarehouseStock:
    vid: str
    area_id: str
    warehouse: str
    country: str
    total_inventory: int
    cj_managed_inventory: int
    factory_inventory: int


@dataclass(frozen=True)
class CJStockObservation:
    vid: str
    observed_at_utc: datetime
    warehouses: tuple[CJWarehouseStock, ...]


class CJCatalogService:
    """Small dependency-injected service over the existing authenticated CJ client.

    Only three documented GET operations are reachable. No bulk scanning,
    Shopify calls, order creation, API writes, or local database writes.
    """

    def __init__(self, cj: CJAuthClient, *, now: Callable[[], datetime] | None = None):
        self._cj = cj
        self._now = now or (lambda: datetime.now(timezone.utc))

    def search(self, term: str, *, limit: int = 3) -> tuple[CJProduct, ...]:
        if not isinstance(term, str) or not 2 <= len(term) <= 80 or term != term.strip() or not term.isprintable():
            raise CJCatalogError("Search term must be 2-80 printable characters.")
        if type(limit) is not int or not 1 <= limit <= 5:
            raise CJCatalogError("Search limit must be between 1 and 5.")
        data = self._cj.catalog_get(_SEARCH, {"keyWord": term, "page": 1, "size": limit})
        if not isinstance(data, dict):
            raise CJCatalogError("CJ product response has invalid structure.")
        content = data.get("content")
        if not isinstance(content, list) or len(content) > 30:
            raise CJCatalogError("CJ product list structure is invalid.")
        result: list[CJProduct] = []
        seen: set[str] = set()
        for group in content:
            if not isinstance(group, dict) or not isinstance(group.get("productList"), list):
                raise CJCatalogError("CJ grouped product list is invalid.")
            for raw in group["productList"]:
                if not isinstance(raw, dict):
                    raise CJCatalogError("CJ product entry is invalid.")
                product = CJProduct(
                    pid=_id(raw.get("id"), "product ID"),
                    spu=_id(raw.get("spu") or raw.get("sku"), "product SPU"),
                    name=_safe_text(raw.get("nameEn"), "product name"),
                )
                if product.pid in seen:
                    continue
                seen.add(product.pid)
                result.append(product)
                if len(result) >= limit:
                    return tuple(result)
        return tuple(result)

    def variants(self, pid: str) -> tuple[CJVariant, ...]:
        """Strict identity lookup: never accept or silently omit an invalid SKU."""
        return self._variant_batch(pid, skip_invalid_sku=False).variants

    def variants_for_discovery(self, pid: str) -> CJDiscoveryVariants:
        """Discovery only: quarantine invalid SKU rows; retain strict IDs and structure."""
        return self._variant_batch(pid, skip_invalid_sku=True)

    def _variant_batch(self, pid: str, *, skip_invalid_sku: bool) -> CJDiscoveryVariants:
        pid = _id(pid, "product ID")
        data = self._cj.catalog_get(_VARIANTS, {"pid": pid})
        if not isinstance(data, list) or len(data) > 500:
            raise CJCatalogError("CJ variant list is invalid or exceeds the review limit.")
        items: list[CJVariant] = []
        seen: set[str] = set()
        invalid_sku_rows = 0
        for raw in data:
            if not isinstance(raw, dict):
                raise CJCatalogError("CJ variant entry is invalid.")
            parent = _id(raw.get("pid"), "variant parent product ID")
            vid = _id(raw.get("vid"), "variant ID")
            if parent.casefold() != pid.casefold() or vid in seen:
                raise CJCatalogError("CJ variant parent or uniqueness verification failed.")
            # Check identity even on rows that cannot become discovery candidates.
            seen.add(vid)
            sku = raw.get("variantSku")
            if skip_invalid_sku and (not isinstance(sku, str) or not _IDENTIFIER.fullmatch(sku)):
                invalid_sku_rows += 1
                continue
            item = CJVariant(
                pid=parent, vid=vid,
                sku=_id(sku, "variant SKU"),
                name=_safe_text(raw.get("variantNameEn") or raw.get("variantKey") or sku, "variant name"),
            )
            items.append(item)
        return CJDiscoveryVariants(tuple(items), invalid_sku_rows)

    def stock(self, vid: str) -> CJStockObservation:
        vid = _id(vid, "variant ID")
        data = self._cj.catalog_get(_STOCK, {"vid": vid})
        if not isinstance(data, list) or len(data) > 100:
            raise CJCatalogError("CJ warehouse stock list is invalid or too large.")
        warehouses: list[CJWarehouseStock] = []
        seen: set[str] = set()
        for raw in data:
            if not isinstance(raw, dict):
                raise CJCatalogError("CJ warehouse entry is invalid.")
            country = raw.get("countryCode")
            if not isinstance(country, str) or not _COUNTRY.fullmatch(country):
                raise CJCatalogError("CJ warehouse country code is invalid.")
            area = raw.get("areaId")
            if type(area) not in (str, int) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(area)):
                raise CJCatalogError("CJ warehouse area ID is invalid.")
            warehouse = CJWarehouseStock(
                vid=_id(raw.get("vid"), "stock variant ID"),
                area_id=str(area),
                warehouse=_safe_text(raw.get("areaEn"), "warehouse name"),
                country=country,
                total_inventory=_quantity(raw.get("totalInventoryNum"), "total stock"),
                cj_managed_inventory=_quantity(raw.get("cjInventoryNum"), "CJ-managed stock"),
                factory_inventory=_quantity(raw.get("factoryInventoryNum"), "factory stock"),
            )
            # Fail closed on mismatched SKU/variant or inconsistent stock totals.
            if warehouse.vid.casefold() != vid.casefold():
                raise CJCatalogError("CJ returned stock for the wrong variant.")
            if warehouse.cj_managed_inventory + warehouse.factory_inventory != warehouse.total_inventory:
                raise CJCatalogError("CJ warehouse totals are inconsistent.")
            key = f"{country}:{area}"
            if key in seen:
                raise CJCatalogError("CJ returned a duplicate warehouse area.")
            seen.add(key)
            warehouses.append(warehouse)
        stamp = self._now()
        if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
            raise CJCatalogError("Observation time must be timezone-aware.")
        return CJStockObservation(vid, stamp.astimezone(timezone.utc), tuple(warehouses))
