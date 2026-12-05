"""V2.8D/8: read-only CJ ↔ Shopify candidate mapping inspection.

A matching SKU is evidence for *review*, never proof of product identity. The
only Shopify GraphQL operations are fixed read-only queries; supplier mappings,
Shopify inventory, and SQLite are NEVER modified by this module.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from supplier.adapters.cj_catalog import CJVariant
from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly, StoreIdentityRejected
from supplier.mapping.models import SupplierVariantMapping, SHOPIFY_VARIANT_GID_PATTERN

_SHOPIFY_INVENTORY_ITEM_GID = re.compile(r"gid://shopify/InventoryItem/[1-9]\d*\Z")
_SHOPIFY_PRODUCT_GID = re.compile(r"gid://shopify/Product/[1-9]\d*\Z")
_CJ_ID = re.compile(r"[A-Za-z0-9_-]{4,200}\Z")

# An exact, immutable read-only GraphQL query. NEVER accept GraphQL from CLI input.
SHOPIFY_VARIANT_REVIEW_QUERY = """query ShopifyCJMappingVariantRead($id: ID!) {
  productVariant(id: $id) {
    id
    sku
    title
    product { id title status }
    inventoryItem { id tracked }
    inventoryQuantity
  }
}"""


class CJShopifyReviewError(ValueError):
    """Sanitized, fail-closed mapping review failure."""


class MappingReviewStatus(str, Enum):
    NO_EXACT_SKU_MATCH = "NO_EXACT_SKU_MATCH"
    AMBIGUOUS_SHOPIFY_SKU = "AMBIGUOUS_SHOPIFY_SKU"
    EXISTING_MAPPING_CONFLICT = "EXISTING_MAPPING_CONFLICT"
    HUMAN_PRODUCT_IDENTITY_REVIEW = "HUMAN_PRODUCT_IDENTITY_REVIEW"
    DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW = "DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW"


@dataclass(frozen=True)
class V1ShopifyVariant:
    variant_id: str
    sku: str
    title: str
    inventory_item_id: str | None
    synced_at: str


@dataclass(frozen=True)
class V1VariantSnapshot:
    sync_run: int
    completed_at: str
    variants: tuple[V1ShopifyVariant, ...]


@dataclass(frozen=True)
class CJShopifyCandidateReport:
    status: MappingReviewStatus
    cj_pid: str
    cj_vid: str
    cj_sku: str
    cj_name: str
    shopify_variant_id: str | None
    shopify_sku: str | None
    shopify_title: str | None
    shopify_product_title: str | None
    sku_exact: bool
    v1_sync_run: int
    shop_id: str
    shopify_product_status: str | None = None
    mapping_verified: bool = False
    inventory_ownership_verified: bool = False
    supplier_source_timestamp_verified: bool = False
    shopify_target_quantity: None = None
    shopify_write_authorized: bool = False


class CJCatalogVariantsPort(Protocol):
    def variants(self, pid: str) -> tuple[CJVariant, ...]: ...


class ShopifyGraphQLPort(Protocol):
    store_domain: str
    def graphql(self, query: str, variables: dict | None = None) -> dict: ...


def _clean_text(value: object, label: str, *, allow_empty: bool = False) -> str:
    if (type(value) is not str or len(value) > 240
            or (not allow_empty and not value.strip())
            or not value.isprintable()):
        raise CJShopifyReviewError(f"{label} is missing or invalid")
    return value


def read_v1_variant_snapshot(db_path: str | Path, *, max_variants: int = 5000) -> V1VariantSnapshot:
    """Read V1's *existing* successful sync and variant IDs, never create DB."""
    path = Path(db_path)
    if not path.is_file():
        raise CJShopifyReviewError("V1 database not found; run the existing V1 sync first")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            latest = db.execute("""SELECT id, completed_at FROM sync_runs
                 WHERE status='success' AND completed_at IS NOT NULL
                 ORDER BY id DESC LIMIT 1""").fetchone()
            if latest is None:
                raise CJShopifyReviewError("No completed successful V1 sync is available")
            rows = db.execute("""SELECT shopify_variant_id, sku, title, inventory_item_id, synced_at
                FROM variants ORDER BY shopify_variant_id LIMIT ?""", (max_variants + 1,)).fetchall()
            if not rows or len(rows) > max_variants:
                raise CJShopifyReviewError("V1 variant count is empty or exceeds the review limit")
            result = []
            ids = set()
            for row in rows:
                variant_id = row["shopify_variant_id"]
                if type(variant_id) is not str or not SHOPIFY_VARIANT_GID_PATTERN.fullmatch(variant_id) or variant_id in ids:
                    raise CJShopifyReviewError("Invalid or duplicate Shopify variant ID in V1")
                ids.add(variant_id)
                item = row["inventory_item_id"]
                if item is not None and (type(item) is not str or not _SHOPIFY_INVENTORY_ITEM_GID.fullmatch(item)):
                    raise CJShopifyReviewError("Invalid Shopify inventory item ID in V1")
                result.append(V1ShopifyVariant(
                    variant_id=variant_id,
                    sku=_clean_text(row["sku"] or "", "V1 SKU", allow_empty=True),
                    title=_clean_text(row["title"], "V1 variant title"),
                    inventory_item_id=item,
                    synced_at=_clean_text(row["synced_at"], "V1 sync time"),
                ))
            snapshot = V1VariantSnapshot(int(latest["id"]),
                                         _clean_text(latest["completed_at"], "V1 completed at"),
                                         tuple(result))
            db.execute("ROLLBACK")
            return snapshot
    except sqlite3.Error as exc:
        raise CJShopifyReviewError("V1 SQLite read-only inspection failed") from None


def _live_shopify_variant(
    client: ShopifyGraphQLPort, selected: V1ShopifyVariant, *, allow_draft: bool = False
) -> tuple[str, str, str]:
    """Cross-check the *exact* V1 variant against authenticated Shopify."""
    try:
        response = client.graphql(SHOPIFY_VARIANT_REVIEW_QUERY, {"id": selected.variant_id})
    except Exception:
        raise CJShopifyReviewError("Fresh Shopify variant read failed") from None
    node = response.get("productVariant") if type(response) is dict else None
    if type(node) is not dict:
        raise CJShopifyReviewError("Shopify variant not returned")
    product, inventory = node.get("product"), node.get("inventoryItem")
    if type(product) is not dict or type(inventory) is not dict:
        raise CJShopifyReviewError("Shopify variant relations are incomplete")
    if (node.get("id") != selected.variant_id or node.get("sku") != selected.sku
            or inventory.get("id") != selected.inventory_item_id):
        raise CJShopifyReviewError("Fresh Shopify variant disagrees with V1 identity")
    if inventory.get("tracked") is not True:
        raise CJShopifyReviewError("Shopify inventory tracking is not enabled")
    status = product.get("status")
    if status != "ACTIVE" and not (allow_draft and status == "DRAFT"):
        raise CJShopifyReviewError("Shopify product is not active")
    # Drafts are permitted for operator inspection ONLY, with 0 inventory.
    # This does not qualify them for fulfillment or any Shopify write.
    if status == "DRAFT":
        available = node.get("inventoryQuantity")
        if type(available) is not int or available != 0:
            raise CJShopifyReviewError("Draft Shopify variant must have exactly zero inventory")
    if type(product.get("id")) is not str or not _SHOPIFY_PRODUCT_GID.fullmatch(product["id"]):
        raise CJShopifyReviewError("Shopify product ID is invalid")
    return (_clean_text(node.get("title"), "Shopify variant title"),
            _clean_text(product.get("title"), "Shopify product title"), status)


def review_cj_shopify_candidate(
    *, catalog: CJCatalogVariantsPort, client: ShopifyGraphQLPort,
    snapshot: V1VariantSnapshot, cj_pid: str, cj_vid: str,
    expected_shop_id: str, expected_domain: str,
    shopify_variant_id: str | None = None,
    active_mappings: tuple[SupplierVariantMapping, ...] = (),
    allow_draft: bool = False,
) -> CJShopifyCandidateReport:
    """Read CJ and Shopify, then return a non-authoritative candidate result.

    Even an exact SKU + an independently checked Shopify variant is NOT proof
    that the merchant sources that product from CJ. Human proof is required.
    """
    if type(allow_draft) is not bool:
        raise CJShopifyReviewError("Draft review flag must be boolean")
    if (type(cj_pid) is not str or not _CJ_ID.fullmatch(cj_pid)
            or type(cj_vid) is not str or not _CJ_ID.fullmatch(cj_vid)):
        raise CJShopifyReviewError("CJ product or variant ID is invalid")
    if shopify_variant_id is not None and (
        type(shopify_variant_id) is not str or
        not SHOPIFY_VARIANT_GID_PATTERN.fullmatch(shopify_variant_id)
    ):
        raise CJShopifyReviewError("Explicit Shopify variant ID is invalid")
    if (type(expected_shop_id) is not str or not expected_shop_id.startswith("gid://shopify/Shop/")
            or type(expected_domain) is not str):
        raise CJShopifyReviewError("Expected Shopify identity is invalid")
    # Check store identity BEFORE querying or accepting any mapping candidates.
    try:
        live_shop = ShopifyStoreIdentityReadOnly(client).read()
    except StoreIdentityRejected:
        raise CJShopifyReviewError("Shopify store identity verification failed") from None
    if live_shop.shop_id != expected_shop_id or live_shop.domain != expected_domain:
        raise CJShopifyReviewError("Authenticated Shopify store does not match pinned store")

    try:
        cj_variants = catalog.variants(cj_pid)
    except Exception:
        raise CJShopifyReviewError("CJ variant lookup failed") from None
    matches = [v for v in cj_variants if v.vid == cj_vid and v.pid == cj_pid]
    if len(matches) != 1:
        raise CJShopifyReviewError("CJ product and variant relationship was not verified")
    cj = matches[0]
    # Never suggest a target if Shopify SKU was merely similar or partial.
    if shopify_variant_id:
        candidates = [v for v in snapshot.variants if v.variant_id == shopify_variant_id]
        if not candidates:
            raise CJShopifyReviewError("Explicit Shopify variant is absent from V1 snapshot")
    else:
        candidates = [v for v in snapshot.variants if v.sku == cj.sku]

    base = dict(cj_pid=cj.pid, cj_vid=cj.vid, cj_sku=cj.sku,
                cj_name=cj.name, v1_sync_run=snapshot.sync_run,
                shop_id=live_shop.shop_id)
    if not candidates:
        return CJShopifyCandidateReport(status=MappingReviewStatus.NO_EXACT_SKU_MATCH,
            shopify_variant_id=None, shopify_sku=None, shopify_title=None,
            shopify_product_title=None, sku_exact=False, **base)
    if len(candidates) != 1:
        return CJShopifyCandidateReport(status=MappingReviewStatus.AMBIGUOUS_SHOPIFY_SKU,
            shopify_variant_id=None, shopify_sku=None, shopify_title=None,
            shopify_product_title=None, sku_exact=False, **base)
    selected = candidates[0]
    if any(m.active and (m.shopify_variant_id == selected.variant_id or
                         (m.supplier_code == "cj" and m.supplier_sku == cj.sku))
           for m in active_mappings):
        return CJShopifyCandidateReport(status=MappingReviewStatus.EXISTING_MAPPING_CONFLICT,
            shopify_variant_id=selected.variant_id, shopify_sku=selected.sku,
            shopify_title=selected.title, shopify_product_title=None,
            sku_exact=selected.sku == cj.sku, **base)
    if allow_draft and selected.sku != cj.sku:
        raise CJShopifyReviewError("Draft mapping requires exact CJ and Shopify SKU equality")
    if selected.inventory_item_id is None:
        raise CJShopifyReviewError("Shopify variant has no V1 inventory item ID")
    variant_title, product_title, product_status = _live_shopify_variant(
        client, selected, allow_draft=allow_draft
    )
    review_status = (
        MappingReviewStatus.DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW
        if product_status == "DRAFT"
        else MappingReviewStatus.HUMAN_PRODUCT_IDENTITY_REVIEW
    )
    return CJShopifyCandidateReport(status=review_status,
        shopify_variant_id=selected.variant_id, shopify_sku=selected.sku,
        shopify_title=variant_title, shopify_product_title=product_title,
        sku_exact=selected.sku == cj.sku, shopify_product_status=product_status, **base)
