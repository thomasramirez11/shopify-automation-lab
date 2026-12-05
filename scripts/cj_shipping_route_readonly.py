"""V2.8D/6: Inspect CJ shipping methods and stock for one verified variant.

No Shopify API calls, no SQLite writes, no order/payment calls. A shipping
method query is CJ's documented POST endpoint but performs no mutation.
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
from supplier.adapters.cj_auth import CJAuthClient, CJAuthError
from supplier.adapters.cj_catalog import CJCatalogService, CJCatalogError
from supplier.policies.cj_shipping_route import (
    CJShippingReviewError, inspect_cj_shipping_route,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CJ variant shipping-method review (read only)")
    parser.add_argument("--pid", help="Real CJ product ID (PID)")
    parser.add_argument("--vid", help="Real CJ variant ID (VID)")
    parser.add_argument("--origin", help="CJ stock warehouse country, e.g. CN")
    parser.add_argument("--destination", help="Customer destination country, e.g. CO")
    parser.add_argument("--read", action="store_true", help="Allow CJ's limited query calls")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/6 CJ SHIPPING ROUTE REVIEW")
    print("MODE: CJ READ-ONLY VARIANTS, STOCK + SHIPPING METHOD QUERY")
    print("CJ ORDER/INVENTORY WRITES: 0 | SHOPIFY NETWORK/WRITES: 0 | SQLITE WRITES: 0")
    if not args.read:
        print("STATUS: NOT RUN — add --read to permit CJ catalog/route queries")
        return 0
    if not all((args.pid, args.vid, args.origin, args.destination)):
        print("STATUS: BLOCKED")
        print("REASON: --pid, --vid, --origin and --destination are required")
        return 2
    try:
        # Validate BEFORE loading secrets or sending any API request.
        from supplier.policies.cj_shipping_route import _ID, _COUNTRY
        if not (_ID.fullmatch(args.pid) and _ID.fullmatch(args.vid) and
                _COUNTRY.fullmatch(args.origin) and _COUNTRY.fullmatch(args.destination)):
            raise CJShippingReviewError("CJ IDs or country codes are malformed.")
        load_dotenv(ROOT / ".env", override=False)
        with CJAuthClient(api_key=os.environ.get("CJ_API_KEY")) as cj:
            report = inspect_cj_shipping_route(
                catalog=CJCatalogService(cj), logistics=cj, pid=args.pid,
                vid=args.vid, origin=args.origin, destination=args.destination,
            )
    except (CJAuthError, CJCatalogError, CJShippingReviewError) as exc:
        print("STATUS: BLOCKED")
        print("REASON:", str(exc))
        print("SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2
    print("STATUS:", report.status.value)
    print("CJ PID:", args.pid)
    print("CJ VID:", report.vid)
    print("CJ SKU:", report.sku)
    print("ORIGIN / DESTINATION:", report.origin, "/", report.destination)
    print("CJ-MANAGED UNITS AT ORIGIN:", report.cj_managed_units)
    print("FACTORY-REPORTED UNITS AT ORIGIN:", report.factory_reported_units)
    print("SHIPPING METHODS RETURNED:", len(report.names))
    for name in report.names:
        print("  METHOD:", name)
    print("NOTE: CJ method listing is not a shipment guarantee, quote, customs clearance, or stock allocation.")
    print("CJ SUPPLIER SOURCE TIMESTAMP VERIFIED:", report.source_timestamp_verified)
    print("CJ FULFILLMENT GUARANTEED:", report.fulfillment_guaranteed)
    print("CJ INVENTORY OWNERSHIP VERIFIED:", report.inventory_ownership_verified)
    print("SHOPIFY VARIANT MAPPING VERIFIED:", report.shopify_mapping_verified)
    print("SHOPIFY TARGET GENERATED:", report.shopify_target_quantity is not None)
    print("SHOPIFY INVENTORY WRITE AUTHORIZED:", report.shopify_write_authorized)
    print("RESULT: ROUTE REVIEW COMPLETE | CJ/SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
