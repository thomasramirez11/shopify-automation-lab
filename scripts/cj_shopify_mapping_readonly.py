"""V2.8D/8: read-only CJ-to-Shopify variant mapping candidate inspection.

No mapping is written. No Shopify mutations. No local SQLite writes.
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
from supplier.mapping.json_loader import JsonSupplierMappingLoader
from supplier.mapping.models import SHOPIFY_VARIANT_GID_PATTERN
from scripts.supplier_batch_consolidated_rehearsal import PINNED_SHOP, PINNED_DOMAIN


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CJ ↔ Shopify variant mapping review, no writes")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--list-shopify", action="store_true", help="List last V1-synced local variants; no network")
    modes.add_argument("--read", action="store_true", help="Permit CJ catalog and Shopify read-only queries")
    parser.add_argument("--pid", help="Exact CJ product PID")
    parser.add_argument("--vid", help="Exact CJ variant VID")
    parser.add_argument("--shopify-variant-id", help="Explicit Shopify ProductVariant GID for human review")
    parser.add_argument("--allow-draft", action="store_true",
                        help="Inspect a DRAFT product with exactly zero inventory; never approve mapping")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/8 CJ ↔ SHOPIFY MAPPING REVIEW")
    print("MODE: READ-ONLY DISCOVERY | MAPPING REGISTRATION: DISABLED")
    print("CJ WRITES: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    if args.allow_draft and not args.read:
        print("STATUS: BLOCKED — --allow-draft requires --read")
        return 2
    if not args.list_shopify and not args.read:
        print("STATUS: NOT RUN — choose --list-shopify or --pid PID --vid VID --read")
        return 0
    if args.list_shopify and any((args.pid, args.vid, args.shopify_variant_id, args.allow_draft)):
        print("STATUS: BLOCKED — --list-shopify takes no product identifiers")
        return 2
    if args.read and (not args.pid or not args.vid):
        print("STATUS: BLOCKED — --pid and --vid are required")
        return 2
    if args.shopify_variant_id and not SHOPIFY_VARIANT_GID_PATTERN.fullmatch(args.shopify_variant_id):
        print("STATUS: BLOCKED — invalid Shopify variant ID")
        return 2
    try:
        # Import config only after input is validated; config loads .env.
        from config.settings import DATABASE_PATH, SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET, SHOPIFY_API_VERSION
        snapshot = read_v1_variant_snapshot(DATABASE_PATH)
        print("V1 SUCCESSFUL SYNC RUN:", snapshot.sync_run)
        print("V1 SYNC COMPLETED AT:", snapshot.completed_at)
        if args.list_shopify:
            print("STATUS: V1_SHOPIFY_VARIANTS_READ_ONLY")
            for v in snapshot.variants:
                print(f"  SKU={v.sku or '(blank)'} | VARIANT={v.variant_id} | ITEM={v.inventory_item_id or '(missing)'} | {v.title}")
            print("NOTE: This is the last V1 SQLite snapshot, not a live Shopify catalog read.")
            print("RESULT: READ-ONLY COMPLETE | CJ/SHOPIFY NETWORK: 0 | SQLITE WRITES: 0")
            return 0
        if SHOPIFY_STORE_DOMAIN != PINNED_DOMAIN:
            raise CJShopifyReviewError("Configured Shopify domain does not match pinned test store")
        # Existing SAMPLE mappings are checked for conflicts, not treated as CJ mappings.
        sample_registry = JsonSupplierMappingLoader(
            ROOT / "supplier" / "samples" / "sample_supplier_mappings.json"
        ).load_registry()
        from shopify.client import ShopifyClient
        client = ShopifyClient(
            store_domain=SHOPIFY_STORE_DOMAIN, client_id=SHOPIFY_CLIENT_ID,
            client_secret=SHOPIFY_CLIENT_SECRET, api_version=SHOPIFY_API_VERSION,
        )
        load_dotenv(ROOT / ".env", override=False)
        with CJAuthClient(api_key=os.environ.get("CJ_API_KEY")) as cj:
            report = review_cj_shopify_candidate(
                catalog=CJCatalogService(cj), client=client, snapshot=snapshot,
                cj_pid=args.pid, cj_vid=args.vid,
                expected_shop_id=PINNED_SHOP, expected_domain=PINNED_DOMAIN,
                shopify_variant_id=args.shopify_variant_id,
                active_mappings=sample_registry.list_mappings(active_only=True),
                allow_draft=args.allow_draft,
            )
    except Exception as exc:
        # Never print exception text from raw network/authentication failures.
        print("STATUS: BLOCKED")
        print("REASON:", str(exc) if isinstance(exc, CJShopifyReviewError) else "CJ/Shopify read-only review unavailable")
        print("CJ/SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2
    print("STATUS:", report.status.value)
    print("CJ PID:", report.cj_pid)
    print("CJ VID:", report.cj_vid)
    print("CJ SKU:", report.cj_sku)
    print("CJ VARIANT NAME:", report.cj_name)
    print("SHOPIFY VARIANT ID:", report.shopify_variant_id or "NONE")
    print("SHOPIFY SKU:", report.shopify_sku or "NONE")
    if report.shopify_product_title:
        print("SHOPIFY PRODUCT:", report.shopify_product_title)
    if report.shopify_product_status:
        print("SHOPIFY PRODUCT STATUS:", report.shopify_product_status)
    if report.status.value == "DRAFT_HUMAN_PRODUCT_IDENTITY_REVIEW":
        print("NOTE: Draft has zero inventory; inspection only, not mapping approval.")
    print("EXACT SKU EQUALITY:", report.sku_exact)
    print("MAPPING VERIFIED:", report.mapping_verified)
    print("INVENTORY SOURCE-OF-TRUTH VERIFIED:", report.inventory_ownership_verified)
    print("SHOPIFY TARGET GENERATED:", report.shopify_target_quantity is not None)
    print("SHOPIFY WRITE AUTHORIZED:", report.shopify_write_authorized)
    print("NOTE: Identical SKUs are not proof of identical goods or sourcing rights.")
    print("NOTE: Existing AUTO-Cap-001 and AUTO-shirt-L are unrelated test products, not CJ mappings.")
    print("RESULT: READ-ONLY REVIEW COMPLETE | CJ/SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
