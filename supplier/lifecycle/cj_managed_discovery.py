"""V2.8D/11: bounded, supplier-only CJ-managed stock candidate discovery.

Observations are *not* a promise of fulfillability, a Shopify inventory target,
or an operator-approved supplier-to-Shopify mapping. No Shopify dependencies.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from supplier.adapters.cj_catalog import CJCatalogService

_ORIGIN = re.compile(r"^[A-Z]{2}$")


class CJDiscoveryError(ValueError):
    """Fixed application error; never contains raw supplier response data."""


class DiscoveryStatus(str, Enum):
    CJ_MANAGED_CANDIDATES_OBSERVED = "CJ_MANAGED_CANDIDATES_OBSERVED"
    NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE = "NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE"


@dataclass(frozen=True)
class ManagedCandidate:
    pid: str
    product_name: str
    vid: str
    sku: str
    variant_name: str
    origin_country: str
    warehouse: str
    area_id: str
    cj_managed_units: int
    factory_units: int
    observed_at_utc: datetime


@dataclass(frozen=True)
class DiscoveryResult:
    status: DiscoveryStatus
    search: str
    origin_country: str
    products_found: int
    products_examined: int
    variants_examined: int
    stock_reads: int
    candidates: tuple[ManagedCandidate, ...]
    api_points_upper_estimate: int
    invalid_sku_rows_skipped: int = 0
    # Fixed, non-overridable safety facts.
    supplier_timestamp_verified: bool = False
    shipping_verified: bool = False
    shopify_mapping_verified: bool = False
    inventory_source_of_truth_verified: bool = False
    shopify_target_generated: bool = False
    shopify_write_authorized: bool = False


def validate_discovery_options(*, search: str, origin_country: str,
                               max_products: int, max_variants_per_product: int,
                               max_stock_reads: int) -> None:
    """Validate bound inputs before any supplier network traffic is initiated."""
    if (not isinstance(search, str) or not 2 <= len(search) <= 80
            or search != search.strip() or not search.isprintable()):
        raise CJDiscoveryError("Search must contain 2-80 printable characters.")
    if not isinstance(origin_country, str) or not _ORIGIN.fullmatch(origin_country):
        raise CJDiscoveryError("Origin must be a two-letter uppercase country code.")
    for value, lower, upper, label in (
        (max_products, 1, 3, "max_products"),
        (max_variants_per_product, 1, 2, "max_variants_per_product"),
        (max_stock_reads, 1, 6, "max_stock_reads"),
    ):
        if type(value) is not int or not lower <= value <= upper:
            raise CJDiscoveryError(f"{label} exceeds the bounded CJ review limit.")



def discover_managed_candidates(
    catalog: CJCatalogService,
    *,
    search: str,
    origin_country: str = "CN",
    max_products: int = 3,
    max_variants_per_product: int = 2,
    max_stock_reads: int = 4,
) -> DiscoveryResult:
    """Inspect at most 3 products, 6 variants and 6 stock reads.

    Search and variants follow CJ's deterministic returned order. Positive
    warehouse-level `cjInventoryNum` alone is a *candidate*, never sellable stock.
    Refuse ambiguous duplicate supplier identifiers instead of picking a winner.
    """
    validate_discovery_options(search=search, origin_country=origin_country,
                               max_products=max_products,
                               max_variants_per_product=max_variants_per_product,
                               max_stock_reads=max_stock_reads)

    products = catalog.search(search, limit=max_products)
    if len(products) > max_products:
        raise CJDiscoveryError("CJ product search exceeded the requested limit.")
    checked_products = 0
    checked_variants = 0
    reads = 0
    skipped = 0
    seen_vids: set[str] = set()
    seen_skus: set[str] = set()
    candidates: list[ManagedCandidate] = []
    for product in products:
        if reads >= max_stock_reads:
            break
        checked_products += 1
        batch = catalog.variants_for_discovery(product.pid)
        skipped += batch.invalid_sku_rows
        for variant in batch.variants[:max_variants_per_product]:
            if reads >= max_stock_reads:
                break
            if variant.pid != product.pid:
                raise CJDiscoveryError("Variant parent product ID does not match discovery result.")
            if variant.vid in seen_vids or variant.sku in seen_skus:
                raise CJDiscoveryError("Duplicate CJ variant ID or SKU found in sampled catalog.")
            seen_vids.add(variant.vid)
            seen_skus.add(variant.sku)
            checked_variants += 1
            observation = catalog.stock(variant.vid)
            reads += 1
            if observation.vid != variant.vid:
                raise CJDiscoveryError("CJ stock response does not match requested variant.")
            for row in observation.warehouses:
                if row.vid != variant.vid:
                    raise CJDiscoveryError("CJ warehouse row variant ID mismatch.")
                if row.country != origin_country or row.cj_managed_inventory == 0:
                    continue
                candidates.append(ManagedCandidate(
                    pid=product.pid, product_name=product.name,
                    vid=variant.vid, sku=variant.sku,
                    variant_name=variant.name,
                    origin_country=row.country, warehouse=row.warehouse,
                    area_id=row.area_id, cj_managed_units=row.cj_managed_inventory,
                    factory_units=row.factory_inventory,
                    observed_at_utc=observation.observed_at_utc,
                ))
    return DiscoveryResult(
        status=(DiscoveryStatus.CJ_MANAGED_CANDIDATES_OBSERVED if candidates
                else DiscoveryStatus.NO_CJ_MANAGED_CANDIDATES_IN_SAMPLE),
        search=search, origin_country=origin_country,
        products_found=len(products), products_examined=checked_products,
        variants_examined=checked_variants, stock_reads=reads,
        candidates=tuple(candidates),
        api_points_upper_estimate=50 + (10 * checked_products) + (10 * reads),
        invalid_sku_rows_skipped=skipped,
    )
