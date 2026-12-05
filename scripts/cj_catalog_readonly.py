"""V2.8D/4: Explicit CJ catalog requests; no Shopify network or local writes."""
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CJ product and warehouse stock read-only inspection")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--search", metavar="TERM", help="Search CJ catalog (product IDs/SPUs)")
    modes.add_argument("--variants", metavar="CJ_PID", help="List variants for one CJ product")
    modes.add_argument("--stock", metavar="CJ_VID", help="Read CJ warehouse inventory for one variant")
    parser.add_argument("--limit", type=int, default=3, help="Search page size, maximum 5")
    parser.add_argument("--read", action="store_true", help="Explicitly allow CJ GET requests")
    args = parser.parse_args(argv)

    print("SHOPIFY AUTOMATION LAB — V2.8D/4 CJ CATALOG / WAREHOUSE READ")
    print("CJ OPERATION: AUTHENTICATION + ALLOWLISTED GET ONLY")
    print("SHOPIFY NETWORK/WRITES: 0 | CJ INVENTORY/ORDER WRITES: 0 | SQLITE WRITES: 0")
    if not args.read or all(x is None for x in (args.search, args.variants, args.stock)):
        print("STATUS: NOT RUN — supply --read and exactly one of --search, --variants, --stock")
        return 0
    load_dotenv(ROOT / ".env", override=False)
    try:
        with CJAuthClient(api_key=os.environ.get("CJ_API_KEY")) as cj:
            catalog = CJCatalogService(cj)
            if args.search is not None:
                products = catalog.search(args.search, limit=args.limit)
                print("STATUS: CJ_PRODUCTS_READ_ONLY")
                print("PRODUCTS SHOWN:", len(products))
                for product in products:
                    print(f"  PID={product.pid} | SPU={product.spu} | {product.name}")
                print("NEXT: use --variants CJ_PID --read with a real PID above")
            elif args.variants is not None:
                variants = catalog.variants(args.variants)
                print("STATUS: CJ_VARIANTS_READ_ONLY")
                print("VARIANTS FOUND:", len(variants))
                for v in variants[:12]:
                    print(f"  VID={v.vid} | SKU={v.sku} | {v.name}")
                if len(variants) > 12:
                    print("ADDITIONAL VARIANTS OMITTED:", len(variants) - 12)
                print("NEXT: use --stock CJ_VID --read with a real VID above")
            else:
                observation = catalog.stock(args.stock)
                print("STATUS: CJ_WAREHOUSE_STOCK_READ_ONLY")
                print("CJ VARIANT ID:", observation.vid)
                print("OBSERVED AT UTC (API retrieval time, NOT supplier feed timestamp):",
                      observation.observed_at_utc.isoformat())
                print("WAREHOUSES FOUND:", len(observation.warehouses))
                for wh in observation.warehouses:
                    print(f"  {wh.warehouse} ({wh.country}, area={wh.area_id}): "
                          f"total={wh.total_inventory}, "
                          f"CJ-managed={wh.cj_managed_inventory}, "
                          f"factory={wh.factory_inventory}")
                print("SHOPIFY INVENTORY UPDATE AUTHORIZED: False")
                print("NOTE: CJ stock quantities are not equivalent to sellable Shopify stock.")
        print("RESULT: READ-ONLY COMPLETE | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 0
    except (CJAuthError, CJCatalogError) as exc:
        print("STATUS: BLOCKED")
        print("REASON:", str(exc))
        print("SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
