"""V2.8D/11: bounded CJ catalog discovery, with no Shopify or SQLite calls."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from supplier.adapters.cj_auth import CJAuthClient, CJAuthError
from supplier.adapters.cj_catalog import CJCatalogService, CJCatalogError
from supplier.lifecycle.cj_managed_discovery import (
    CJDiscoveryError, discover_managed_candidates, validate_discovery_options,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only CJ-managed stock candidate discovery")
    parser.add_argument("--search", type=str, default="baseball cap", help="Supplier search term")
    parser.add_argument("--origin", default="CN", help="Warehouse country code, e.g. CN")
    parser.add_argument("--max-products", type=int, default=3, help="Maximum 3")
    parser.add_argument("--max-variants-per-product", type=int, default=2, help="Maximum 2")
    parser.add_argument("--max-stock-reads", type=int, default=4, help="Maximum 6")
    parser.add_argument("--read", action="store_true", help="Explicitly allow bounded CJ catalog GET requests")
    args = parser.parse_args(argv)

    print("SHOPIFY AUTOMATION LAB — V2.8D/11A CJ-MANAGED STOCK DISCOVERY")
    print("MODE: CJ AUTH + BOUNDED READ-ONLY CATALOG/VARIANT/STOCK GETS")
    print("CJ ORDER / INVENTORY WRITES: 0 | SHOPIFY NETWORK / WRITES: 0 | SQLITE WRITES: 0")
    if not args.read:
        print("STATUS: NOT_RUN — --read required to contact CJ")
        return 0
    try:
        # Reject all invalid bounds before creating an authenticated CJ client.
        discover_args = dict(
            search=args.search, origin_country=args.origin,
            max_products=args.max_products,
            max_variants_per_product=args.max_variants_per_product,
            max_stock_reads=args.max_stock_reads,
        )
        validate_discovery_options(**discover_args)
        load_dotenv(ROOT / ".env", override=False)
        with CJAuthClient(api_key=os.environ.get("CJ_API_KEY")) as cj:
            report = discover_managed_candidates(CJCatalogService(cj), **discover_args)
        print("STATUS:", report.status.value)
        print("SEARCH:", report.search, "| REVIEW ORIGIN:", report.origin_country)
        print("PRODUCTS FOUND / EXAMINED:", report.products_found, "/", report.products_examined)
        print("VARIANTS EXAMINED:", report.variants_examined)
        print("INVALID SKU ROWS SKIPPED (all returned rows):", report.invalid_sku_rows_skipped)
        print("STOCK READS:", report.stock_reads)
        print("ESTIMATED API POINTS FOR CATALOG CALLS:", report.api_points_upper_estimate)
        print("CJ-MANAGED WAREHOUSE CANDIDATES:", len(report.candidates))
        for item in report.candidates:
            print(f"  PID={item.pid} | VID={item.vid} | SKU={item.sku}")
            print(f"  {item.product_name} / {item.variant_name}")
            print(f"  ORIGIN={item.origin_country} | WAREHOUSE={item.warehouse} (area={item.area_id}) ")
            print(f"  CJ-managed={item.cj_managed_units} | factory={item.factory_units}")
            print(f"  OBSERVED_AT_UTC={item.observed_at_utc.isoformat()} (NOT supplier source freshness)")
        print("SUPPLIER SOURCE TIMESTAMP VERIFIED: False")
        print("SHIPPING VERIFIED: False | SHOPIFY MAPPING VERIFIED: False")
        print("INVENTORY SOURCE-OF-TRUTH VERIFIED: False")
        print("SHOPIFY TARGET GENERATED: False | SHOPIFY WRITE AUTHORIZED: False")
        print("RESULT: BOUNDED SUPPLIER DISCOVERY COMPLETE — NO SHOPIFY OR SQLITE WRITES")
        return 0
    except (CJAuthError, CJCatalogError, CJDiscoveryError) as exc:
        print("STATUS: BLOCKED")
        print("REASON:", str(exc))
        print("SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
