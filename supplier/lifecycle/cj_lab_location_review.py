"""V2.8D/16: pinned location-bound lab review. No permission or mutation plan."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json

from supplier.batch.live_store_identity import ShopifyStoreIdentityReadOnly
from supplier.batch.live_readonly_query_fence import ReadOnlyShopifyQueryFence
from supplier.execution.readback import INVENTORY_READBACK_QUERY
from supplier.lifecycle.cj_bounded_test_plan import RehearsalStatus, rehearse_inventory
from supplier.mapping.cj_shopify_review import SHOPIFY_VARIANT_REVIEW_QUERY
from supplier.discovery.service import ACCESS_SCOPES_QUERY

# Deliberately restricted to the independently observed lab scenario. Do not
# make these configurable in this checkpoint or reuse them in another store.
SHOP = 'gid://shopify/Shop/102740558196'
DOMAIN = 'cpmczv-rh.myshopify.com'
LOCATION = 'gid://shopify/Location/119691084148'
VID = '1403920039480004608'
PID = '1403920038016192512'
SKU = 'CJGD117239401AZ'
VARIANT = 'gid://shopify/ProductVariant/57233707925876'
ITEM = 'gid://shopify/InventoryItem/58136544903540'
PRODUCT = 'gid://shopify/Product/15602912985460'


class LabLocationError(ValueError):
    """Sanitized failure; no review is generated."""


@dataclass(frozen=True)
class LabLocationReview:
    purpose: str
    shop_id: str
    shop_domain: str
    product_id: str
    variant_id: str
    inventory_item_id: str
    location_id: str
    sku: str
    cj_pid: str
    cj_vid: str
    origin: str
    destination: str
    area_id: str
    mapping_sha256: str
    v1_sync_run: int
    baseline_available: int
    managed_observed: int
    review_quantity: int
    hypothetical_quantity: int
    lab_cap: int
    shipping_methods: tuple[str, ...]
    inventory_authority_verified: bool = False
    supplier_source_timestamp_verified: bool = False
    fulfillment_guaranteed: bool = False
    shopify_target_generated: bool = False
    shopify_write_authorized: bool = False

    @property
    def review_sha256(self) -> str:
        # Stable across equivalent observations. Not a signature, timestamp,
        # allocation, execution token, or proof of operator identity.
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True,
            separators=(',', ':'), ensure_ascii=True).encode('utf-8')).hexdigest()


def validate_scope(*, vid: str, location_id: str, cap: int) -> None:
    if vid != VID or location_id != LOCATION or type(cap) is not int or not 1 <= cap <= 5:
        raise LabLocationError('Only the pinned hoodie, lab location and 1–5 unit cap are allowed')


def _check_variant(client) -> None:
    data = client.graphql(SHOPIFY_VARIANT_REVIEW_QUERY, {'id': VARIANT})
    node = data.get('productVariant') if type(data) is dict else None
    if type(node) is not dict:
        raise LabLocationError('Pinned Shopify variant unavailable')
    product, item = node.get('product'), node.get('inventoryItem')
    if (node.get('id') != VARIANT or node.get('sku') != SKU
        or type(node.get('inventoryQuantity')) is not int or node['inventoryQuantity'] != 0
        or type(product) is not dict or product.get('id') != PRODUCT or product.get('status') != 'DRAFT'
        or type(item) is not dict or item.get('id') != ITEM or item.get('tracked') is not True):
        raise LabLocationError('Pinned draft identity, tracking or zero aggregate stock changed')


def _check_scopes(client) -> None:
    data = client.graphql(ACCESS_SCOPES_QUERY, {})
    install = data.get('currentAppInstallation') if type(data) is dict else None
    scopes = install.get('accessScopes') if type(install) is dict else None
    if type(scopes) is not list or any(type(s) is not dict or type(s.get('handle')) is not str for s in scopes):
        raise LabLocationError('Shopify scopes unavailable')
    if not {'read_inventory', 'write_inventory'}.issubset({s['handle'] for s in scopes}):
        raise LabLocationError('Required inventory permissions not present')


def _check_zero_level(fence: ReadOnlyShopifyQueryFence) -> None:
    data = fence.graphql(INVENTORY_READBACK_QUERY, {'inventoryItemId': ITEM, 'locationId': LOCATION})
    item = data.get('inventoryItem') if type(data) is dict else None
    if type(item) is not dict or item.get('id') != ITEM or item.get('sku') != SKU or item.get('tracked') is not True:
        raise LabLocationError('Pinned inventory item identity or tracking changed')
    level = item.get('inventoryLevel')
    loc = level.get('location') if type(level) is dict else None
    if (type(level) is not dict or level.get('isActive') is not True or type(loc) is not dict
        or loc.get('id') != LOCATION or loc.get('isActive') is not True):
        raise LabLocationError('Pinned inventory level or location not active')
    quantities = level.get('quantities')
    if (type(quantities) is not list or len(quantities) != 1 or type(quantities[0]) is not dict
        or quantities[0].get('name') != 'available' or type(quantities[0].get('quantity')) is not int
        or quantities[0]['quantity'] != 0):
        raise LabLocationError('Exact location baseline must be zero and unambiguous')


def review_lab_location(report, client, *, location_id: str, cap: int,
                        now_utc: datetime | None = None) -> LabLocationReview:
    """Caller supplies a freshly authenticated report, never serialized CLI input."""
    validate_scope(vid=report.cj_vid, location_id=location_id, cap=cap)
    if (report.shop_id != SHOP or report.cj_pid != PID or report.sku != SKU
        or report.shopify_variant_id != VARIANT or report.shopify_inventory_item_id != ITEM
        or report.origin != 'US' or report.destination != 'US' or getattr(client, 'store_domain', None) != DOMAIN):
        raise LabLocationError('Supplier link or configured store is outside the pinned lab scope')
    def rehearsal():
        p = rehearse_inventory(report, area_id='2', max_lab_units=cap,
                                now_utc=now_utc or datetime.now(timezone.utc))
        if p.status is not RehearsalStatus.LAB_REHEARSAL_ONLY or not p.hypothetical_draft_quantity:
            raise LabLocationError('Fresh positive bounded rehearsal required')
        return p
    rehearsal()
    identity = ShopifyStoreIdentityReadOnly(client)
    before = identity.read()
    if before.shop_id != SHOP or before.domain != DOMAIN:
        raise LabLocationError('Authenticated shop does not match pinned development store')
    _check_scopes(client)
    _check_variant(client)
    fence = ReadOnlyShopifyQueryFence(client)
    _check_zero_level(fence)
    _check_zero_level(fence)
    _check_variant(client)
    if identity.read() != before:
        raise LabLocationError('Authenticated shop identity changed during review')
    p = rehearsal()  # Recheck retrieval age after Shopify network operations.
    return LabLocationReview('LAB_ONLY_LOCATION_REVIEW_V1', SHOP, DOMAIN, PRODUCT, VARIANT, ITEM,
        LOCATION, SKU, PID, VID, 'US', 'US', '2', p.evidence_sha256, report.v1_sync_run,
        0, p.cj_managed_observed, p.review_quantity, p.hypothetical_draft_quantity,
        cap, tuple(sorted(report.shipping.names)))
