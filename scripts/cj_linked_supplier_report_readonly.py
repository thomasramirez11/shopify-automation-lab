"""V2.8D/10: inspect ONE attested CJ test Draft across CJ, Shopify and V1.

No --record/--execute mode exists. All SQLite access is query-only; the CJ
shipping-method POST is a documented read query, not an order mutation.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from supplier.adapters.cj_auth import CJAuthClient
from supplier.adapters.cj_catalog import CJCatalogService
from supplier.lifecycle.cj_linked_readonly import CJLinkedReadError, CJLinkedTestReport, inspect_attested_cj_draft
from supplier.mapping.cj_shopify_review import read_v1_variant_snapshot
from supplier.mapping.cj_test_attestation import read_test_attestations
from supplier.mapping.json_loader import JsonSupplierMappingLoader
from scripts.supplier_batch_consolidated_rehearsal import PINNED_SHOP, PINNED_DOMAIN

REGISTRY = ROOT / 'data' / 'cj_test_mapping_attestations.db'
_COUNTRY = re.compile(r'[A-Z]{2}\Z')
_VID = re.compile(r'[0-9]{4,30}\Z')


def load_linked_report(*, vid: str, origin: str, destination: str) -> CJLinkedTestReport:
    """Shared authenticated, read-only supplier-link workflow."""
    # Fail before loading credentials if no verified local test attestation exists.
    stored = read_test_attestations(REGISTRY)
    from config.settings import (
        DATABASE_PATH, SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID,
        SHOPIFY_CLIENT_SECRET, SHOPIFY_API_VERSION,
    )
    if SHOPIFY_STORE_DOMAIN != PINNED_DOMAIN:
        raise CJLinkedReadError('Configured Shopify store is not the pinned test store')
    snapshot = read_v1_variant_snapshot(DATABASE_PATH)
    active = JsonSupplierMappingLoader(
        ROOT / 'supplier' / 'samples' / 'sample_supplier_mappings.json'
    ).load_registry().list_mappings(active_only=True)
    # Verify recorded VID before any outbound request.
    from supplier.lifecycle.cj_linked_readonly import _registered_test_mapping
    _registered_test_mapping(stored, vid=vid,
        expected_shop_id=PINNED_SHOP, expected_domain=PINNED_DOMAIN)
    from shopify.client import ShopifyClient
    shop = ShopifyClient(
        store_domain=SHOPIFY_STORE_DOMAIN, client_id=SHOPIFY_CLIENT_ID,
        client_secret=SHOPIFY_CLIENT_SECRET, api_version=SHOPIFY_API_VERSION,
    )
    load_dotenv(ROOT / '.env', override=False)
    with CJAuthClient(api_key=os.environ.get('CJ_API_KEY')) as cj:
        report = inspect_attested_cj_draft(
            rows=stored, snapshot=snapshot, catalog=CJCatalogService(cj),
            shopify_client=shop, logistics=cj, active_mappings=active,
            vid=vid, origin=origin, destination=destination,
            expected_shop_id=PINNED_SHOP, expected_domain=PINNED_DOMAIN,
        )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Read-only CJ→Shopify test supplier link report')
    parser.add_argument('--vid', help='Registered CJ variant ID')
    parser.add_argument('--origin', default='CN', help='CJ warehouse country (default CN)')
    parser.add_argument('--destination', default='CO', help='Customer country (default CO)')
    parser.add_argument('--read', action='store_true', help='Opt in to CJ and Shopify read-only checks')
    args = parser.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/10 ATTESTED SUPPLIER LINK REPORT')
    print('MODE: CJ + SHOPIFY READS | V1 + TEST REGISTRY SQLITE READ ONLY')
    print('CJ ORDERS/INVENTORY WRITES: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0')
    print('ACTIVE SUPPLIER MAPPING REGISTRY: UNCHANGED')
    if not args.read:
        print('STATUS: NOT RUN — add --read for authorized source reads')
        return 0
    if (not args.vid or not _VID.fullmatch(args.vid)
            or not _COUNTRY.fullmatch(args.origin) or not _COUNTRY.fullmatch(args.destination)):
        print('STATUS: BLOCKED — exact numeric CJ VID and valid origin/destination required')
        return 2
    try:
        report = load_linked_report(vid=args.vid, origin=args.origin, destination=args.destination)
    except CJLinkedReadError as exc:
        print('STATUS: BLOCKED')
        print('REASON:', exc)
        return 2
    except Exception:
        print('STATUS: BLOCKED')
        print('REASON: Local evidence or authenticated read-only verification unavailable')
        return 2
    print('STATUS:', report.status.value)
    print('TEST REGISTRY SHA256:', report.stored_evidence_sha256)
    print('ATTESTED MAPPING ACTIVE:', report.mapping_active)
    print('V1 VERIFIED SYNC RUN:', report.v1_sync_run)
    print('CJ PID / VID:', report.cj_pid, '/', report.cj_vid)
    print('EXACT CJ / SHOPIFY SKU:', report.sku)
    print('SHOPIFY VARIANT:', report.shopify_variant_id)
    print('SHOPIFY INVENTORY ITEM:', report.shopify_inventory_item_id)
    print('SHOPIFY PRODUCT STATUS: DRAFT (live identity verified, zero inventory)')
    print('ORIGIN / DESTINATION:', report.origin, '/', report.destination)
    print('CJ RETRIEVED AT UTC:', report.stock.captured_at_utc.isoformat())
    print('WAREHOUSE REVIEW:', report.stock.status.value)
    for warehouse in report.stock.warehouses:
        print(f'  {warehouse.warehouse} ({warehouse.origin_country}, area={warehouse.area_id}): '
              f'total={warehouse.total_reported} CJ-managed={warehouse.cj_managed} '
              f'factory={warehouse.factory_reported} | preview={warehouse.preview_cj_only} '
              f'| status={warehouse.status.value}')
    print('SHIPPING STATUS:', report.shipping.status.value)
    print('SHIPPING METHODS FOUND:', len(report.shipping.names))
    for method in report.shipping.names:
        print('  METHOD:', method)
    print('SUPPLIER SOURCE TIMESTAMP VERIFIED:', report.supplier_source_timestamp_verified)
    print('FULFILLMENT GUARANTEED:', report.fulfillment_guaranteed)
    print('INVENTORY AUTHORITY VERIFIED:', report.inventory_authority_verified)
    print('SHOPIFY TARGET GENERATED:', report.shopify_target_quantity is not None)
    print('SHOPIFY WRITE AUTHORIZED:', report.shopify_write_authorized)
    print('RESULT: ATTESTED TEST LINK REVIEWED — NO INVENTORY PLAN / WRITES')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
