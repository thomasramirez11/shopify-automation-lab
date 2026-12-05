"""V2.8D/5 — Real CJ warehouse inventory eligibility *inspection*.

No Shopify client, no order / inventory writes, no SQLite writes.
`--review-origin` selects warehouses for hypothetical CJ-managed inventory
review, NOT permission to publish stock or an assertion of a shipping route.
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
from supplier.policies.cj_stock_eligibility import (
    CJStockPolicyError, CJStockReviewPolicy, review_cj_stock,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Review CJ warehouse stock without Shopify writes")
    parser.add_argument("--vid", help="Exact real CJ variant ID")
    parser.add_argument("--destination", help="Customer destination country code, e.g. CO")
    parser.add_argument("--review-origin", action="append", default=[], metavar="CC",
                        help="Warehouse origin country to examine; NOT shipping authorization")
    parser.add_argument("--read", action="store_true", help="Allow the single CJ warehouse GET")
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/5 CJ STOCK ELIGIBILITY")
    print("MODE: CJ AUTH + READ-ONLY STOCK GET; SHOPIFY CLIENT NOT CREATED")
    print("CJ WRITES: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    if not args.read:
        print("STATUS: NOT RUN — add --read for a real supplier inventory read")
        return 0
    if not args.vid or not args.destination:
        print("STATUS: BLOCKED")
        print("REASON: --vid and --destination are required for inspection")
        return 2
    try:
        policy = CJStockReviewPolicy(
            destination_country=args.destination,
            review_origin_countries=tuple(args.review_origin),
        )
        load_dotenv(ROOT / ".env", override=False)
        with CJAuthClient(api_key=os.environ.get("CJ_API_KEY")) as cj:
            observation = CJCatalogService(cj).stock(args.vid)
        result = review_cj_stock(observation, policy)
    except (CJAuthError, CJCatalogError, CJStockPolicyError) as exc:
        print("STATUS: BLOCKED")
        print("REASON:", str(exc))
        print("SHOPIFY TARGET GENERATED: False | SHOPIFY WRITES: 0")
        return 2

    print("STATUS:", result.status.value)
    print("CJ VARIANT ID:", result.vid)
    print("DESTINATION:", result.destination_country, "(shipping eligibility NOT verified)")
    print("REVIEW ORIGINS:", ", ".join(policy.review_origin_countries) or "NONE")
    print("API RETRIEVED AT UTC:", result.captured_at_utc.isoformat())
    print("NOTE: Retrieval timestamp does NOT establish supplier source-data freshness")
    print("WAREHOUSES:", len(result.warehouses))
    for wh in result.warehouses:
        print(f"  {wh.warehouse} ({wh.origin_country}, area={wh.area_id}): "
              f"total={wh.total_reported} CJ-managed={wh.cj_managed} "
              f"factory={wh.factory_reported} | status={wh.status.value} "
              f"| CJ-ONLY REVIEW PREVIEW={wh.preview_cj_only}")
    print("SUPPLIER SOURCE TIMESTAMP VERIFIED: False")
    print("SHIPPING ROUTE VERIFIED: False")
    print("INVENTORY SOURCE-OF-TRUTH VERIFIED: False")
    print("SHOPIFY TARGET GENERATED: False")
    print("SHOPIFY INVENTORY UPDATE AUTHORIZED: False")
    print("RESULT: SUPPLIER REVIEW COMPLETE | CJ WRITES: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
