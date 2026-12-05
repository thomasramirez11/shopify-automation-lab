"""V2.8D/2: authenticated supplier HTTPS -> V1 dry run; no Shopify calls."""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from supplier.adapters.https_json_supplier import HttpsJsonSupplierAdapter, HttpsSupplierError
from supplier.adapters.json_file_supplier import SupplierFeedError
from supplier.comparison.snapshot import SQLiteShopifyComparisonSnapshotAdapter, ShopifySnapshotError
from supplier.lifecycle.feed_to_plan import build_supplier_products_dry_run, FeedPlanError
from supplier.mapping.json_loader import SupplierMappingFeedError


@contextmanager
def _read_v1(path: Path):
    if not path.is_file():
        raise FeedPlanError("V1 SQLite database is missing.")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only authenticated HTTPS supplier preview")
    parser.add_argument("--endpoint", required=True, help="Verified supplier HTTPS JSON feed URL (no query)")
    parser.add_argument("--expected-host", required=True, help="Independently confirmed supplier host")
    parser.add_argument("--supplier", required=True, help="Normalized supplier code in mapping file")
    parser.add_argument("--mappings", required=True, help="Validated supplier-to-Shopify mapping JSON")
    parser.add_argument("--v1-db", default=str(ROOT / "data/shopify.db"))
    parser.add_argument("--token-env", default="SUPPLIER_FEED_TOKEN", help="Environment variable, not secret value")
    parser.add_argument("--max-age-hours", type=int, default=24)
    args = parser.parse_args(argv)
    print("SHOPIFY AUTOMATION LAB — V2.8D/2 AUTHENTICATED SUPPLIER PREVIEW")
    print("MODE: AUTHENTICATED HTTPS READ -> V1 SQLITE READ ONLY")
    print("SHOPIFY NETWORK: 0 | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    try:
        if not re.fullmatch(r"SUPPLIER_[A-Z0-9_]*TOKEN", args.token_env):
            raise FeedPlanError("Token variable must be a SUPPLIER_*TOKEN environment variable.")
        load_dotenv(ROOT / ".env", override=False)
        token = os.getenv(args.token_env)
        if not token:
            raise HttpsSupplierError("Supplier API token is missing.")
        adapter = HttpsJsonSupplierAdapter(
            endpoint=args.endpoint, expected_host=args.expected_host, bearer_token=token,
        )
        snapshot = adapter.fetch()
        with _read_v1(Path(args.v1_db)) as db:
            @contextmanager
            def connection_factory():
                yield db
            reader = SQLiteShopifyComparisonSnapshotAdapter(connection_factory=connection_factory)
            report = build_supplier_products_dry_run(
                products=snapshot.products, feed_digest=snapshot.content_sha256,
                mapping_path=args.mappings, supplier_code=args.supplier,
                snapshot_reader=reader.get_snapshot, max_age_hours=args.max_age_hours,
            )
    except (OSError, sqlite3.Error, HttpsSupplierError, SupplierFeedError,
            SupplierMappingFeedError, ShopifySnapshotError, FeedPlanError, ValueError) as exc:
        # No exception messages: third-party clients may include sensitive URLs.
        print("STATUS: BLOCKED — remote feed, mappings, or V1 data not trusted")
        print("ERROR TYPE:", type(exc).__name__)
        print("EXECUTION ALLOWED: False | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
        return 2
    print("PINNED SUPPLIER HOST:", snapshot.supplier_host)
    print("FEED BYTES:", snapshot.bytes_received)
    print("FEED SHA256:", report.feed_digest)
    print("MAPPING SHA256:", report.mapping_digest)
    print("FEED PRODUCTS:", report.feed_products, "| ACTIVE MAPPINGS:", report.mapped_products)
    print("STATUS:", report.status.value)
    print("REASON:", report.reason)
    if report.plan is not None and report.manifest is not None:
        print("PLAN SHA256:", report.plan.fingerprint)
        print("MANIFEST SHA256:", report.manifest.manifest_fingerprint)
        print("PLANNED CHANGES:", report.plan.planned_mutations)
        for item in report.plan.items:
            print(f"  {item.supplier_sku} -> {item.shopify_sku}: "
                  f"{item.current_inventory_quantity} -> {item.proposed_inventory_quantity} "
                  f"[{item.decision_status.value} / {item.decision_reason.value}]")
    print("EXECUTION ALLOWED: False | SHOPIFY WRITES: 0 | SQLITE WRITES: 0")
    return 0 if report.plan is not None else 2


if __name__ == "__main__":
    raise SystemExit(main())
