"""V2.8D/9: safe, operator-attested, TEST-ONLY CJ -> Shopify draft mapping.

Default --read: CJ and Shopify read-only, V1 and registry SQLite read-only.
--record: writes ONLY a separate local TEST attestation registry, NOT active
supplier mappings, Shopify inventory, products, orders or supplier records.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from supplier.adapters.cj_auth import CJAuthClient
from supplier.adapters.cj_catalog import CJCatalogService
from supplier.mapping.cj_shopify_review import (
    CJShopifyReviewError, read_v1_variant_snapshot, review_cj_shopify_candidate,
)
from supplier.mapping.cj_test_attestation import (
    DraftMappingAttestationError, create_draft_test_evidence, fingerprint,
    preview_test_attestation, record_test_attestation, read_test_attestations,
)
from supplier.mapping.json_loader import JsonSupplierMappingLoader
from supplier.mapping.models import SHOPIFY_VARIANT_GID_PATTERN
from scripts.supplier_batch_consolidated_rehearsal import PINNED_SHOP, PINNED_DOMAIN

REGISTRY = ROOT / 'data' / 'cj_test_mapping_attestations.db'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Operator-attested TEST draft mapping; NO Shopify writes")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--read', action='store_true', help='Preview fresh CJ/Shopify draft candidate, no writes')
    modes.add_argument('--record', action='store_true', help='Record only a TEST-ONLY local attestation')
    modes.add_argument('--inspect', action='store_true', help='Inspect local attestations, no network or writes')
    parser.add_argument('--pid', help='CJ product ID')
    parser.add_argument('--vid', help='CJ variant ID')
    parser.add_argument('--shopify-variant-id', help='Explicit Shopify draft ProductVariant GID')
    parser.add_argument('--review-sha256', help='Exact fingerprint printed by --read')
    parser.add_argument('--acknowledge-test-product', action='store_true',
                        help='I manually created this test draft for this exact CJ variant; not real supplier approval')
    args = parser.parse_args(argv)
    print('SHOPIFY AUTOMATION LAB — V2.8D/9 TEST DRAFT MAPPING ATTESTATION')
    print('SHOPIFY / CJ WRITES: 0 | V1 SQLITE WRITES: 0 | ACTIVE MAPPINGS CHANGED: 0')
    print('INVENTORY AUTHORITY: UNVERIFIED | SHOPIFY LIVE WRITES: HARD DISABLED')

    if args.inspect:
        if any((args.pid, args.vid, args.shopify_variant_id, args.review_sha256,
                args.acknowledge_test_product)):
            print('STATUS: BLOCKED — --inspect takes no identifiers or approvals')
            return 2
        try:
            rows = read_test_attestations(REGISTRY)
        except DraftMappingAttestationError as exc:
            print('STATUS: BLOCKED —', exc)
            return 2
        print('STATUS: TEST_REGISTRY_INSPECTED')
        print('TEST MAPPINGS:', len(rows))
        for row in rows:
            e = row.evidence
            print(f'  CJ VID={e.cj_vid} | SKU={e.cj_sku} | SHOPIFY VARIANT={e.shopify_variant_id} | ACTIVE=False')
            print('  EVIDENCE SHA256:', row.evidence_sha256)
        print('SQLITE WRITES: 0 | SHOPIFY WRITES: 0')
        return 0

    if not (args.read or args.record):
        print('STATUS: NOT RUN — use --read, --record, or --inspect')
        return 0
    if (not args.pid or not args.vid or not args.shopify_variant_id
            or not SHOPIFY_VARIANT_GID_PATTERN.fullmatch(args.shopify_variant_id)):
        print('STATUS: BLOCKED — exact CJ PID, VID and Shopify variant GID required')
        return 2
    if args.read and (args.review_sha256 is not None or args.acknowledge_test_product):
        print('STATUS: BLOCKED — approvals only apply to --record')
        return 2
    if args.record and (not args.review_sha256 or not args.acknowledge_test_product):
        print('STATUS: BLOCKED — --record requires fingerprint and test-product acknowledgment')
        return 2
    try:
        # The reused reviewer validates the pinned real store and fixed, read-only queries.
        from config.settings import (DATABASE_PATH, SHOPIFY_STORE_DOMAIN,
            SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET, SHOPIFY_API_VERSION)
        if SHOPIFY_STORE_DOMAIN != PINNED_DOMAIN:
            raise CJShopifyReviewError('Configured Shopify domain differs from pinned test store')
        snapshot = read_v1_variant_snapshot(DATABASE_PATH)
        registry = JsonSupplierMappingLoader(
            ROOT / 'supplier' / 'samples' / 'sample_supplier_mappings.json'
        ).load_registry()
        from shopify.client import ShopifyClient
        shop = ShopifyClient(
            store_domain=SHOPIFY_STORE_DOMAIN, client_id=SHOPIFY_CLIENT_ID,
            client_secret=SHOPIFY_CLIENT_SECRET, api_version=SHOPIFY_API_VERSION,
        )
        load_dotenv(ROOT / '.env', override=False)
        with CJAuthClient(api_key=os.environ.get('CJ_API_KEY')) as cj:
            report = review_cj_shopify_candidate(
                catalog=CJCatalogService(cj), client=shop, snapshot=snapshot,
                cj_pid=args.pid, cj_vid=args.vid,
                shopify_variant_id=args.shopify_variant_id,
                expected_shop_id=PINNED_SHOP, expected_domain=PINNED_DOMAIN,
                active_mappings=registry.list_mappings(active_only=True), allow_draft=True,
            )
        evidence = create_draft_test_evidence(
            report=report, snapshot=snapshot, shop_domain=PINNED_DOMAIN,
        )
        status, digest = preview_test_attestation(evidence=evidence, db_path=REGISTRY)
        print('FRESH REVIEW:', report.status.value)
        print('CJ VID:', evidence.cj_vid)
        print('CJ SKU:', evidence.cj_sku)
        print('SHOPIFY VARIANT:', evidence.shopify_variant_id)
        print('SHOPIFY INVENTORY ITEM:', evidence.shopify_inventory_item_id)
        print('SHOPIFY DRAFT:', evidence.shopify_product_title)
        print('V1 SUCCESSFUL SYNC RUN:', evidence.v1_sync_run)
        print('ATTESTATION SHA256:', digest)
        print('EXISTING TEST REGISTRY:', status)
        if args.read:
            print('RESULT: CANDIDATE REVIEWED — NO RECORD WRITTEN')
            print('TEST MAPPING ACTIVE: False | SHOPIFY WRITE AUTHORIZED: False')
            return 0
        # An operator approval alone cannot allow Shopify writes. Only local test evidence.
        recorded = record_test_attestation(
            evidence=evidence, db_path=REGISTRY,
            approved_sha256=args.review_sha256,
            operator_asserted_same_test_product=args.acknowledge_test_product,
        )
        print('RESULT:', 'TEST ATTESTATION RECORDED' if recorded == 'NEW' else 'TEST ATTESTATION ALREADY RECORDED')
        print('TEST MAPPING ACTIVE: False | SHOPIFY WRITE AUTHORIZED: False')
        print('LOCAL TEST SQLITE WRITES:', 1 if recorded == 'NEW' else 0)
        return 0
    except (CJShopifyReviewError, DraftMappingAttestationError) as exc:
        print('STATUS: BLOCKED')
        print('REASON:', exc)
    except Exception:
        # Never leak raw provider errors, tokens, or JSON.
        print('STATUS: BLOCKED')
        print('REASON: CJ or Shopify verification was unavailable')
    print('SHOPIFY / CJ WRITES: 0 | V1 SQLITE WRITES: 0')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
